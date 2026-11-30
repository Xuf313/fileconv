import pymupdf

from .images import normalize_image
from .model import Cell, Document, Image, PageBreak, Paragraph, Run, Table

LINE_TOLERANCE = 2.0
MIN_IMAGE_SIZE = 12.0
BOLD_FLAG = 16
ITALIC_FLAG = 2


def color_hex(value):
    if not value:
        return None
    return f"#{(value >> 16) & 0xFF:02x}{(value >> 8) & 0xFF:02x}{value & 0xFF:02x}"


def merge_positions(values):
    merged = []
    for value in sorted(values):
        if merged and value - merged[-1][-1] <= LINE_TOLERANCE:
            merged[-1].append(value)
        else:
            merged.append([value])
    return [sum(group) / len(group) for group in merged]


def centre_inside(box, rect):
    centre_x = (box[0] + box[2]) / 2
    centre_y = (box[1] + box[3]) / 2
    return rect[0] - 1 <= centre_x <= rect[2] + 1 and rect[1] - 1 <= centre_y <= rect[3] + 1


class Segment:
    __slots__ = ("horizontal", "position", "start", "end")

    def __init__(self, horizontal, position, start, end):
        self.horizontal = horizontal
        self.position = position
        self.start = min(start, end)
        self.end = max(start, end)

    def covers(self, position, point):
        return abs(self.position - position) <= LINE_TOLERANCE and self.start - LINE_TOLERANCE <= point <= self.end + LINE_TOLERANCE

    def touches(self, other):
        if self.horizontal == other.horizontal:
            return (abs(self.position - other.position) <= LINE_TOLERANCE
                    and self.start <= other.end + LINE_TOLERANCE and other.start <= self.end + LINE_TOLERANCE)
        horizontal, vertical = (self, other) if self.horizontal else (other, self)
        return (horizontal.start - LINE_TOLERANCE <= vertical.position <= horizontal.end + LINE_TOLERANCE
                and vertical.start - LINE_TOLERANCE <= horizontal.position <= vertical.end + LINE_TOLERANCE)


def page_segments(page):
    segments = []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                start, end = item[1], item[2]
                if abs(start.y - end.y) <= 0.5:
                    segments.append(Segment(True, (start.y + end.y) / 2, start.x, end.x))
                elif abs(start.x - end.x) <= 0.5:
                    segments.append(Segment(False, (start.x + end.x) / 2, start.y, end.y))
            elif item[0] == "re":
                rect = item[1]
                if rect.height <= LINE_TOLERANCE and rect.width > LINE_TOLERANCE:
                    segments.append(Segment(True, (rect.y0 + rect.y1) / 2, rect.x0, rect.x1))
                elif rect.width <= LINE_TOLERANCE and rect.height > LINE_TOLERANCE:
                    segments.append(Segment(False, (rect.x0 + rect.x1) / 2, rect.y0, rect.y1))
                elif rect.width > LINE_TOLERANCE and rect.height > LINE_TOLERANCE and drawing.get("color") is not None:
                    segments += [Segment(True, rect.y0, rect.x0, rect.x1), Segment(True, rect.y1, rect.x0, rect.x1),
                                 Segment(False, rect.x0, rect.y0, rect.y1), Segment(False, rect.x1, rect.y0, rect.y1)]
    return segments


def group_segments(segments):
    parents = list(range(len(segments)))

    def find(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    for first in range(len(segments)):
        for second in range(first + 1, len(segments)):
            if segments[first].touches(segments[second]):
                parents[find(first)] = find(second)
    groups = {}
    for index, segment in enumerate(segments):
        groups.setdefault(find(index), []).append(segment)
    return list(groups.values())


def grid_from_segments(segments):
    horizontals = [segment for segment in segments if segment.horizontal]
    verticals = [segment for segment in segments if not segment.horizontal]
    if len(horizontals) < 2 or len(verticals) < 2:
        return None
    xs = merge_positions(segment.position for segment in verticals)
    ys = merge_positions(segment.position for segment in horizontals)
    if len(xs) < 2 or len(ys) < 2:
        return None
    rows, cols = len(ys) - 1, len(xs) - 1
    owner = [[(row, col) for col in range(cols)] for row in range(rows)]

    def root(row, col):
        while owner[row][col] != (row, col):
            row, col = owner[row][col]
        return row, col

    def join(first, second):
        first_root, second_root = root(*first), root(*second)
        if first_root != second_root:
            owner[second_root[0]][second_root[1]] = first_root

    for row in range(rows):
        middle_y = (ys[row] + ys[row + 1]) / 2
        for col in range(cols - 1):
            if not any(segment.covers(xs[col + 1], middle_y) for segment in verticals):
                join((row, col), (row, col + 1))
    for row in range(rows - 1):
        for col in range(cols):
            middle_x = (xs[col] + xs[col + 1]) / 2
            if not any(segment.covers(ys[row + 1], middle_x) for segment in horizontals):
                join((row, col), (row + 1, col))

    regions = {}
    for row in range(rows):
        for col in range(cols):
            regions.setdefault(root(row, col), []).append((row, col))
    cells = []
    for members in regions.values():
        first_row = min(row for row, _ in members)
        last_row = max(row for row, _ in members)
        first_col = min(col for _, col in members)
        last_col = max(col for _, col in members)
        cells.append((first_row, first_col, last_row - first_row + 1, last_col - first_col + 1,
                      (xs[first_col], ys[first_row], xs[last_col + 1], ys[last_row + 1])))
    return rows, cols, cells, (xs[0], ys[0], xs[-1], ys[-1])


class PdfReader:
    def __init__(self, path):
        self.pdf = pymupdf.open(str(path))
        self.document = Document()
        self.content_left = None
        self.content_right = None

    def read(self):
        if self.pdf.needs_pass:
            from .hwp5 import HwpError
            raise HwpError("This PDF is password-protected. Remove the password, then try again.")
        if self.pdf.page_count:
            first_page = self.pdf[0].rect
            self.document.page_width = first_page.width
            self.document.page_height = first_page.height
        self.document.title = (self.pdf.metadata or {}).get("title", "") or ""
        for page in self.pdf:
            for block in page.get_text("dict")["blocks"]:
                if block["type"] == 0 and any(span["text"].strip() for line in block["lines"] for span in line["spans"]):
                    self.track_bounds(block["bbox"])
        for page in self.pdf:
            if page.number:
                self.document.blocks.append(PageBreak())
            self.document.blocks.extend(self.read_page(page))
        self.apply_margins()
        self.pdf.close()
        return self.document

    def apply_margins(self):
        document = self.document
        if self.content_left is not None:
            document.margin_left = min(max(self.content_left, 18.0), document.page_width / 4)
            document.margin_right = min(max(document.page_width - self.content_right, 18.0), document.page_width / 4)
        document.margin_top = document.margin_bottom = 42.0

        def shift(blocks):
            for block in blocks:
                if isinstance(block, Paragraph):
                    block.left_indent = max(block.left_indent - document.margin_left, 0.0)
        shift(document.blocks)

    def track_bounds(self, box):
        self.content_left = box[0] if self.content_left is None else min(self.content_left, box[0])
        self.content_right = box[2] if self.content_right is None else max(self.content_right, box[2])

    def read_page(self, page):
        text_blocks = [block for block in page.get_text("dict")["blocks"] if block["type"] == 0]
        images = self.page_images(page)
        tables = []
        for group in group_segments(page_segments(page)):
            grid = grid_from_segments(group)
            if grid:
                tables.append(grid)
        placed = []
        for rows, cols, cells, bounds in tables:
            table = Table(rows=rows, cols=cols)
            for row, col, rowspan, colspan, rect in cells:
                cell = Cell(row=row, col=col, rowspan=rowspan, colspan=colspan, width=rect[2] - rect[0])
                clipped = page.get_text("dict", clip=pymupdf.Rect(rect))["blocks"]
                cell_elements = [(block["bbox"], self.convert_block(block, (rect[0] + 2, rect[2] - 2)))
                                 for block in clipped if block["type"] == 0]
                cell_elements += [(box, image) for box, image in images if centre_inside(box, rect)]
                cell.blocks = [item for _, item in sorted(cell_elements, key=lambda element: (element[0][1], element[0][0])) if item]
                table.cells.append(cell)
            placed.append((bounds, table))
            self.track_bounds(bounds)
        table_bounds = [bounds for bounds, _ in placed]
        for block in text_blocks:
            if not any(centre_inside(block["bbox"], bounds) for bounds in table_bounds):
                paragraph = self.convert_block(block, (0.0, page.rect.width), track=True)
                if paragraph:
                    placed.append((block["bbox"], paragraph))
        for box, image in images:
            if not any(centre_inside(box, bounds) for bounds in table_bounds):
                placed.append((box, image))
        placed.sort(key=lambda element: (round(element[0][1]), element[0][0]))
        return self.with_spacing(placed)

    def with_spacing(self, placed):
        blocks = []
        previous_bottom = None
        for box, block in placed:
            if isinstance(block, Paragraph) and previous_bottom is not None:
                gap = box[1] - previous_bottom
                if gap > block.max_size * 0.9:
                    block.space_before = min(gap - block.max_size * 0.5, 36.0)
            previous_bottom = box[3]
            blocks.append(block)
        return blocks

    def page_images(self, page):
        images = []
        for info in page.get_image_info(xrefs=True):
            box = info["bbox"]
            width, height = box[2] - box[0], box[3] - box[1]
            if info.get("xref", 0) <= 0 or width < MIN_IMAGE_SIZE or height < MIN_IMAGE_SIZE:
                continue
            try:
                extracted = self.pdf.extract_image(info["xref"])
            except Exception:
                continue
            data = normalize_image(extracted["image"]) if extracted else None
            if data:
                images.append((box, Image(data=data, width=width, height=height)))
        return images

    def convert_block(self, block, region, track=False):
        lines = [line for line in block.get("lines", []) if any(span["text"].strip() for span in line["spans"])]
        if not lines:
            return None
        paragraph = Paragraph()
        for line_index, line in enumerate(lines):
            if line_index:
                previous_text = paragraph.runs[-1].text if paragraph.runs else ""
                if previous_text and not previous_text.endswith((" ", "-")):
                    paragraph.runs[-1].text += " "
            for span in line["spans"]:
                text = span["text"]
                if not text:
                    continue
                font_name = span.get("font", "")
                style = {
                    "size": round(span["size"], 1),
                    "bold": bool(span["flags"] & BOLD_FLAG) or "bold" in font_name.lower(),
                    "italic": bool(span["flags"] & ITALIC_FLAG) or "italic" in font_name.lower() or "oblique" in font_name.lower(),
                    "underline": False,
                    "color": color_hex(span.get("color", 0)),
                }
                last = paragraph.runs[-1] if paragraph.runs else None
                if last and all(getattr(last, key) == value for key, value in style.items()):
                    last.text += text
                else:
                    paragraph.runs.append(Run(text=text, **style))
        for run in paragraph.runs:
            run.text = run.text.replace(" ", " ")
        if paragraph.runs:
            paragraph.runs[-1].text = paragraph.runs[-1].text.rstrip()
        first_x = lines[0]["bbox"][0]
        block_x0, _, block_x1, _ = block["bbox"]
        region_left, region_right = region
        if len(lines) > 1:
            body_x = min(line["bbox"][0] for line in lines[1:])
            paragraph.left_indent = body_x
            paragraph.first_line_indent = first_x - body_x
            pitches = [lines[index + 1]["bbox"][1] - lines[index]["bbox"][1] for index in range(len(lines) - 1)]
            pitch = sorted(pitches)[len(pitches) // 2]
            if pitch > 0:
                paragraph.line_spacing = max(1.0, min(pitch / paragraph.max_size, 3.0))
            if max(line["bbox"][2] for line in lines[:-1]) > block_x1 - 2:
                paragraph.align = "justify"
        else:
            paragraph.left_indent = first_x
            paragraph.line_spacing = 1.6
        if track:
            region_left, region_right = self.content_left, self.content_right
        lines_centred = all(abs((line["bbox"][0] + line["bbox"][2]) / 2 - (region_left + region_right) / 2) < 8 for line in lines)
        if paragraph.align != "justify" and lines_centred and block_x0 > region_left + 12:
            paragraph.align = "center"
        elif paragraph.align != "justify" and abs(block_x1 - region_right) < 6 and block_x0 > (region_left + region_right) / 2:
            paragraph.align = "right"
        if paragraph.align in ("center", "right"):
            paragraph.left_indent = region_left if track else 0.0
            paragraph.first_line_indent = 0.0
        elif not track:
            paragraph.left_indent = max(paragraph.left_indent - region_left, 0.0)
        return paragraph


def read_pdf(path):
    return PdfReader(path).read()
