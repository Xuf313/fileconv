import json
import threading
import urllib.error
import urllib.parse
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
def test_page_previews(server_address, sample_name):
    body = (SAMPLES / sample_name).read_bytes()
    response = post(f"{server_address}/api/pages?name={sample_name}&first=1&count=2&width=300", body)
    payload = json.loads(response.read())
    assert payload["pages"] >= 3
    assert payload["first"] == 1
    assert len(payload["images"]) == 2
    assert all(image.startswith("data:image/jpeg;base64,") for image in payload["images"])


def test_hosted_limits_and_blocked_addresses(server_address, monkeypatch):
    monkeypatch.setenv("HWPCONV_HOSTED", "1")
    config = json.loads(urllib.request.urlopen(f"{server_address}/api/config").read())
    assert config["hosted"] is True and config["maxBytes"] < 5 * 1024 * 1024
    with pytest.raises(urllib.error.HTTPError) as too_big:
        post(f"{server_address}/api/convert?format=pdf&name=big.txt", b"a" * (config["maxBytes"] + 1))
    assert too_big.value.code == 413
    for address in ("http://127.0.0.1:8765/", "http://169.254.169.254/latest/meta-data/", "http://localhost/", "file:///etc/passwd"):
        with pytest.raises(urllib.error.HTTPError) as blocked:
            urllib.request.urlopen(f"{server_address}/api/fetch?url={urllib.parse.quote(address)}")
        assert blocked.value.code == 400


def test_converts_to_every_format(server_address):
    body = (SAMPLES / "noori.hwp").read_bytes()
    for output_format in ["pdfa", "pptx", "xlsx", "jpg", "png", "html", "md", "txt"]:
        response = post(f"{server_address}/api/convert?format={output_format}&name=noori.hwp", body)
        assert response.headers["X-File-Extension"] in (output_format, "pdf", "zip")
        assert len(response.read()) > 100
