"""The values of a closed list in a tool's result, told with the names the project's screens give them (``run_tool``).

The model never sees the result's schema and repeats a code as it reads it: the Hub's assistant wrote «lead» and
«walk_in» for what a customer's card calls «Contacto» and «En el local». The result carries, once, the name of each
value its screens name, in the person's language, under the path of its datum (``SCREEN_NAMES``); the name is the one
a write's card says (``choice_label``), of the field a ``choices_of`` mark names.
"""

import json
import re
from typing import Literal

import pytest
from django.utils import translation
from live import assistant
from live.assistant import screen_names
from ninja import Field, Schema

from tests.test_assistant import ctx, op

#: The values the app's models name, by the app and the field that name them.
NAMED = {("testapp", "status"): {"open", "done", "vip"}, ("sale", "method"): {"card"}, ("testapp", "weekday"): {1}}


@pytest.fixture(autouse=True)
def labels(monkeypatch):
    """Each value named by its field and the active language, so a test sees which field and language named it; «vip»
    as the screens write it, «VIP»."""

    def label(app, entity, name, value):
        if value not in NAMED.get((app, name), ()):
            return None
        return "VIP" if value == "vip" else f"{name}:{value}@{translation.get_language()}"

    monkeypatch.setattr(screen_names, "choice_label", label)


Status = Literal["open", "done", "vip"]


class ItemOut(Schema):
    status: Status
    note: str


class FiguresOut(Schema):
    status: Status
    note: str
    total: int
    weekday: int
    rows: list[ItemOut]
    best: ItemOut | None
    states: list[Status] = Field(json_schema_extra={"choices_of": "status"})
    method: str = Field(json_schema_extra={"choices_of": "sale.method"})
    methods: list[str] = Field(json_schema_extra={"choices_of": "sale.method"})


FIGURES = {
    "status": "open",
    "note": "open",
    "total": 3,
    "weekday": 1,
    "rows": [{"status": "open", "note": ""}, {"status": "done", "note": "done"}, {"status": "open", "note": "x"}],
    "best": {"status": "done", "note": ""},
    "states": ["done", "vip"],
    "method": "card",
    "methods": ["card", "cash"],
}


def read(figures: dict = FIGURES, **kwargs) -> dict:
    figures_op = op("testapp.probe.figures", kind="query", output=FiguresOut, fn=lambda ctx, data: figures)
    outcome = assistant.run_tool(ctx("testapp.manage", language="es"), figures_op, "{}", words=assistant.ResultWords(**kwargs))
    assert outcome.outcome == "ok"
    return json.loads(outcome.content)


def test_each_value_its_screens_name_comes_once_with_its_name_in_the_persons_language_under_its_datum():
    told = read()
    assert told[assistant.SCREEN_NAMES] == {
        "status": {"open": "status:open@es"},
        "weekday": {"1": "weekday:1@es"},
        "rows.status": {"open": "status:open@es", "done": "status:done@es"},
        "best.status": {"done": "status:done@es"},
        "states": {"done": "status:done@es"},
        "method": {"card": "method:card@es"},
        "methods": {"card": "method:card@es"},
    }


def test_the_codes_stay_as_they_were():
    told = read()
    assert {key: value for key, value in told.items() if key != assistant.SCREEN_NAMES} == written(FIGURES)


def test_with_nothing_its_screens_name_a_result_reads_as_its_operation_wrote_it():
    unnamed = {**FIGURES, "status": "vip", "weekday": 0, "rows": [], "best": None, "states": [], "method": "cash", "methods": []}
    assert read(unnamed) == written(unnamed)


def written(figures: dict) -> dict:
    return json.loads(FiguresOut.model_validate(figures).model_dump_json())


def test_a_long_result_keeps_its_names_and_says_how_many_rows_it_had():
    rows = [{"status": "open", "note": "a note"}, {"status": "done", "note": "another"}] * 2000
    told = read({**FIGURES, "rows": rows})
    assert len(json.dumps(told, ensure_ascii=False, separators=(",", ":"))) <= assistant.MAX_RESULT_CHARS
    assert told[assistant.SCREEN_NAMES]["rows.status"] == {"open": "status:open@es", "done": "status:done@es"}
    assert re.findall(r"\d+", told["cut"])[1] == "4000"


def test_the_name_of_a_value_is_the_one_its_field_gives_it_or_none():
    figures_op = op("testapp.probe.figures", kind="query", output=FiguresOut)
    with translation.override("es"):
        assert screen_names.screen_name(figures_op, "status", None, "done") == "status:done@es"
        assert screen_names.screen_name(figures_op, "methods", "sale.method", "card") == "method:card@es"
        assert screen_names.screen_name(figures_op, "note", None, "open") is None


# ── A record a datum of the result names by its key ─────────────────────────────────────────────────────────────────

#: A datum that names a record by its key, as a write's card reads it: the model hears the record's name beside it.
A_CATEGORY = {"refers": {"read": "testapp.category.get", "by": "key", "name": ["name"]}}

#: The records the project names, by their key; any other is one it cannot read (gone, not this person's).
RECORDS = {"restaurant.food": "Restaurant — food", "product.generic": "Product — generic", "drink": "Drink"}


class LineOut(Schema):
    tax_category_key: str | None = Field(json_schema_extra=A_CATEGORY)


class SoldOut(Schema):
    tax_category_key: str = Field(json_schema_extra=A_CATEGORY)
    note: str
    lines: list[LineOut]


SOLD = {
    "tax_category_key": "restaurant.food",
    "note": "restaurant.food",
    "lines": [
        {"tax_category_key": "product.generic"},
        {"tax_category_key": "restaurant.food"},
        {"tax_category_key": "product.generic"},
        {"tax_category_key": None},
        {"tax_category_key": "gone"},
        {"tax_category_key": "drink"},
    ],
}


def sold(sale: dict = SOLD, asked: list | None = None) -> dict:
    """What the model reads of a read answering ``sale``, the project naming each record its schema marks by
    ``RECORDS`` (``asked``: each value it was asked to name, with the mark it came with)."""

    def reference(value, prop):
        if asked is not None:
            asked.append((value, prop.get("refers")))
        return RECORDS.get(value)

    sold_op = op("testapp.probe.sold", kind="query", output=SoldOut, fn=lambda ctx, data: sale)
    words = assistant.ResultWords(reference=reference)
    outcome = assistant.run_tool(ctx("testapp.manage", language="es"), sold_op, "{}", words=words)
    assert outcome.outcome == "ok"
    return json.loads(outcome.content)


def test_each_record_a_datum_names_by_its_key_comes_once_with_its_name_under_its_datum():
    told = sold()
    assert told[assistant.SCREEN_NAMES] == {
        "tax_category_key": {"restaurant.food": "Restaurant — food"},
        "lines.tax_category_key": {"product.generic": "Product — generic", "restaurant.food": "Restaurant — food"},
    }
    assert {key: value for key, value in told.items() if key != assistant.SCREEN_NAMES} == SoldOut.model_validate(
        SOLD
    ).model_dump(mode="json")


def test_each_record_is_read_once_by_its_datum_with_the_mark_its_schema_gives_it():
    asked: list = []
    sold(asked=asked)
    assert asked == [
        ("restaurant.food", A_CATEGORY["refers"]),
        ("product.generic", A_CATEGORY["refers"]),
        ("restaurant.food", A_CATEGORY["refers"]),
        ("gone", A_CATEGORY["refers"]),
        ("drink", A_CATEGORY["refers"]),
    ]


def test_a_name_that_only_capitalizes_its_key_is_not_told():
    told = sold({**SOLD, "tax_category_key": "drink", "lines": []})
    assert assistant.SCREEN_NAMES not in told


def test_without_the_projects_words_for_a_record_the_result_reads_as_its_operation_wrote_it():
    sold_op = op("testapp.probe.sold", kind="query", output=SoldOut, fn=lambda ctx, data: SOLD)
    outcome = assistant.run_tool(ctx("testapp.manage", language="es"), sold_op, "{}")
    assert outcome.content == SoldOut.model_validate(SOLD).model_dump_json()
