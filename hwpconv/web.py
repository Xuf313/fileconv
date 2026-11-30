import argparse
import json
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import OUTPUT_ALIASES, HwpError, convert

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
CONTENT_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "hwpx": "application/hwp+zip",
}


class ConverterHandler(BaseHTTPRequestHandler):
    def log_message(self, format_string, *arguments):
        pass

    def send_json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if urlparse(self.path).path not in ("/", "/index.html"):
            self.send_json(404, {"error": "Not found"})
            return
        body = (STATIC_DIR / "index.html").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        request_url = urlparse(self.path)
        if request_url.path != "/api/convert":
            self.send_json(404, {"error": "Not found"})
            return
        query = parse_qs(request_url.query)
        output_format = OUTPUT_ALIASES.get(query.get("format", ["pdf"])[0], query.get("format", ["pdf"])[0])
        file_name = Path(query.get("name", ["document.hwp"])[0]).name
        if output_format not in CONTENT_TYPES:
            self.send_json(400, {"error": "Choose PDF, Word, or HWP as the output format."})
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            self.send_json(400, {"error": "The file is empty."})
            return
        if length > MAX_UPLOAD_BYTES:
            self.send_json(413, {"error": "The file is larger than 200 MB."})
            return
        upload = self.rfile.read(length)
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
                self.send_json(500, {"error": "This document couldn't be converted. It may be damaged or use features that aren't supported."})
                return
            body = output_path.read_bytes()
        download_name = f"{Path(file_name).stem}.{output_format}"
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPES[output_format])
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(download_name)}")
        self.end_headers()
        self.wfile.write(body)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="hwpconv-app", description="Open the HWP Converter in your browser.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    arguments = parser.parse_args(argv)
    server = ThreadingHTTPServer(("127.0.0.1", arguments.port), ConverterHandler)
    address = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"HWP Converter is running at {address}  (Ctrl+C to quit)")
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
