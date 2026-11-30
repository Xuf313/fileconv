import io
import shutil
import subprocess
import unicodedata
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image as FlowImage
from reportlab.platypus import Paragraph as FlowParagraph
from reportlab.platypus import PageBreak as FlowPageBreak
from reportlab.platypus import SimpleDocTemplate, Spacer
from reportlab.platypus import Table as FlowTable
from reportlab.platypus import TableStyle

from .model import Image, PageBreak, Paragraph, Table

FONT_FAMILY = "HwpBody"
ALIGNMENTS = {"left": TA_LEFT, "right": TA_RIGHT, "center": TA_CENTER, "justify": TA_JUSTIFY}
FONT_CANDIDATES = [
    ("NanumGothic", "NanumGothic:bold"),
    ("Noto Sans CJK KR", "Noto Sans CJK KR:bold"),
    ("Malgun Gothic", "Malgun Gothic:bold"),
    ("UnDotum", "UnDotum:bold"),
]
FONT_FALLBACK_PATHS = [
    ("/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf"),
    ("C:/Windows/Fonts/malgun.ttf", "C:/Windows/Fonts/malgunbd.ttf"),
    (str(Path.home() / "Library/Fonts/NanumGothic.ttf"), str(Path.home() / "Library/Fonts/NanumGothicBold.ttf")),
    ("/Library/Fonts/NanumGothic.ttf", "/Library/Fonts/NanumGothicBold.ttf"),
    ("/System/Library/Fonts/Supplemental/AppleGothic.ttf", "/System/Library/Fonts/Supplemental/AppleGothic.ttf"),
    ("/Library/Fonts/AppleGothic.ttf", "/Library/Fonts/AppleGothic.ttf"),
]
CELL_PADDING = 3


class GlyphResolver:
    def __init__(self):
        self.primary_chars = set()
        self.fallback_fonts = {}
        self.char_fonts = {}

    def load(self, font_name):
        self.primary_chars = set(pdfmetrics.getFont(font_name).face.charToGlyph)

    def fallback_font_for(self, char):
        if char in self.char_fonts:
            return self.char_fonts[char]
        font_name = None
        path = fc_match(f":charset={ord(char):x}")
        if path:
            font_name = self.fallback_fonts.get(path)
            if font_name is None:
                try:
                    font_name = f"HwpFallback{len(self.fallback_fonts)}"
                    pdfmetrics.registerFont(TTFont(font_name, path))
                    if ord(char) not in pdfmetrics.getFont(font_name).face.charToGlyph:
                        font_name = None
                except Exception:
                    font_name = None
                self.fallback_fonts[path] = font_name
        self.char_fonts[char] = font_name
        return font_name

    def markup(self, text):
        parts = []
        for char in text:
            if char in "\n\t" or ord(char) in self.primary_chars:
                parts.append(escape(char))
                continue
            normalized = unicodedata.normalize("NFKC", char)
            if normalized and all(ord(item) in self.primary_chars for item in normalized):
                parts.append(escape(normalized))
                continue
            font_name = self.fallback_font_for(char)
            parts.append(f'<font name="{font_name}">{escape(char)}</font>' if font_name else escape(char))
        return "".join(parts)


glyph_resolver = GlyphResolver()


def fc_match(pattern):
    if not shutil.which("fc-match"):
        return None
    result = subprocess.run(["fc-match", "-f", "%{file}", pattern], capture_output=True, text=True)
    path = result.stdout.strip()
    return path if path.lower().endswith((".ttf", ".otf")) and Path(path).exists() else None


BUNDLED_FONTS = Path(__file__).resolve().parent / "fonts"


def find_korean_font(regular_override=None, bold_override=None):
    if regular_override:
        return regular_override, bold_override or regular_override
    bundled_regular, bundled_bold = BUNDLED_FONTS / "NanumGothic.ttf", BUNDLED_FONTS / "NanumGothicBold.ttf"
    if bundled_regular.exists():
        return str(bundled_regular), str(bundled_bold if bundled_bold.exists() else bundled_regular)
    for regular_pattern, bold_pattern in FONT_CANDIDATES:
        regular = fc_match(regular_pattern)
        family_key = regular_pattern.replace(" ", "").lower()[:6]
        if regular and family_key in Path(regular).name.lower():
            return regular, fc_match(bold_pattern) or regular
    for regular, bold in FONT_FALLBACK_PATHS:
        if Path(regular).exists():
            return regular, bold if Path(bold).exists() else regular
    raise RuntimeError("No Korean TrueType font found. Install NanumGothic or pass --font PATH.")


def register_fonts(regular_path, bold_path):
    if FONT_FAMILY in pdfmetrics.getRegisteredFontNames():
        return
    pdfmetrics.registerFont(TTFont(FONT_FAMILY, regular_path))
    pdfmetrics.registerFont(TTFont(FONT_FAMILY + "-Bold", bold_path))
    pdfmetrics.registerFontFamily(FONT_FAMILY, normal=FONT_FAMILY, bold=FONT_FAMILY + "-Bold",
                                  italic=FONT_FAMILY, boldItalic=FONT_FAMILY + "-Bold")
    glyph_resolver.load(FONT_FAMILY)


def run_markup(run):
    text = glyph_resolver.markup(run.text).replace("\n", "<br/>").replace("\t", "&nbsp;" * 4)
    text = text.replace("  ", " &nbsp;")
    if run.bold:
        text = f"<b>{text}</b>"
    if run.italic:
        text = f"<i>{text}</i>"
    if run.underline:
        text = f"<u>{text}</u>"
    color_attribute = f' color="{run.color}"' if run.color else ""
    return f'<font size="{run.size:.1f}"{color_attribute}>{text}</font>'


def build_paragraph(paragraph):
    size = paragraph.max_size
    hanging = max(-paragraph.first_line_indent, 0.0)
    style = ParagraphStyle(
        "hwp", fontName=FONT_FAMILY, fontSize=size, leading=size * max(paragraph.line_spacing, 1.0),
        alignment=ALIGNMENTS.get(paragraph.align, TA_LEFT), wordWrap="CJK",
        leftIndent=paragraph.left_indent + hanging, rightIndent=paragraph.right_indent,
        firstLineIndent=paragraph.first_line_indent, spaceBefore=paragraph.space_before,
        spaceAfter=paragraph.space_after,
    )
    markup = "".join(run_markup(run) for run in paragraph.runs if run.text)
    return FlowParagraph(markup or "&nbsp;", style)


def build_image(image, max_width, max_height):
    flow_image = FlowImage(io.BytesIO(image.data))
    width = image.width or flow_image.imageWidth * 0.75
    height = image.height or flow_image.imageHeight * 0.75
    scale = min(1.0, max_width / width if width else 1.0, max_height / height if height else 1.0)
    flow_image.drawWidth = width * scale
    flow_image.drawHeight = height * scale
    return flow_image


def build_table(table, available_width, max_height):
    widths = table.column_widths(available_width)
    grid = [["" for _ in range(table.cols)] for _ in range(table.rows)]
    commands = [
        ("FONTNAME", (0, 0), (-1, -1), FONT_FAMILY),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), CELL_PADDING),
        ("BOTTOMPADDING", (0, 0), (-1, -1), CELL_PADDING),
    ]
    paddings = [min(CELL_PADDING, width / 4) for width in widths]
    for col_index, padding in enumerate(paddings):
        commands.append(("LEFTPADDING", (col_index, 0), (col_index, -1), padding))
        commands.append(("RIGHTPADDING", (col_index, 0), (col_index, -1), padding))
    for cell in table.cells:
        if cell.row >= table.rows or cell.col >= table.cols:
            continue
        last_col = min(cell.col + cell.colspan, table.cols) - 1
        last_row = min(cell.row + cell.rowspan, table.rows) - 1
        cell_width = sum(widths[cell.col:last_col + 1]) - paddings[cell.col] - paddings[last_col]
        grid[cell.row][cell.col] = build_flowables(cell.blocks, max(cell_width, 1), max_height)
        if last_col > cell.col or last_row > cell.row:
            commands.append(("SPAN", (cell.col, cell.row), (last_col, last_row)))
        top, right, bottom, left = cell.edge_widths()
        start, end = (cell.col, cell.row), (last_col, last_row)
        for command, width, first, second in (("LINEABOVE", top, start, (last_col, cell.row)),
                                               ("LINEBELOW", bottom, (cell.col, last_row), end),
                                               ("LINEBEFORE", left, start, (cell.col, last_row)),
                                               ("LINEAFTER", right, (last_col, cell.row), end)):
            if width > 0:
                commands.append((command, first, second, width, colors.black))
    table_align = "CENTER" if table.align == "center" else "LEFT"
    return FlowTable(grid, colWidths=widths, style=TableStyle(commands), splitInRow=1, hAlign=table_align)


def build_flowables(blocks, available_width, max_height):
    flowables = []
    for block in blocks:
        if isinstance(block, Paragraph):
            flowables.append(build_paragraph(block))
        elif isinstance(block, Image):
            flowables.append(build_image(block, available_width, max_height))
        elif isinstance(block, Table) and block.rows and block.cols:
            flowables.append(build_table(block, available_width, max_height))
            flowables.append(Spacer(1, 4))
        elif isinstance(block, PageBreak) and flowables:
            flowables.append(FlowPageBreak())
    while flowables and isinstance(flowables[-1], FlowPageBreak):
        flowables.pop()
    return flowables


def write_pdf(document, output_path, font_path=None, bold_font_path=None):
    register_fonts(*find_korean_font(font_path, bold_font_path))
    template = SimpleDocTemplate(
        str(output_path),
        pagesize=(document.page_width, document.page_height),
        leftMargin=document.margin_left,
        rightMargin=document.margin_right,
        topMargin=document.margin_top,
        bottomMargin=document.margin_bottom,
        title=document.title,
        initialFontName=FONT_FAMILY,
    )
    max_height = document.page_height - document.margin_top - document.margin_bottom - 12
    template.build(build_flowables(document.blocks, template.width, max_height))
