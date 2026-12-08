"""The refusal of a permission a person lacks says it in the words of its switch, never by its code."""

import pytest
from django.utils import translation
from live.errors import PermissionDenied
from live.meta import all_live_app_configs
from live.permissions import refusal


@pytest.mark.parametrize(
    ("language", "message"),
    [
        ("en", "You don't have permission to “Add, change and remove things”."),
        ("es", "No tienes permiso para «Add, change and remove things»."),
    ],
)
def test_a_declared_permission_is_refused_by_its_phrase(language, message):
    with translation.override(language):
        error = refusal("testapp.manage")

    assert isinstance(error, PermissionDenied)
    assert error.status == 403
    assert error.envelope() == {"error": {"code": "permission_denied", "message": message}}


@pytest.mark.parametrize(
    ("language", "message"),
    [
        ("en", "You don't have permission to do this."),
        ("es", "No tienes permiso para hacer esto."),
    ],
)
def test_a_permission_no_app_declares_is_refused_without_naming_it(language, message):
    with translation.override(language):
        error = refusal("stock.view_costs")

    assert error.envelope() == {"error": {"code": "permission_denied", "message": message}}


def test_the_refusal_keeps_the_missing_permission_out_of_its_envelope():
    error = refusal("testapp.manage")

    assert error.permission == "testapp.manage"
    assert "testapp.manage" not in str(error.envelope())


def test_no_declared_permission_is_ever_refused_by_its_code():
    declared = [permission for config in all_live_app_configs() for permission in config.permissions]

    assert declared
    for language in ("en", "es"):
        with translation.override(language):
            assert [p for p in declared if p in refusal(p).message] == []
