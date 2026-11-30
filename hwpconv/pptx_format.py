import io
from pathlib import Path

from .images import normalize_image
from .model import Cell, Document, Image, PageBreak, Paragraph, Run, Table

EMU_PER_POINT = 12700
DEFAULT_TEXT_SIZE = 18.0
TITLE_TEXT_SIZE = 36.0
SLIDE_TEXT_FONT = "Malgun Gothic"
BACKGROUND_DPI = 150


def emu_to_points(value):
    return (value or 0) / EMU_PER_POINT


def color_of(font):
    try:
        if font.color is not None and font.color.type is not None and font.color.rgb is not None:
            value = f"#{str(font.color.rgb).lower()}"
            return None if value == "#000000" else value
    except (AttributeError, KeyError, ValueError):
        return None
    return None


def is_title(shape):
    try:
        return shape.is_placeholder and shape.placeholder_format.type in (1, 3, 15)
    except (AttributeError, ValueError):
        return False


def text_frame_paragraphs(text_frame, title=False, scale=1.0):
    from pptx.enum.text import PP_ALIGN

    alignments = {PP_ALIGN.CENTER: "center", PP_ALIGN.RIGHT: "right", PP_ALIGN.JUSTIFY: "justify"}
    default_size = TITLE_TEXT_SIZE if title else DEFAULT_TEXT_SIZE
    paragraphs = []
    for source in text_frame.paragraphs:
        paragraph = Paragraph(align=alignments.get(source.alignment, "left"), line_spacing=1.2,
                              left_indent=source.level * 18.0)
        for run in source.runs:
            if not run.text:
                continue
            size = run.font.size.pt if run.font.size else (source.font.size.pt if source.font.size else default_size)
            paragraph.runs.append(Run(
                text=run.text.replace("\x0b", "\n"),
                size=size * scale,
                bold=bool(run.font.bold if run.font.bold is not None else (source.font.bold or title)),
                italic=bool(run.font.italic),
                underline=bool(run.font.underline),
                color=color_of(run.font),
            ))
        paragraphs.append(paragraph)
    while paragraphs and not paragraphs[-1].runs:
        paragraphs.pop()
    return paragraphs


def table_from_shape(shape):
    source = shape.table
    rows, cols = len(source.rows), len(source.columns)
    table = Table(rows=rows, cols=cols)
    column_widths = [emu_to_points(column.width) for column in source.columns]
    for row_index in range(rows):
        for col_index in range(cols):
            cell = source.cell(row_index, col_index)
            if cell.is_spanned:
                continue
            rowspan = cell.span_height if cell.is_merge_origin else 1
            colspan = cell.span_width if cell.is_merge_origin else 1
            table.cells.append(Cell(row=row_index, col=col_index, rowspan=rowspan, colspan=colspan,
                                    width=sum(column_widths[col_index:col_index + colspan]),
                                    blocks=text_frame_paragraphs(cell.text_frame, scale=0.8) or [Paragraph()]))
    return table


def flatten_shapes(shapes, transform=(0.0, 0.0, 1.0, 1.0)):
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    offset_x, offset_y, scale_x, scale_y = transform
    flattened = []
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            xfrm = shape._element.grpSpPr.find("{http://schemas.openxmlformats.org/drawingml/2006/main}xfrm")
            child_transform = transform
            if xfrm is not None:
                namespace = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
                child_offset = xfrm.find(namespace + "chOff")
                child_extent = xfrm.find(namespace + "chExt")
                if child_offset is not None and child_extent is not None:
                    child_width = int(child_extent.get("cx")) or 1
                    child_height = int(child_extent.get("cy")) or 1
                    group_scale_x = (shape.width or child_width) / child_width
                    group_scale_y = (shape.height or child_height) / child_height
                    child_transform = (
                        offset_x + scale_x * ((shape.left or 0) - int(child_offset.get("x")) * group_scale_x),
                        offset_y + scale_y * ((shape.top or 0) - int(child_offset.get("y")) * group_scale_y),
                        scale_x * group_scale_x,
                        scale_y * group_scale_y,
                    )
            flattened.extend(flatten_shapes(shape.shapes, child_transform))
            continue
        left = offset_x + scale_x * (shape.left or 0)
        top = offset_y + scale_y * (shape.top or 0)
        width = scale_x * (shape.width or 0)
        height = scale_y * (shape.height or 0)
        flattened.append((shape, emu_to_points(left), emu_to_points(top), emu_to_points(width), emu_to_points(height)))
    return flattened


def is_picture(shape):
    return shape.shape_type == 13 or (shape.shape_type == 14 and hasattr(shape, "image"))


def picture_data(shape):
    try:
        return normalize_image(shape.image.blob)
    except (AttributeError, ValueError, KeyError):
        return None


def solid_fill_hex(shape):
    try:
        fill = shape.fill
        if fill.type == 1 and fill.fore_color.type is not None:
            return f"#{str(fill.fore_color.rgb).lower()}"
    except (AttributeError, KeyError, ValueError, TypeError):
        return None
    return None


def read_pptx(path):
    from pptx import Presentation

    presentation = Presentation(str(path))
    document = Document(page_width=emu_to_points(presentation.slide_width),
                        page_height=emu_to_points(presentation.slide_height),
                        margin_left=36.0, margin_right=36.0, margin_top=30.0, margin_bottom=30.0)
    document.title = presentation.core_properties.title or ""
    for slide_index, slide in enumerate(presentation.slides):
        if slide_index:
            document.blocks.append(PageBreak())
        shapes = sorted(flatten_shapes(slide.shapes), key=lambda item: (round(item[2] / 20), item[1]))
        for shape, _, _, width, height in shapes:
            if getattr(shape, "has_table", False) and shape.has_table:
                document.blocks.append(table_from_shape(shape))
            elif is_picture(shape):
                data = picture_data(shape)
                if data:
                    document.blocks.append(Image(data=data, width=width, height=height))
            elif getattr(shape, "has_text_frame", False) and shape.has_text_frame and shape.text_frame.text.strip():
                document.blocks.extend(text_frame_paragraphs(shape.text_frame, title=is_title(shape)))
    return document


def render_pptx_pdf(path, pdf_path, font_path=None):
    from pptx import Presentation
    from reportlab.lib.colors import HexColor
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import Frame
    from reportlab.lib.utils import ImageReader

    from .pdf_writer import FONT_FAMILY, build_paragraph, build_table, find_korean_font, register_fonts

    register_fonts(*find_korean_font(font_path, None))
    presentation = Presentation(str(path))
    page_width = emu_to_points(presentation.slide_width)
    page_height = emu_to_points(presentation.slide_height)
    canvas = Canvas(str(pdf_path), pagesize=(page_width, page_height), initialFontName=FONT_FAMILY)
    canvas.setTitle(presentation.core_properties.title or Path(path).stem)
    for slide in presentation.slides:
        background = None
        try:
            fill = slide.background.fill
            if fill.type == 1:
                background = f"#{str(fill.fore_color.rgb)}"
        except (AttributeError, KeyError, ValueError, TypeError):
            background = None
        canvas.setFillColor(HexColor(background or "#ffffff"))
        canvas.rect(0, 0, page_width, page_height, stroke=0, fill=1)
        for shape, left, top, width, height in flatten_shapes(slide.shapes):
            bottom = page_height - top - height
            fill_color = solid_fill_hex(shape)
            if fill_color and width > 0 and height > 0:
                canvas.setFillColor(HexColor(fill_color))
                canvas.rect(left, bottom, width, height, stroke=0, fill=1)
            if getattr(shape, "has_table", False) and shape.has_table:
                flowable = build_table(table_from_shape(shape), width, page_height)
                Frame(left, bottom - page_height, width, height + page_height, leftPadding=0, rightPadding=0,
                      topPadding=0, bottomPadding=0, showBoundary=0).addFromList([flowable], canvas)
            elif is_picture(shape):
                data = picture_data(shape)
                if data and width > 0 and height > 0:
                    canvas.drawImage(ImageReader(io.BytesIO(data)), left, bottom, width, height, mask="auto")
            elif getattr(shape, "has_text_frame", False) and shape.has_text_frame and shape.text_frame.text.strip():
                text_frame = shape.text_frame
                pad_left, pad_right, pad_top, pad_bottom = (
                    emu_to_points(margin) if margin is not None else default
                    for margin, default in ((text_frame.margin_left, 7.2), (text_frame.margin_right, 7.2),
                                            (text_frame.margin_top, 3.6), (text_frame.margin_bottom, 3.6)))
                frame_width = max(width, 20)
                if text_frame.word_wrap is False:
                    frame_width = max(frame_width, page_width - left)
                inner_width = max(frame_width - pad_left - pad_right, 10)
                flowables = [build_paragraph(paragraph) for paragraph in text_frame_paragraphs(text_frame, title=is_title(shape))]
                content_height = sum(flowable.wrap(inner_width, page_height)[1] for flowable in flowables)
                frame_height = max(height, content_height + pad_top + pad_bottom)
                frame = Frame(left, page_height - top - frame_height, frame_width, frame_height,
                              leftPadding=pad_left, rightPadding=pad_right, topPadding=pad_top, bottomPadding=pad_bottom,
                              showBoundary=0)
                frame.addFromList(flowables, canvas)
        canvas.showPage()
    canvas.save()


def write_pptx_from_pdf(pdf_path, output_path, title=""):
    import pymupdf
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Emu, Pt

    presentation = Presentation()
    blank_layout = presentation.slide_layouts[6]
    with pymupdf.open(str(pdf_path)) as source:
        first = source[0].rect
        presentation.slide_width = Emu(int(first.width * EMU_PER_POINT))
        presentation.slide_height = Emu(int(first.height * EMU_PER_POINT))
        backgrounds = pymupdf.open(str(pdf_path))
        for page_number, page in enumerate(source):
            text = page.get_text("dict")
            clean_page = backgrounds[page_number]
            for block in text["blocks"]:
                if block["type"] == 0:
                    for line in block["lines"]:
                        for span in line["spans"]:
                            if span["text"].strip():
                                clean_page.add_redact_annot(pymupdf.Rect(span["bbox"]))
            clean_page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                                        graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
            zoom = BACKGROUND_DPI / 72
            background_png = clean_page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")
            slide = presentation.slides.add_slide(blank_layout)
            slide.shapes.add_picture(io.BytesIO(background_png), 0, 0, presentation.slide_width, presentation.slide_height)
            for block in text["blocks"]:
                if block["type"] != 0:
                    continue
                for line in block["lines"]:
                    spans = [span for span in line["spans"] if span["text"]]
                    if not "".join(span["text"] for span in spans).strip():
                        continue
                    x0, y0, x1, y1 = line["bbox"]
                    box = slide.shapes.add_textbox(Emu(int(x0 * EMU_PER_POINT)), Emu(int(y0 * EMU_PER_POINT)),
                                                   Emu(int(max(x1 - x0, 4) * EMU_PER_POINT * 1.08)),
                                                   Emu(int(max(y1 - y0, 4) * EMU_PER_POINT)))
                    frame = box.text_frame
                    frame.word_wrap = False
                    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
                    paragraph = frame.paragraphs[0]
                    for span in spans:
                        run = paragraph.add_run()
                        run.text = span["text"]
                        run.font.size = Pt(round(span["size"], 1))
                        run.font.name = SLIDE_TEXT_FONT
                        run.font.bold = bool(span["flags"] & 16) or "bold" in span.get("font", "").lower()
                        run.font.italic = bool(span["flags"] & 2)
                        color = span.get("color", 0)
                        run.font.color.rgb = RGBColor((color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF)
        backgrounds.close()
    if title:
        presentation.core_properties.title = title
    presentation.save(str(output_path))
    return Path(output_path)
