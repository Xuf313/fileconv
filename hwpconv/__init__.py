import zipfile
from pathlib import Path

from .docx_writer import write_docx
from .hwp5 import HwpError, read_hwp5
from .hwpx import read_hwpx
from .hwpx_writer import write_hwpx
from .pdf_writer import write_pdf

ConversionError = HwpError
OUTPUT_ALIASES = {"hwp": "hwpx", "word": "docx"}
OUTPUT_FORMATS = ("pdf", "docx", "hwpx")
UNKNOWN_FILE_MESSAGE = "This isn't an HWP, Word, or PDF file."

__all__ = ["read_document", "convert", "detect_kind", "write_pdf", "write_docx", "write_hwpx",
           "HwpError", "ConversionError", "OUTPUT_FORMATS"]


def detect_kind(input_path):
    with open(input_path, "rb") as handle:
        signature = handle.read(8)
    if signature.startswith(b"%PDF"):
        return "pdf"
    if signature.startswith(b"PK"):
        try:
            with zipfile.ZipFile(input_path) as archive:
                names = set(archive.namelist())
        except zipfile.BadZipFile:
            raise HwpError(UNKNOWN_FILE_MESSAGE)
        if "word/document.xml" in names:
            return "docx"
        return "hwpx"
    if signature == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "hwp"
    raise HwpError(UNKNOWN_FILE_MESSAGE)


def read_document(input_path):
    input_path = Path(input_path)
    kind = detect_kind(input_path)
    if kind == "pdf":
        from .pdf_reader import read_pdf
        return read_pdf(input_path)
    if kind == "docx":
        from .docx_reader import read_docx
        return read_docx(input_path)
    if kind == "hwpx":
        return read_hwpx(input_path)
    return read_hwp5(input_path)


def convert(input_path, output_path, output_format=None, font_path=None):
    output_path = Path(output_path)
    output_format = (output_format or output_path.suffix.lstrip(".")).lower()
    output_format = OUTPUT_ALIASES.get(output_format, output_format)
    if output_format not in OUTPUT_FORMATS:
        raise ValueError(f"Unsupported output format: {output_format}")
    document = read_document(input_path)
    if output_format == "pdf":
        write_pdf(document, output_path, font_path=font_path)
    elif output_format == "docx":
        write_docx(document, output_path)
    else:
        write_hwpx(document, output_path)
    return output_path
