import argparse
import base64
import errno
import hashlib
import json
import re
import tempfile
import threading
import urllib.parse
import webbrowser
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import OUTPUT_ALIASES, OUTPUT_FORMATS, HwpError, convert, detect_kind, output_extension, render_pdf
from .netguard import BlockedAddress, hosted, open_url

STATIC_DIR = Path(__file__).resolve().parent / "static"
SOURCE_URL = "https://github.com/Xuf313/fileconv"
LOCAL_MAX_BYTES = 200 * 1024 * 1024
HOSTED_MAX_BYTES = 4 * 1024 * 1024 + 300 * 1024
MAX_PAGE_WIDTH = 1600
DRAIN_LIMIT_BYTES = 300 * 1024 * 1024
MAX_PAGES_PER_REQUEST = 4
CACHED_DOCUMENTS = 12
GENERIC_FAILURE = "This document couldn't be converted. It may be damaged or use features that aren't supported."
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


def max_bytes():
    return HOSTED_MAX_BYTES if hosted() else LOCAL_MAX_BYTES


def size_label(limit):
    return f"{limit / 1024 / 1024:.1f} MB".replace(".0 MB", " MB")


class PdfCache:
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


pdf_cache = PdfCache(CACHED_DOCUMENTS)


def render_pages(pdf_bytes, first, count, width):
    import pymupdf

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
        total = pdf.page_count
        images = []
        for number in range(first, min(first + count, total)):
            page = pdf[number]
            zoom = width / page.rect.width
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            images.append("data:image/jpeg;base64," + base64.b64encode(pixmap.tobytes("jpeg", jpg_quality=82)).decode("ascii"))
    return total, images


def fetch_web_page(url):
    with open_url(url, timeout=20, accept="text/html,*/*") as response:
        final_url = response.geturl()
        body = response.read(max_bytes() + 1)
        charset = response.headers.get_content_charset()
    if len(body) > max_bytes():
        raise HwpError(f"That page is larger than {size_label(max_bytes())}.")
    if charset and charset.lower() not in ("utf-8", "utf8"):
        try:
            body = body.decode(charset).encode("utf-8")
        except (LookupError, UnicodeDecodeError):
            pass
    title_match = re.search(rb"<title[^>]*>(.*?)</title>", body, re.S | re.I)
    title = title_match.group(1).decode("utf-8", "replace").strip() if title_match else ""
    host = urllib.parse.urlparse(final_url).netloc or "page"
    name = re.sub(r'[\\/:*?"<>|\s]+', " ", title or host).strip()[:80] or "page"
    return final_url, f"{name}.html", body


class ConverterHandler(BaseHTTPRequestHandler):
    def log_message(self, format_string, *arguments):
        pass

    def send_json(self, status, payload):
        self.send_bytes(status, json.dumps(payload).encode(), "application/json", {"Cache-Control": "no-store"})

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
        if length > max_bytes():
            remaining = min(length, DRAIN_LIMIT_BYTES)
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 1024 * 1024))
                if not chunk:
                    break
                remaining -= len(chunk)
            self.send_json(413, {"error": f"Files larger than {size_label(max_bytes())} can't be converted here."})
            return None
        return self.rfile.read(length)

    def do_GET(self):
        request_url = urlparse(self.path)
        if request_url.path in ("/", "/index.html"):
            self.send_bytes(200, (STATIC_DIR / "index.html").read_bytes(), "text/html; charset=utf-8",
                            {"Cache-Control": "no-store"})
        elif request_url.path == "/api/config":
            self.send_json(200, {"hosted": hosted(), "maxBytes": max_bytes(), "sourceUrl": SOURCE_URL})
        elif request_url.path == "/api/fetch":
            self.handle_fetch(parse_qs(request_url.query))
        else:
            self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        request_url = urlparse(self.path)
        query = parse_qs(request_url.query)
        file_name = Path(query.get("name", ["document"])[0]).name
        base_url = query.get("base", [None])[0]
        if request_url.path == "/api/convert":
            self.handle_convert(query, file_name, base_url)
        elif request_url.path == "/api/pages":
            self.handle_pages(query, file_name, base_url)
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
        if hosted() and len(body) > HOSTED_MAX_BYTES:
            self.send_json(413, {"error": f"The converted file is larger than {size_label(HOSTED_MAX_BYTES)}, "
                                          "which is the limit on this website."})
            return
        extension = result_path.suffix.lstrip(".")
        download_name = f"{Path(file_name).stem}.{extension}"
        self.send_bytes(200, body, CONTENT_TYPES.get(extension, "application/octet-stream"), {
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(download_name)}",
            "X-File-Extension": extension,
        })

    def handle_pages(self, query, file_name, base_url):
        upload = self.read_upload()
        if upload is None:
            return
        first = max(int(query.get("first", ["0"])[0]), 0)
        count = max(1, min(int(query.get("count", ["1"])[0]), MAX_PAGES_PER_REQUEST))
        width = max(120, min(int(query.get("width", ["900"])[0]), MAX_PAGE_WIDTH))
        key = hashlib.sha1(upload + file_name.encode() + (base_url or "").encode()).hexdigest()
        pdf_bytes = pdf_cache.get(key)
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
            pdf_cache.put(key, pdf_bytes)
        total, images = render_pages(pdf_bytes, first, count, width)
        self.send_json(200, {"pages": total, "first": first, "images": images})

    def handle_fetch(self, query):
        url = (query.get("url", [""])[0] or "").strip()
        if url and "://" not in url:
            url = "https://" + url
        try:
            final_url, name, body = fetch_web_page(url)
        except BlockedAddress:
            self.send_json(400, {"error": "Enter the address of a public web page, starting with http:// or https://."})
            return
        except HwpError as error:
            self.send_json(413, {"error": str(error)})
            return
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
