"""A value walked with its schema datum by datum, and a schema walked alone, each datum by where it is.

The items of a list are their list's datum, and so are the values of an object whose keys are open
(``additionalProperties``: an API key's actions by app, the kind of each datum an event brings by its name): their key
is data, not a name. A schema walked alone takes each branch of a union, the shapes its value may have.
"""

from typing import Annotated, Any, Literal

from live import assistant
from ninja import Field, Schema

Status = Literal["open", "done"]
#: A value whose field is ``status``, wherever it goes.
Marked = Annotated[str, Field(json_schema_extra={"choices_of": "status"})]


class ItemOut(Schema):
    status: Status


class EventOut(Schema):
    data: dict[str, ItemOut]


class FigureOut(Schema):
    type: Literal["figure"]
    format: Literal["currency", "number"]


class TableOut(Schema):
    type: Literal["table"]
    formats: dict[str, Literal["currency", "percent"]]


class AnswerOut(Schema):
    status: Status
    rows: list[ItemOut]
    states: list[Status] = Field(json_schema_extra={"choices_of": "status"})
    granted: dict[str, list[Marked]]
    kinds: dict[str, str] = Field(json_schema_extra={"choices_of": "status"})
    events: list[EventOut]
    payload: dict[str, Any]
    outputs: list[FigureOut | TableOut]


ANSWER = {
    "status": "open",
    "rows": [{"status": "done"}],
    "states": ["done"],
    "granted": {"sale": ["open"], "*": ["done"]},
    "kinds": {"a": "done"},
    "events": [{"data": {"total": {"status": "open"}}}],
    "payload": {"status": "paid"},
    "outputs": [{"type": "figure", "format": "number"}, {"type": "table", "formats": {"c": "percent"}}],
}


def codes(prop: dict) -> list | None:
    """The values a schema allows, a list's or a single one's."""
    return prop.get("enum") or ([prop["const"]] if "const" in prop else None)


def walked(answer: dict = ANSWER) -> tuple[Any, list[tuple]]:
    """``answer`` as the walk tells it, each leaf in angle brackets, and where each leaf was, with its schema's list."""
    seen: list[tuple] = []

    def leaf(value: Any, prop: dict, at: assistant.Datum) -> Any:
        seen.append((value, at.path, at.name, at.mark, codes(prop)))
        return f"<{value}>"

    schema = AnswerOut.model_json_schema()
    return assistant.each_datum(answer, schema, schema.get("$defs", {}), leaf), seen


def test_each_leaf_is_told_where_it_is_a_list_s_items_and_an_open_object_s_values_by_their_list_or_object():
    _, seen = walked()
    assert seen == [
        ("open", "status", "status", None, ["open", "done"]),
        ("done", "rows.status", "status", None, ["open", "done"]),
        ("done", "states", "states", "status", ["open", "done"]),
        ("open", "granted", "granted", "status", None),
        ("done", "granted", "granted", "status", None),
        ("done", "kinds", "kinds", "status", None),
        ("open", "events.data.status", "status", None, ["open", "done"]),
        ("paid", "payload.status", "status", None, None),
        ("figure", "outputs.type", "type", None, ["figure"]),
        ("number", "outputs.format", "format", None, ["currency", "number"]),
        ("table", "outputs.type", "type", None, ["table"]),
        ("percent", "outputs.formats", "formats", None, ["currency", "percent"]),
    ]


def test_the_walk_gives_back_the_value_with_each_leaf_as_told_and_every_key_as_it_was():
    told, _ = walked()
    assert told == {
        "status": "<open>",
        "rows": [{"status": "<done>"}],
        "states": ["<done>"],
        "granted": {"sale": ["<open>"], "*": ["<done>"]},
        "kinds": {"a": "<done>"},
        "events": [{"data": {"total": {"status": "<open>"}}}],
        "payload": {"status": "<paid>"},
        "outputs": [{"type": "<figure>", "format": "<number>"}, {"type": "<table>", "formats": {"c": "<percent>"}}],
    }


class ShapesOut(Schema):
    rows: list[ItemOut]
    best: ItemOut | None
    granted: dict[str, list[Marked]]
    outputs: list[FigureOut | TableOut]
    payload: dict[str, Any]


def declared(schema: dict) -> list[tuple]:
    return [(at.path, at.name, at.mark, codes(prop)) for at, prop in assistant.schema_data(schema)]


def test_a_schema_alone_names_each_datum_at_any_depth_once_per_shape_an_open_object_s_values_at_its_braces():
    assert declared(ShapesOut.model_json_schema()) == [
        ("rows", "rows", None, None),
        ("rows[]", "rows", None, None),
        ("rows[].status", "status", None, ["open", "done"]),
        ("best", "best", None, None),
        ("best.status", "status", None, ["open", "done"]),
        ("granted", "granted", None, None),
        ("granted{}", "granted", None, None),
        ("granted{}[]", "granted", "status", None),
        ("outputs", "outputs", None, None),
        ("outputs[]", "outputs", None, None),
        ("outputs[].type", "type", None, ["figure"]),
        ("outputs[].format", "format", None, ["currency", "number"]),
        ("outputs[]", "outputs", None, None),
        ("outputs[].type", "type", None, ["table"]),
        ("outputs[].formats", "formats", None, None),
        ("outputs[].formats{}", "formats", None, ["currency", "percent"]),
        ("payload", "payload", None, None),
    ]


class TreeOut(Schema):
    name: str
    children: list["TreeOut"]


def test_a_schema_that_names_itself_is_walked_a_few_levels_deep_and_ends():
    paths = [path for path, *_ in declared(TreeOut.model_json_schema())]
    assert "children[].name" in paths
    assert max(path.count("[]") for path in paths) < 10


class InnermostOut(Schema):
    rows: list[ItemOut]


class FourthOut(Schema):
    inner: InnermostOut | None


class ThirdOut(Schema):
    inner: FourthOut | None


class SecondOut(Schema):
    inner: ThirdOut | None


class NestedOut(Schema):
    inner: SecondOut | None
    last: str | None = Field(json_schema_extra={"choices_of": "status"})


def test_a_union_is_its_datum_in_another_shape_not_a_level_deeper_and_keeps_what_the_datum_says_itself():
    """A schema that names nothing twice is walked whole: an optional object is one level, as a required one, and the
    mark of an optional datum is its own."""
    found = declared(NestedOut.model_json_schema())
    assert ("inner.inner.inner.inner.rows[].status", "status", None, ["open", "done"]) in found
    assert ("last", "last", "status", None) in found
