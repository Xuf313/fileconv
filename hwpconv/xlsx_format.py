import datetime
import io
from pathlib import Path

from .images import normalize_image
from .model import Cell, Document, Image, PageBreak, Paragraph, Run, Table

CHARACTER_WIDTH_POINTS = 5.6
DEFAULT_COLUMN_CHARACTERS = 8.43
DEFAULT_ROW_POINTS = 15.0
MAX_ROWS = 2000
MAX_COLUMNS = 60
LANDSCAPE = (841.89, 595.28)


def format_value(value, number_format):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime.datetime):
        return value.strftime("%Y-%m-%d %H:%M") if (value.hour or value.minute) else value.strftime("%Y-%m-%d")
    if isinstance(value, datetime.date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, float):
        if "%" in (number_format or ""):
            return f"{value * 100:.{number_format.count('0') - 1 if '.' in number_format else 0}f}%"
        if "#,##0" in (number_format or ""):
            decimals = len(number_format.split(".")[1].split(";")[0].rstrip("_)").replace("#", "0")) if "." in number_format else 0
            return f"{value:,.{decimals}f}"
        return f"{value:.10g}"
    if isinstance(value, int) and "#,##0" in (number_format or ""):
        return f"{value:,}"
    return str(value)


def cell_color(font):
    try:
        if font.color is not None and font.color.type == "rgb" and font.color.rgb:
            value = "#" + str(font.color.rgb)[-6:].lower()
            return None if value == "#000000" else value
    except (AttributeError, TypeError):
        return None
    return None


def read_xlsx(path):
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    workbook = load_workbook(str(path), data_only=True)
    document = Document()
    document.title = workbook.properties.title or ""
    widest = 0.0
    for sheet_index, sheet in enumerate(workbook.worksheets):
        if sheet.sheet_state != "visible":
            continue
        if document.blocks:
            document.blocks.append(PageBreak())
        document.blocks.append(Paragraph(runs=[Run(text=sheet.title, size=15.0, bold=True)], space_after=8.0))
        max_row = min(sheet.max_row, MAX_ROWS)
        max_col = min(sheet.max_column, MAX_COLUMNS)
        while max_row > 1 and all(sheet.cell(max_row, col).value in (None, "") for col in range(1, max_col + 1)):
            max_row -= 1
        while max_col > 1 and all(sheet.cell(row, max_col).value in (None, "") for row in range(1, max_row + 1)):
            max_col -= 1
        merged = {}
        covered = set()
        for merged_range in sheet.merged_cells.ranges:
            if merged_range.min_row > max_row or merged_range.min_col > max_col:
                continue
            merged[(merged_range.min_row, merged_range.min_col)] = (
                min(merged_range.max_row, max_row) - merged_range.min_row + 1,
                min(merged_range.max_col, max_col) - merged_range.min_col + 1,
            )
            for row in range(merged_range.min_row, merged_range.max_row + 1):
                for col in range(merged_range.min_col, merged_range.max_col + 1):
                    if (row, col) != (merged_range.min_row, merged_range.min_col):
                        covered.add((row, col))
        widths = []
        for col in range(1, max_col + 1):
            dimension = sheet.column_dimensions.get(get_column_letter(col))
            characters = dimension.width if dimension is not None and dimension.width else DEFAULT_COLUMN_CHARACTERS
            widths.append(characters * CHARACTER_WIDTH_POINTS)
        widest = max(widest, sum(widths))
        table = Table(rows=max_row, cols=max_col)
        for row in range(1, max_row + 1):
            for col in range(1, max_col + 1):
                if (row, col) in covered:
                    continue
                source = sheet.cell(row, col)
                rowspan, colspan = merged.get((row, col), (1, 1))
                text = format_value(source.value, source.number_format)
                alignment = {"center": "center", "centerContinuous": "center", "right": "right", "justify": "justify"}.get(
                    source.alignment.horizontal, "right" if isinstance(source.value, (int, float)) and not isinstance(source.value, bool) else "left")
                size = source.font.sz or 11.0
                paragraph = Paragraph(align=alignment, line_spacing=1.2)
                if text:
                    paragraph.runs.append(Run(text=text, size=float(size) * 0.82, bold=bool(source.font.b),
                                              italic=bool(source.font.i), underline=bool(source.font.u),
                                              color=cell_color(source.font)))
                table.cells.append(Cell(row=row - 1, col=col - 1, rowspan=rowspan, colspan=colspan,
                                        width=sum(widths[col - 1:col - 1 + colspan]), blocks=[paragraph]))
        document.blocks.append(table)
        for image in getattr(sheet, "_images", []):
            try:
                data = normalize_image(image._data())
            except Exception:
                data = None
            if data:
                document.blocks.append(Image(data=data, width=float(image.width) * 0.75, height=float(image.height) * 0.75))
    if widest > document.body_width * 1.15:
        document.page_width, document.page_height = LANDSCAPE
    return document


def plain_text(blocks):
    parts = []
    for block in blocks:
        if isinstance(block, Paragraph):
            parts.append(block.text)
        elif isinstance(block, Table):
            for cell in block.cells:
                parts.append(plain_text(cell.blocks))
    return "\n".join(part for part in parts if part)


def typed_value(text):
    stripped = text.strip()
    candidate = stripped.replace(",", "")
    if candidate and candidate.lstrip("-").replace(".", "", 1).isdigit() and not (len(candidate) > 1 and candidate.startswith("0") and not candidate.startswith("0.")):
        try:
            return int(candidate) if "." not in candidate else float(candidate)
        except ValueError:
            return stripped
    return stripped


def write_xlsx(document, output_path):
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as SheetImage
    from openpyxl.styles import Alignment, Border, Font, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.pagebreak import Break

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Document"
    thin = Side(style="thin", color="000000")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    column_points = {}
    row = 1

    def style_for(paragraph):
        runs = [run for run in paragraph.runs if run.text.strip()]
        if not runs:
            return Font()
        first = runs[0]
        color = (first.color or "#000000").lstrip("#").upper()
        return Font(bold=all(run.bold for run in runs), italic=all(run.italic for run in runs),
                    size=max(run.size for run in runs), color="FF" + color)

    wide_tables = [block for block in document.blocks if isinstance(block, Table) and block.rows and block.cols > 1]
    grid_columns = max((table.cols for table in wide_tables), default=1)
    for table in wide_tables:
        for index, width in enumerate(table.column_widths(document.body_width), start=1):
            column_points[index] = max(column_points.get(index, 0), width)
    if not column_points:
        column_points[1] = document.body_width
    for index in range(1, grid_columns + 1):
        column_points.setdefault(index, DEFAULT_COLUMN_CHARACTERS * CHARACTER_WIDTH_POINTS)

    def span_points(first_column, last_column):
        return sum(column_points.get(index, 0) for index in range(first_column, last_column + 1))

    def needed_height(text, size, width):
        lines = 0
        for line in (text or " ").split("\n"):
            lines += max(1, -(-int(len(line) * size * 0.95) // max(int(width) - 6, 10)))
        return lines * size * 1.35 + 4

    row_heights = {}
    for block in document.blocks:
        if isinstance(block, Paragraph):
            if block.text.strip():
                cell = sheet.cell(row, 1, typed_value(block.text))
                cell.font = style_for(block)
            row += 1
        elif isinstance(block, Table) and block.rows and block.cols:
            stretch = block.cols == 1
            for source in block.cells:
                if source.row >= block.rows or source.col >= block.cols:
                    continue
                top, left = row + source.row, 1 + source.col
                bottom = top + min(source.rowspan, block.rows - source.row) - 1
                right = grid_columns if stretch else left + min(source.colspan, block.cols - source.col) - 1
                text = plain_text(source.blocks)
                target = sheet.cell(top, left, typed_value(text) if "\n" not in text else text)
                paragraphs = [item for item in source.blocks if isinstance(item, Paragraph)]
                if paragraphs:
                    target.font = style_for(paragraphs[0])
                align = paragraphs[0].align if paragraphs else "left"
                target.alignment = Alignment(horizontal={"justify": "left"}.get(align, align), vertical="center", wrap_text=True)
                edge_top, edge_right, edge_bottom, edge_left = source.edge_widths()

                def side_for(width):
                    return Side(style="medium" if width > 0.65 else "thin", color="000000") if width > 0 else Side()

                for border_row in range(top, bottom + 1):
                    for border_col in range(left, right + 1):
                        sheet.cell(border_row, border_col).border = border if source.borders is None else Border(
                            top=side_for(edge_top) if border_row == top else Side(),
                            bottom=side_for(edge_bottom) if border_row == bottom else Side(),
                            left=side_for(edge_left) if border_col == left else Side(),
                            right=side_for(edge_right) if border_col == right else Side())
                if bottom > top or right > left:
                    sheet.merge_cells(start_row=top, start_column=left, end_row=bottom, end_column=right)
                size = target.font.sz or 11
                height = needed_height(text, float(size), span_points(left, right)) / (bottom - top + 1)
                for spanned_row in range(top, bottom + 1):
                    row_heights[spanned_row] = max(row_heights.get(spanned_row, DEFAULT_ROW_POINTS), height)
            row += block.rows + 1
        elif isinstance(block, Image):
            picture = SheetImage(io.BytesIO(block.data))
            if block.width and block.height:
                picture.width = block.width / 0.75
                picture.height = block.height / 0.75
            sheet.add_image(picture, f"A{row}")
            row += max(1, int((block.height or picture.height * 0.75) / DEFAULT_ROW_POINTS) + 1)
        elif isinstance(block, PageBreak):
            sheet.row_breaks.append(Break(id=row - 1))
    for index, points in column_points.items():
        sheet.column_dimensions[get_column_letter(index)].width = max(points / CHARACTER_WIDTH_POINTS, 4)
    for row_number, height in row_heights.items():
        sheet.row_dimensions[row_number].height = min(height, 400)
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    if document.title:
        workbook.properties.title = document.title
    workbook.save(str(output_path))
    return Path(output_path)
