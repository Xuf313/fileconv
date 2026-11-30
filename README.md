# hwpconv

Convert between HWP/HWPX, Word (DOCX), and PDF. Pure Python, no Hancom Office or LibreOffice needed.

HWP output is written as `.hwpx`, Hancom's current document format, which Hancom Office 2014 and later open directly.

## Install

```bash
pip install -e .
```

PDF output needs a Korean TrueType font (NanumGothic, Malgun Gothic, …). On Debian/Ubuntu: `apt install fonts-nanum`. Or pass `--font path/to/font.ttf`.

## App

```bash
hwpconv-app
```

Opens the converter in your browser: drop files in, pick PDF, Word, or HWP, and download. Switching the format adds another download to each file. Everything runs on your computer at `127.0.0.1`; nothing is uploaded anywhere. Use `--port` to change the port and `--no-browser` to skip opening a tab.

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
