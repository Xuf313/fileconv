import base64
import io
import re
import urllib.parse
from html import escape
from html.parser import HTMLParser

from PIL import Image as PILImage

from .images import normalize_image
from .model import Cell, Document, Image, PageBreak, Paragraph, Run, Table

TEXT_ENCODINGS = ("utf-8-sig", "utf-16", "cp949", "euc-kr", "latin-1")
HEADING_SIZES = {"h1": 24.0, "h2": 20.0, "h3": 17.0, "h4": 15.0, "h5": 13.0, "h6": 12.0}
BODY_SIZE = 10.5
BLOCK_TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre", "section", "article",
              "header", "footer", "main", "aside", "nav", "figure", "figcaption", "dt", "dd", "address", "caption"}
SKIPPED_TAGS = {"script", "style", "noscript", "template", "svg", "head", "button", "select", "iframe", "canvas"}
VOID_TAGS = {"br", "img", "hr", "meta", "link", "input", "col", "area", "base", "wbr", "source"}
MAX_REMOTE_IMAGES = 40
MAX_REMOTE_IMAGE_BYTES = 8 * 1024 * 1024


def decode_text(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    for encoding in TEXT_ENCODINGS:
        if encoding == "utf-16":
            continue
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def read_txt(path):
    document = Document()
    text = decode_text(open(path, "rb").read()).replace("\r\n", "\n").replace("\r", "\n")
    for page_index, page_text in enumerate(text.split("\f")):
        if page_index:
            document.blocks.append(PageBreak())
        for line in page_text.split("\n"):
            document.blocks.append(Paragraph(runs=[Run(text=line, size=BODY_SIZE)] if line else [], line_spacing=1.5))
    while document.blocks and isinstance(document.blocks[-1], Paragraph) and not document.blocks[-1].runs:
        document.blocks.pop()
    return document


def block_plain_text(block):
    if isinstance(block, Paragraph):
        return block.text
    if isinstance(block, Table):
        return "\n".join(table_rows_text(block))
    return ""


def table_rows_text(table):
    grid = [["" for _ in range(table.cols)] for _ in range(table.rows)]
    for cell in table.cells:
        if cell.row < table.rows and cell.col < table.cols:
            grid[cell.row][cell.col] = " ".join(block_plain_text(block).replace("\n", " ") for block in cell.blocks).strip()
    return ["\t".join(row).rstrip() for row in grid]


def write_txt(document, output_path):
    lines = []
    for block in document.blocks:
        if isinstance(block, PageBreak):
            lines.append("\f")
        elif isinstance(block, Paragraph):
            lines.append(block.text)
        elif isinstance(block, Table):
            lines.extend(table_rows_text(block))
            lines.append("")
    text = "\n".join(lines).replace("\n\f\n", "\n\f")
    with open(output_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text.rstrip("\n") + "\n")


def parse_style(style):
    rules = {}
    for declaration in (style or "").split(";"):
        if ":" in declaration:
            name, value = declaration.split(":", 1)
            rules[name.strip().lower()] = value.strip().lower()
    return rules


def css_length_to_points(value, base_size):
    match = re.match(r"(-?[\d.]+)\s*(pt|px|em|rem|%)?", value or "")
    if not match:
        return None
    number = float(match.group(1))
    unit = match.group(2) or "px"
    return {"pt": number, "px": number * 0.75, "em": number * base_size, "rem": number * BODY_SIZE,
            "%": number / 100 * base_size}[unit]


def css_color(value):
    value = (value or "").strip()
    if re.fullmatch(r"#[0-9a-f]{6}", value):
        return value
    if re.fullmatch(r"#[0-9a-f]{3}", value):
        return "#" + "".join(char * 2 for char in value[1:])
    match = re.fullmatch(r"rgba?\((\d+)\s*,\s*(\d+)\s*,\s*(\d+).*\)", value)
    if match:
        return "#" + "".join(f"{min(int(part), 255):02x}" for part in match.groups())
    return None


class TableBuilder:
    def __init__(self):
        self.table = Table(rows=0, cols=0)
        self.row = -1
        self.occupied = set()
        self.cell = None

    def start_row(self):
        self.row += 1

    def start_cell(self, colspan, rowspan, width):
        if self.row < 0:
            self.start_row()
        col = 0
        while (self.row, col) in self.occupied:
            col += 1
        for row_offset in range(rowspan):
            for col_offset in range(colspan):
                self.occupied.add((self.row + row_offset, col + col_offset))
        self.cell = Cell(row=self.row, col=col, rowspan=rowspan, colspan=colspan, width=width)
        self.table.cells.append(self.cell)
        return self.cell

    def finish(self):
        if self.table.cells:
            self.table.rows = max(cell.row + cell.rowspan for cell in self.table.cells)
            self.table.cols = max(cell.col + cell.colspan for cell in self.table.cells)
        return self.table


class HtmlToDocument(HTMLParser):
    def __init__(self, base_url=None):
        super().__init__(convert_charrefs=True)
        self.document = Document()
        self.base_url = base_url
        self.remote_images = 0
        self.containers = [self.document.blocks]
        self.tables = []
        self.styles = [{"size": BODY_SIZE, "bold": False, "italic": False, "underline": False, "color": None}]
        self.tag_stack = []
        self.paragraph = None
        self.align_stack = ["left"]
        self.list_stack = []
        self.skip_depth = 0
        self.preformatted = 0
        self.in_title = False
        self.title_parts = []

    @property
    def blocks(self):
        return self.containers[-1]

    def flush(self):
        if self.paragraph is not None:
            if self.paragraph.runs:
                self.paragraph.runs[-1].text = self.paragraph.runs[-1].text.rstrip(" ")
                self.paragraph.runs = [run for run in self.paragraph.runs if run.text]
            if self.paragraph.runs:
                self.blocks.append(self.paragraph)
            self.paragraph = None

    def current_paragraph(self):
        if self.paragraph is None:
            self.paragraph = Paragraph(align=self.align_stack[-1], line_spacing=1.5,
                                       left_indent=12.0 * len(self.list_stack))
        return self.paragraph

    def push_style(self, **changes):
        style = dict(self.styles[-1])
        style.update({key: value for key, value in changes.items() if value is not None})
        self.styles.append(style)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag in SKIPPED_TAGS:
            if tag not in VOID_TAGS:
                self.skip_depth += 1
                self.tag_stack.append(tag)
            return
        if tag == "title":
            self.in_title = True
        if self.skip_depth:
            if tag not in VOID_TAGS:
                self.tag_stack.append(tag)
            return
        rules = parse_style(attributes.get("style"))
        if "page-break-before" in rules or rules.get("break-before") == "page":
            self.flush()
            self.blocks.append(PageBreak())

        if tag == "br":
            self.add_text("\n", raw=True)
            return
        if tag == "img":
            self.add_image(attributes)
            return
        if tag == "hr":
            self.flush()
            return
        if tag in VOID_TAGS:
            return

        self.tag_stack.append(tag)
        size = self.styles[-1]["size"]
        bold = italic = underline = None
        if tag in HEADING_SIZES:
            size, bold = HEADING_SIZES[tag], True
        if tag in ("b", "strong", "th"):
            bold = True
        if tag in ("i", "em", "cite"):
            italic = True
        if tag in ("u", "ins"):
            underline = True
        if rules.get("font-weight") in ("bold", "bolder", "600", "700", "800", "900"):
            bold = True
        if rules.get("font-style") == "italic":
            italic = True
        if "underline" in rules.get("text-decoration", ""):
            underline = True
        if "font-size" in rules:
            size = css_length_to_points(rules["font-size"], size) or size
        self.push_style(size=size, bold=bold, italic=italic, underline=underline, color=css_color(rules.get("color")))

        align = rules.get("text-align") or (attributes.get("align") or "").lower()
        align = {"center": "center", "right": "right", "justify": "justify", "left": "left"}.get(align, self.align_stack[-1])
        self.align_stack.append(align)

        if tag in ("ul", "ol"):
            self.flush()
            self.list_stack.append({"ordered": tag == "ol", "counter": 0})
        elif tag == "li":
            self.flush()
            marker = "• "
            if self.list_stack:
                state = self.list_stack[-1]
                state["counter"] += 1
                if state["ordered"]:
                    marker = f"{state['counter']}. "
            self.add_text(marker, raw=True)
        elif tag == "pre":
            self.flush()
            self.preformatted += 1
        elif tag == "table":
            self.flush()
            self.tables.append(TableBuilder())
        elif tag == "tr" and self.tables:
            self.tables[-1].start_row()
        elif tag in ("td", "th") and self.tables:
            self.flush()
            width = css_length_to_points(rules.get("width") or attributes.get("width"), BODY_SIZE) or 0.0
            cell = self.tables[-1].start_cell(int(attributes.get("colspan") or 1), int(attributes.get("rowspan") or 1), width)
            self.containers.append(cell.blocks)
        elif tag in BLOCK_TAGS:
            self.flush()
            if tag in HEADING_SIZES:
                paragraph = self.current_paragraph()
                paragraph.space_before = 10.0
                paragraph.space_after = 4.0

    def handle_endtag(self, tag):
        if tag in VOID_TAGS or tag not in self.tag_stack:
            if tag == "title":
                self.in_title = False
            return
        while self.tag_stack:
            open_tag = self.tag_stack.pop()
            self.close_tag(open_tag)
            if open_tag == tag:
                break

    def close_tag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in SKIPPED_TAGS:
            self.skip_depth = max(self.skip_depth - 1, 0)
            return
        if self.skip_depth:
            return
        if len(self.styles) > 1:
            self.styles.pop()
        if len(self.align_stack) > 1:
            self.align_stack.pop()
        if tag in ("td", "th") and self.tables:
            self.flush()
            if len(self.containers) > 1:
                self.containers.pop()
        elif tag == "table" and self.tables:
            self.flush()
            table = self.tables.pop().finish()
            if table.cells:
                self.blocks.append(table)
        elif tag in ("ul", "ol"):
            self.flush()
            if self.list_stack:
                self.list_stack.pop()
        elif tag == "pre":
            self.flush()
            self.preformatted = max(self.preformatted - 1, 0)
        elif tag in BLOCK_TAGS:
            self.flush()

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)
            return
        if self.skip_depth:
            return
        self.add_text(data)

    def add_text(self, text, raw=False):
        if not raw and not self.preformatted:
            text = re.sub(r"\s+", " ", text)
            if not text.strip() and (self.paragraph is None or not self.paragraph.runs):
                return
            if self.paragraph is None or not self.paragraph.runs or self.paragraph.runs[-1].text.endswith((" ", "\n")):
                text = text.lstrip(" ")
        if not text:
            return
        paragraph = self.current_paragraph()
        style = self.styles[-1]
        last = paragraph.runs[-1] if paragraph.runs else None
        if last and all(getattr(last, key) == value for key, value in style.items()):
            last.text += text
        else:
            paragraph.runs.append(Run(text=text, **style))

    def add_image(self, attributes):
        source = attributes.get("src") or ""
        data = None
        if source.startswith("data:") and "," in source:
            header, payload = source.split(",", 1)
            try:
                data = base64.b64decode(payload) if ";base64" in header else urllib.parse.unquote_to_bytes(payload)
            except ValueError:
                data = None
        elif self.base_url and source and self.remote_images < MAX_REMOTE_IMAGES:
            self.remote_images += 1
            data = fetch_bytes(urllib.parse.urljoin(self.base_url, source), MAX_REMOTE_IMAGE_BYTES)
        data = normalize_image(data) if data else None
        if not data:
            return
        width = css_length_to_points(attributes.get("width"), BODY_SIZE) or 0.0
        height = css_length_to_points(attributes.get("height"), BODY_SIZE) or 0.0
        if width and not height or height and not width:
            with PILImage.open(io.BytesIO(data)) as picture:
                ratio = picture.height / picture.width if picture.width else 1
            height = height or width * ratio
            width = width or height / ratio if ratio else width
        self.flush()
        self.blocks.append(Image(data=data, width=width, height=height))

    def result(self):
        while self.tag_stack:
            self.close_tag(self.tag_stack.pop())
        self.flush()
        while self.tables:
            table = self.tables.pop().finish()
            if table.cells:
                self.document.blocks.append(table)
        self.document.title = " ".join("".join(self.title_parts).split())
        return self.document


def fetch_bytes(url, limit):
    from .netguard import open_url

    try:
        with open_url(url, timeout=15) as response:
            return response.read(limit + 1)[:limit]
    except Exception:
        return None


def html_to_document(html, base_url=None):
    parser = HtmlToDocument(base_url=base_url)
    parser.feed(html)
    parser.close()
    return parser.result()


def read_html(path, base_url=None):
    return html_to_document(decode_text(open(path, "rb").read()), base_url=base_url)


def read_markdown(path):
    import markdown

    text = decode_text(open(path, "rb").read())
    html = markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists", "nl2br"])
    return html_to_document(html)


def image_data_uri(image):
    with PILImage.open(io.BytesIO(image.data)) as picture:
        media_type = {"JPEG": "image/jpeg", "PNG": "image/png", "GIF": "image/gif"}.get(picture.format, "image/png")
    return f"data:{media_type};base64,{base64.b64encode(image.data).decode('ascii')}"


def run_html(run, body_size):
    text = escape(run.text).replace("\n", "<br>").replace("\t", "&emsp;")
    styles = []
    if abs(run.size - body_size) > 0.1:
        styles.append(f"font-size:{run.size:g}pt")
    if run.color:
        styles.append(f"color:{run.color}")
    if run.bold:
        text = f"<b>{text}</b>"
    if run.italic:
        text = f"<i>{text}</i>"
    if run.underline:
        text = f"<u>{text}</u>"
    return f'<span style="{";".join(styles)}">{text}</span>' if styles else text


def paragraph_html(paragraph, body_size):
    styles = []
    if paragraph.align != "left":
        styles.append(f"text-align:{paragraph.align}")
    hanging = max(-paragraph.first_line_indent, 0.0)
    if paragraph.left_indent + hanging:
        styles.append(f"margin-left:{paragraph.left_indent + hanging:g}pt")
    if paragraph.first_line_indent:
        styles.append(f"text-indent:{paragraph.first_line_indent:g}pt")
    if paragraph.space_before:
        styles.append(f"margin-top:{paragraph.space_before:g}pt")
    if paragraph.space_after:
        styles.append(f"margin-bottom:{paragraph.space_after:g}pt")
    if abs(paragraph.line_spacing - 1.6) > 0.01:
        styles.append(f"line-height:{paragraph.line_spacing:.2f}")
    content = "".join(run_html(run, body_size) for run in paragraph.runs if run.text) or "&nbsp;"
    style_attribute = f' style="{";".join(styles)}"' if styles else ""
    return f"<p{style_attribute}>{content}</p>"


def blocks_html(blocks, body_size, available_width):
    parts = []
    for block in blocks:
        if isinstance(block, Paragraph):
            parts.append(paragraph_html(block, body_size))
        elif isinstance(block, Image):
            width = min(block.width or available_width, available_width)
            parts.append(f'<p><img src="{image_data_uri(block)}" style="width:{width:g}pt;max-width:100%" alt=""></p>')
        elif isinstance(block, Table) and block.rows and block.cols:
            parts.append(table_html(block, body_size, available_width))
        elif isinstance(block, PageBreak):
            parts.append('<div class="page-break" style="break-after:page"></div>')
    return "\n".join(parts)


def table_html(table, body_size, available_width):
    widths = table.column_widths(available_width)
    anchored = {}
    for cell in table.cells:
        if cell.row < table.rows and cell.col < table.cols:
            anchored.setdefault(cell.row, []).append(cell)
    rows = []
    for row_index in range(table.rows):
        cells = []
        for cell in sorted(anchored.get(row_index, []), key=lambda item: item.col):
            colspan = min(cell.colspan, table.cols - cell.col)
            rowspan = min(cell.rowspan, table.rows - cell.row)
            span = (f' colspan="{colspan}"' if colspan > 1 else "") + (f' rowspan="{rowspan}"' if rowspan > 1 else "")
            width = sum(widths[cell.col:cell.col + colspan])
            content = blocks_html(cell.blocks, body_size, width) or "&nbsp;"
            edges = cell.edge_widths()
            border_style = ";".join(f"border-{side}:{f'{value:g}pt solid #000' if value > 0 else 'none'}"
                                    for side, value in zip(("top", "right", "bottom", "left"), edges))
            cells.append(f'<td{span} style="width:{width:g}pt;{border_style}">{content}</td>')
        rows.append(f"<tr>{''.join(cells)}</tr>")
    margin = "margin-left:auto;margin-right:auto" if table.align == "center" else "margin-left:0"
    return f'<table style="{margin}">{"".join(rows)}</table>'


def body_font_size(document):
    sizes = []

    def collect(blocks):
        for block in blocks:
            if isinstance(block, Paragraph):
                sizes.extend(run.size for run in block.runs for _ in range(len(run.text)))
            elif isinstance(block, Table):
                for cell in block.cells:
                    collect(cell.blocks)
    collect(document.blocks)
    return sorted(sizes)[len(sizes) // 2] if sizes else BODY_SIZE


def document_html(document):
    body_size = body_font_size(document)
    title = escape(document.title or "Document")
    body = blocks_html(document.blocks, body_size, document.body_width)
    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
body {{ max-width: {document.body_width:g}pt; margin: 40px auto; padding: 0 16px; font: {body_size:g}pt/1.6 "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", sans-serif; color: #111; }}
p {{ margin: 0; }}
table {{ border-collapse: collapse; margin: 6pt 0; }}
td {{ border: 0.75pt solid #000; padding: 3pt 5pt; vertical-align: middle; }}
img {{ height: auto; }}
@media print {{ body {{ margin: 0; }} }}
</style>
</head>
<body>
{body}
</body>
</html>
"""


def write_html(document, output_path):
    with open(output_path, "w", encoding="utf-8") as handle:
        handle.write(document_html(document))


MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>|])")


def markdown_escape(text):
    escaped = MARKDOWN_SPECIAL.sub(r"\\\1", text)
    return re.sub(r"^(\s*)([#>+-]|\d+\.)(\s)", r"\1\\\2\3", escaped)


def run_markdown(run):
    text = markdown_escape(run.text)
    if not text.strip():
        return text
    leading = text[: len(text) - len(text.lstrip())]
    trailing = text[len(text.rstrip()):]
    core = text.strip()
    if run.bold and run.italic:
        core = f"***{core}***"
    elif run.bold:
        core = f"**{core}**"
    elif run.italic:
        core = f"*{core}*"
    return leading + core + trailing


def paragraph_markdown(paragraph, body_size):
    runs = [run for run in paragraph.runs if run.text]
    if not runs:
        return ""
    largest = max(run.size for run in runs)
    all_bold = all(run.bold for run in runs if run.text.strip())
    if all_bold and largest >= body_size * 1.3 and "\n" not in paragraph.text:
        level = 1 if largest >= body_size * 2 else 2 if largest >= body_size * 1.6 else 3
        return "#" * level + " " + markdown_escape(paragraph.text.strip())
    text = "".join(run_markdown(run) for run in runs)
    return text.replace("\t", "    ").replace("\n", "  \n")


def table_markdown(table, body_size):
    grid = [["" for _ in range(table.cols)] for _ in range(table.rows)]
    for cell in table.cells:
        if cell.row < table.rows and cell.col < table.cols:
            parts = []
            for block in cell.blocks:
                if isinstance(block, Paragraph):
                    parts.append(paragraph_markdown(block, body_size).replace("  \n", "<br>").lstrip("#").strip())
                elif isinstance(block, Table):
                    parts.append(markdown_escape(" ".join(table_rows_text(block))))
            grid[cell.row][cell.col] = "<br>".join(part for part in parts if part)
    lines = ["| " + " | ".join(grid[0]) + " |", "|" + "|".join(" --- " for _ in range(table.cols)) + "|"]
    lines += ["| " + " | ".join(row) + " |" for row in grid[1:]]
    return "\n".join(lines)


def write_markdown(document, output_path):
    body_size = body_font_size(document)
    parts = []
    for block in document.blocks:
        if isinstance(block, Paragraph):
            text = paragraph_markdown(block, body_size)
            if text:
                parts.append(text)
        elif isinstance(block, Table) and block.rows and block.cols:
            parts.append(table_markdown(block, body_size))
        elif isinstance(block, Image):
            parts.append(f"![image]({image_data_uri(block)})")
        elif isinstance(block, PageBreak):
            parts.append('<div style="break-after:page"></div>')
    with open(output_path, "w", encoding="utf-8") as handle:
        handle.write("\n\n".join(parts).strip() + "\n")
