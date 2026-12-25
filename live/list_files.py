"""A list as a file for the person who downloads it, in the three formats a list offers: a CSV (the standard library,
with the mark Excel needs and no cell a spreadsheet would run), an Excel (XlsxWriter), whose figures and days are
figures and days the spreadsheet shows in its reader's language, and a PDF (WeasyPrint, ``live.pdf``), a table that
reads as a document: its title, what it was downloaded with, and its headers again on every page.

Each cell comes as what it is: a text, a figure, an amount (``Money``), a day, a moment on the clock of whoever keeps
the list, a time or a yes or no. How an amount, a figure and a moment read in words is the project's (``Writing``): the
Hub writes them as CLDR does, in the business's currency."""

import csv
import datetime as dt
import io
import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

import xlsxwriter
from django.template.loader import render_to_string
from django.utils import translation
from django.utils.translation import pgettext_lazy

from live import pdf
from live.list_columns import Printed, kept_whole

YES = pgettext_lazy("list file", "Yes")
NO = pgettext_lazy("list file", "No")
#: What a spreadsheet runs as a formula when a cell starts with it (OWASP «CSV injection»).
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
#: Excel reads a CSV as UTF-8 only when it starts with this mark.
BOM = "﻿"
#: Above these many columns a PDF's page is landscape.
PORTRAIT_COLUMNS = 7
#: What Excel refuses in a sheet's name, and how long one can be.
REFUSED_IN_SHEET = re.compile(r"[\[\]:*?/\\]+")
SHEET_LENGTH = 31
#: What some computer refuses in a file's name, and how long a name grows before its extension.
REFUSED_IN_FILE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
NAME_LENGTH = 100
#: Excel's own formats for a day, a moment and a time: it writes them as its reader's computer does.
DAY_FORMAT, MOMENT_FORMAT, TIME_FORMAT = 14, 22, 20
PDF_PAGE = "live/list_file.html"
PDF_STYLESHEET = "live/list_file.css"


@dataclass(frozen=True)
class Money:
    """An amount in minor units of ``currency``: 1250 is 12.50 €."""

    cents: int
    currency: str


Figure = int | float | Decimal
Moment = dt.date | dt.datetime | dt.time
Cell = str | Figure | bool | Money | Moment | None


class Writing(Protocol):
    """How a project writes what a list's file says in words, for the person who downloads it (``language``): an
    amount in the units of its currency (``units``: 12.50 for 1250 cents of a euro) and as its screens write it
    (``money``), Excel's format of an amount in a currency (``money_format``), a figure with the language's separators
    (``figure``) and a day, a moment or a time (``moment``)."""

    language: str

    def units(self, value: Money) -> Decimal: ...

    def money(self, value: Money) -> str: ...

    def money_format(self, currency: str) -> str: ...

    def figure(self, value: Figure) -> str: ...

    def moment(self, value: Moment) -> str: ...


@dataclass(frozen=True)
class Table:
    title: str
    #: What a PDF says under its title: when it was downloaded, and each filter it was downloaded with.
    lines: list[str]
    columns: list[str]
    rows: list[list[Cell]]
    writing: Writing


def text_cell(text: str) -> str:
    """A text cell of a CSV, with an apostrophe in front of what a spreadsheet would run. Only text: a figure (a stock
    of -3) is written as it is."""
    return f"'{text}" if text.startswith(FORMULA_STARTS) else text


def file_name(text: str, extension: str) -> str:
    """``text`` as a file's name, with a dash for what no computer takes, cut short, and ``extension``."""
    return f"{REFUSED_IN_FILE.sub('-', text)[:NAME_LENGTH].strip('-. ')}.{extension}"


def sheet_name(text: str) -> str:
    """``text`` as Excel takes a sheet's name: a dash for what it refuses, 31 characters at most, and no apostrophe or
    space at its ends."""
    return REFUSED_IN_SHEET.sub("-", text)[:SHEET_LENGTH].strip("' ")


def csv_file(table: Table) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    with translation.override(table.writing.language):
        writer.writerow([text_cell(column) for column in table.columns])
        writer.writerows([_csv_cell(value, table.writing) for value in row] for row in table.rows)
    return (BOM + buffer.getvalue()).encode()


def _csv_cell(value: Cell, writing: Writing) -> str:
    if value is None:
        return ""
    if isinstance(value, Money):
        return str(writing.units(value))
    if isinstance(value, bool):
        return str(YES if value else NO)
    if isinstance(value, dt.date | dt.time):
        return _csv_moment(value)
    if isinstance(value, str):
        return text_cell(value)
    return str(value)


def _csv_moment(value: Moment) -> str:
    """A moment as ``2026-12-08 10:30``, a day as ``2026-12-08`` and a time as ``10:30``: what any spreadsheet reads."""
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, dt.time):
        return value.strftime("%H:%M")
    return value.isoformat()


def excel_file(table: Table) -> bytes:
    buffer = io.BytesIO()
    with translation.override(table.writing.language), xlsxwriter.Workbook(buffer, {"in_memory": True}) as book:
        _Sheet(book, table).write()
    return buffer.getvalue()


class _Sheet:
    def __init__(self, book: xlsxwriter.Workbook, table: Table) -> None:
        self.book = book
        self.table = table
        self.sheet = book.add_worksheet(sheet_name(table.title) or None)
        self.formats: dict[str | int, object] = {}

    def write(self) -> None:
        bold = self.book.add_format({"bold": True})
        for at, column in enumerate(self.table.columns):
            self.sheet.set_column(at, at, 18)
            self.sheet.write_string(0, at, column, bold)
        self.sheet.freeze_panes(1, 0)
        for line, row in enumerate(self.table.rows, start=1):
            for at, value in enumerate(row):
                self._cell(line, at, value)

    def _cell(self, line: int, at: int, value: Cell) -> None:
        """A figure as a number, an amount with its currency's format, a day, a moment or a time as one, a yes or no
        in words and a text always as text; nothing for an empty cell."""
        if value is None:
            return
        writing = self.table.writing
        if isinstance(value, Money):
            money_format = self._format(writing.money_format(value.currency))
            self.sheet.write_number(line, at, float(writing.units(value)), money_format)
        elif isinstance(value, bool):
            self.sheet.write_string(line, at, str(YES if value else NO))
        elif isinstance(value, dt.datetime):
            self.sheet.write_datetime(line, at, value, self._format(MOMENT_FORMAT))
        elif isinstance(value, dt.date):
            self.sheet.write_datetime(line, at, dt.datetime.combine(value, dt.time()), self._format(DAY_FORMAT))
        elif isinstance(value, dt.time):
            self.sheet.write_datetime(line, at, value, self._format(TIME_FORMAT))
        elif isinstance(value, int | float | Decimal):
            self.sheet.write_number(line, at, float(value))
        else:
            self.sheet.write_string(line, at, str(value))

    def _format(self, number_format: str | int):
        if number_format not in self.formats:
            self.formats[number_format] = self.book.add_format({"num_format": number_format})
        return self.formats[number_format]


def pdf_file(table: Table) -> bytes:
    return pdf.render_pdf(pdf_page(table), stylesheets=[render_to_string(PDF_STYLESHEET)])


def pdf_page(table: Table) -> str:
    """The HTML page ``pdf_file`` prints: the title, its lines and the table, each cell in the project's words."""
    writing = table.writing
    landscape = len(table.columns) > PORTRAIT_COLUMNS
    with translation.override(writing.language):
        cells = [[_printed(value, writing) for value in row] for row in table.rows]
        headers = [Printed(column, figure=_figures(table.rows, at)) for at, column in enumerate(table.columns)]
        whole = kept_whole(headers, cells, landscape=landscape, width=_measured(headers, *cells))
        return render_to_string(
            PDF_PAGE,
            {
                "language": writing.language,
                "title": table.title,
                "lines": table.lines,
                "landscape": landscape,
                "columns": [{"text": header.text, "number": header.figure} for header in headers],
                "rows": [
                    [{"text": cell.text, "look": cell.look(whole=kept)} for cell, kept in zip(row, whole, strict=True)]
                    for row in cells
                ],
            },
        )


def _measured(*lines: list[Printed]) -> Callable[[str], float]:
    """The millimetres a text of these lines prints in, with the letters of the PDF's stylesheet."""
    widths = pdf.character_widths(
        {character for line in lines for printed in line for character in printed.shown},
        stylesheets=[render_to_string(PDF_STYLESHEET)],
    )
    return lambda text: sum(map(widths.__getitem__, text))


def _figures(rows: list[list[Cell]], at: int) -> bool:
    """Whether the column ``at`` holds figures: its cells and its header go to the right."""
    cells = [row[at] for row in rows if at < len(row) and row[at] is not None]
    return bool(cells) and all(_is_figure(cell) for cell in cells)


def _is_figure(value: Cell) -> bool:
    return isinstance(value, Money | int | float | Decimal) and not isinstance(value, bool)


def _printed(value: Cell, writing: Writing) -> Printed:
    return Printed(_pdf_text(value, writing), figure=_is_figure(value), moment=isinstance(value, dt.date | dt.time))


def _pdf_text(value: Cell, writing: Writing) -> str:
    """A cell as the project's screens write it."""
    if value is None:
        return ""
    if isinstance(value, Money):
        return writing.money(value)
    if isinstance(value, bool):
        return str(YES if value else NO)
    if isinstance(value, dt.date | dt.time):
        return writing.moment(value)
    if isinstance(value, int | float | Decimal):
        return writing.figure(value)
    return str(value)
