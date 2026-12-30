"""Which operations a screen uses: the ones with a ninja route (``bind``) and the live queries (``live``)."""

import sys

import pytest
from live import screens
from live.live_registry import live, live_registry
from live.ninja import bind
from live.screens import on_screen
from ninja import Router


@pytest.fixture(autouse=True)
def only_what_the_test_declares(monkeypatch):
    monkeypatch.setattr(screens, "used", set())


def test_an_operation_with_a_route_is_on_a_screen():
    assert not on_screen("testapp.thing.list")
    bind(Router(), "testapp.thing.list", "/things")
    assert on_screen("testapp.thing.list")


def test_a_live_query_is_on_a_screen(monkeypatch):
    monkeypatch.setattr(live_registry, "subscribable", {})
    monkeypatch.setattr(live_registry, "_by_event", None)
    assert not on_screen("testapp.thing.get")
    live("testapp.thing.get", on=["testapp.thing.created"])
    assert on_screen("testapp.thing.get")


def test_the_routes_are_read_even_in_a_process_that_serves_no_request(monkeypatch, settings, tmp_path):
    """A worker or a command never loads the URLconf on its own, and the routes are declared as it is imported."""
    (tmp_path / "lazy_urls.py").write_text(
        "from live.ninja import bind\nfrom ninja import Router\nbind(Router(), 'testapp.thing.list', '/things')\n"
    )
    monkeypatch.syspath_prepend(tmp_path)
    settings.ROOT_URLCONF = "lazy_urls"
    try:
        assert on_screen("testapp.thing.list")
    finally:
        sys.modules.pop("lazy_urls", None)
