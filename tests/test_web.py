import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from hwpconv.web import ConverterHandler

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture(scope="module")
def server_address():
    server = ThreadingHTTPServer(("127.0.0.1", 0), ConverterHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def post(url, body):
    request = urllib.request.Request(url, data=body, method="POST")
    return urllib.request.urlopen(request)


def test_serves_page(server_address):
    page = urllib.request.urlopen(server_address + "/").read().decode()
    assert "<title>HWP Converter</title>" in page


@pytest.mark.parametrize("output_format, signature", [("pdf", b"%PDF"), ("docx", b"PK")])
def test_converts_upload(server_address, output_format, signature):
    response = post(f"{server_address}/api/convert?format={output_format}&name=noori.hwp",
                    (SAMPLES / "noori.hwp").read_bytes())
    assert response.read(4).startswith(signature)
    assert f"noori.{output_format}" in response.headers["Content-Disposition"]


def test_reports_readable_error(server_address):
    with pytest.raises(urllib.error.HTTPError) as caught:
        post(f"{server_address}/api/convert?format=pdf&name=notes.hwp", b"plain text")
    assert caught.value.code == 422
    assert json.loads(caught.value.read())["error"] == "This isn't a valid .hwp file. It may be damaged."


@pytest.mark.parametrize("sample_name", ["noori.hwp", "noori.hwpx"])
def test_document_pages(server_address, sample_name):
    response = post(f"{server_address}/api/document?name={sample_name}", (SAMPLES / sample_name).read_bytes())
    payload = json.loads(response.read())
    assert payload["pages"] >= 2
    page = urllib.request.urlopen(f"{server_address}/api/document/{payload['id']}/page/1?width=300")
    assert page.headers["Content-Type"] == "image/png"
    assert page.read(8) == b"\x89PNG\r\n\x1a\n"


def test_converts_to_every_format(server_address):
    body = (SAMPLES / "noori.hwp").read_bytes()
    for output_format in ["pdfa", "pptx", "xlsx", "jpg", "png", "html", "md", "txt"]:
        response = post(f"{server_address}/api/convert?format={output_format}&name=noori.hwp", body)
        assert response.headers["X-File-Extension"] in (output_format, "pdf", "zip")
        assert len(response.read()) > 100
