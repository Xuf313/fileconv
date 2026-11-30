import re

import pymupdf

from .images import normalize_image
from .model import Cell, Document, Image, PageBreak, Paragraph, Run, Table

LINE_TOLERANCE = 2.0
MIN_IMAGE_SIZE = 12.0
MIN_RULE_LENGTH = 40.0
RULE_EDGE_TOLERANCE = 4.0
UNIFORM_RULE_GAP = 60.0
COLUMN_GAP = 6.0
WORD_GAP_RATIO = 0.18
CAPTION_DISTANCE = 22.0
TABLE_LINE_SPACING = 1.15
PAGE_NUMBER_PATTERN = re.compile(r"^\s*[-–—]?\s*(\d{1,4}|[ivxlcIVXLC]{1,6})\s*[-–—]?\s*(/\s*\d{1,4})?\s*$")
PAGE_NUMBER_ZONE = 0.88
TABLE_CELL_ALLOWANCE = 8.0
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
    __slots__ = ("horizontal", "position", "start", "end", "width")

    def __init__(self, horizontal, position, start, end, width=0.5):
        self.horizontal = horizontal
        self.position = position
        self.start = min(start, end)
        self.end = max(start, end)
        self.width = width or 0.5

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
        stroke = drawing.get("width") or 0.5
        for item in drawing["items"]:
            if item[0] == "l":
                start, end = item[1], item[2]
                if abs(start.y - end.y) <= 0.5:
                    segments.append(Segment(True, (start.y + end.y) / 2, start.x, end.x, stroke))
                elif abs(start.x - end.x) <= 0.5:
                    segments.append(Segment(False, (start.x + end.x) / 2, start.y, end.y, stroke))
            elif item[0] == "re":
                rect = item[1]
                if rect.height <= LINE_TOLERANCE and rect.width > LINE_TOLERANCE:
                    segments.append(Segment(True, (rect.y0 + rect.y1) / 2, rect.x0, rect.x1, max(rect.height, 0.3)))
                elif rect.width <= LINE_TOLERANCE and rect.height > LINE_TOLERANCE:
                    segments.append(Segment(False, (rect.x0 + rect.x1) / 2, rect.y0, rect.y1, max(rect.width, 0.3)))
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


def inside_bounds(box, bounds, margin=1.0):
    return (bounds[0] - margin <= box[0] and box[2] <= bounds[2] + margin
            and bounds[1] - margin <= box[1] and box[3] <= bounds[3] + margin)


def ruled_table_rules(segments, used_bounds):
    candidates = [segment for segment in segments if segment.horizontal and segment.end - segment.start >= MIN_RULE_LENGTH
                  and not any(inside_bounds((segment.start, segment.position, segment.end, segment.position), bounds)
                              for bounds in used_bounds)]
    groups = []
    for segment in sorted(candidates, key=lambda item: (item.start, item.position)):
        for group in groups:
            if abs(group[0].start - segment.start) <= RULE_EDGE_TOLERANCE and abs(group[0].end - segment.end) <= RULE_EDGE_TOLERANCE:
                group.append(segment)
                break
        else:
            groups.append([segment])
    tables = []
    for group in groups:
        rules = sorted(group, key=lambda item: item.position)
        merged = []
        for rule in rules:
            if merged and abs(rule.position - merged[-1].position) <= LINE_TOLERANCE:
                continue
            merged.append(rule)
        if len(merged) < 2:
            continue
        heaviest = max(rule.width for rule in merged)
        if heaviest - min(rule.width for rule in merged) > 0.1:
            current = []
            for rule in merged:
                heavy = rule.width >= heaviest - 0.05
                if heavy and len(current) >= 1 and (current[0].width >= heaviest - 0.05):
                    current.append(rule)
                    tables.append(current)
                    current = []
                elif heavy:
                    current = [rule]
                elif current:
                    current.append(rule)
        else:
            current = [merged[0]]
            for previous, rule in zip(merged, merged[1:]):
                if rule.position - previous.position <= UNIFORM_RULE_GAP:
                    current.append(rule)
                else:
                    if len(current) >= 2:
                        tables.append(current)
                    current = [rule]
            if len(current) >= 2:
                tables.append(current)
    return tables


def split_span(span):
    pieces = []
    current = []

    def flush():
        if current:
            box = (current[0]["bbox"][0], min(char["bbox"][1] for char in current),
                   current[-1]["bbox"][2], max(char["bbox"][3] for char in current))
            piece = {key: span[key] for key in ("size", "flags", "font", "color")}
            piece.update(text="".join(char["c"] for char in current), bbox=box)
            pieces.append(piece)
            current.clear()

    for char in span["chars"]:
        if not char["c"].strip():
            flush()
            continue
        if current and char["bbox"][0] - current[-1]["bbox"][2] > WORD_GAP_RATIO * span["size"]:
            flush()
        current.append(char)
    flush()
    return pieces


def page_blocks(page, clip=None):
    blocks = []
    for block in page.get_text("rawdict", clip=clip)["blocks"]:
        if block["type"] != 0:
            continue
        lines = []
        for line in block["lines"]:
            pieces = [piece for span in line["spans"] for piece in split_span(span)]
            if pieces:
                lines.append({"bbox": line["bbox"], "spans": pieces})
        if lines:
            blocks.append({"type": 0, "bbox": block["bbox"], "lines": lines})
    return blocks


def span_items(page, bounds):
    clip = pymupdf.Rect(bounds[0] - 1, bounds[1], bounds[2] + 1, bounds[3])
    return [piece for block in page_blocks(page, clip) for line in block["lines"] for piece in line["spans"]
            if centre_inside(piece["bbox"], bounds)]


def vertical_overlap(first_top, first_bottom, second_top, second_bottom):
    return min(first_bottom, second_bottom) - max(first_top, second_top)


def cluster_rows(spans):
    rows = []
    for span in sorted(spans, key=lambda item: item["bbox"][1] - item["bbox"][3]):
        top, bottom = span["bbox"][1], span["bbox"][3]
        height = max(bottom - top, 0.1)
        best = None
        for row in rows:
            overlap = vertical_overlap(top, bottom, row["top"], row["bottom"])
            if overlap >= 0.4 * min(height, row["bottom"] - row["top"]) and (best is None or overlap > best[0]):
                best = (overlap, row)
        if best:
            row = best[1]
            row["spans"].append(span)
            row["top"] = min(row["top"], top) if height > 0.6 * (row["bottom"] - row["top"]) else row["top"]
            row["bottom"] = max(row["bottom"], bottom) if height > 0.6 * (row["bottom"] - row["top"]) else row["bottom"]
        else:
            rows.append({"spans": [span], "top": top, "bottom": bottom})
    return sorted(rows, key=lambda row: row["top"])


def text_width(paragraph):
    width = 0.0
    for run in paragraph.runs:
        for char in run.text:
            wide = ord(char) >= 0x1100 and not 0x2000 <= ord(char) <= 0x206F
            width += run.size * (1.0 if wide else 0.56)
    return width


def merge_intervals(pieces, gap):
    merged = []
    for piece in sorted(pieces, key=lambda item: item["bbox"][0]):
        start, end = piece["bbox"][0], piece["bbox"][2]
        if merged and start <= merged[-1]["end"] + gap:
            merged[-1]["end"] = max(merged[-1]["end"], end)
            merged[-1]["pieces"].append(piece)
        else:
            merged.append({"start": start, "end": end, "pieces": [piece]})
    return merged


def column_layout(spans, left, right, vertical_positions):
    intervals = [[group["start"], group["end"]] for group in merge_intervals(spans, COLUMN_GAP)]
    for position in vertical_positions:
        for index, (start, end) in enumerate(intervals):
            if start + 1 < position < end - 1:
                intervals[index:index + 1] = [[start, position], [position, end]]
                break
    edges = [left]
    for (_, previous_end), (next_start, _) in zip(intervals, intervals[1:]):
        boundary = (previous_end + next_start) / 2
        for position in vertical_positions:
            if previous_end - 1 <= position <= next_start + 1:
                boundary = position
        edges.append(boundary)
    edges.append(right)
    return edges, intervals


def phrase_columns(phrase, intervals, edges):
    start, end = phrase["start"], phrase["end"]
    overlaps = [max(0.0, min(end, column_end) - max(start, column_start)) for column_start, column_end in intervals]
    touched = [index for index, overlap in enumerate(overlaps)
               if overlap > 0 and overlap >= 0.3 * (intervals[index][1] - intervals[index][0])]
    if touched:
        return touched[0], touched[-1]
    if any(overlaps):
        best = max(range(len(overlaps)), key=lambda index: overlaps[index])
        return best, best
    centre = (start + end) / 2
    nearest = min(range(len(intervals)), key=lambda index: abs((intervals[index][0] + intervals[index][1]) / 2 - centre))
    for index in range(len(edges) - 1):
        if edges[index] <= centre < edges[index + 1]:
            return index, index
    return nearest, nearest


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
        text_blocks = page_blocks(page)
        images = self.page_images(page)
        tables = []
        for group in group_segments(page_segments(page)):
            grid = grid_from_segments(group)
            if grid:
                tables.append(grid)
        placed = []
        segments_on_page = page_segments(page)
        for rows, cols, cells, bounds in tables:
            table = Table(rows=rows, cols=cols)
            for row, col, rowspan, colspan, rect in cells:
                cell = Cell(row=row, col=col, rowspan=rowspan, colspan=colspan, width=rect[2] - rect[0])
                clipped = page_blocks(page, pymupdf.Rect(rect))
                cell_elements = [(block["bbox"], self.convert_block(block, (rect[0] + 2, rect[2] - 2)))
                                 for block in clipped if block["type"] == 0]
                cell_elements += [(box, image) for box, image in images if centre_inside(box, rect)]
                cell.blocks = [item for _, item in sorted(cell_elements, key=lambda element: (element[0][1], element[0][0])) if item]
                table.cells.append(cell)
            placed.append((bounds, table))
            self.track_bounds(bounds)
        ruled_tables = []
        for rules in ruled_table_rules(segments_on_page, [bounds for bounds, _ in placed]):
            ruled = self.build_ruled_table(page, rules, segments_on_page, images)
            if ruled:
                ruled_tables.append(ruled)
                self.track_bounds(ruled[0])
        placed.extend(self.group_side_by_side(ruled_tables, text_blocks))
        table_bounds = [bounds for bounds, _ in placed]
        for block in text_blocks:
            lines = [line for line in block["lines"]
                     if not any(centre_inside(line["bbox"], bounds) for bounds in table_bounds)]
            if not lines:
                continue
            if len(lines) != len(block["lines"]):
                block = dict(block, lines=lines, bbox=(min(line["bbox"][0] for line in lines), min(line["bbox"][1] for line in lines),
                                                       max(line["bbox"][2] for line in lines), max(line["bbox"][3] for line in lines)))
            paragraph = self.convert_block(block, (0.0, page.rect.width), track=True)
            if paragraph and block["bbox"][1] > page.rect.height * PAGE_NUMBER_ZONE and PAGE_NUMBER_PATTERN.match(paragraph.text):
                continue
            if paragraph:
                placed.append((block["bbox"], paragraph))
        for box, image in images:
            if not any(centre_inside(box, bounds) for bounds in table_bounds):
                placed.append((box, image))
        placed.sort(key=lambda element: (round(element[0][1]), element[0][0]))
        return self.with_spacing(placed)

    def group_side_by_side(self, tables, text_blocks):
        rows = []
        for bounds, table in sorted(tables, key=lambda item: item[0][1]):
            for row in rows:
                if vertical_overlap(bounds[1], bounds[3], row["top"], row["bottom"]) > 0.5 * (bounds[3] - bounds[1]):
                    row["tables"].append((bounds, table))
                    row["top"] = min(row["top"], bounds[1])
                    row["bottom"] = max(row["bottom"], bounds[3])
                    break
            else:
                rows.append({"tables": [(bounds, table)], "top": bounds[1], "bottom": bounds[3]})
        result = []
        for row in rows:
            if len(row["tables"]) == 1:
                result.append(row["tables"][0])
                continue
            members = sorted(row["tables"], key=lambda item: item[0][0])
            outer = Table(rows=1, cols=len(members), align="left")
            union = [min(bounds[0] for bounds, _ in members), row["top"], max(bounds[2] for bounds, _ in members), row["bottom"]]
            for index, (bounds, table) in enumerate(members):
                table.align = "left"
                captions = []
                for block in text_blocks:
                    for line in block["lines"]:
                        box = line["bbox"]
                        if (bounds[1] - CAPTION_DISTANCE <= box[3] <= bounds[1] + 1 and bounds[0] - 8 <= box[0] and box[2] <= bounds[2] + 8
                                and any(span["text"].strip() for span in line["spans"])):
                            captions.append(line)
                blocks = []
                for line in sorted(captions, key=lambda item: item["bbox"][1]):
                    paragraph = self.convert_block({"bbox": line["bbox"], "lines": [line]}, (bounds[0], bounds[2]))
                    if paragraph:
                        blocks.append(paragraph)
                    union[1] = min(union[1], line["bbox"][1])
                blocks.append(table)
                outer.cells.append(Cell(row=0, col=index, width=bounds[2] - bounds[0] + 12, blocks=blocks,
                                        borders=(0.0, 0.0, 0.0, 0.0)))
            result.append((tuple(union), outer))
        return result

    def build_ruled_table(self, page, rules, segments, images):
        left, right = rules[0].start, rules[0].end
        top, bottom = rules[0].position, rules[-1].position
        bounds = (left, top, right, bottom)
        spans = span_items(page, bounds)
        if not spans:
            return None
        rows = cluster_rows(spans)
        if len(rows) < 2:
            return None
        verticals = [segment for segment in segments if not segment.horizontal
                     and left - 2 <= segment.position <= right + 2 and segment.end > top and segment.start < bottom]
        vertical_positions = sorted({round(segment.position, 1) for segment in verticals})
        body_spans = spans
        if len(rules) >= 3:
            header_end = rules[1].position
            below = [span for span in spans if span["bbox"][1] > header_end]
            if below:
                body_spans = below
        edges, intervals = column_layout(body_spans, left, right,
                                         [position for position in vertical_positions if left + 2 < position < right - 2])
        if len(edges) < 3:
            return None
        cols = len(edges) - 1
        table = Table(rows=len(rows), cols=cols, align="left")
        page_centre = (self.content_left + self.content_right) / 2 if self.content_left is not None else page.rect.width / 2
        if abs((left + right) / 2 - page_centre) < 12 and right - left < (self.content_right or right) - (self.content_left or left) - 24:
            table.align = "center"

        def rule_width_at(y):
            nearest = min(rules, key=lambda rule: abs(rule.position - y))
            return nearest.width if abs(nearest.position - y) <= max(6.0, 0.6 * (rows[0]["bottom"] - rows[0]["top"])) else 0.0

        def vertical_width_at(x, row):
            for segment in verticals:
                if abs(segment.position - x) <= 2 and segment.start <= (row["top"] + row["bottom"]) / 2 + 2 <= segment.end + 4:
                    return segment.width
            return 0.0

        def row_edges(row_index):
            row = rows[row_index]
            upper = top if row_index == 0 else (rows[row_index - 1]["bottom"] + row["top"]) / 2
            lower = bottom if row_index == len(rows) - 1 else (row["bottom"] + rows[row_index + 1]["top"]) / 2
            return rule_width_at(upper), rule_width_at(lower)

        def make_cell(row_index, first, last, blocks):
            row = rows[row_index]
            upper, lower = row_edges(row_index)
            borders = (upper, vertical_width_at(edges[last + 1], row), lower, vertical_width_at(edges[first], row))
            return Cell(row=row_index, col=first, colspan=last - first + 1, width=edges[last + 1] - edges[first],
                        blocks=blocks, borders=borders)

        for row_index, row in enumerate(rows):
            grouped = {}
            for phrase in merge_intervals(row["spans"], COLUMN_GAP):
                first, last = phrase_columns(phrase, intervals, edges)
                entry = grouped.setdefault(first, {"spans": [], "last": first})
                entry["spans"].extend(phrase["pieces"])
                entry["last"] = max(entry["last"], last)
            occupied = set()
            for first in sorted(grouped):
                if first in occupied:
                    continue
                entry = grouped[first]
                last = entry["last"]
                while last > first and any(other in grouped for other in range(first + 1, last + 1)):
                    last -= 1
                occupied.update(range(first, last + 1))
                cell_spans = sorted(entry["spans"], key=lambda span: span["bbox"][0])
                line_box = (min(span["bbox"][0] for span in cell_spans), min(span["bbox"][1] for span in cell_spans),
                            max(span["bbox"][2] for span in cell_spans), max(span["bbox"][3] for span in cell_spans))
                block = {"bbox": line_box, "lines": [{"bbox": line_box, "spans": cell_spans}]}
                paragraph = self.convert_block(block, (edges[first] + 2, edges[last + 1] - 2))
                table.cells.append(make_cell(row_index, first, last, [paragraph] if paragraph else [Paragraph()]))
            for col in range(cols):
                if col not in occupied:
                    table.cells.append(make_cell(row_index, col, col, [Paragraph()]))
        needed = [edges[index + 1] - edges[index] for index in range(cols)]
        for cell in table.cells:
            for block in cell.blocks:
                if isinstance(block, Paragraph):
                    block.line_spacing = TABLE_LINE_SPACING
                    if cell.colspan == 1:
                        needed[cell.col] = max(needed[cell.col], text_width(block) + TABLE_CELL_ALLOWANCE)
        for cell in table.cells:
            cell.width = sum(needed[cell.col:cell.col + cell.colspan])
        return bounds, table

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
            previous_right = None
            for span in line["spans"]:
                text = span["text"]
                if not text:
                    continue
                gap = span["bbox"][0] - previous_right if previous_right is not None else 0.0
                previous_right = span["bbox"][2]
                if (gap > WORD_GAP_RATIO * span["size"] and paragraph.runs and not text.startswith(" ")
                        and not paragraph.runs[-1].text.endswith(" ")):
                    text = " " + text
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
