import io
import re
import zipfile
from xml.sax.saxutils import escape

from PIL import Image as PILImage

from .model import Image, PageBreak, Paragraph, Table

HWPUNIT_PER_POINT = 100
PARA_UNIT_PER_POINT = 200
FONT_FACE = "함초롬돋움"
LANGUAGES = ["HANGUL", "LATIN", "HANJA", "JAPANESE", "OTHER", "SYMBOL", "USER"]
LANGUAGE_ATTRIBUTES = ["hangul", "latin", "hanja", "japanese", "other", "symbol", "user"]
ALIGNMENTS = {"left": "LEFT", "right": "RIGHT", "center": "CENTER", "justify": "JUSTIFY"}
CELL_MARGIN = 141
TABLE_BORDER_FILL = 3
NO_BORDER_FILL = 1
FIRST_CUSTOM_BORDER_FILL = 4
HWP_LINE_WIDTHS_MM = (0.1, 0.12, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.7, 1.0, 1.5, 2.0)
MM_PER_POINT = 0.3528


def hwp_line_width(points):
    millimetres = points * MM_PER_POINT
    nearest = min(HWP_LINE_WIDTHS_MM, key=lambda width: abs(width - millimetres))
    return f"{nearest:g} mm" if nearest not in (1.0, 2.0) else f"{nearest:.1f} mm"
INVALID_XML_CHARS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")

NAMESPACES = (
    'xmlns:ha="http://www.hancom.co.kr/hwpml/2011/app" '
    'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" '
    'xmlns:hp10="http://www.hancom.co.kr/hwpml/2016/paragraph" '
    'xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
    'xmlns:hc="http://www.hancom.co.kr/hwpml/2011/core" '
    'xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head" '
    'xmlns:hhs="http://www.hancom.co.kr/hwpml/2011/history" '
    'xmlns:hm="http://www.hancom.co.kr/hwpml/2011/master-page" '
    'xmlns:hpf="http://www.hancom.co.kr/schema/2011/hpf" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:opf="http://www.idpf.org/2007/opf/" '
    'xmlns:ooxmlchart="http://www.hancom.co.kr/hwpml/2016/ooxmlchart" '
    'xmlns:epub="http://www.idpf.org/2007/ops" '
    'xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0"'
)
XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'


def hwpunit(points):
    return int(round(points * HWPUNIT_PER_POINT))


def para_unit(points):
    return int(round(points * PARA_UNIT_PER_POINT))


def clean_text(text):
    return escape(INVALID_XML_CHARS.sub("", text))


def per_language(value):
    return " ".join(f'{attribute}="{value}"' for attribute in LANGUAGE_ATTRIBUTES)


class StyleTable:
    def __init__(self, key_function):
        self.key_function = key_function
        self.entries = {}

    def id_for(self, item):
        key = self.key_function(item)
        if key not in self.entries:
            self.entries[key] = len(self.entries)
        return self.entries[key]


def char_key(run):
    return (round(run.size, 1), run.bold, run.italic, run.underline, (run.color or "#000000").upper())


def para_key(paragraph):
    return (paragraph.align, round(paragraph.left_indent, 1), round(paragraph.right_indent, 1),
            round(paragraph.first_line_indent, 1), round(paragraph.space_before, 1),
            round(paragraph.space_after, 1), int(round(paragraph.line_spacing * 100)))


class HwpxWriter:
    def __init__(self, document):
        self.document = document
        self.char_shapes = StyleTable(char_key)
        self.para_shapes = StyleTable(para_key)
        self.default_char = self.char_shapes.id_for(_DefaultRun())
        self.default_para = self.para_shapes.id_for(Paragraph())
        self.images = []
        self.object_id = 1000
        self.custom_border_fills = {}

    def next_object_id(self):
        self.object_id += 1
        return self.object_id

    def write(self, output_path):
        section = self.section_xml()
        header = self.header_xml()
        with zipfile.ZipFile(output_path, "w") as archive:
            archive.writestr(zipfile.ZipInfo("mimetype"), "application/hwp+zip", compress_type=zipfile.ZIP_STORED)
            archive.writestr(zipfile.ZipInfo("version.xml"), self.version_xml(), compress_type=zipfile.ZIP_STORED)
            deflated = {"compress_type": zipfile.ZIP_DEFLATED}
            archive.writestr("Contents/header.xml", header, **deflated)
            for _, file_name, data, _ in self.images:
                archive.writestr(f"BinData/{file_name}", data, **deflated)
            archive.writestr("Contents/section0.xml", section, **deflated)
            archive.writestr("settings.xml", self.settings_xml(), **deflated)
            archive.writestr("Preview/PrvText.txt", self.preview_text().encode("utf-8"), **deflated)
            archive.writestr("META-INF/container.rdf", self.container_rdf(), **deflated)
            archive.writestr("Contents/content.hpf", self.content_hpf(), **deflated)
            archive.writestr("META-INF/container.xml", self.container_xml(), **deflated)
            archive.writestr("META-INF/manifest.xml", XML_DECLARATION + '<odf:manifest xmlns:odf="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"/>', **deflated)

    def version_xml(self):
        return (XML_DECLARATION + '<hv:HCFVersion xmlns:hv="http://www.hancom.co.kr/hwpml/2011/version" '
                'tagetApplication="WORDPROCESSOR" major="5" minor="1" micro="0" buildNumber="1" os="1" '
                'xmlVersion="1.2" application="Hancom Office Hangul" appVersion="10, 0, 0, 5060 WIN32LEWindows_8"/>')

    def settings_xml(self):
        return (XML_DECLARATION + '<ha:HWPApplicationSetting xmlns:ha="http://www.hancom.co.kr/hwpml/2011/app" '
                'xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0">'
                '<ha:CaretPosition listIDRef="0" paraIDRef="0" pos="0"/></ha:HWPApplicationSetting>')

    def container_xml(self):
        return (XML_DECLARATION + '<ocf:container xmlns:ocf="urn:oasis:names:tc:opendocument:xmlns:container" '
                'xmlns:hpf="http://www.hancom.co.kr/schema/2011/hpf"><ocf:rootfiles>'
                '<ocf:rootfile full-path="Contents/content.hpf" media-type="application/hwpml-package+xml"/>'
                '<ocf:rootfile full-path="Preview/PrvText.txt" media-type="text/plain"/>'
                '<ocf:rootfile full-path="META-INF/container.rdf" media-type="application/rdf+xml"/>'
                '</ocf:rootfiles></ocf:container>')

    def container_rdf(self):
        package = "http://www.hancom.co.kr/hwpml/2016/meta/pkg#"
        parts = "".join(
            f'<rdf:Description rdf:about=""><ns0:hasPart xmlns:ns0="{package}" rdf:resource="{path}"/></rdf:Description>'
            f'<rdf:Description rdf:about="{path}"><rdf:type rdf:resource="{package}{kind}"/></rdf:Description>'
            for path, kind in (("Contents/header.xml", "HeaderFile"), ("Contents/section0.xml", "SectionFile"))
        )
        return (XML_DECLARATION + '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">' + parts +
                f'<rdf:Description rdf:about=""><rdf:type rdf:resource="{package}Document"/></rdf:Description></rdf:RDF>')

    def content_hpf(self):
        title = clean_text(self.document.title or "")
        image_items = "".join(
            f'<opf:item id="{image_id}" href="BinData/{file_name}" media-type="{media_type}" isEmbeded="1"/>'
            for image_id, file_name, _, media_type in self.images
        )
        return (XML_DECLARATION + f'<opf:package {NAMESPACES} version="" unique-identifier="" id="">'
                f'<opf:metadata><opf:title>{title}</opf:title><opf:language>ko</opf:language></opf:metadata>'
                '<opf:manifest><opf:item id="header" href="Contents/header.xml" media-type="application/xml"/>'
                f'{image_items}<opf:item id="section0" href="Contents/section0.xml" media-type="application/xml"/>'
                '<opf:item id="settings" href="settings.xml" media-type="application/xml"/></opf:manifest>'
                '<opf:spine><opf:itemref idref="header"/><opf:itemref idref="section0"/></opf:spine></opf:package>')

    def preview_text(self):
        lines = []

        def collect(blocks):
            for block in blocks:
                if isinstance(block, Paragraph):
                    lines.append(block.text)
                elif isinstance(block, Table):
                    for cell in block.cells:
                        collect(cell.blocks)
        collect(self.document.blocks)
        return "\r\n".join(lines)[:2000]

    def header_xml(self):
        fonts = "".join(
            f'<hh:fontface lang="{language}" fontCnt="1"><hh:font id="0" face="{FONT_FACE}" type="TTF" isEmbedded="0">'
            '<hh:typeInfo familyType="FCAT_GOTHIC" weight="6" proportion="4" contrast="0" strokeVariation="1" '
            'armStyle="1" letterform="1" midline="1" xHeight="1"/></hh:font></hh:fontface>'
            for language in LANGUAGES
        )
        border_fills = "".join(self.border_fill_xml(fill_id, border_type, width)
                               for fill_id, border_type, width in ((1, "NONE", "0.1 mm"), (2, "NONE", "0.1 mm"),
                                                                   (3, "SOLID", "0.12 mm")))
        border_fills += "".join(self.custom_border_fill_xml(fill_id, sides)
                                for sides, fill_id in self.custom_border_fills.items())
        border_fill_count = 3 + len(self.custom_border_fills)
        char_properties = "".join(self.char_property_xml(shape_id, key)
                                  for key, shape_id in self.char_shapes.entries.items())
        para_properties = "".join(self.para_property_xml(shape_id, key)
                                  for key, shape_id in self.para_shapes.entries.items())
        return (
            XML_DECLARATION + f'<hh:head {NAMESPACES} version="1.2" secCnt="1">'
            '<hh:beginNum page="1" footnote="1" endnote="1" pic="1" tbl="1" equation="1"/><hh:refList>'
            f'<hh:fontfaces itemCnt="{len(LANGUAGES)}">{fonts}</hh:fontfaces>'
            f'<hh:borderFills itemCnt="{border_fill_count}">{border_fills}</hh:borderFills>'
            f'<hh:charProperties itemCnt="{len(self.char_shapes.entries)}">{char_properties}</hh:charProperties>'
            '<hh:tabProperties itemCnt="1"><hh:tabPr id="0" autoTabLeft="0" autoTabRight="0"/></hh:tabProperties>'
            f'<hh:paraProperties itemCnt="{len(self.para_shapes.entries)}">{para_properties}</hh:paraProperties>'
            f'<hh:styles itemCnt="1"><hh:style id="0" type="PARA" name="바탕글" engName="Normal" '
            f'paraPrIDRef="{self.default_para}" charPrIDRef="{self.default_char}" nextStyleIDRef="0" langID="1042" lockForm="0"/></hh:styles>'
            '</hh:refList><hh:compatibleDocument targetProgram="HWP201X"><hh:layoutCompatibility/></hh:compatibleDocument>'
            '<hh:docOption><hh:linkinfo path="" pageInherit="0" footnoteInherit="0"/></hh:docOption>'
            '<hh:trackchageConfig flags="56"/></hh:head>'
        )

    def border_fill_for(self, cell):
        if cell.borders is None:
            return TABLE_BORDER_FILL
        top, right, bottom, left = cell.borders
        sides = tuple(hwp_line_width(width) if width > 0 else None for width in (left, right, top, bottom))
        if sides not in self.custom_border_fills:
            self.custom_border_fills[sides] = FIRST_CUSTOM_BORDER_FILL + len(self.custom_border_fills)
        return self.custom_border_fills[sides]

    def custom_border_fill_xml(self, fill_id, sides):
        parts = "".join(
            f'<hh:{side}Border type="{"SOLID" if width else "NONE"}" width="{width or "0.1 mm"}" color="#000000"/>'
            for side, width in zip(("left", "right", "top", "bottom"), sides))
        return (f'<hh:borderFill id="{fill_id}" threeD="0" shadow="0" centerLine="NONE" breakCellSeparateLine="0">'
                '<hh:slash type="NONE" Crooked="0" isCounter="0"/><hh:backSlash type="NONE" Crooked="0" isCounter="0"/>'
                f'{parts}<hh:diagonal type="NONE" width="0.1 mm" color="#000000"/></hh:borderFill>')

    def border_fill_xml(self, fill_id, border_type, width):
        sides = "".join(f'<hh:{side}Border type="{border_type}" width="{width}" color="#000000"/>'
                        for side in ("left", "right", "top", "bottom"))
        return (f'<hh:borderFill id="{fill_id}" threeD="0" shadow="0" centerLine="NONE" breakCellSeparateLine="0">'
                '<hh:slash type="NONE" Crooked="0" isCounter="0"/><hh:backSlash type="NONE" Crooked="0" isCounter="0"/>'
                f'{sides}<hh:diagonal type="SOLID" width="0.1 mm" color="#000000"/></hh:borderFill>')

    def char_property_xml(self, shape_id, key):
        size, bold, italic, underline, color = key
        flags = ("<hh:italic/>" if italic else "") + ("<hh:bold/>" if bold else "")
        if underline:
            flags += '<hh:underline type="BOTTOM" shape="SOLID" color="#000000"/>'
        return (f'<hh:charPr id="{shape_id}" height="{hwpunit(size)}" textColor="{color}" shadeColor="none" '
                'useFontSpace="0" useKerning="0" symMark="NONE" borderFillIDRef="2">'
                f'<hh:fontRef {per_language(0)}/><hh:ratio {per_language(100)}/><hh:spacing {per_language(0)}/>'
                f'<hh:relSz {per_language(100)}/><hh:offset {per_language(0)}/>{flags}</hh:charPr>')

    def para_property_xml(self, shape_id, key):
        align, left, right, first_line, before, after, line_spacing = key
        hanging = max(-first_line, 0.0)
        left_margin = max(left - hanging, 0.0)
        return (f'<hh:paraPr id="{shape_id}" tabPrIDRef="0" condense="0" fontLineHeight="0" snapToGrid="1" '
                'suppressLineNumbers="0" checked="0">'
                f'<hh:align horizontal="{ALIGNMENTS.get(align, "LEFT")}" vertical="BASELINE"/>'
                '<hh:heading type="NONE" idRef="0" level="0"/>'
                '<hh:breakSetting breakLatinWord="KEEP_WORD" breakNonLatinWord="KEEP_WORD" widowOrphan="0" '
                'keepWithNext="0" keepLines="0" pageBreakBefore="0" lineWrap="BREAK"/>'
                '<hh:autoSpacing eAsianEng="0" eAsianNum="0"/><hh:margin>'
                f'<hc:intent value="{para_unit(first_line)}" unit="HWPUNIT"/>'
                f'<hc:left value="{para_unit(left_margin)}" unit="HWPUNIT"/>'
                f'<hc:right value="{para_unit(right)}" unit="HWPUNIT"/>'
                f'<hc:prev value="{para_unit(before)}" unit="HWPUNIT"/>'
                f'<hc:next value="{para_unit(after)}" unit="HWPUNIT"/></hh:margin>'
                f'<hh:lineSpacing type="PERCENT" value="{max(line_spacing, 100)}" unit="HWPUNIT"/>'
                '<hh:border borderFillIDRef="2" offsetLeft="0" offsetRight="0" offsetTop="0" offsetBottom="0" '
                'connect="0" ignoreMargin="0"/></hh:paraPr>')

    def section_properties_xml(self):
        document = self.document
        landscape = "NARROWLY" if document.page_width > document.page_height else "WIDELY"
        width, height = sorted((hwpunit(document.page_width), hwpunit(document.page_height)))
        margins = (f'left="{hwpunit(document.margin_left)}" right="{hwpunit(document.margin_right)}" '
                   f'top="{hwpunit(document.margin_top)}" bottom="{hwpunit(document.margin_bottom)}"')
        page_border = "".join(
            f'<hp:pageBorderFill type="{kind}" borderFillIDRef="1" textBorder="PAPER" headerInside="0" '
            'footerInside="0" fillArea="PAPER"><hp:offset left="1417" right="1417" top="1417" bottom="1417"/></hp:pageBorderFill>'
            for kind in ("BOTH", "EVEN", "ODD")
        )
        note_properties = (
            '<hp:autoNumFormat type="DIGIT" userChar="" prefixChar="" suffixChar=")" supscript="0"/>'
            '<hp:noteLine length="-1" type="SOLID" width="0.12 mm" color="#000000"/>'
            '<hp:noteSpacing betweenNotes="283" belowLine="567" aboveLine="850"/>'
            '<hp:numbering type="CONTINUOUS" newNum="1"/>'
        )
        return (
            '<hp:secPr id="" textDirection="HORIZONTAL" spaceColumns="1134" tabStop="8000" outlineShapeIDRef="0" '
            'memoShapeIDRef="0" textVerticalWidthHead="0" masterPageCnt="0">'
            '<hp:grid lineGrid="0" charGrid="0" wonggojiFormat="0"/>'
            '<hp:startNum pageStartsOn="BOTH" page="0" pic="0" tbl="0" equation="0"/>'
            '<hp:visibility hideFirstHeader="0" hideFirstFooter="0" hideFirstMasterPage="0" border="SHOW_ALL" '
            'fill="SHOW_ALL" hideFirstPageNum="0" hideFirstEmptyLine="0" showLineNumber="0"/>'
            '<hp:lineNumberShape restartType="0" countBy="0" distance="0" startNumber="0"/>'
            f'<hp:pagePr landscape="{landscape}" width="{width}" height="{height}" gutterType="LEFT_ONLY">'
            f'<hp:margin header="0" footer="0" gutter="0" {margins}/></hp:pagePr>'
            f'<hp:footNotePr>{note_properties}<hp:placement place="EACH_COLUMN" beneathText="0"/></hp:footNotePr>'
            f'<hp:endNotePr>{note_properties}<hp:placement place="END_OF_DOCUMENT" beneathText="0"/></hp:endNotePr>'
            f'{page_border}</hp:secPr>'
            '<hp:ctrl><hp:colPr id="" type="NEWSPAPER" layout="LEFT" colCount="1" sameSz="1" sameGap="0"/></hp:ctrl>'
        )

    def section_xml(self):
        blocks = [block for block in self.document.blocks]
        while blocks and isinstance(blocks[0], PageBreak):
            blocks.pop(0)
        blocks = blocks or [Paragraph()]
        body = []
        break_pending = False
        for block in blocks:
            if isinstance(block, PageBreak):
                break_pending = True
                continue
            xml = self.block_xml(block, self.document.body_width, first=not body)
            if break_pending:
                xml = xml.replace('pageBreak="0"', 'pageBreak="1"', 1)
                break_pending = False
            body.append(xml)
        return XML_DECLARATION + f'<hs:sec {NAMESPACES}>' + "".join(body) + "</hs:sec>"

    def block_xml(self, block, available_width, first=False):
        if isinstance(block, Paragraph):
            return self.paragraph_xml(block, first)
        if isinstance(block, Table):
            content = self.table_xml(block, available_width) if block.rows and block.cols else ""
        elif isinstance(block, Image):
            content = self.picture_xml(block, available_width)
        else:
            content = ""
        prefix = self.section_run() if first else ""
        para_id = self.default_para
        if isinstance(block, Table) and block.align == "center":
            para_id = self.para_shapes.id_for(Paragraph(align="center"))
        return (f'<hp:p id="0" paraPrIDRef="{para_id}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
                f'{prefix}<hp:run charPrIDRef="{self.default_char}">{content}<hp:t/></hp:run></hp:p>')

    def section_run(self):
        return f'<hp:run charPrIDRef="{self.default_char}">{self.section_properties_xml()}</hp:run>'

    def paragraph_xml(self, paragraph, first=False):
        para_id = self.para_shapes.id_for(paragraph)
        runs = []
        for run in paragraph.runs:
            if not run.text:
                continue
            parts = []
            for index, line in enumerate(run.text.split("\n")):
                if index:
                    parts.append("<hp:lineBreak/>")
                parts.append('<hp:tab width="4000" leader="0" type="1"/>'.join(clean_text(piece) for piece in line.split("\t")))
            runs.append(f'<hp:run charPrIDRef="{self.char_shapes.id_for(run)}"><hp:t>{"".join(parts)}</hp:t></hp:run>')
        if not runs:
            size_source = paragraph.runs[0] if paragraph.runs else _DefaultRun()
            runs.append(f'<hp:run charPrIDRef="{self.char_shapes.id_for(size_source)}"><hp:t/></hp:run>')
        prefix = self.section_run() if first else ""
        return (f'<hp:p id="0" paraPrIDRef="{para_id}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
                f'{prefix}{"".join(runs)}</hp:p>')

    def table_xml(self, table, available_width):
        widths = table.column_widths(available_width)
        row_heights = [0.0] * table.rows
        anchored = {}
        for cell in table.cells:
            if cell.row < table.rows and cell.col < table.cols:
                anchored.setdefault(cell.row, []).append(cell)
                line_count = max(1, sum(1 for block in cell.blocks if isinstance(block, Paragraph)))
                if cell.rowspan == 1:
                    row_heights[cell.row] = max(row_heights[cell.row], line_count * 16 + 4)
        row_heights = [height or 20 for height in row_heights]
        rows_xml = []
        for row_index in range(table.rows):
            cells_xml = []
            for cell in sorted(anchored.get(row_index, []), key=lambda item: item.col):
                last_col = min(cell.col + cell.colspan, table.cols)
                last_row = min(cell.row + cell.rowspan, table.rows)
                cell_width = sum(widths[cell.col:last_col])
                cell_height = sum(row_heights[cell.row:last_row])
                inner_width = max(cell_width - 2 * CELL_MARGIN / HWPUNIT_PER_POINT, 10)
                content = "".join(self.block_xml(block, inner_width) for block in cell.blocks) or self.paragraph_xml(Paragraph())
                cells_xml.append(
                    f'<hp:tc name="" header="0" hasMargin="0" protect="0" editable="0" dirty="0" borderFillIDRef="{self.border_fill_for(cell)}">'
                    '<hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" vertAlign="CENTER" linkListIDRef="0" '
                    'linkListNextIDRef="0" textWidth="0" textHeight="0" hasTextRef="0" hasNumRef="0">'
                    f'{content}</hp:subList>'
                    f'<hp:cellAddr colAddr="{cell.col}" rowAddr="{cell.row}"/>'
                    f'<hp:cellSpan colSpan="{last_col - cell.col}" rowSpan="{last_row - cell.row}"/>'
                    f'<hp:cellSz width="{hwpunit(cell_width)}" height="{hwpunit(cell_height)}"/>'
                    f'<hp:cellMargin left="{CELL_MARGIN}" right="{CELL_MARGIN}" top="{CELL_MARGIN}" bottom="{CELL_MARGIN}"/></hp:tc>'
                )
            rows_xml.append(f'<hp:tr>{"".join(cells_xml)}</hp:tr>')
        return (
            f'<hp:tbl id="{self.next_object_id()}" zOrder="0" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" '
            'textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" pageBreak="CELL" repeatHeader="1" '
            f'rowCnt="{table.rows}" colCnt="{table.cols}" cellSpacing="0" borderFillIDRef="{NO_BORDER_FILL if table.has_custom_borders else TABLE_BORDER_FILL}" noAdjust="0">'
            f'<hp:sz width="{hwpunit(sum(widths))}" widthRelTo="ABSOLUTE" height="{hwpunit(sum(row_heights))}" '
            'heightRelTo="ABSOLUTE" protect="0"/>'
            '<hp:pos treatAsChar="1" affectLSpacing="0" flowWithText="1" allowOverlap="0" holdAnchorAndSO="0" '
            'vertRelTo="PARA" horzRelTo="COLUMN" vertAlign="TOP" horzAlign="LEFT" vertOffset="0" horzOffset="0"/>'
            '<hp:outMargin left="0" right="0" top="0" bottom="0"/>'
            f'<hp:inMargin left="{CELL_MARGIN}" right="{CELL_MARGIN}" top="{CELL_MARGIN}" bottom="{CELL_MARGIN}"/>'
            f'{"".join(rows_xml)}</hp:tbl>'
        )

    def picture_xml(self, image, available_width):
        try:
            with PILImage.open(io.BytesIO(image.data)) as picture:
                pixel_width, pixel_height = picture.size
                extension = {"JPEG": "jpg", "PNG": "png", "GIF": "gif"}.get(picture.format, "png")
        except Exception:
            return ""
        image_id = f"image{len(self.images) + 1}"
        media_type = {"jpg": "image/jpg", "png": "image/png", "gif": "image/gif"}[extension]
        self.images.append((image_id, f"{image_id}.{extension}", image.data, media_type))
        width = image.width or pixel_width * 0.75
        height = image.height or pixel_height * 0.75
        scale = min(1.0, available_width / width) if width else 1.0
        width_units, height_units = hwpunit(width * scale), hwpunit(height * scale)
        original_width, original_height = pixel_width * 75, pixel_height * 75
        scale_x = width_units / original_width if original_width else 1
        scale_y = height_units / original_height if original_height else 1
        object_id = self.next_object_id()
        return (
            f'<hp:pic id="{object_id}" zOrder="{object_id}" numberingType="PICTURE" textWrap="TOP_AND_BOTTOM" '
            'textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" href="" groupLevel="0" '
            f'instid="{object_id + 500000}" reverse="0">'
            '<hp:offset x="0" y="0"/>'
            f'<hp:orgSz width="{original_width}" height="{original_height}"/>'
            f'<hp:curSz width="{width_units}" height="{height_units}"/>'
            '<hp:flip horizontal="0" vertical="0"/><hp:rotationInfo angle="0"/>'
            '<hp:renderingInfo><hc:transMatrix e1="1" e2="0" e3="0" e4="0" e5="1" e6="0"/>'
            f'<hc:scaMatrix e1="{scale_x:.6f}" e2="0" e3="0" e4="0" e5="{scale_y:.6f}" e6="0"/>'
            '<hc:rotMatrix e1="1" e2="0" e3="0" e4="0" e5="1" e6="0"/></hp:renderingInfo>'
            f'<hp:imgRect><hc:pt0 x="0" y="0"/><hc:pt1 x="{original_width}" y="0"/>'
            f'<hc:pt2 x="{original_width}" y="{original_height}"/><hc:pt3 x="0" y="{original_height}"/></hp:imgRect>'
            f'<hp:imgClip left="0" right="{original_width}" top="0" bottom="{original_height}"/>'
            '<hp:inMargin left="0" right="0" top="0" bottom="0"/>'
            f'<hc:img binaryItemIDRef="{image_id}" bright="0" contrast="0" effect="REAL_PIC" alpha="0"/>'
            '<hp:effects/>'
            f'<hp:sz width="{width_units}" widthRelTo="ABSOLUTE" height="{height_units}" heightRelTo="ABSOLUTE" protect="0"/>'
            '<hp:pos treatAsChar="1" affectLSpacing="0" flowWithText="1" allowOverlap="0" holdAnchorAndSO="0" '
            'vertRelTo="PARA" horzRelTo="COLUMN" vertAlign="TOP" horzAlign="LEFT" vertOffset="0" horzOffset="0"/>'
            '<hp:outMargin left="0" right="0" top="0" bottom="0"/></hp:pic>'
        )


class _DefaultRun:
    size = 10.0
    bold = False
    italic = False
    underline = False
    color = None


def write_hwpx(document, output_path):
    HwpxWriter(document).write(str(output_path))
