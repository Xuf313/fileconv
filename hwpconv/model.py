from dataclasses import dataclass, field
from typing import Optional, Union

DEFAULT_BORDER = 0.5


@dataclass
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    underline: bool = False
    size: float = 10.0
    color: Optional[str] = None


@dataclass
class Paragraph:
    runs: list = field(default_factory=list)
    align: str = "left"
    left_indent: float = 0.0
    right_indent: float = 0.0
    first_line_indent: float = 0.0
    space_before: float = 0.0
    space_after: float = 0.0
    line_spacing: float = 1.6

    @property
    def text(self):
        return "".join(run.text for run in self.runs)

    @property
    def max_size(self):
        return max((run.size for run in self.runs), default=10.0)


@dataclass
class Image:
    data: bytes
    width: float
    height: float


@dataclass
class Cell:
    row: int
    col: int
    rowspan: int = 1
    colspan: int = 1
    width: float = 0.0
    blocks: list = field(default_factory=list)
    borders: Optional[tuple] = None

    def edge_widths(self):
        return self.borders if self.borders is not None else (DEFAULT_BORDER,) * 4


@dataclass
class Table:
    rows: int
    cols: int
    cells: list = field(default_factory=list)
    align: str = "center"

    @property
    def has_custom_borders(self):
        return any(cell.borders is not None for cell in self.cells)

    def column_widths(self, available_width):
        widths = [0.0] * self.cols
        for cell in self.cells:
            if cell.colspan == 1 and cell.col < self.cols and cell.width > 0:
                widths[cell.col] = max(widths[cell.col], cell.width)
        known = [width for width in widths if width > 0]
        fallback = (sum(known) / len(known)) if known else available_width / max(self.cols, 1)
        widths = [width or fallback for width in widths]
        total = sum(widths)
        if total > available_width:
            widths = [width * available_width / total for width in widths]
        return widths


@dataclass
class PageBreak:
    pass


Block = Union[Paragraph, Image, Table, PageBreak]


@dataclass
class Document:
    blocks: list = field(default_factory=list)
    page_width: float = 595.28
    page_height: float = 841.89
    margin_left: float = 56.69
    margin_right: float = 56.69
    margin_top: float = 56.69
    margin_bottom: float = 56.69
    title: str = ""

    @property
    def body_width(self):
        return self.page_width - self.margin_left - self.margin_right
