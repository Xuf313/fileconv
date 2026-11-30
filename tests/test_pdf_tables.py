from reportlab.pdfgen.canvas import Canvas

from hwpconv import convert, read_document
from hwpconv.model import Paragraph, Table
from hwpconv.pdf_writer import FONT_FAMILY, find_korean_font, register_fonts

PAGE_HEIGHT = 841.89
HEADER = ["step", "N", "D(u), p(u)", "D(v), p(v)"]
BODY = [["0", "t", "2,t", "4,t"], ["1", "tu", "", "4,t"], ["2", "tuv", "3,u", "5,v"]]
COLUMNS = [63, 100, 170, 260]


def draw_rule_table(canvas, top):
    canvas.setFont(FONT_FAMILY, 10)
    canvas.setLineWidth(0.8)
    canvas.line(56, PAGE_HEIGHT - top, 330, PAGE_HEIGHT - top)
    for index, text in enumerate(HEADER):
        canvas.drawString(COLUMNS[index], PAGE_HEIGHT - top - 13, text)
    canvas.setLineWidth(0.5)
    canvas.line(56, PAGE_HEIGHT - top - 19, 330, PAGE_HEIGHT - top - 19)
    for row_index, row in enumerate(BODY):
        for index, text in enumerate(row):
            canvas.drawString(COLUMNS[index], PAGE_HEIGHT - top - 32 - row_index * 13, text)
    canvas.setLineWidth(0.8)
    canvas.line(56, PAGE_HEIGHT - top - 32 - len(BODY) * 13 + 6, 330, PAGE_HEIGHT - top - 32 - len(BODY) * 13 + 6)


def build_pdf(path):
    register_fonts(*find_korean_font())
    canvas = Canvas(str(path), pagesize=(595.28, PAGE_HEIGHT))
    canvas.setFont(FONT_FAMILY, 12)
    canvas.drawString(56, PAGE_HEIGHT - 60, "출발 노드 t")
    draw_rule_table(canvas, 80)
    canvas.setFont(FONT_FAMILY, 10)
    canvas.drawString(56, PAGE_HEIGHT - 160, "최단 경로를 아래에 적는다.")
    for x_position, glyph in ((100, "가"), (118, "나"), (136, "다")):
        canvas.drawString(x_position, PAGE_HEIGHT - 180, glyph)
    canvas.drawCentredString(297, 30, "1")
    canvas.save()


def test_reads_rule_only_table(tmp_path):
    source = tmp_path / "rules.pdf"
    build_pdf(source)
    document = read_document(source)
    tables = [block for block in document.blocks if isinstance(block, Table)]
    assert len(tables) == 1
    table = tables[0]
    assert (table.rows, table.cols) == (4, 4)
    grid = [["" for _ in range(table.cols)] for _ in range(table.rows)]
    for cell in table.cells:
        grid[cell.row][cell.col] = " ".join(block.text for block in cell.blocks if isinstance(block, Paragraph))
    assert grid[0] == HEADER
    assert grid[1:] == BODY
    first_row = [cell for cell in table.cells if cell.row == 0]
    last_row = [cell for cell in table.cells if cell.row == table.rows - 1]
    assert all(cell.borders[0] > 0.7 for cell in first_row)
    assert all(cell.borders[2] > 0 for cell in first_row)
    assert all(cell.borders[2] > 0.7 for cell in last_row)
    assert all(cell.borders[1] == 0 and cell.borders[3] == 0 for cell in table.cells)

    texts = [block.text for block in document.blocks if isinstance(block, Paragraph)]
    assert "최단 경로를 아래에 적는다." in texts
    assert "가 나 다" in texts
    assert "1" not in texts


def test_rule_table_survives_word_and_hwp(tmp_path):
    source = tmp_path / "rules.pdf"
    build_pdf(source)
    for extension in ("docx", "hwpx"):
        result = convert(source, tmp_path / f"out.{extension}")
        tables = [block for block in read_document(result).blocks if isinstance(block, Table)]
        assert len(tables) == 1 and (tables[0].rows, tables[0].cols) == (4, 4)
