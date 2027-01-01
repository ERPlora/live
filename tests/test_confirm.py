"""What is settled before an operation runs on a person's yes (``confirm=``) and why no model is offered it
(``not_for_models=``), each said beside the operation and not in what its ``ai=`` tells the model."""

import dataclasses

import pytest
from live import screens
from live.assistant import description, is_tool, preview_of, risk, tool_spec
from live.checks import check_ai_declared
from live.confirm import Confirm
from live.errors import LiveMisuse
from live.hidden import REASONS
from live.operations import AI, INTERNAL, Hidden, Operation, registry
from ninja import Schema

NAME = "testapp.probe.run"
PREVIEW = {"operation": "testapp.probe.figures", "fields": ["total"]}


class NoIn(Schema):
    pass


def run_probe(ctx, data):
    """Runs the probe."""


def op(**said):
    return Operation(
        name=NAME, kind="command", permission="testapp.manage", input=NoIn, output=NoIn, expose_api=False,
        fn=run_probe, **{"ai": None, **said},
    )


@pytest.fixture
def screen(monkeypatch):
    monkeypatch.setattr(screens, "used", {NAME})


def test_an_operation_that_says_nothing_has_nothing_to_settle():
    said = op().confirmation
    assert said == Confirm()
    assert (said.risk, said.check, said.preview, said.approved_as) == ("normal", None, None, None)


def test_what_confirm_says_is_what_is_read():
    probe = op(confirm=Confirm(risk="high", preview=PREVIEW, check="testapp.probe.figures"))
    assert (risk(probe), preview_of(probe)) == ("high", PREVIEW)
    assert probe.confirmation.check == "testapp.probe.figures"


EVERYTHING = {
    "risk": "high",
    "check": ("testapp.probe.figures",),
    "preview": PREVIEW,
    "approved_as": "testapp.probe.run_approved",
    "summary": run_probe,
    "items": {"lines": run_probe},
    "in_person": True,
    "yes_permission": "testapp.manage_all",
}


def test_what_ai_still_says_is_read_the_same():
    """The declarations no app has moved yet."""
    assert set(EVERYTHING) == {field.name for field in dataclasses.fields(Confirm)}
    assert op(ai={"description": "Runs it.", "asks": {}, **EVERYTHING}).confirmation == Confirm(**EVERYTHING)
    assert op(ai=AI("Runs it.", risk="high", preview=PREVIEW)).confirmation == Confirm(risk="high", preview=PREVIEW)
    assert op(ai=Hidden("secret", risk="high")).confirmation == Confirm(risk="high")
    assert op(ai=INTERNAL).confirmation == Confirm()


def test_a_tool_told_by_its_docstring_keeps_its_risk_and_its_preview(screen):
    probe = op(confirm=Confirm(risk="high", preview=PREVIEW))
    assert is_tool(probe)
    assert probe.ai_spec() == AI("Runs the probe.", risk="high", preview=PREVIEW)
    assert tool_spec(probe) == tool_spec(op(ai=AI("Runs the probe.", risk="high", preview=PREVIEW)))


@pytest.mark.parametrize("reason", REASONS)
def test_what_is_not_for_models_is_no_tool(screen, reason):
    probe = op(not_for_models=reason, confirm=Confirm(risk="high"))
    assert not is_tool(probe)
    assert probe.ai_spec() == Hidden(reason, risk="high")
    assert (description(probe), risk(probe)) == ("", "high")


# ── Its checks ────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("said", "problem"),
    [
        ({"not_for_models": "dangerous"}, "reason 'dangerous'"),
        ({"not_for_models": ""}, "reason ''"),
        ({"confirm": Confirm(risk="huge")}, "risk 'huge'"),
        ({"confirm": Confirm(risk="huge"), "ai": INTERNAL}, "risk 'huge'"),
    ],
)
def test_a_reason_or_a_risk_out_of_its_list_fails(monkeypatch, screen, said, problem):
    monkeypatch.setitem(registry, NAME, op(**said))
    [message] = check_ai_declared()
    assert (message.id, message.obj) == ("live.E017", NAME)
    assert problem in message.msg


def declare(**said):
    """``@operation`` over a function of an app's services, as Python declares it."""
    from live.operations import operation

    def probe(ctx, data):
        """Runs the probe."""

    probe.__module__ = "testapp.services"
    return operation("testapp.probe.declared", kind="command", permission=None, input=NoIn, output=NoIn, **said)(probe)


@pytest.fixture
def no_probe_left():
    yield
    registry.pop("testapp.probe.declared", None)


def test_operation_takes_both(no_probe_left):
    declared = declare(confirm=Confirm(risk="high"), not_for_models="secret")
    assert registry["testapp.probe.declared"] is declared
    assert (declared.confirm, declared.not_for_models) == (Confirm(risk="high"), "secret")


@pytest.mark.parametrize("changed", [{"confirm": Confirm(risk="high")}, {"not_for_models": "secret"}])
def test_the_same_function_saying_another_thing_is_another_declaration(no_probe_left, changed):
    fn = declare().fn
    from live.operations import operation

    again = operation("testapp.probe.declared", kind="command", permission=None, input=NoIn, output=NoIn, **changed)
    with pytest.raises(LiveMisuse, match="already declared"):
        again(fn)


@pytest.mark.parametrize(
    "said",
    [
        {"ai": {"description": "Runs it.", "risk": "high"}, "confirm": Confirm(check="testapp.probe.figures")},
        {"ai": AI("Runs it.", risk="high"), "confirm": Confirm()},
        {"ai": AI("Runs it."), "not_for_models": "secret"},
        {"ai": Hidden("secret"), "not_for_models": "secret"},
    ],
)
def test_what_is_said_in_both_places_fails_at_once(no_probe_left, said):
    """Half of a move would drop the risk ``ai=`` still says."""
    with pytest.raises(LiveMisuse, match="once"):
        declare(**said)


def test_what_ai_only_tells_the_model_stays_beside_confirm(no_probe_left):
    declared = declare(ai={"description": "Runs it."}, confirm=Confirm(risk="high"))
    assert risk(declared) == "high"
