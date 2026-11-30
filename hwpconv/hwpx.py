import posixpath
import re
import zipfile
import xml.etree.ElementTree as ElementTree

from .hwp5 import HwpError
from .images import normalize_image
from .model import Cell, Document, Image, PageBreak, Paragraph, Run, Table

HWPUNIT_PER_POINT = 100.0
PARA_UNIT_PER_POINT = 200.0
DEFAULT_PARA_SHAPE = {"align": "left"}
ALIGNMENTS = {"LEFT": "left", "RIGHT": "right", "CENTER": "center", "JUSTIFY": "justify",
              "DISTRIBUTE": "justify", "DISTRIBUTE_SPACE": "justify"}
SKIPPED_ELEMENTS = {"header", "footer", "secPr", "colPr", "pageNum", "pageHiding", "linesegarray",
                    "shapeComment", "autoNum", "newNum", "fieldBegin", "fieldEnd", "bookmark"}


def local_name(element):
    return element.tag.rsplit("}", 1)[-1]


def children_named(element, name):
    return [child for child in element if local_name(child) == name]


def first_child(element, name):
    return next((child for child in element if local_name(child) == name), None)


def find_descendant(element, name):
    return next((node for node in element.iter() if local_name(node) == name), None)


class HwpxReader:
    def __init__(self, path):
        self.archive = zipfile.ZipFile(path)
        self.char_shapes = {}
        self.para_shapes = {}
        self.bin_items = {}
        self.document = Document()
        self.page_defined = False

    def read(self):
        self.read_manifest()
        self.read_header()
        section_paths = self.section_paths()
        if not section_paths:
            raise HwpError("This isn't an HWP, Word, or PDF file.")
        for section_path in section_paths:
            root = ElementTree.fromstring(self.archive.read(section_path))
            for paragraph in children_named(root, "p"):
                if paragraph.get("pageBreak") == "1" and self.document.blocks:
                    self.document.blocks.append(PageBreak())
                self.document.blocks.extend(self.convert_paragraph(paragraph))
        self.archive.close()
        return self.document

    def section_paths(self):
        names = [name for name in self.archive.namelist() if re.fullmatch(r"Contents/section\d+\.xml", name)]
        return sorted(names, key=lambda name: int(re.search(r"\d+", posixpath.basename(name)).group()))

    def read_manifest(self):
        if "Contents/content.hpf" not in self.archive.namelist():
            return
        root = ElementTree.fromstring(self.archive.read("Contents/content.hpf"))
        for node in root.iter():
            if local_name(node) == "item" and node.get("id") and node.get("href"):
                self.bin_items[node.get("id")] = node.get("href")
            if local_name(node) == "title" and node.text:
                self.document.title = node.text

    def read_header(self):
        if "Contents/header.xml" not in self.archive.namelist():
            return
        root = ElementTree.fromstring(self.archive.read("Contents/header.xml"))
        for node in root.iter():
            name = local_name(node)
            if name == "charPr":
                underline = first_child(node, "underline")
                color = node.get("textColor", "#000000").lower()
                self.char_shapes[node.get("id")] = {
                    "size": int(node.get("height", "1000")) / 100.0 or 10.0,
                    "bold": first_child(node, "bold") is not None,
                    "italic": first_child(node, "italic") is not None,
                    "underline": underline is not None and underline.get("type", "NONE") not in ("NONE", ""),
                    "color": None if color in ("#000000", "none") else color[:7],
                }
            elif name == "paraPr":
                self.para_shapes[node.get("id")] = self.read_para_shape(node)

    def read_para_shape(self, node):
        align = find_descendant(node, "align")
        horizontal = align.get("horizontal", "LEFT") if align is not None else "LEFT"
        shape = {"align": ALIGNMENTS.get(horizontal, "left")}
        margin = find_descendant(node, "margin")
        if margin is not None:
            values = {local_name(child): int(child.get("value", "0")) / PARA_UNIT_PER_POINT for child in margin}
            shape.update(left_indent=values.get("left", 0.0), right_indent=values.get("right", 0.0),
                         first_line_indent=values.get("intent", 0.0), space_before=values.get("prev", 0.0),
                         space_after=values.get("next", 0.0))
        spacing = find_descendant(node, "lineSpacing")
        if spacing is not None and spacing.get("type", "PERCENT") == "PERCENT":
            shape["line_spacing"] = int(spacing.get("value", "160")) / 100.0
        return shape

    def char_style(self, shape_id):
        return self.char_shapes.get(shape_id, {"size": 10.0, "bold": False, "italic": False,
                                               "underline": False, "color": None})

    def convert_paragraph(self, paragraph):
        shape = self.para_shapes.get(paragraph.get("paraPrIDRef"), DEFAULT_PARA_SHAPE)
        blocks = []
        current = Paragraph(**shape)

        def append_text(text, style):
            if not text:
                return
            if current.runs and all(getattr(current.runs[-1], key) == value for key, value in style.items()):
                current.runs[-1].text += text
            else:
                current.runs.append(Run(text=text, **style))

        def flush():
            nonlocal current
            if current.runs:
                blocks.append(current)
                current = Paragraph(**shape)

        for run in children_named(paragraph, "run"):
            style = self.char_style(run.get("charPrIDRef"))
            for item in run:
                name = local_name(item)
                if name == "t":
                    append_text(self.text_of(item), style)
                elif name == "secPr":
                    self.read_page_def(item)
                elif name in SKIPPED_ELEMENTS or name == "ctrl":
                    continue
                elif name == "tbl":
                    flush()
                    blocks.append(self.convert_table(item))
                elif name == "pic":
                    image = self.convert_picture(item)
                    if image:
                        flush()
                        blocks.append(image)
                else:
                    nested = self.collect_paragraphs(item)
                    if nested:
                        flush()
                        blocks.extend(nested)

        if current.runs or not blocks:
            blocks.append(current)
        return blocks

    def text_of(self, text_element):
        parts = [text_element.text or ""]
        for child in text_element:
            name = local_name(child)
            if name == "tab":
                parts.append("\t")
            elif name == "lineBreak":
                parts.append("\n")
            elif name in ("nbSpace", "fwSpace"):
                parts.append(" ")
            elif name == "hyphen":
                parts.append("-")
            parts.append(child.tail or "")
        return "".join(parts)

    def collect_paragraphs(self, element):
        blocks = []
        for child in element:
            name = local_name(child)
            if name == "p":
                blocks.extend(self.convert_paragraph(child))
            elif name not in SKIPPED_ELEMENTS:
                blocks.extend(self.collect_paragraphs(child))
        return blocks

    def read_page_def(self, section_properties):
        if self.page_defined:
            return
        page = first_child(section_properties, "pagePr")
        if page is None:
            return
        margin = first_child(page, "margin")
        width = int(page.get("width", "59528"))
        height = int(page.get("height", "84188"))
        if page.get("landscape") == "NARROWLY":
            width, height = height, width
        document = self.document
        document.page_width = width / HWPUNIT_PER_POINT
        document.page_height = height / HWPUNIT_PER_POINT
        if margin is not None:
            value = lambda key: int(margin.get(key, "0")) / HWPUNIT_PER_POINT
            document.margin_left = value("left")
            document.margin_right = value("right")
            document.margin_top = value("top") + value("header")
            document.margin_bottom = value("bottom") + value("footer")
        self.page_defined = True

    def convert_picture(self, picture):
        image_ref = find_descendant(picture, "img")
        size = first_child(picture, "sz")
        if size is None:
            size = first_child(picture, "curSz")
        if image_ref is None:
            return None
        href = self.bin_items.get(image_ref.get("binaryItemIDRef"))
        if href is None or href not in self.archive.namelist():
            return None
        data = normalize_image(self.archive.read(href))
        if data is None:
            return None
        width = int(size.get("width", "0")) / HWPUNIT_PER_POINT if size is not None else 0
        height = int(size.get("height", "0")) / HWPUNIT_PER_POINT if size is not None else 0
        return Image(data=data, width=width, height=height)

    def convert_table(self, table_element):
        table = Table(rows=int(table_element.get("rowCnt", "0")), cols=int(table_element.get("colCnt", "0")))
        for row_index, row in enumerate(children_named(table_element, "tr")):
            for col_index, cell_element in enumerate(children_named(row, "tc")):
                address = first_child(cell_element, "cellAddr")
                span = first_child(cell_element, "cellSpan")
                size = first_child(cell_element, "cellSz")
                cell = Cell(
                    row=int(address.get("rowAddr", row_index)) if address is not None else row_index,
                    col=int(address.get("colAddr", col_index)) if address is not None else col_index,
                    rowspan=max(int(span.get("rowSpan", "1")), 1) if span is not None else 1,
                    colspan=max(int(span.get("colSpan", "1")), 1) if span is not None else 1,
                    width=int(size.get("width", "0")) / HWPUNIT_PER_POINT if size is not None else 0,
                )
                sub_list = first_child(cell_element, "subList")
                if sub_list is not None:
                    cell.blocks = self.collect_paragraphs(sub_list)
                table.cells.append(cell)
        if table.cells:
            table.rows = max(table.rows, max(cell.row + cell.rowspan for cell in table.cells))
            table.cols = max(table.cols, max(cell.col + cell.colspan for cell in table.cells))
        return table


def read_hwpx(path):
    return HwpxReader(path).read()
