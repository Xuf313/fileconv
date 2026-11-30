# hwpconv

Convert documents between HWP, Word, PDF, PowerPoint, Excel, images, web pages, Markdown and plain text, in any direction. Everything runs on your own computer; no Hancom Office, Microsoft Office or LibreOffice needed.

| Input | Output |
| --- | --- |
| HWP, HWPX | PDF, PDF/A |
| Word (.docx) | Word (.docx) |
| PDF | HWP (.hwpx) |
| PowerPoint (.pptx) | PowerPoint (.pptx) |
| Excel (.xlsx) | Excel (.xlsx) |
| JPG, PNG, GIF, BMP, WebP, TIFF | JPG, PNG |
| Web page (.html, or a web address) | Web page (.html) |
| Markdown (.md) | Markdown (.md) |
| Plain text (.txt) | Plain text (.txt) |

Any input converts to any output.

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

Opens the converter in your browser.

- Drop files in, or use **Add Files…**. Use **Add Web Page…** to convert a site by its address.
- Pick a format from **Convert to**. Each finished conversion is stamped on the page as a red seal; click the seal to save that version. Picking another format adds another seal.
- Click a page to preview it. The preview shows every page of the original and of each converted version, with a tab for each and a Save button.

Everything runs on your computer at `127.0.0.1`; your files are never uploaded. Press Ctrl+C in the terminal to quit. Use `--port` to change the port and `--no-browser` to skip opening a tab.

If `hwpconv-app` isn't found, run `python3 -m hwpconv.web` (Windows: `py -m hwpconv.web`).

## Command line

```bash
hwpconv report.hwp                 # -> report.pdf
hwpconv report.hwpx -f docx        # -> report.docx
hwpconv letter.docx -f hwp         # -> letter.hwpx
hwpconv scan.pdf -f xlsx           # tables from a PDF into Excel
hwpconv slides.pptx -f pdf         # -> slides.pdf
hwpconv report.hwp -f pdfa         # -> report-pdfa.pdf (PDF/A-2b)
hwpconv report.hwp -f jpg          # one page -> report.jpg, several -> report.zip
hwpconv *.hwp -f both -o out/      # PDF + DOCX into out/
```

```python
from hwpconv import convert
convert("report.hwp", "report.pdf")
convert("letter.docx", "letter.hwpx")
convert("slides.pptx", "slides.pdf")
```

## How each format is handled

- **HWP output** is written as `.hwpx`, Hancom's current format, which Hancom Office 2014 and later open directly.
- **PowerPoint output**: each page becomes a slide. The page's artwork is the slide background and its text sits on top as editable text boxes.
- **PowerPoint input**: slides keep their layout in PDF and image output. For Word, HWP and the other text formats, each slide's text, tables and pictures flow in order.
- **Excel output** puts text and tables on one sheet, keeping merged cells. **Excel input** turns each sheet into a table.
- **PDF input** recovers text, font sizes, bold and italic, colors, alignment, tables drawn with lines, and images. Scanned PDFs come through as page images (no OCR).
- **PDF/A** output targets PDF/A-2b: fonts embedded, sRGB color profile and PDF/A metadata. It hasn't been checked with an official validator such as veraPDF.

## Not supported

Old binary Office files (.doc, .ppt, .xls), password-protected or distribution-only (배포용) HWP files, HWP 3.x, headers and footers, footnotes, equations, charts, WMF/EMF images, drawing shapes, multi-column layout, and Excel formulas (their last calculated values are used).
