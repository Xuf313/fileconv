import struct
import zlib

import olefile

from .images import normalize_image
from .model import Cell, Document, Image, PageBreak, Paragraph, Run, Table

TAG_BIN_DATA = 18
TAG_CHAR_SHAPE = 21
TAG_PARA_SHAPE = 25
TAG_PARA_HEADER = 66
TAG_PARA_TEXT = 67
TAG_PARA_CHAR_SHAPE = 68
TAG_CTRL_HEADER = 71
TAG_LIST_HEADER = 72
TAG_PAGE_DEF = 73
TAG_TABLE = 77
TAG_SHAPE_PICTURE = 85

SINGLE_CHAR_CONTROLS = {0, 10, 13, 24, 25, 26, 27, 28, 29, 30, 31}
INLINE_CONTROLS = {4, 5, 6, 7, 8, 9, 19, 20}
SKIPPED_CONTROLS = {"head", "foot", "secd", "cold", "pgnp", "pghd", "atno", "nwno", "tcmt", "bokm", "idxm"}
ALIGNMENTS = {0: "justify", 1: "left", 2: "right", 3: "center", 4: "justify", 5: "justify"}

HWPUNIT_PER_POINT = 100.0
PARA_UNIT_PER_POINT = 200.0
DEFAULT_PARA_SHAPE = {"align": "left"}


class HwpError(Exception):
    pass


class Record:
    __slots__ = ("tag", "level", "payload", "children")

    def __init__(self, tag, level, payload):
        self.tag = tag
        self.level = level
        self.payload = payload
        self.children = []


def ctrl_id_of(payload):
    return payload[:4][::-1].decode("latin-1") if len(payload) >= 4 else ""


def parse_records(data):
    records = []
    offset = 0
    while offset + 4 <= len(data):
        (header,) = struct.unpack_from("<I", data, offset)
        offset += 4
        tag = header & 0x3FF
        level = (header >> 10) & 0x3FF
        size = (header >> 20) & 0xFFF
        if size == 0xFFF:
            (size,) = struct.unpack_from("<I", data, offset)
            offset += 4
        records.append(Record(tag, level, data[offset:offset + size]))
        offset += size
    return records


def build_tree(records):
    root = Record(-1, -1, b"")
    stack = [root]
    for record in records:
        while stack[-1].level >= record.level:
            stack.pop()
        stack[-1].children.append(record)
        stack.append(record)
    return root.children


def decompress(data):
    try:
        return zlib.decompress(data, -15)
    except zlib.error:
        return data


def read_utf16_string(payload, offset):
    (length,) = struct.unpack_from("<H", payload, offset)
    offset += 2
    text = payload[offset:offset + length * 2].decode("utf-16-le", "replace")
    return text, offset + length * 2


def colorref_to_hex(value):
    red, green, blue = value & 0xFF, (value >> 8) & 0xFF, (value >> 16) & 0xFF
    return None if (red, green, blue) == (0, 0, 0) else f"#{red:02x}{green:02x}{blue:02x}"


class Hwp5Reader:
    def __init__(self, path):
        if not olefile.isOleFile(path):
            raise HwpError("This isn't an HWP, Word, or PDF file.")
        self.ole = olefile.OleFileIO(path)
        if not self.ole.exists("FileHeader"):
            if self.ole.exists("WordDocument"):
                raise HwpError("Old Word (.doc) files can't be converted. Save it as .docx first.")
            raise HwpError("This isn't an HWP, Word, or PDF file.")
        header = self.ole.openstream("FileHeader").read()
        if not header.startswith(b"HWP Document File"):
            raise HwpError("This file isn't a valid HWP document.")
        (properties,) = struct.unpack_from("<I", header, 36)
        self.compressed = bool(properties & 0x1)
        if properties & 0x2:
            raise HwpError("This document is password-protected. Remove the password in Hancom Office, then try again.")
        if properties & 0x4:
            raise HwpError("Distribution-only (배포용) documents can't be converted.")
        self.char_shapes = []
        self.para_shapes = []
        self.bin_extensions = {}
        self.document = Document()
        self.page_defined = False

    def stream(self, name):
        data = self.ole.openstream(name).read()
        return decompress(data) if self.compressed else data

    def read(self):
        self.read_doc_info()
        for section_name in self.section_names():
            for paragraph_record in build_tree(parse_records(self.stream(section_name))):
                if paragraph_record.tag == TAG_PARA_HEADER:
                    breaks_page = len(paragraph_record.payload) > 11 and paragraph_record.payload[11] & 0x04
                    if breaks_page and self.document.blocks:
                        self.document.blocks.append(PageBreak())
                    self.document.blocks.extend(self.convert_paragraph(paragraph_record))
        self.ole.close()
        return self.document

    def section_names(self):
        sections = [entry for entry in self.ole.listdir() if len(entry) == 2 and entry[0] == "BodyText"]
        sections.sort(key=lambda entry: int(entry[1].replace("Section", "") or 0))
        return ["/".join(entry) for entry in sections]

    def read_doc_info(self):
        bin_index = 0
        for record in parse_records(self.stream("DocInfo")):
            payload = record.payload
            if record.tag == TAG_CHAR_SHAPE and len(payload) >= 56:
                (base_size,) = struct.unpack_from("<i", payload, 42)
                (properties,) = struct.unpack_from("<I", payload, 46)
                (text_color,) = struct.unpack_from("<I", payload, 52)
                self.char_shapes.append({
                    "size": base_size / 100.0 or 10.0,
                    "italic": bool(properties & 0x1),
                    "bold": bool(properties & 0x2),
                    "underline": ((properties >> 2) & 0x3) == 1,
                    "color": colorref_to_hex(text_color),
                })
            elif record.tag == TAG_PARA_SHAPE and len(payload) >= 28:
                properties, left, right, indent, before, after, spacing = struct.unpack_from("<I6i", payload, 0)
                self.para_shapes.append({
                    "align": ALIGNMENTS.get((properties >> 2) & 0x7, "left"),
                    "left_indent": left / PARA_UNIT_PER_POINT,
                    "right_indent": right / PARA_UNIT_PER_POINT,
                    "first_line_indent": indent / PARA_UNIT_PER_POINT,
                    "space_before": before / PARA_UNIT_PER_POINT,
                    "space_after": after / PARA_UNIT_PER_POINT,
                    "line_spacing": spacing / 100.0 if (properties & 0x3) == 0 and spacing > 0 else 1.6,
                })
            elif record.tag == TAG_BIN_DATA and len(payload) >= 2:
                bin_index += 1
                (properties,) = struct.unpack_from("<H", payload, 0)
                if properties & 0xF in (1, 2):
                    (bin_id,) = struct.unpack_from("<H", payload, 2)
                    extension, _ = read_utf16_string(payload, 4)
                    self.bin_extensions[bin_index] = (bin_id, extension)

    def read_bin_data(self, bin_index):
        if bin_index not in self.bin_extensions:
            return None
        bin_id, extension = self.bin_extensions[bin_index]
        name = f"BinData/BIN{bin_id:04X}.{extension}"
        if not self.ole.exists(name):
            return None
        return normalize_image(decompress(self.ole.openstream(name).read()))

    def char_style(self, shape_id):
        if 0 <= shape_id < len(self.char_shapes):
            return self.char_shapes[shape_id]
        return {"size": 10.0, "bold": False, "italic": False, "underline": False, "color": None}

    def convert_paragraph(self, paragraph_record):
        payload = paragraph_record.payload
        para_shape_id = struct.unpack_from("<H", payload, 8)[0] if len(payload) >= 10 else 0
        shape = self.para_shapes[para_shape_id] if para_shape_id < len(self.para_shapes) else DEFAULT_PARA_SHAPE

        text_data = b""
        shape_changes = [(0, 0)]
        controls = []
        for child in paragraph_record.children:
            if child.tag == TAG_PARA_TEXT:
                text_data = child.payload
            elif child.tag == TAG_PARA_CHAR_SHAPE:
                shape_changes = [struct.unpack_from("<II", child.payload, index * 8)
                                 for index in range(len(child.payload) // 8)]
            elif child.tag == TAG_CTRL_HEADER:
                controls.append(child)

        blocks = []
        current = Paragraph(**shape)
        control_iter = iter(controls)
        shape_index = 0
        position = 0
        total = len(text_data) // 2

        def append_text(text, at_position):
            nonlocal shape_index
            while shape_index + 1 < len(shape_changes) and shape_changes[shape_index + 1][0] <= at_position:
                shape_index += 1
            style = self.char_style(shape_changes[shape_index][1])
            if current.runs and all(getattr(current.runs[-1], key) == value for key, value in style.items()):
                current.runs[-1].text += text
            else:
                current.runs.append(Run(text=text, **style))

        while position < total:
            (code,) = struct.unpack_from("<H", text_data, position * 2)
            if code >= 32:
                append_text(chr(code), position)
                position += 1
            elif code in SINGLE_CHAR_CONTROLS:
                if code == 10:
                    append_text("\n", position)
                elif code == 24:
                    append_text("-", position)
                elif code in (30, 31):
                    append_text(" ", position)
                position += 1
            elif code in INLINE_CONTROLS:
                if code == 9:
                    append_text("\t", position)
                position += 8
            else:
                control = next(control_iter, None)
                if control is not None:
                    nested = self.convert_control(control)
                    if nested:
                        if current.runs:
                            blocks.append(current)
                            current = Paragraph(**shape)
                        blocks.extend(nested)
                position += 8

        if current.runs or not blocks:
            blocks.append(current)
        return blocks

    def convert_control(self, control):
        ctrl_id = ctrl_id_of(control.payload)
        if ctrl_id == "secd":
            self.read_page_def(control)
            return []
        if ctrl_id in SKIPPED_CONTROLS:
            return []
        if ctrl_id == "tbl ":
            return [self.convert_table(control)]
        if ctrl_id == "gso ":
            return self.convert_shape(control)
        return self.collect_paragraphs(control.children)

    def read_page_def(self, control):
        if self.page_defined:
            return
        for child in control.children:
            if child.tag == TAG_PAGE_DEF and len(child.payload) >= 36:
                width, height, left, right, top, bottom, header, footer, _ = struct.unpack_from("<9I", child.payload, 0)
                properties = struct.unpack_from("<I", child.payload, 36)[0] if len(child.payload) >= 40 else 0
                if properties & 0x1:
                    width, height = height, width
                document = self.document
                document.page_width = width / HWPUNIT_PER_POINT
                document.page_height = height / HWPUNIT_PER_POINT
                document.margin_left = left / HWPUNIT_PER_POINT
                document.margin_right = right / HWPUNIT_PER_POINT
                document.margin_top = (top + header) / HWPUNIT_PER_POINT
                document.margin_bottom = (bottom + footer) / HWPUNIT_PER_POINT
                self.page_defined = True
                return

    def collect_paragraphs(self, records):
        blocks = []
        for record in records:
            if record.tag == TAG_PARA_HEADER:
                blocks.extend(self.convert_paragraph(record))
            elif record.tag == TAG_CTRL_HEADER:
                blocks.extend(self.convert_control(record))
            else:
                blocks.extend(self.collect_paragraphs(record.children))
        return blocks

    def convert_shape(self, control):
        payload = control.payload
        width = struct.unpack_from("<I", payload, 16)[0] / HWPUNIT_PER_POINT if len(payload) >= 24 else 0
        height = struct.unpack_from("<I", payload, 20)[0] / HWPUNIT_PER_POINT if len(payload) >= 24 else 0
        picture = self.find_record(control, TAG_SHAPE_PICTURE)
        if picture is not None and len(picture.payload) >= 73:
            (bin_index,) = struct.unpack_from("<H", picture.payload, 71)
            data = self.read_bin_data(bin_index)
            if data:
                return [Image(data=data, width=width, height=height)]
            return []
        return self.collect_paragraphs(control.children)

    def find_record(self, record, tag):
        for child in record.children:
            if child.tag == tag:
                return child
            found = self.find_record(child, tag)
            if found is not None:
                return found
        return None

    def convert_table(self, control):
        table_record = next((child for child in control.children if child.tag == TAG_TABLE), None)
        rows, cols = struct.unpack_from("<HH", table_record.payload, 4) if table_record else (0, 0)
        table = Table(rows=rows, cols=cols)
        current_cell = None
        for child in control.children:
            if child.tag == TAG_LIST_HEADER:
                payload = child.payload
                col, row, colspan, rowspan = struct.unpack_from("<4H", payload, 8)
                (width,) = struct.unpack_from("<I", payload, 16)
                current_cell = Cell(row=row, col=col, rowspan=max(rowspan, 1), colspan=max(colspan, 1),
                                    width=width / HWPUNIT_PER_POINT)
                table.cells.append(current_cell)
                current_cell.blocks.extend(self.collect_paragraphs(child.children))
            elif child.tag == TAG_PARA_HEADER and current_cell is not None:
                current_cell.blocks.extend(self.convert_paragraph(child))
        if table.cells:
            table.rows = max(table.rows, max(cell.row + cell.rowspan for cell in table.cells))
            table.cols = max(table.cols, max(cell.col + cell.colspan for cell in table.cells))
        return table


def read_hwp5(path):
    return Hwp5Reader(path).read()
