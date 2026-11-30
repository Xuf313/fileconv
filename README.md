# hwpconv

Convert between HWP/HWPX, Word (DOCX), and PDF. Pure Python, no Hancom Office or LibreOffice needed.

HWP output is written as `.hwpx`, Hancom's current document format, which Hancom Office 2014 and later open directly.

## Install

You need Python 3.9 or later ([python.org/downloads](https://www.python.org/downloads/)).

1. On GitHub, click **Code → Download ZIP**, then unzip it.
2. Open Terminal (Mac) or Command Prompt (Windows) in the unzipped folder and run:

```bash
python3 -m pip install .
```

On Windows, use `py -m pip install .` instead.

PDF output needs a Korean font. Windows (Malgun Gothic) and Mac (AppleGothic) already have one. On Linux: `apt install fonts-nanum`. Or pass `--font path/to/font.ttf`.

## App

```bash
hwpconv-app
```

Opens the converter in your browser. Drop files in, pick PDF, Word, or HWP, and click the red seal on a page to save it. Switching the format stamps another seal on each page. Everything runs on your computer at `127.0.0.1`; nothing is uploaded anywhere. Press Ctrl+C in the terminal to quit. Use `--port` to change the port and `--no-browser` to skip opening a tab.

If `hwpconv-app` isn't found, run `python3 -m hwpconv.web` (Windows: `py -m hwpconv.web`).

## Command line

```bash
hwpconv report.hwp                 # -> report.pdf
hwpconv report.hwpx -f docx        # -> report.docx
hwpconv *.hwp -f both -o out/      # PDF + DOCX into out/
hwpconv letter.docx -f hwp         # -> letter.hwpx
hwpconv scan.pdf -f hwp            # -> scan.hwpx
```

```python
from hwpconv import convert
convert("report.hwp", "report.pdf")
convert("report.hwpx", "report.docx")
convert("letter.docx", "letter.hwpx")
```

## Supported

- Text with bold / italic / underline / size / color
- Paragraph alignment, indents, spacing, line height
- Tables (merged cells, nested tables), images (JPG/PNG/GIF/BMP)
- Page size and margins

PDF input: text, font sizes, bold/italic, colors, alignment, ruled tables, and images are recovered. Scanned PDFs come through as page images (no OCR).

## Not supported

Password-protected or distribution (배포용) files, HWP 3.x, headers/footers, footnotes, equations, charts, WMF/EMF images, drawing shapes, multi-column layout.
