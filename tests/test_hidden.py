"""``Hidden``: the one way to keep an operation of a screen out of the assistant, always with its reason."""

import pytest
from live.assistant import catalog, description, is_tool, risk
from live.checks import check_ai_declared
from live.context import OperationContext, Scope
from live.hidden import REASONS
from live.operations import Hidden, Operation, registry
from ninja import Schema


class NoIn(Schema):
    pass


def op(ai):
    return Operation(
        name="testapp.probe.run",
        kind="command",
        permission="testapp.manage",
        input=NoIn,
        output=NoIn,
        expose_api=False,
        ai=ai,
        fn=lambda ctx, data: {},
        database=False,
    )


def test_the_reasons_are_a_closed_list():
    assert REASONS == ("secret", "health", "system", "empties_business", "identity_document")


@pytest.mark.parametrize("reason", REASONS)
def test_what_is_hidden_is_no_tool_even_for_who_may_do_everything(monkeypatch, reason):
    hidden = op(Hidden(reason=reason))
    monkeypatch.setitem(registry, hidden.name, hidden)
    ctx = OperationContext(scope=Scope("hub", "a"), actor="ana", permissions=frozenset({"*"}), language="en")
    assert not is_tool(hidden)
    assert hidden.name not in catalog(ctx, active_labels={"testapp"})
    assert check_ai_declared() == []


def test_what_is_hidden_still_says_its_risk():
    """What an automation must never run alone says so, tool or not."""
    assert risk(op(Hidden(reason="secret"))) == "normal"
    assert risk(op(Hidden(reason="secret", risk="high"))) == "high"


def test_a_declaration_that_hides_tells_the_model_nothing():
    hidden = Hidden(reason="secret")
    assert not hidden
    assert description(op(hidden)) == ""


@pytest.mark.parametrize(
    ("declared", "problem"),
    [
        (Hidden(reason="dangerous"), "reason 'dangerous'"),
        (Hidden(reason=""), "reason ''"),
        (Hidden(reason="secret", risk="huge"), "risk 'huge'"),
    ],
)
def test_a_reason_or_a_risk_out_of_its_list_fails(monkeypatch, declared, problem):
    monkeypatch.setitem(registry, "testapp.probe.run", op(declared))
    [message] = check_ai_declared()
    assert (message.id, message.obj) == ("live.E017", "testapp.probe.run")
    assert problem in message.msg
