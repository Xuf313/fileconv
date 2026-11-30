import io
import tempfile
import zipfile
from pathlib import Path

from PIL import Image as PILImage
from PIL import ImageOps

from .images import normalize_image
from .model import Document, Image, PageBreak

RENDER_DPI = 150
JPEG_QUALITY = 90
IMAGE_PAGE_MARGIN = 28.35


def read_image_archive(path):
    document = None
    with zipfile.ZipFile(path) as archive:
        for name in sorted(item for item in archive.namelist() if not item.endswith("/")):
            page = read_image(io.BytesIO(archive.read(name)))
            if document is None:
                document = page
            else:
                document.blocks.append(PageBreak())
                document.blocks.extend(page.blocks)
    return document


def read_image(path):
    with PILImage.open(path) as picture:
        frames = []
        for frame_index in range(getattr(picture, "n_frames", 1)):
            picture.seek(frame_index)
            frame = ImageOps.exif_transpose(picture.copy())
            output = io.BytesIO()
            if frame.mode in ("RGBA", "LA", "P"):
                frame.convert("RGBA").save(output, format="PNG")
            else:
                frame.convert("RGB").save(output, format="JPEG", quality=95)
            frames.append((output.getvalue(), frame.width, frame.height))
    document = Document(margin_left=IMAGE_PAGE_MARGIN, margin_right=IMAGE_PAGE_MARGIN,
                        margin_top=IMAGE_PAGE_MARGIN, margin_bottom=IMAGE_PAGE_MARGIN)
    first_width, first_height = frames[0][1], frames[0][2]
    if first_width > first_height:
        document.page_width, document.page_height = document.page_height, document.page_width
    for index, (data, width, height) in enumerate(frames):
        if index:
            document.blocks.append(PageBreak())
        available_width = document.body_width
        available_height = document.page_height - document.margin_top - document.margin_bottom - 14
        scale = min(available_width / width, available_height / height)
        document.blocks.append(Image(data=normalize_image(data) or data, width=width * scale, height=height * scale))
    return document


def render_pdf_pages(pdf_path, image_format):
    import pymupdf

    pages = []
    zoom = RENDER_DPI / 72
    with pymupdf.open(str(pdf_path)) as pdf:
        for page in pdf:
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            if image_format == "png":
                pages.append(pixmap.tobytes("png"))
            else:
                picture = PILImage.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                output = io.BytesIO()
                picture.save(output, format="JPEG", quality=JPEG_QUALITY, dpi=(RENDER_DPI, RENDER_DPI))
                pages.append(output.getvalue())
    return pages


def write_page_images(pdf_path, output_path, image_format):
    pages = render_pdf_pages(pdf_path, image_format)
    output_path = Path(output_path)
    if len(pages) == 1:
        output_path.write_bytes(pages[0])
        return output_path
    archive_path = output_path.with_suffix(".zip")
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_STORED) as archive:
        width = len(str(len(pages)))
        for index, data in enumerate(pages, start=1):
            archive.writestr(f"{output_path.stem}-{index:0{width}d}.{image_format}", data)
    return archive_path


def write_images(document, output_path, image_format, font_path=None):
    from .pdf_writer import write_pdf

    with tempfile.TemporaryDirectory() as work_dir:
        pdf_path = Path(work_dir) / "pages.pdf"
        write_pdf(document, pdf_path, font_path=font_path)
        return write_page_images(pdf_path, output_path, image_format)
