import io
import shutil
import zipfile
from pathlib import Path

import pikepdf
import pytest
from PIL import Image as PILImage
from PIL import ImageDraw

from hwpconv import OUTPUT_FORMATS, convert, detect_kind, output_extension, read_document
from hwpconv.pdfa import fonts_embedded

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
SOURCE_NAMES = ["noori.hwp", "noori.hwpx", "noori.docx", "noori.pdf", "report.pptx", "sales.xlsx",
                "photo.jpg", "photo.png", "page.html", "notes.md", "memo.txt"]
EXPECTED_TEXT = {
    "noori": "한국형발사체", "report": "지역별 실적", "sales": "서울", "page": "행사 안내",
    "notes": "회의록", "memo": "회의",
}


def build_sources(folder):
    shutil.copy(SAMPLES / "noori.hwp", folder / "noori.hwp")
    shutil.copy(SAMPLES / "noori.hwpx", folder / "noori.hwpx")
    convert(SAMPLES / "noori.hwp", folder / "noori.docx")
    convert(SAMPLES / "noori.hwp", folder / "noori.pdf")

    picture = PILImage.new("RGB", (640, 400), "#2b6cb0")
    ImageDraw.Draw(picture).rectangle((40, 40, 600, 360), outline="white", width=6)
    picture.save(folder / "photo.jpg", quality=90)
    picture.convert("RGBA").save(folder / "photo.png")

    from pptx import Presentation
    from pptx.util import Inches
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "분기 보고서"
    slide.placeholders[1].text_frame.text = "매출 12% 증가"
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "지역별 실적"
    table = slide.shapes.add_table(3, 3, Inches(1), Inches(2), Inches(8), Inches(1.5)).table
    for row_index, values in enumerate([["지역", "매출", "성장"], ["서울", "1,200", "8%"], ["부산", "640", "15%"]]):
        for col_index, value in enumerate(values):
            table.cell(row_index, col_index).text = value
    buffer = io.BytesIO()
    picture.save(buffer, format="PNG")
    buffer.seek(0)
    slide.shapes.add_picture(buffer, Inches(6.5), Inches(4.2), Inches(2.4))
    deck.save(folder / "report.pptx")

    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    sheet.title = "매출"
    sheet.append(["2026년 매출 요약"])
    sheet.merge_cells("A1:C1")
    sheet.append(["지역", "1분기", "2분기"])
    sheet.append(["서울", 1200, 1350.5])
    book.save(folder / "sales.xlsx")

    (folder / "page.html").write_text(
        "<html><head><title>안내</title></head><body><h1>행사 안내</h1><p><b>정기 총회</b></p>"
        "<table><tr><th>항목</th><th colspan=2>내용</th></tr><tr><td>준비물</td><td>신분증</td><td>필기구</td></tr></table>"
        "</body></html>", encoding="utf-8")
    (folder / "notes.md").write_text("# 회의록\n\n- 예산 검토\n\n| 항목 | 담당 |\n| --- | --- |\n| 예산 | 김민수 |\n", encoding="utf-8")
    (folder / "memo.txt").write_text("메모\n내일 회의.\n", encoding="utf-8")


@pytest.fixture(scope="module")
def sources(tmp_path_factory):
    folder = tmp_path_factory.mktemp("sources")
    build_sources(folder)
    return folder


def all_text(blocks):
    parts = []
    for block in blocks:
        parts.append(getattr(block, "text", ""))
        for cell in getattr(block, "cells", []):
            parts.append(all_text(cell.blocks))
    return " ".join(parts)


@pytest.mark.parametrize("source_name", SOURCE_NAMES)
@pytest.mark.parametrize("output_format", OUTPUT_FORMATS)
def test_every_conversion(sources, tmp_path, source_name, output_format):
    source = sources / source_name
    result = Path(convert(source, tmp_path / f"out.{output_extension(output_format)}", output_format))
    assert result.exists() and result.stat().st_size > 0
    stem = source.stem
    if output_format in ("jpg", "png"):
        if result.suffix == ".zip":
            with zipfile.ZipFile(result) as archive:
                assert len(archive.namelist()) > 1
        else:
            PILImage.open(result).verify()
        return
    if output_format == "pdfa":
        with pikepdf.open(result) as pdf:
            assert pdf.open_metadata().get("pdfaid:part") == "2"
            assert "/OutputIntents" in pdf.Root
            assert fonts_embedded(pdf)
    if stem in EXPECTED_TEXT and output_format not in ("pptx",):
        assert EXPECTED_TEXT[stem] in all_text(read_document(result).blocks)


def test_detects_every_input(sources):
    kinds = {name: detect_kind(sources / name) for name in SOURCE_NAMES}
    assert kinds == {"noori.hwp": "hwp", "noori.hwpx": "hwpx", "noori.docx": "docx", "noori.pdf": "pdf",
                     "report.pptx": "pptx", "sales.xlsx": "xlsx", "photo.jpg": "image", "photo.png": "image",
                     "page.html": "html", "notes.md": "md", "memo.txt": "txt"}


def test_pptx_keeps_editable_text(sources, tmp_path):
    from pptx import Presentation
    result = convert(sources / "noori.hwp", tmp_path / "out.pptx")
    deck = Presentation(str(result))
    text = " ".join(shape.text_frame.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame)
    assert "한국형발사체" in text
