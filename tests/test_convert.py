import subprocess
from pathlib import Path

import pytest
from docx import Document as WordDocument

from hwpconv import HwpError, convert, read_document

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
EXPECTED_TEXT = "한국형발사체"


@pytest.mark.parametrize("sample_name", ["noori.hwp", "noori.hwpx"])
def test_reads_text_and_tables(sample_name):
    document = read_document(SAMPLES / sample_name)
    assert any(EXPECTED_TEXT in getattr(block, "text", "") for block in document.blocks)
    assert any(hasattr(block, "cells") for block in document.blocks)


@pytest.mark.parametrize("sample_name", ["noori.hwp", "noori.hwpx"])
def test_pdf_output(sample_name, tmp_path):
    output_path = convert(SAMPLES / sample_name, tmp_path / "out.pdf")
    extracted = subprocess.run(["pdftotext", str(output_path), "-"], capture_output=True, text=True).stdout
    assert EXPECTED_TEXT in extracted


@pytest.mark.parametrize("sample_name", ["noori.hwp", "noori.hwpx"])
def test_docx_output(sample_name, tmp_path):
    output_path = convert(SAMPLES / sample_name, tmp_path / "out.docx")
    word_document = WordDocument(str(output_path))
    body_text = "\n".join(paragraph.text for paragraph in word_document.paragraphs)
    assert EXPECTED_TEXT in body_text
    assert word_document.tables
    assert word_document.inline_shapes or any(table._tbl.xpath(".//pic:pic") for table in word_document.tables)


def test_rejects_unknown_format(tmp_path):
    bogus_path = tmp_path / "bogus.hwp"
    bogus_path.write_text("not a hwp file")
    with pytest.raises(HwpError):
        read_document(bogus_path)
