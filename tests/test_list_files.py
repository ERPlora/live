"""A list written to a file, as the person downloads it: a CSV any spreadsheet reads, an Excel whose figures and days
are figures and days, and a PDF that reads as a document. Each with its columns' headers, every amount, figure and
moment in the words of the project that writes it, and no cell a spreadsheet would run."""

import csv
import datetime as dt
import io
from dataclasses import dataclass
from decimal import Decimal

import openpyxl
import pypdfium2

from live import list_files
from live.list_files import BOM, Money, Table, text_cell

WHEN = dt.datetime(2026, 12, 8, 10, 30)
A4 = (595, 842)


@dataclass(frozen=True)
class Plain:
    """A project's words as plain as they come, each easy to find in a file: two decimals, an amount with its code."""

    language: str = "es"

    def units(self, value: Money) -> Decimal:
        return Decimal(value.cents).scaleb(-2)

    def money(self, value: Money) -> str:
        return f"{self.units(value)} {value.currency}"

    def money_format(self, currency: str) -> str:
        return f'#,##0.00 "{currency}"'

    def figure(self, value) -> str:
        return f"n{value}"

    def moment(self, value) -> str:
        return f"{value:%d.%m-%H:%M}" if isinstance(value, dt.datetime) else value.isoformat()


def table(rows=None, columns=None, language="es") -> Table:
    return Table(
        title="Ventas",
        lines=["8 dic 2026, 10:30", "Pago: Tarjeta"],
        columns=columns or ["Número", "Total", "Cuándo", "Día", "Pagada", "Nota", "Líneas"],
        rows=rows
        if rows is not None
        else [
            ["T-1", Money(1250, "EUR"), WHEN, dt.date(2026, 12, 8), True, "=SUM(A1:A9)", 3],
            ["T-2", Money(5, "EUR"), None, None, False, "Sin nota", Decimal("1.5")],
        ],
        writing=Plain(language),
    )


def csv_rows(content: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))


def pdf_pages(content: bytes) -> list[tuple[tuple[int, int], str]]:
    document = pypdfium2.PdfDocument(content)
    return [
        (tuple(round(side) for side in page.get_size()), page.get_textpage().get_text_range()) for page in document
    ]


# The file's name


def test_a_file_is_named_without_what_no_computer_takes_and_without_end_dots_or_spaces():
    assert list_files.file_name('Sales: "card"/cash?', "pdf") == "Sales- -card-cash.pdf"
    assert list_files.file_name("Sales\nby day", "xlsx") == "Sales-by day.xlsx"
    assert list_files.file_name(" A. ", "csv") == "A.csv"


def test_a_long_name_makes_a_short_file_name():
    assert list_files.file_name("x" * 500, "csv") == "x" * 100 + ".csv"


# A CSV's cells


def test_a_text_a_spreadsheet_would_run_as_a_formula_gets_an_apostrophe_in_front():
    assert [text_cell(text) for text in ("=SUM(A1:A9)", "+34 600", "-5", "@x", "\tx", "\rx")] == [
        "'=SUM(A1:A9)",
        "'+34 600",
        "'-5",
        "'@x",
        "'\tx",
        "'\rx",
    ]


def test_any_other_text_is_written_as_it_is():
    assert [text_cell(text) for text in ("Café", "", "1=1", "a-b")] == ["Café", "", "1=1", "a-b"]


def test_a_csv_starts_with_the_mark_that_makes_excel_read_it_as_utf_8():
    assert BOM.encode() == b"\xef\xbb\xbf"


# CSV


def test_a_csv_has_the_mark_excel_needs_its_headers_and_each_value_as_any_spreadsheet_reads_it():
    content = list_files.csv_file(table())
    assert content.startswith(BOM.encode())
    assert csv_rows(content) == [
        ["Número", "Total", "Cuándo", "Día", "Pagada", "Nota", "Líneas"],
        ["T-1", "12.50", "2026-12-08 10:30", "2026-12-08", "Sí", "'=SUM(A1:A9)", "3"],
        ["T-2", "0.05", "", "", "No", "Sin nota", "1.5"],
    ]


def test_a_csv_says_yes_and_no_in_its_readers_language():
    rows = csv_rows(list_files.csv_file(table(language="en")))
    assert [row[4] for row in rows[1:]] == ["Yes", "No"]


def test_a_header_a_spreadsheet_would_run_is_text_too():
    content = list_files.csv_file(table(rows=[], columns=["+Total"]))
    assert csv_rows(content) == [["'+Total"]]


# Excel


def test_an_excel_has_its_headers_and_its_figures_and_days_as_figures_and_days():
    book = openpyxl.load_workbook(io.BytesIO(list_files.excel_file(table())))
    sheet = book.active
    assert sheet.title == "Ventas"
    assert [cell.value for cell in sheet[1]] == ["Número", "Total", "Cuándo", "Día", "Pagada", "Nota", "Líneas"]
    assert all(cell.font.bold for cell in sheet[1])
    number, total, when, day, paid, note, lines = sheet[2]
    assert (number.value, total.value, when.value, day.value, paid.value, lines.value) == (
        "T-1",
        12.5,
        WHEN,
        dt.datetime(2026, 12, 8),
        "Sí",
        3,
    )
    assert total.number_format == '#,##0.00 "EUR"'
    assert (note.value, note.data_type) == ("=SUM(A1:A9)", "s")
    assert [cell.value for cell in sheet[3]][2:4] == [None, None]
    assert sheet.freeze_panes == "A2"


def test_an_excel_sheet_takes_the_title_as_excel_takes_a_sheets_name():
    named = Table(
        title="Ventas: noviembre/diciembre [todas] y algo más largo", lines=[], columns=["A"], rows=[], writing=Plain()
    )
    sheet = openpyxl.load_workbook(io.BytesIO(list_files.excel_file(named))).active
    assert sheet.title == "Ventas- noviembre-diciembre -to"


def test_a_sheets_name_drops_what_excel_refuses_and_an_apostrophe_at_its_ends():
    assert list_files.sheet_name("'Q1: [all]' ") == "Q1- -all-"


# PDF


def test_a_pdf_has_the_title_its_lines_and_each_value_in_the_projects_words():
    [(size, text)] = pdf_pages(list_files.pdf_file(table()))
    assert size == A4
    for said in ("Ventas", "8 dic 2026, 10:30", "Pago: Tarjeta", "Número", "12.50 EUR", "08.12-10:30", "2026-12-08"):
        assert said in text
    for said in ("=SUM(A1:A9)", "Sí", "n3", "n1.5"):
        assert said in text


def test_a_pdf_of_many_columns_is_landscape():
    wide = table(rows=[[str(number) for number in range(9)]], columns=[f"Column {number}" for number in range(9)])
    [(size, _)] = pdf_pages(list_files.pdf_file(wide))
    assert size == tuple(reversed(A4))


def test_a_long_pdf_repeats_the_headers_on_every_page():
    rows = [[f"T-{number}", Money(100, "EUR"), WHEN, None, True, "", 1] for number in range(150)]
    pages = pdf_pages(list_files.pdf_file(table(rows=rows)))
    assert len(pages) > 1
    assert all("Número" in text and "Cuándo" in text for _, text in pages)
    assert "Pago: Tarjeta" in pages[0][1]
    assert "T-149" in pages[-1][1]


def test_a_pdf_puts_a_column_of_figures_and_its_header_to_the_right():
    page = list_files.pdf_page(table())
    assert '<th class="num">Líneas</th>' in page
    assert '<th class="num">Total</th>' in page
    assert "<th>Nota</th>" in page


def test_a_pdf_leaves_a_column_of_figures_and_words_to_the_left():
    mixed = Table(title="Stock", lines=[], columns=["Count"], rows=[[3], ["Unknown"]], writing=Plain())
    assert "<th>Count</th>" in list_files.pdf_page(mixed)
