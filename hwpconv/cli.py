import argparse
import sys
from pathlib import Path

from . import OUTPUT_ALIASES, convert

FORMAT_CHOICES = ["pdf", "docx", "word", "hwp", "hwpx", "both"]


def parse_arguments(argv):
    parser = argparse.ArgumentParser(prog="hwpconv", description="Convert between HWP/HWPX, Word (DOCX) and PDF.")
    parser.add_argument("inputs", nargs="+", type=Path, help="HWP, HWPX, DOCX or PDF files")
    parser.add_argument("-f", "--format", choices=FORMAT_CHOICES, default="pdf",
                        help="output format: pdf, docx, hwp (writes .hwpx), or both (pdf + docx)")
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
            output_path = output_dir / f"{input_path.stem}.{output_format}"
            if output_path.resolve() == input_path.resolve():
                print(f"{input_path}: already a .{output_format} file, skipped", file=sys.stderr)
                continue
            try:
                convert(input_path, output_path, output_format, font_path=arguments.font)
                print(f"{input_path} -> {output_path}")
            except Exception as error:
                failures += 1
                print(f"{input_path}: {error}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
