"""The columns of a list printed as a PDF: a number, a state or a day reads in one piece while the page has room for it,
what goes to a second line is the long text, and nothing is ever printed outside the page."""

import datetime as dt

import pypdfium2
import pytest

from live import list_files
from live.list_columns import Printed, kept_whole
from live.list_files import Money, Table
from tests.test_list_files import Plain

DAY = dt.date(2026, 12, 24)
MOMENT = dt.datetime(2026, 12, 24, 10, 30)
TOTAL = Money(121000, "EUR")
#: The margin of the page (12 mm) in points, less the thickness of the line under a row.
MARGIN = 32
EMAIL = "administracion.facturas@talleresmecanicoshermanosperez.example.com"


class Spaced(Plain):
    """Days and moments with spaces in them, as a person reads them."""

    def moment(self, value) -> str:
        return f"{value:%d dic %Y, %H:%M}" if isinstance(value, dt.datetime) else f"{value:%d dic %Y}"


def printed(columns: list[str], *rows: list) -> pypdfium2.PdfDocument:
    listed = Table(title="Lista", lines=[], columns=columns, rows=list(rows), writing=Spaced())
    return pypdfium2.PdfDocument(list_files.pdf_file(listed))


def text(document: pypdfium2.PdfDocument) -> str:
    return "\n".join(page.get_textpage().get_text_range() for page in document)


def fits(document: pypdfium2.PdfDocument) -> bool:
    """Whether everything printed ends before the right margin of its page."""
    return all(
        shown.get_bounds()[2] <= page.get_size()[0] - MARGIN for page in document for shown in page.get_objects()
    )


def invoices() -> pypdfium2.PdfDocument:
    customer = "Talleres Mecánicos Hermanos Pérez y Asociados SL"
    return printed(
        ["Número", "Fecha", "Cliente", "Tipo", "Total", "Estado", "Sustituye a"],
        ["FACT-2026-000002", DAY, customer, "Factura completa", TOTAL, "Cancelada", "TICKET-2026-000001"],
        ["RECT-2026-000001", DAY, customer, "Factura rectificativa", TOTAL, "Emitida", None],
    )


@pytest.mark.parametrize(
    "whole", ["FACT-2026-000002", "RECT-2026-000001", "TICKET-2026-000001", "Cancelada", "rectificativa", "24 dic 2026"]
)
def test_a_number_a_state_and_a_day_read_in_one_piece(whole):
    document = invoices()

    assert whole in text(document)
    assert fits(document)


def test_a_number_reads_in_one_piece_beside_a_large_amount_and_a_long_state():
    customer = "Consultoría Martínez y Asociados SL"
    columns = ["Número", "Cliente", "Total", "Estado", "Fecha", "Tipo", "Sustituye a"]

    document = printed(
        columns,
        ["Q9Z78T-2026-000003", customer, Money(14938270, "EUR"), "Emitida", DAY, "Factura", None],
        ["Q9Z78T-2026-000005", customer, Money(3850, "EUR"), "Cancelada", DAY, "Factura", None],
        ["R4KX2P-2026-000001", customer, Money(-3850, "EUR"), "Emitida", DAY, "Rectificativa", None],
        ["Q9Z78T-2026-000006", customer, None, "Emitida", DAY, "Factura", "TQ7M3N-2026-000001"],
    )

    assert "TQ7M3N-2026-000001" in text(document)
    assert fits(document)


def test_a_word_too_long_for_the_page_is_cut_and_stays_inside_it():
    address = "https://example.com/" + "a" * 200

    document = printed(["Nombre", "Web", "Total"], ["Ana", address, TOTAL])

    assert fits(document)
    assert address in "".join(text(document).split())


def test_only_the_longest_word_is_cut_when_not_all_fit():
    document = printed(
        ["Nombre", "Correo", "Teléfono", "NIF", "Ciudad", "Alta", "Etiquetas"],
        ["Ana María Fernández", EMAIL, "+34 600 123 456", "B12345674", "San Sebastián de los Reyes", DAY, "Habitual"],
    )

    shown = text(document)
    assert fits(document)
    assert EMAIL not in shown
    assert EMAIL in "".join(shown.split())
    for whole in ("Fernández", "B12345674", "Sebastián", "24 dic 2026", "Habitual"):
        assert whole in shown


def test_a_list_with_more_columns_than_the_page_holds_whole_stays_inside_it():
    row = ["FACT-2026-000002", DAY, "Talleres Mecánicos", "Cancelada", "TICKET-2026-000001", EMAIL, MOMENT]

    document = printed([f"Col {number}" for number in range(14)], row * 2)

    assert fits(document)
    assert "Cancelada" in text(document)


def test_a_long_header_takes_its_room_too():
    headers = [f"Establecimiento{number}" for number in range(6)]

    document = printed(headers, ["FACT-2026-000002"] * 6)

    assert fits(document)


def test_the_room_of_an_amount_is_never_given_to_another_column():
    amount = Money(123456789012, "EUR")
    row = ["FACT-2026-0000002", "TICKET-2026-00001", "TARJETA-2026-0001", *[amount] * 4]

    document = printed(["Número", "Tique", "Pago", "Base", "IVA", "Cobro", "Total"], row)

    assert fits(document)
    assert text(document).count("1234567890.12 EUR") == 4


def whole(headers: list[Printed], words: list[int], landscape: bool = False) -> list[bool]:
    """What is decided for a list with one row, whose cells are words of these many millimetres: a letter of one."""
    return kept_whole(headers, [[Printed("a" * length) for length in words]], landscape=landscape, width=len)


def test_the_header_of_an_amount_takes_its_room_in_one_line():
    texts, title = [Printed("Número"), Printed("Tique")], "Base imponible sin IVA " * 2

    assert whole([*texts, Printed(title)], [75, 75, 0])[:2] == [True, True]
    assert whole([*texts, Printed(title, figure=True)], [75, 75, 0])[:2] == [True, False]


def test_a_landscape_page_has_room_for_more_whole_words():
    headers = [Printed("Col")] * 8

    assert whole(headers, [29] * 8, landscape=True) == [True] * 8
    assert not all(whole(headers, [29] * 8))


def test_the_space_at_the_sides_of_each_cell_is_counted():
    assert whole([Printed("Col")] * 2, [90, 90]) == [True, True]
    assert whole([Printed("Col")] * 2, [91, 91]) == [True, False]


def test_a_word_takes_the_room_its_letters_print_in_not_their_count():
    headers, narrow = [Printed("Col")] * 2, Printed("i" * 60)

    def width(text: str) -> float:
        return sum(2 if letter == "W" else 1 for letter in text)

    assert kept_whole(headers, [[narrow, Printed("W" * 55)]], landscape=False, width=width) == [True, True]
    assert kept_whole(headers, [[narrow, Printed("W" * 61)]], landscape=False, width=width) == [True, False]
