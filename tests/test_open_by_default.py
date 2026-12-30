"""What an operation without ``ai=`` is to the assistant: a tool when it has a screen and a permission of an app, told
to the model by its docstring; a piece of the inside otherwise."""

import pytest
from live import screens
from live.assistant import asks_of, catalog, description, is_tool, risk, tool_spec
from live.checks import check_ai_declared, check_assistant_asks
from live.context import OperationContext, Scope
from live.operations import AI, INTERNAL, Operation, registry
from ninja import Schema

NAME = "testapp.probe.run"


class NoIn(Schema):
    pass


def documented(ctx, data):
    """Runs the probe and
    says how it went.

    The second paragraph is for whoever maintains it.
    """


def undocumented(ctx, data):
    pass


def op(*, ai=None, permission="testapp.manage", fn=documented):
    return Operation(
        name=NAME, kind="command", permission=permission, input=NoIn, output=NoIn, expose_api=False, ai=ai, fn=fn
    )


@pytest.fixture
def screen(monkeypatch):
    monkeypatch.setattr(screens, "used", {NAME})


def catalogued(monkeypatch, probe):
    monkeypatch.setitem(registry, NAME, probe)
    ctx = OperationContext(scope=Scope("hub", "a"), actor="ana", permissions=frozenset({"*"}), language="en")
    return NAME in catalog(ctx, active_labels={"testapp"})


def test_what_a_screen_does_the_assistant_does_too(monkeypatch, screen):
    assert catalogued(monkeypatch, op())
    assert op().ai_spec() == AI(description="Runs the probe and says how it went.")


def test_its_docstring_tells_the_model_what_it_does(screen):
    assert description(op()) == "Runs the probe and says how it went."
    assert tool_spec(op())["description"] == "Runs the probe and says how it went."
    assert (risk(op()), asks_of(op())) == ("normal", {})


def test_what_has_no_screen_is_no_tool_unless_it_says_so(monkeypatch):
    monkeypatch.setattr(screens, "used", set())
    assert not catalogued(monkeypatch, op())
    assert op().ai_spec() is None and description(op()) == ""
    assert catalogued(monkeypatch, op(ai=AI(description="Runs the probe.")))


@pytest.mark.parametrize("permission", [None, "testapp.system", "system.testapp"])
def test_what_only_the_platform_runs_is_no_tool(monkeypatch, screen, permission):
    assert not catalogued(monkeypatch, op(permission=permission))


@pytest.mark.parametrize("ai", [INTERNAL, {"description": "Not an assistant tool: a pad."}, {"description": "System only."}])
def test_what_says_it_is_no_tool_is_not_opened_by_its_screen(monkeypatch, screen, ai):
    assert not catalogued(monkeypatch, op(ai=ai))


# ── Its checks ────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_tool_without_a_word_for_the_model_fails(monkeypatch, screen):
    monkeypatch.setitem(registry, NAME, op(fn=undocumented))
    [message] = check_ai_declared()
    assert (message.id, message.obj) == ("live.E017", NAME)
    assert "without a description" in message.msg and "docstring" in message.hint


def test_a_piece_of_the_inside_needs_no_word(monkeypatch):
    monkeypatch.setattr(screens, "used", set())
    monkeypatch.setitem(registry, NAME, op(fn=undocumented))
    assert check_ai_declared() == []


@pytest.mark.parametrize("ai", [None, AI(description="Runs it.", risk="high"), {"description": "Runs it."}])
def test_what_opens_by_default_needs_no_asks(monkeypatch, settings, screen, ai):
    settings.LIVE_ASSISTANT_ASKS_REQUIRED = ("testapp",)
    monkeypatch.setitem(registry, NAME, op(ai=ai))
    assert [message.msg for message in check_assistant_asks() if NAME in message.msg] == []


def test_the_asks_it_does_say_are_still_checked(monkeypatch, settings, screen):
    settings.LIVE_ASSISTANT_ASKS_REQUIRED = ("testapp",)
    monkeypatch.setitem(registry, NAME, op(ai=AI(description="Runs it.", asks={"es": ("lanza la sonda", "prueba")})))
    assert [message.msg for message in check_assistant_asks() if NAME in message.msg] == [
        f"Operation {NAME!r} has no asks in 'en'."
    ]
