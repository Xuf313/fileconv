import argparse
import errno
import json
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import OUTPUT_ALIASES, HwpError, convert, detect_kind

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
PREVIEW_WIDTH = 360
GENERIC_FAILURE = "This document couldn't be converted. It may be damaged or use features that aren't supported."
CONTENT_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "hwpx": "application/hwp+zip",
}


def render_preview(input_path, work_dir):
    import pymupdf

    pdf_path = input_path
    if detect_kind(input_path) != "pdf":
        pdf_path = Path(work_dir) / "preview.pdf"
        convert(input_path, pdf_path, "pdf")
    with pymupdf.open(str(pdf_path)) as pdf:
        if not pdf.page_count:
            raise HwpError("This document has no pages.")
        page = pdf[0]
        zoom = PREVIEW_WIDTH / page.rect.width
        return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")


class ConverterHandler(BaseHTTPRequestHandler):
    def log_message(self, format_string, *arguments):
        pass

    def send_json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_bytes(status, body, "application/json")

    def send_bytes(self, status, body, content_type, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if urlparse(self.path).path not in ("/", "/index.html"):
            self.send_json(404, {"error": "Not found"})
            return
        self.send_bytes(200, (STATIC_DIR / "index.html").read_bytes(), "text/html; charset=utf-8",
                        {"Cache-Control": "no-store"})

    def read_upload(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            self.send_json(400, {"error": "The file is empty."})
            return None
        if length > MAX_UPLOAD_BYTES:
            self.send_json(413, {"error": "The file is larger than 200 MB."})
            return None
        return self.rfile.read(length)

    def do_POST(self):
        request_url = urlparse(self.path)
        query = parse_qs(request_url.query)
        file_name = Path(query.get("name", ["document"])[0]).name
        if request_url.path == "/api/convert":
            self.handle_convert(query, file_name)
        elif request_url.path == "/api/preview":
            self.handle_preview(file_name)
        else:
            self.send_json(404, {"error": "Not found"})

    def handle_convert(self, query, file_name):
        requested = query.get("format", ["pdf"])[0]
        output_format = OUTPUT_ALIASES.get(requested, requested)
        if output_format not in CONTENT_TYPES:
            self.send_json(400, {"error": "Choose PDF, Word, or HWP as the output format."})
            return
        upload = self.read_upload()
        if upload is None:
            return
        with tempfile.TemporaryDirectory() as work_dir:
            input_path = Path(work_dir) / ("input" + (Path(file_name).suffix or ".bin"))
            output_path = Path(work_dir) / f"output.{output_format}"
            input_path.write_bytes(upload)
            try:
                convert(input_path, output_path, output_format)
            except HwpError as error:
                self.send_json(422, {"error": str(error)})
                return
            except Exception:
                self.send_json(500, {"error": GENERIC_FAILURE})
                return
            body = output_path.read_bytes()
        download_name = f"{Path(file_name).stem}.{output_format}"
        self.send_bytes(200, body, CONTENT_TYPES[output_format],
                        {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(download_name)}"})

    def handle_preview(self, file_name):
        upload = self.read_upload()
        if upload is None:
            return
        with tempfile.TemporaryDirectory() as work_dir:
            input_path = Path(work_dir) / ("input" + (Path(file_name).suffix or ".bin"))
            input_path.write_bytes(upload)
            try:
                image = render_preview(input_path, work_dir)
            except HwpError as error:
                self.send_json(422, {"error": str(error)})
                return
            except Exception:
                self.send_json(500, {"error": GENERIC_FAILURE})
                return
        self.send_bytes(200, image, "image/png")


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
