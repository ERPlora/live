"""A value walked with its schema datum by datum, and a schema walked alone, each datum by where it is (``Datum``).

Where a datum is: its names from the top, joined by dots. The items of a list are their list's datum, and so are the
values of an object whose keys are open (``additionalProperties``: an API key's actions by app, the kind of each datum
an event brings by its name): their key is data, not the name of a field, so they are named as their object, the way a
write's card says them. ``each_datum`` walks a value, the branch of a union it fits; ``schema_data`` walks a schema
without one, every branch of a union, for a check of each datum a schema may hold.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import Any

from live.assistant.fields import CHOICES_OF, _referred, fitting


@dataclass(frozen=True)
class Datum:
    """Where a value is: its ``path`` from the top, its ``name`` and the ``choices_of`` ``mark`` that names its field.
    A list's items and the values of an object's open keys have their list's or their object's."""

    path: str = ""
    name: str = ""
    mark: str | None = None

    def key(self, key: str) -> "Datum":
        """The datum ``key`` of the object here."""
        return Datum(f"{self.path}.{key}" if self.path else key, key)


#: The top of an answer or of a tool's data.
TOP = Datum()

#: Tells a value that is neither an object nor a list, given its schema and where it is.
Leaf = Callable[[Any, dict, Datum], Any]


def open_values(prop: dict) -> dict | None:
    """The schema of the values of an object whose keys are open (``additionalProperties``), or ``None``: free values
    (``dict[str, Any]``) say nothing of themselves."""
    values = prop.get("additionalProperties")
    return values if isinstance(values, dict) and values else None


def each_datum(value: Any, prop: dict, defs: dict, leaf: Leaf, at: Datum = TOP) -> Any:
    """``value`` (JSON), whose schema is ``prop``, with each datum that is neither an object nor a list as ``leaf``
    tells it, and every key as it was. A free object's keys are its data's names."""
    prop = fitting(value, prop, defs)
    at = replace(at, mark=prop.get(CHOICES_OF, at.mark))
    if isinstance(value, dict):
        props, values = prop.get("properties", {}), open_values(prop)
        told = {}
        for key, inner in value.items():
            inner_prop, inner_at = _inner(key, props, values, at)
            told[key] = each_datum(inner, inner_prop, defs, leaf, inner_at)
        return told
    if isinstance(value, list):
        items = prop.get("items")
        return [each_datum(item, items if isinstance(items, dict) else {}, defs, leaf, at) for item in value]
    return leaf(value, prop, at)


def _inner(key: str, props: dict, values: dict | None, at: Datum) -> tuple[dict, Datum]:
    """The schema of the value at ``key`` of the object at ``at`` and where it is."""
    if key in props:
        return props[key], at.key(key)
    if values is not None:
        return values, at
    return {}, at.key(key)


#: How deep a schema is walked alone: one may name itself. A union is its datum in another shape, not a level deeper.
MAX_DEPTH = 8


def schema_data(schema: dict) -> Iterator[tuple[Datum, dict]]:
    """Each datum ``schema`` declares at any depth, with its schema, once per branch of a union. Here nothing tells a
    list's items nor an object's open values from their list or object, so their path says them: ``<list>[]`` and
    ``<object>{}``."""
    defs = schema.get("$defs", {})
    for key, prop in _referred(schema, defs).get("properties", {}).items():
        yield from _declared(prop, defs, TOP.key(key), 0)


def _declared(prop: dict, defs: dict, at: Datum, depth: int) -> Iterator[tuple[Datum, dict]]:
    if depth > MAX_DEPTH:
        return
    prop = _referred(prop, defs)
    branches = [_referred(branch, defs) for branch in (*prop.get("anyOf", ()), *prop.get("oneOf", ()))]
    if branches:
        outer = {key: inner for key, inner in prop.items() if key not in ("anyOf", "oneOf", "discriminator")}
        for branch in branches:
            if branch.get("type") != "null":
                yield from _declared({**branch, **outer}, defs, at, depth)
        return
    at = replace(at, mark=prop.get(CHOICES_OF, at.mark))
    yield at, prop
    if isinstance(prop.get("items"), dict):
        yield from _declared(prop["items"], defs, replace(at, path=f"{at.path}[]"), depth + 1)
    for key, inner in prop.get("properties", {}).items():
        yield from _declared(inner, defs, at.key(key), depth + 1)
    values = open_values(prop)
    if values is not None:
        yield from _declared(values, defs, replace(at, path=f"{at.path}{{}}"), depth + 1)
