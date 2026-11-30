import argparse
import sys
from pathlib import Path

from . import OUTPUT_ALIASES, OUTPUT_FORMATS, convert, output_extension

FORMAT_CHOICES = sorted(set(OUTPUT_FORMATS) | set(OUTPUT_ALIASES) | {"both"})


def parse_arguments(argv):
    parser = argparse.ArgumentParser(
        prog="hwpconv",
        description="Convert between HWP/HWPX, Word, PDF, PDF/A, PowerPoint, Excel, JPG/PNG, HTML, Markdown and text.",
    )
    parser.add_argument("inputs", nargs="+", type=Path, help="files to convert")
    parser.add_argument("-f", "--format", choices=FORMAT_CHOICES, default="pdf", metavar="FORMAT",
                        help="pdf, pdfa, docx, hwp, pptx, xlsx, jpg, png, html, md, txt, or both (pdf + docx)")
    parser.add_argument("-o", "--output-dir", type=Path, help="output directory (default: next to input)")
    parser.add_argument("--font", help="TrueType font for PDF output (must support Korean)")
    return parser.parse_args(argv)


def main(argv=None):
    arguments = parse_arguments(argv)
    if arguments.format == "both":
        formats = ["pdf", "docx"]
    else:
        formats = [OUTPUT_ALIASES.get(arguments.format, arguments.format)]
    failures = 0
    for input_path in arguments.inputs:
        output_dir = arguments.output_dir or input_path.parent
        output_dir.mkdir(parents=True, exist_ok=True)
        for output_format in formats:
            suffix = "-pdfa" if output_format == "pdfa" else ""
            output_path = output_dir / f"{input_path.stem}{suffix}.{output_extension(output_format)}"
            if output_path.resolve() == input_path.resolve():
                print(f"{input_path}: already a .{output_extension(output_format)} file, skipped", file=sys.stderr)
                continue
            try:
                result = convert(input_path, output_path, output_format, font_path=arguments.font)
                print(f"{input_path} -> {result}")
            except Exception as error:
                failures += 1
                print(f"{input_path}: {error}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
