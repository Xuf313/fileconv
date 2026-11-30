import zipfile
import xml.dom.minidom
from pathlib import Path

import pytest

from hwpconv import convert, detect_kind, read_document

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
EXPECTED_TEXT = "한국형발사체"


def count_blocks(blocks, totals=None):
    totals = totals if totals is not None else {}
    for block in blocks:
        totals[type(block).__name__] = totals.get(type(block).__name__, 0) + 1
        for cell in getattr(block, "cells", []):
            count_blocks(cell.blocks, totals)
    return totals


def all_text(blocks):
    parts = []
    for block in blocks:
        parts.append(getattr(block, "text", ""))
        for cell in getattr(block, "cells", []):
            parts.append(all_text(cell.blocks))
    return " ".join(parts)


@pytest.fixture(scope="module")
def sources(tmp_path_factory):
    folder = tmp_path_factory.mktemp("sources")
    docx_path = convert(SAMPLES / "noori.hwp", folder / "noori.docx")
    pdf_path = convert(SAMPLES / "noori.hwp", folder / "noori.pdf")
    return {"docx": docx_path, "pdf": pdf_path, "hwp": SAMPLES / "noori.hwp"}


@pytest.mark.parametrize("kind", ["hwp", "docx", "pdf"])
def test_converts_to_hwpx(sources, kind, tmp_path):
    output_path = convert(sources[kind], tmp_path / "out.hwpx")
    with zipfile.ZipFile(output_path) as archive:
        assert archive.namelist()[0] == "mimetype"
        assert archive.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        assert archive.read("mimetype") == b"application/hwp+zip"
        for name in archive.namelist():
            if name.endswith((".xml", ".hpf", ".rdf")):
                xml.dom.minidom.parseString(archive.read(name))
    assert detect_kind(output_path) == "hwpx"
    document = read_document(output_path)
    totals = count_blocks(document.blocks)
    assert EXPECTED_TEXT in all_text(document.blocks)
    assert totals.get("Table", 0) >= 4
    assert totals.get("Image", 0) >= 4


def test_word_and_pdf_keep_structure(sources):
    original = count_blocks(read_document(sources["hwp"]).blocks)
    from_word = count_blocks(read_document(sources["docx"]).blocks)
    from_pdf = count_blocks(read_document(sources["pdf"]).blocks)
    assert from_word == original
    assert from_pdf["Image"] == original["Image"]
    assert from_pdf["Table"] >= original["Table"] - 1


def test_word_to_pdf(sources, tmp_path):
    output_path = convert(sources["docx"], tmp_path / "out.pdf")
    assert output_path.read_bytes().startswith(b"%PDF")
