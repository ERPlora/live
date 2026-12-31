"""Why a stream cannot follow a query with the parameters it was given: each refused parameter says why in the
person's language, as a route of the API says it, and never in pydantic's own English words."""

import json
from dataclasses import replace

import pydantic
import pytest
from django.utils import translation
from django.utils.translation import gettext

from live import stream_changes
from live.operations import registry
from tests.testapp import queries as _testapp_queries  # noqa: F401  (registers testapp operations)

LIST = "testapp.thing.list"


class Period(pydantic.BaseModel):
    date_from: str = ""
    date_to: str = ""

    @pydantic.model_validator(mode="after")
    def _ends_after_it_starts(self) -> "Period":
        if self.date_to < self.date_from:
            raise ValueError(gettext("Enter a valid value."))
        return self


def refusal(item: dict) -> dict:
    """The ``error`` of the frame that refuses ``item``."""
    subscription, frame = stream_changes.build(item)
    assert subscription is None
    data = next(line for line in frame.decode().splitlines() if line.startswith("data: "))
    return json.loads(data.removeprefix("data: "))["error"]


def test_a_parameter_of_the_wrong_kind_says_why_in_the_person_s_language():
    with translation.override("es"):
        error = refusal({"id": "list", "op": LIST, "params": {"limit": "abc"}})

    assert error["code"] == "invalid_payload"
    assert error["fields"] == {"limit": "Introduce un número entero."}


@pytest.fixture
def period_list(monkeypatch):
    """The list query, taking a period whose end may not come before its start."""
    monkeypatch.setitem(registry, LIST, replace(registry[LIST], input=Period))


def test_a_rule_of_the_query_says_only_its_own_words(period_list):
    with translation.override("es"):
        error = refusal({"id": "list", "op": LIST, "params": {"date_from": "2026-12-08", "date_to": "2026-12-02"}})

    assert error["fields"] == {"__all__": "Introduce un valor válido."}


def test_the_refusal_itself_is_in_the_person_s_language_as_a_route_of_the_api_says_it():
    with translation.override("es"):
        error = refusal({"id": "list", "op": LIST, "params": {"limit": "abc"}})

    assert error["message"] == "Revisa los datos marcados."


def test_a_refusal_of_the_whole_query_is_said_by_its_own_rule(period_list):
    with translation.override("es"):
        error = refusal({"id": "list", "op": LIST, "params": {"date_from": "2026-12-08", "date_to": "2026-12-02"}})

    assert error["message"] == "Introduce un valor válido."
