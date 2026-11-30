from docx import Document as open_word_document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import qn
from docx.table import Table as WordTable
from docx.text.paragraph import Paragraph as WordParagraph

from .images import normalize_image
from .model import Cell, Document, Image, PageBreak, Paragraph, Run, Table

EMU_PER_POINT = 12700
TWIPS_PER_POINT = 20
WORD_TO_HWP_LINE_RATIO = 1.4
ALIGNMENTS = {
    WD_ALIGN_PARAGRAPH.CENTER: "center",
    WD_ALIGN_PARAGRAPH.RIGHT: "right",
    WD_ALIGN_PARAGRAPH.JUSTIFY: "justify",
    WD_ALIGN_PARAGRAPH.DISTRIBUTE: "justify",
    WD_ALIGN_PARAGRAPH.LEFT: "left",
}


def style_chain(style):
    while style is not None:
        yield style
        style = style.base_style


def first_defined(values, default):
    for value in values:
        if value is not None:
            return value
    return default


def points(length, default=0.0):
    return length.pt if length is not None else default


class DocxReader:
    def __init__(self, path):
        self.word = open_word_document(str(path))
        self.document = Document()
        normal = self.word.styles["Normal"] if "Normal" in [style.name for style in self.word.styles] else None
        self.default_size = first_defined((style.font.size.pt if style.font.size else None
                                           for style in style_chain(normal)), 11.0) if normal else 11.0

    def read(self):
        section = self.word.sections[0]
        document = self.document
        document.page_width = points(section.page_width, 595.28)
        document.page_height = points(section.page_height, 841.89)
        document.margin_left = points(section.left_margin, 72.0)
        document.margin_right = points(section.right_margin, 72.0)
        document.margin_top = points(section.top_margin, 72.0)
        document.margin_bottom = points(section.bottom_margin, 72.0)
        document.title = self.word.core_properties.title or ""
        document.blocks = self.read_container(self.word.element.body, self.word)
        return document

    def read_container(self, element, parent):
        blocks = []
        for child in element.iterchildren():
            if child.tag == qn("w:p"):
                blocks.extend(self.convert_paragraph(WordParagraph(child, parent)))
            elif child.tag == qn("w:tbl"):
                blocks.append(self.convert_table(WordTable(child, parent)))
            elif child.tag == qn("w:sdt"):
                content = child.find(qn("w:sdtContent"))
                if content is not None:
                    blocks.extend(self.read_container(content, parent))
        return blocks

    def paragraph_format_value(self, word_paragraph, attribute):
        own = getattr(word_paragraph.paragraph_format, attribute)
        styles = style_chain(word_paragraph.style)
        return first_defined([own] + [getattr(style.paragraph_format, attribute) for style in styles], None)

    def run_style(self, word_run, word_paragraph):
        styles = list(style_chain(word_run.style)) + list(style_chain(word_paragraph.style))

        def resolve(attribute, default):
            return first_defined([getattr(word_run.font, attribute)] + [getattr(style.font, attribute) for style in styles], default)

        size = resolve("size", None)
        color_format = word_run.font.color
        color = None
        if color_format is not None and color_format.type is not None and color_format.rgb is not None:
            color = f"#{str(color_format.rgb).lower()}"
            if color == "#000000":
                color = None
        return {
            "size": size.pt if size is not None else self.default_size,
            "bold": bool(resolve("bold", False)),
            "italic": bool(resolve("italic", False)),
            "underline": bool(resolve("underline", False)),
            "color": color,
        }

    def convert_paragraph(self, word_paragraph):
        paragraph = Paragraph()
        alignment = self.paragraph_format_value(word_paragraph, "alignment")
        paragraph.align = ALIGNMENTS.get(alignment, "left")
        paragraph.left_indent = points(self.paragraph_format_value(word_paragraph, "left_indent"))
        paragraph.right_indent = points(self.paragraph_format_value(word_paragraph, "right_indent"))
        paragraph.first_line_indent = points(self.paragraph_format_value(word_paragraph, "first_line_indent"))
        paragraph.space_before = points(self.paragraph_format_value(word_paragraph, "space_before"))
        paragraph.space_after = points(self.paragraph_format_value(word_paragraph, "space_after"))
        line_spacing = self.paragraph_format_value(word_paragraph, "line_spacing")
        rule = self.paragraph_format_value(word_paragraph, "line_spacing_rule")
        images = []
        break_before = bool(self.paragraph_format_value(word_paragraph, "page_break_before"))
        break_after = False

        for item in word_paragraph.iter_inner_content():
            word_runs = item.runs if hasattr(item, "runs") else [item]
            for word_run in word_runs:
                style = self.run_style(word_run, word_paragraph)
                for child in word_run._element.iterchildren():
                    if child.tag == qn("w:t"):
                        self.append_text(paragraph, child.text or "", style)
                    elif child.tag == qn("w:tab"):
                        self.append_text(paragraph, "\t", style)
                    elif child.tag == qn("w:br") and child.get(qn("w:type")) == "page":
                        if paragraph.runs:
                            break_after = True
                        else:
                            break_before = True
                    elif child.tag in (qn("w:br"), qn("w:cr")):
                        self.append_text(paragraph, "\n", style)
                    elif child.tag == qn("w:drawing"):
                        images.extend(self.drawing_images(child))

        if isinstance(line_spacing, float):
            paragraph.line_spacing = max(1.0, line_spacing * WORD_TO_HWP_LINE_RATIO)
        elif line_spacing is not None and rule in (WD_LINE_SPACING.EXACTLY, WD_LINE_SPACING.AT_LEAST):
            paragraph.line_spacing = max(1.0, line_spacing.pt / paragraph.max_size)
        if (break_before or break_after) and not paragraph.runs and not images:
            return [PageBreak()]
        blocks = [paragraph] + images if paragraph.runs or not images else images
        if break_before:
            blocks.insert(0, PageBreak())
        if break_after:
            blocks.append(PageBreak())
        return blocks

    def append_text(self, paragraph, text, style):
        if not text:
            return
        last = paragraph.runs[-1] if paragraph.runs else None
        if last and all(getattr(last, key) == value for key, value in style.items()):
            last.text += text
        else:
            paragraph.runs.append(Run(text=text, **style))

    def drawing_images(self, drawing):
        images = []
        extents = drawing.findall(".//" + qn("wp:extent"))
        for index, blip in enumerate(drawing.findall(".//" + qn("a:blip"))):
            relation_id = blip.get(qn("r:embed"))
            part = self.word.part.related_parts.get(relation_id)
            if part is None:
                continue
            data = normalize_image(part.blob)
            if not data:
                continue
            width = height = 0.0
            if index < len(extents):
                width = int(extents[index].get("cx", "0")) / EMU_PER_POINT
                height = int(extents[index].get("cy", "0")) / EMU_PER_POINT
            images.append(Image(data=data, width=width, height=height))
        return images

    def convert_table(self, word_table):
        grid_widths = [int(column.get(qn("w:w"), "0")) / TWIPS_PER_POINT
                       for column in word_table._tbl.tblGrid.findall(qn("w:gridCol"))]
        rows = word_table._tbl.tr_lst
        table = Table(rows=len(rows), cols=len(grid_widths))
        open_cells = {}
        for row_index, row in enumerate(rows):
            col_index = 0
            grid_before = row.trPr.find(qn("w:gridBefore")) if row.trPr is not None else None
            if grid_before is not None:
                col_index = int(grid_before.get(qn("w:val"), "0"))
            for tc in row.tc_lst:
                span = tc.grid_span
                vertical_merge = tc.vMerge
                if vertical_merge == "continue" and col_index in open_cells:
                    open_cells[col_index].rowspan += 1
                else:
                    cell = Cell(row=row_index, col=col_index, colspan=span,
                                width=sum(grid_widths[col_index:col_index + span]))
                    cell.blocks = self.read_container(tc, word_table)
                    table.cells.append(cell)
                    if vertical_merge == "restart":
                        open_cells[col_index] = cell
                    else:
                        open_cells.pop(col_index, None)
                col_index += span
            table.cols = max(table.cols, col_index)
        return table


def read_docx(path):
    return DocxReader(path).read()
