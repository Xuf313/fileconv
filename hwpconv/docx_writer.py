import io

from docx import Document as WordDocument
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from .model import Image, PageBreak, Paragraph, Table

ALIGNMENTS = {"left": WD_ALIGN_PARAGRAPH.LEFT, "right": WD_ALIGN_PARAGRAPH.RIGHT,
              "center": WD_ALIGN_PARAGRAPH.CENTER, "justify": WD_ALIGN_PARAGRAPH.JUSTIFY}
DEFAULT_FONT = "Malgun Gothic"
CELL_MARGIN = Pt(2)


def set_run_font(run, font_name):
    run.font.name = font_name
    run_properties = run._element.get_or_add_rPr()
    fonts = run_properties.find(qn("w:rFonts"))
    if fonts is None:
        fonts = run_properties.makeelement(qn("w:rFonts"), {})
        run_properties.insert(0, fonts)
    fonts.set(qn("w:eastAsia"), font_name)


TC_BORDER_SUCCESSORS = {qn(f"w:{name}") for name in ("shd", "noWrap", "tcMar", "textDirection", "tcFitText", "vAlign", "hideMark")}


def set_cell_borders(word_cell, top, right, bottom, left):
    cell_properties = word_cell._tc.get_or_add_tcPr()
    existing = cell_properties.find(qn("w:tcBorders"))
    if existing is not None:
        cell_properties.remove(existing)
    borders = cell_properties.makeelement(qn("w:tcBorders"), {})
    for side, width in (("top", top), ("left", left), ("bottom", bottom), ("right", right)):
        if width > 0:
            attributes = {qn("w:val"): "single", qn("w:sz"): str(max(2, int(round(width * 8)))), qn("w:space"): "0", qn("w:color"): "000000"}
        else:
            attributes = {qn("w:val"): "nil"}
        borders.append(borders.makeelement(qn(f"w:{side}"), attributes))
    successor = next((child for child in cell_properties if child.tag in TC_BORDER_SUCCESSORS), None)
    if successor is not None:
        successor.addprevious(borders)
    else:
        cell_properties.append(borders)


def set_cell_margins(word_table, margin):
    table_properties = word_table._tbl.tblPr
    margins = table_properties.makeelement(qn("w:tblCellMar"), {})
    for side in ("top", "left", "bottom", "right"):
        edge = margins.makeelement(qn(f"w:{side}"), {qn("w:w"): str(int(margin.pt * 20)), qn("w:type"): "dxa"})
        margins.append(edge)
    table_properties.append(margins)


def fill_paragraph(word_paragraph, paragraph, font_name):
    word_paragraph.alignment = ALIGNMENTS.get(paragraph.align, WD_ALIGN_PARAGRAPH.LEFT)
    paragraph_format = word_paragraph.paragraph_format
    hanging = max(-paragraph.first_line_indent, 0.0)
    paragraph_format.left_indent = Pt(paragraph.left_indent + hanging)
    paragraph_format.right_indent = Pt(paragraph.right_indent)
    paragraph_format.first_line_indent = Pt(paragraph.first_line_indent)
    paragraph_format.space_before = Pt(paragraph.space_before)
    paragraph_format.space_after = Pt(paragraph.space_after)
    paragraph_format.line_spacing_rule = WD_LINE_SPACING.AT_LEAST
    paragraph_format.line_spacing = Pt(paragraph.max_size * max(paragraph.line_spacing, 1.0))
    for run in paragraph.runs:
        if not run.text:
            continue
        word_run = word_paragraph.add_run(run.text)
        word_run.bold = run.bold or None
        word_run.italic = run.italic or None
        word_run.underline = run.underline or None
        word_run.font.size = Pt(run.size)
        if run.color:
            word_run.font.color.rgb = RGBColor.from_string(run.color.lstrip("#").upper())
        set_run_font(word_run, font_name)


def add_image(word_paragraph, image, max_width):
    width = image.width or max_width
    scale = min(1.0, max_width / width) if width else 1.0
    word_paragraph.add_run().add_picture(io.BytesIO(image.data), width=Pt(width * scale))


class BlockWriter:
    def __init__(self, container, font_name, available_width, is_cell=False):
        self.container = container
        self.font_name = font_name
        self.available_width = available_width
        self.reusable_paragraph = container.paragraphs[0] if is_cell and container.paragraphs else None

    def next_paragraph(self):
        if self.reusable_paragraph is not None:
            paragraph, self.reusable_paragraph = self.reusable_paragraph, None
            return paragraph
        return self.container.add_paragraph()

    def write(self, blocks):
        break_pending = False
        for block in blocks:
            if isinstance(block, PageBreak):
                break_pending = hasattr(self.container, "add_page_break") and self.container.paragraphs != []
                continue
            if isinstance(block, (Paragraph, Image)):
                paragraph = self.next_paragraph()
                if isinstance(block, Paragraph):
                    fill_paragraph(paragraph, block, self.font_name)
                else:
                    add_image(paragraph, block, self.available_width)
                if break_pending:
                    paragraph.paragraph_format.page_break_before = True
                    break_pending = False
            elif isinstance(block, Table) and block.rows and block.cols:
                if break_pending:
                    self.container.add_page_break()
                    break_pending = False
                self.reusable_paragraph = None
                self.write_table(block)

    def write_table(self, table):
        widths = table.column_widths(self.available_width)
        word_table = self.container.add_table(rows=table.rows, cols=table.cols)
        custom_borders = table.has_custom_borders
        if not custom_borders:
            word_table.style = "Table Grid"
        word_table.alignment = WD_TABLE_ALIGNMENT.CENTER if table.align == "center" else WD_TABLE_ALIGNMENT.LEFT
        word_table.autofit = False
        for grid_column, width in zip(word_table._tbl.tblGrid.gridCol_lst, widths):
            grid_column.w = Pt(width)
        set_cell_margins(word_table, CELL_MARGIN)
        for row in word_table.rows:
            for col_index, word_cell in enumerate(row.cells):
                word_cell.width = Pt(widths[col_index])
        for cell in table.cells:
            if cell.row >= table.rows or cell.col >= table.cols:
                continue
            last_row = min(cell.row + cell.rowspan, table.rows) - 1
            last_col = min(cell.col + cell.colspan, table.cols) - 1
            word_cell = word_table.cell(cell.row, cell.col)
            if last_row > cell.row or last_col > cell.col:
                word_cell = word_cell.merge(word_table.cell(last_row, last_col))
            if custom_borders:
                top, right, bottom, left = cell.edge_widths()
                set_cell_borders(word_cell, top, right, bottom if last_row == cell.row else 0.0, left)
                if last_row > cell.row:
                    set_cell_borders(word_table.cell(last_row, cell.col), 0.0, right, bottom, left)
            cell_width = sum(widths[cell.col:last_col + 1]) - 10
            BlockWriter(word_cell, self.font_name, max(cell_width, 20), is_cell=True).write(cell.blocks)


def write_docx(document, output_path, font_name=DEFAULT_FONT):
    word_document = WordDocument()
    section = word_document.sections[0]
    section.page_width = Pt(document.page_width)
    section.page_height = Pt(document.page_height)
    section.left_margin = Pt(document.margin_left)
    section.right_margin = Pt(document.margin_right)
    section.top_margin = Pt(document.margin_top)
    section.bottom_margin = Pt(document.margin_bottom)
    normal_style = word_document.styles["Normal"]
    normal_style.font.name = font_name
    normal_style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), font_name)
    if document.title:
        word_document.core_properties.title = document.title
    BlockWriter(word_document, font_name, document.body_width).write(document.blocks)
    word_document.save(str(output_path))
