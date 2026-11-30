import argparse
import errno
import hashlib
import json
import re
import tempfile
import threading
import urllib.parse
import urllib.request
import webbrowser
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import OUTPUT_ALIASES, OUTPUT_FORMATS, HwpError, convert, detect_kind, output_extension, render_pdf

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_PAGE_WIDTH = 1600
CACHED_DOCUMENTS = 24
GENERIC_FAILURE = "This document couldn't be converted. It may be damaged or use features that aren't supported."
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
CONTENT_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "hwpx": "application/hwp+zip",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "jpg": "image/jpeg",
    "png": "image/png",
    "zip": "application/zip",
    "html": "text/html; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
}


class PageCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key]
        return None

    def put(self, key, pdf_bytes):
        with self.lock:
            self.entries[key] = pdf_bytes
            self.entries.move_to_end(key)
            while len(self.entries) > self.capacity:
                self.entries.popitem(last=False)


page_cache = PageCache(CACHED_DOCUMENTS)


def page_count(pdf_bytes):
    import pymupdf

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
        return pdf.page_count


def render_page(pdf_bytes, page_number, width):
    import pymupdf

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
        page = pdf[max(0, min(page_number, pdf.page_count - 1))]
        zoom = width / page.rect.width
        return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")


def fetch_web_page(url):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*"})
    with urllib.request.urlopen(request, timeout=20) as response:
        final_url = response.geturl()
        body = response.read(MAX_UPLOAD_BYTES)
        charset = response.headers.get_content_charset()
    if charset and charset.lower() not in ("utf-8", "utf8"):
        try:
            body = body.decode(charset).encode("utf-8")
        except (LookupError, UnicodeDecodeError):
            pass
    title_match = re.search(rb"<title[^>]*>(.*?)</title>", body, re.S | re.I)
    title = title_match.group(1).decode("utf-8", "replace").strip() if title_match else ""
    host = urllib.parse.urlparse(final_url).netloc or "page"
    name = re.sub(r'[\\/:*?"<>|]+', " ", title or host).strip()[:80] or "page"
    return final_url, f"{name}.html", body


class ConverterHandler(BaseHTTPRequestHandler):
    def log_message(self, format_string, *arguments):
        pass

    def send_json(self, status, payload):
        self.send_bytes(status, json.dumps(payload).encode(), "application/json")

    def send_bytes(self, status, body, content_type, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def read_upload(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            self.send_json(400, {"error": "The file is empty."})
            return None
        if length > MAX_UPLOAD_BYTES:
            self.send_json(413, {"error": "The file is larger than 200 MB."})
            return None
        return self.rfile.read(length)

    def do_GET(self):
        request_url = urlparse(self.path)
        match = re.fullmatch(r"/api/document/([0-9a-f]{40})/page/(\d+)", request_url.path)
        if request_url.path in ("/", "/index.html"):
            self.send_bytes(200, (STATIC_DIR / "index.html").read_bytes(), "text/html; charset=utf-8",
                            {"Cache-Control": "no-store"})
        elif request_url.path == "/api/fetch":
            self.handle_fetch(parse_qs(request_url.query))
        elif match:
            pdf_bytes = page_cache.get(match.group(1))
            if pdf_bytes is None:
                self.send_json(404, {"error": "This preview has expired. Open it again."})
                return
            query = parse_qs(request_url.query)
            width = max(120, min(int(query.get("width", ["900"])[0]), MAX_PAGE_WIDTH))
            image = render_page(pdf_bytes, int(match.group(2)), width)
            self.send_bytes(200, image, "image/png", {"Cache-Control": "max-age=3600"})
        else:
            self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        request_url = urlparse(self.path)
        query = parse_qs(request_url.query)
        file_name = Path(query.get("name", ["document"])[0]).name
        base_url = query.get("base", [None])[0]
        if request_url.path == "/api/convert":
            self.handle_convert(query, file_name, base_url)
        elif request_url.path == "/api/document":
            self.handle_document(file_name, base_url)
        else:
            self.send_json(404, {"error": "Not found"})

    def handle_convert(self, query, file_name, base_url):
        requested = query.get("format", ["pdf"])[0].lower()
        output_format = OUTPUT_ALIASES.get(requested, requested)
        if output_format not in OUTPUT_FORMATS:
            self.send_json(400, {"error": "Choose one of the listed formats."})
            return
        upload = self.read_upload()
        if upload is None:
            return
        with tempfile.TemporaryDirectory() as work_dir:
            input_path = Path(work_dir) / ("input" + (Path(file_name).suffix or ".bin"))
            output_path = Path(work_dir) / f"output.{output_extension(output_format)}"
            input_path.write_bytes(upload)
            try:
                result_path = Path(convert(input_path, output_path, output_format, base_url=base_url))
            except HwpError as error:
                self.send_json(422, {"error": str(error)})
                return
            except Exception:
                self.send_json(500, {"error": GENERIC_FAILURE})
                return
            body = result_path.read_bytes()
        extension = result_path.suffix.lstrip(".")
        download_name = f"{Path(file_name).stem}.{extension}"
        self.send_bytes(200, body, CONTENT_TYPES.get(extension, "application/octet-stream"), {
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(download_name)}",
            "X-File-Extension": extension,
        })

    def handle_document(self, file_name, base_url):
        upload = self.read_upload()
        if upload is None:
            return
        key = hashlib.sha1(upload + file_name.encode() + (base_url or "").encode()).hexdigest()
        pdf_bytes = page_cache.get(key)
        if pdf_bytes is None:
            with tempfile.TemporaryDirectory() as work_dir:
                input_path = Path(work_dir) / ("input" + (Path(file_name).suffix or ".bin"))
                input_path.write_bytes(upload)
                try:
                    pdf_path = render_pdf(input_path, Path(work_dir) / "preview.pdf", detect_kind(input_path),
                                          base_url=base_url)
                    pdf_bytes = pdf_path.read_bytes()
                except HwpError as error:
                    self.send_json(422, {"error": str(error)})
                    return
                except Exception:
                    self.send_json(500, {"error": GENERIC_FAILURE})
                    return
            page_cache.put(key, pdf_bytes)
        self.send_json(200, {"id": key, "pages": page_count(pdf_bytes)})

    def handle_fetch(self, query):
        url = (query.get("url", [""])[0] or "").strip()
        if url and "://" not in url:
            url = "https://" + url
        if not url.lower().startswith(("http://", "https://")):
            self.send_json(400, {"error": "Enter a web address that starts with http:// or https://."})
            return
        try:
            final_url, name, body = fetch_web_page(url)
        except Exception:
            self.send_json(502, {"error": "That page couldn't be opened. Check the address and your internet connection."})
            return
        self.send_bytes(200, body, "text/html; charset=utf-8", {
            "X-File-Name": quote(name),
            "X-Base-Url": quote(final_url, safe=":/?&=#%"),
        })


def start_server(port):
    try:
        return ThreadingHTTPServer(("127.0.0.1", port), ConverterHandler)
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        return ThreadingHTTPServer(("127.0.0.1", 0), ConverterHandler)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="hwpconv-app", description="Open the HWP Converter in your browser.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    arguments = parser.parse_args(argv)
    server = start_server(arguments.port)
    address = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"HWP Converter is running at {address}  (press Ctrl+C to quit)")
    if not arguments.no_browser:
        threading.Timer(0.4, webbrowser.open, [address]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
