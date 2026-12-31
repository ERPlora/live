"""The values of a closed list in a tool's result, told with the names the project's screens give them (``run_tool``).

The model never sees the result's schema and repeats a code as it reads it: the Hub's assistant wrote «lead» and
«walk_in» for what a customer's card calls «Contacto» and «En el local». The result carries, once, the name of each
value its screens name, in the person's language, under the path of its datum (``SCREEN_NAMES``); the name is the one
a write's card says (``choice_label``), of the field a ``choices_of`` mark names.
"""

import json
import re
from typing import Annotated, Literal

import pytest
from django.apps import apps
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


# ── The values of an object whose keys are open ─────────────────────────────────────────────────────────────────────

#: A value whose field is ``status``, wherever it goes.
MarkedStatus = Annotated[str, Field(json_schema_extra={"choices_of": "status"})]


class OpenOut(Schema):
    granted: dict[str, list[MarkedStatus]] = Field(description="By app, as an API key's actions: each item marked.")
    marked: dict[str, str] = Field(json_schema_extra={"choices_of": "status"})
    status: dict[str, Status]


OPEN = {"granted": {"sale": ["open", "done"], "*": ["vip", "open"]}, "marked": {"a": "done"}, "status": {"x": "open", "y": "vip"}}


def test_the_values_of_an_object_whose_keys_are_open_are_named_once_by_its_mark_or_name_under_its_datum():
    """Their key is data (an app, a datum's name), not the name of a field: they are named as their object, the way a
    write's card says them, by the mark of their items, the object's own mark or else the object's name."""
    open_op = op("testapp.probe.open", kind="query", output=OpenOut, fn=lambda ctx, data: OPEN)
    told = json.loads(assistant.run_tool(ctx("testapp.manage", language="es"), open_op, "{}").content)
    assert told == {
        **OPEN,
        assistant.SCREEN_NAMES: {
            "granted": {"open": "status:open@es", "done": "status:done@es"},
            "marked": {"done": "status:done@es"},
            "status": {"open": "status:open@es"},
        },
    }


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


# ── A yes or no its app names ──────────────────────────────────────────────────────────────────────────────────────


class SettingOut(Schema):
    tracked: bool
    own: bool | None
    shown: bool


class SettingsOut(SettingOut):
    rows: list[SettingOut]


SETTING = {"tracked": True, "own": None, "shown": True}


def test_a_yes_or_no_its_app_names_comes_with_its_name_under_the_value_the_result_writes(monkeypatch):
    """The model reads «tracked: true» in English and translated it word by word: the name its app gives each of the
    two says it in the person's language. One nobody names stays as it was."""
    monkeypatch.setitem(NAMED, ("testapp", "tracked"), {True, False})
    monkeypatch.setitem(NAMED, ("testapp", "own"), {True, False})
    rows = [SETTING, {"tracked": False, "own": False, "shown": False}, SETTING]
    figures_op = op("testapp.probe.settings", kind="query", output=SettingsOut, fn=lambda ctx, data: {**SETTING, "rows": rows})
    outcome = assistant.run_tool(ctx("testapp.manage", language="es"), figures_op, "{}")
    told = json.loads(outcome.content)
    assert told == {
        **SETTING,
        "rows": rows,
        assistant.SCREEN_NAMES: {
            "tracked": {"true": "tracked:True@es"},
            "rows.tracked": {"true": "tracked:True@es", "false": "tracked:False@es"},
            "rows.own": {"false": "own:False@es"},
        },
    }


class LookalikesOut(Schema):
    tracked: bool
    weekday: bool
    level: int
    none: int
    answer: str
    blank: str


def test_a_yes_or_no_and_what_looks_like_one_are_never_named_as_each_other(monkeypatch):
    """``True`` equals ``1`` and is not it: a yes or no takes no name from a list coded 0 and 1 (a weekday), and neither
    a 1, a 0, the text «true» nor an empty one takes the name of a yes or no."""
    yes_or_no = ((True, "On"), (False, "Off"))
    declared = {name: yes_or_no for name in ("tracked", "level", "none", "answer", "blank")}
    monkeypatch.setattr(apps.get_app_config("testapp"), "choices", {**declared, "weekday": ((0, "Monday"), (1, "Tuesday"))})
    monkeypatch.setattr(screen_names, "choice_label", assistant.choice_label)
    result = {"tracked": True, "weekday": True, "level": 1, "none": 0, "answer": "true", "blank": ""}
    probe = op("testapp.probe.lookalikes", kind="query", output=LookalikesOut, fn=lambda ctx, data: result)
    told = json.loads(assistant.run_tool(ctx("testapp.manage", language="es"), probe, "{}").content)
    assert told == {**result, assistant.SCREEN_NAMES: {"tracked": {"true": "On"}}}


def longer_names(op, written: dict) -> dict:
    """A project's words that write each row's state by a name ten times its code's length."""
    return {**written, "rows": [{**row, "status": row["status"] * 10} for row in written["rows"]]}


def test_the_projects_rewrite_of_a_named_answer_comes_before_it_is_cut_to_what_the_model_is_told_at_once():
    rows = [{"status": "open", "note": "a note"}, {"status": "done", "note": "another"}] * 2000
    told = read({**FIGURES, "rows": rows}, by_name=longer_names)
    assert len(json.dumps(told, ensure_ascii=False, separators=(",", ":"))) <= assistant.MAX_RESULT_CHARS
    assert {row["status"] for row in told["rows"]} == {"open" * 10, "done" * 10}
    assert re.findall(r"\d+", told["cut"])[1] == "4000"


def test_the_projects_rewrite_reads_the_answer_with_its_names_and_nothing_else_when_none_is_named():
    seen = []
    read(by_name=lambda op, written: seen.append((op.name, written[assistant.SCREEN_NAMES]["status"])) or written)
    unnamed = {**FIGURES, "status": "vip", "weekday": 0, "rows": [], "best": None, "states": [], "method": "cash", "methods": []}
    assert read(unnamed, by_name=lambda op, written: {}) == written(unnamed)
    assert seen == [("testapp.probe.figures", {"open": "status:open@es"})]
