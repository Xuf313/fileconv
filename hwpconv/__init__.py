import shutil
import tempfile
import zipfile
from pathlib import Path

from .docx_writer import write_docx
from .hwp5 import HwpError, read_hwp5
from .hwpx import read_hwpx
from .hwpx_writer import write_hwpx
from .pdf_writer import write_pdf

ConversionError = HwpError
OUTPUT_FORMATS = ("pdf", "pdfa", "docx", "hwpx", "pptx", "xlsx", "jpg", "png", "html", "md", "txt")
OUTPUT_ALIASES = {
    "hwp": "hwpx", "word": "docx", "doc": "docx", "powerpoint": "pptx", "ppt": "pptx", "excel": "xlsx",
    "xls": "xlsx", "jpeg": "jpg", "image": "jpg", "htm": "html", "web": "html", "markdown": "md",
    "text": "txt", "pdf/a": "pdfa", "pdf-a": "pdfa",
}
OUTPUT_EXTENSIONS = {"pdfa": "pdf"}
PAGE_BASED_OUTPUTS = {"pdf", "pdfa", "jpg", "png", "pptx"}
TEXT_EXTENSIONS = {"txt": "txt", "text": "txt", "html": "html", "htm": "html", "md": "md", "markdown": "md"}
IMAGE_SIGNATURES = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"BM", b"II*\x00", b"MM\x00*")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff")
BINARY_EXTENSIONS = {"hwp", "hwpx", "docx", "pdf", "pptx", "xlsx", "doc", "ppt", "xls", "jpg", "jpeg", "png", "gif",
                     "bmp", "webp", "tif", "tiff", "zip"}
UNKNOWN_FILE_MESSAGE = "This file type can't be converted."
OLD_OFFICE_MESSAGES = {
    "WordDocument": "Old Word (.doc) files can't be converted. Save it as .docx first.",
    "PowerPoint Document": "Old PowerPoint (.ppt) files can't be converted. Save it as .pptx first.",
    "Workbook": "Old Excel (.xls) files can't be converted. Save it as .xlsx first.",
}

__all__ = ["read_document", "convert", "detect_kind", "output_extension", "HwpError", "ConversionError",
           "OUTPUT_FORMATS", "OUTPUT_ALIASES"]


def output_extension(output_format):
    return OUTPUT_EXTENSIONS.get(output_format, output_format)


def detect_kind(input_path):
    input_path = Path(input_path)
    with open(input_path, "rb") as handle:
        head = handle.read(512)
    extension = input_path.suffix.lower().lstrip(".")
    if head.startswith(b"%PDF") or b"%PDF-" in head[:64]:
        return "pdf"
    if head.startswith(b"PK"):
        try:
            with zipfile.ZipFile(input_path) as archive:
                names = set(archive.namelist())
        except zipfile.BadZipFile:
            raise HwpError(UNKNOWN_FILE_MESSAGE)
        if "word/document.xml" in names:
            return "docx"
        if "ppt/presentation.xml" in names:
            return "pptx"
        if "xl/workbook.xml" in names:
            return "xlsx"
        if any(name.startswith("Contents/section") for name in names):
            return "hwpx"
        files = [name for name in names if not name.endswith("/")]
        if files and all(name.lower().endswith(IMAGE_EXTENSIONS) for name in files):
            return "images"
        raise HwpError(UNKNOWN_FILE_MESSAGE)
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        import olefile

        with olefile.OleFileIO(str(input_path)) as ole:
            if ole.exists("FileHeader"):
                return "hwp"
            for stream, message in OLD_OFFICE_MESSAGES.items():
                if ole.exists(stream):
                    raise HwpError(message)
        raise HwpError(UNKNOWN_FILE_MESSAGE)
    if head.startswith(IMAGE_SIGNATURES) or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
        return "image"
    if extension in BINARY_EXTENSIONS:
        raise HwpError(f"This isn't a valid .{extension} file. It may be damaged.")
    if extension in TEXT_EXTENSIONS:
        return TEXT_EXTENSIONS[extension]
    lowered = head.lstrip().lower()
    if lowered.startswith((b"<!doctype html", b"<html")):
        return "html"
    try:
        head.decode("utf-8")
        return "txt"
    except UnicodeDecodeError:
        raise HwpError(UNKNOWN_FILE_MESSAGE)


def read_document(input_path, kind=None, base_url=None):
    input_path = Path(input_path)
    kind = kind or detect_kind(input_path)
    if kind == "pdf":
        from .pdf_reader import read_pdf
        return read_pdf(input_path)
    if kind == "docx":
        from .docx_reader import read_docx
        return read_docx(input_path)
    if kind == "hwpx":
        return read_hwpx(input_path)
    if kind == "hwp":
        return read_hwp5(input_path)
    if kind == "pptx":
        from .pptx_format import read_pptx
        return read_pptx(input_path)
    if kind == "xlsx":
        from .xlsx_format import read_xlsx
        return read_xlsx(input_path)
    if kind == "image":
        from .image_formats import read_image
        return read_image(input_path)
    if kind == "images":
        from .image_formats import read_image_archive
        return read_image_archive(input_path)
    from .text_formats import read_html, read_markdown, read_txt
    if kind == "html":
        return read_html(input_path, base_url=base_url)
    return {"txt": read_txt, "md": read_markdown}[kind](input_path)


def render_pdf(input_path, pdf_path, kind=None, font_path=None, base_url=None):
    kind = kind or detect_kind(input_path)
    if kind == "pdf":
        shutil.copyfile(input_path, pdf_path)
    elif kind == "pptx":
        from .pptx_format import render_pptx_pdf
        render_pptx_pdf(input_path, pdf_path, font_path=font_path)
    else:
        write_pdf(read_document(input_path, kind, base_url), pdf_path, font_path=font_path)
    return Path(pdf_path)


def convert(input_path, output_path, output_format=None, font_path=None, base_url=None):
    input_path = Path(input_path)
    output_path = Path(output_path)
    output_format = (output_format or output_path.suffix.lstrip(".")).lower()
    output_format = OUTPUT_ALIASES.get(output_format, output_format)
    if output_format not in OUTPUT_FORMATS:
        raise ValueError(f"Unsupported output format: {output_format}")
    kind = detect_kind(input_path)

    if output_format in PAGE_BASED_OUTPUTS:
        with tempfile.TemporaryDirectory() as work_dir:
            pdf_path = render_pdf(input_path, Path(work_dir) / "pages.pdf", kind, font_path, base_url)
            if output_format == "pdf":
                shutil.copyfile(pdf_path, output_path)
                return output_path
            if output_format == "pdfa":
                from .pdfa import make_pdfa
                if not make_pdfa(pdf_path, output_path):
                    rebuilt = Path(work_dir) / "rebuilt.pdf"
                    write_pdf(read_document(input_path, kind, base_url), rebuilt, font_path=font_path)
                    if not make_pdfa(rebuilt, output_path):
                        raise HwpError("This document couldn't be saved as PDF/A because some of its fonts can't be embedded.")
                return output_path
            if output_format == "pptx":
                from .pptx_format import write_pptx_from_pdf
                return write_pptx_from_pdf(pdf_path, output_path, title=input_path.stem)
            from .image_formats import write_page_images
            return write_page_images(pdf_path, output_path, output_format)

    document = read_document(input_path, kind, base_url)
    if output_format == "docx":
        write_docx(document, output_path)
    elif output_format == "hwpx":
        write_hwpx(document, output_path)
    elif output_format == "xlsx":
        from .xlsx_format import write_xlsx
        write_xlsx(document, output_path)
    else:
        from .text_formats import write_html, write_markdown, write_txt
        {"html": write_html, "md": write_markdown, "txt": write_txt}[output_format](document, output_path)
    return output_path
