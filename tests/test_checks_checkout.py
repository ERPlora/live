"""A module's steps of the charge of Sales (``checkout``): what Sales mounts between the amount and the tenders.

A step names the Vue component of its module that paints it and, if not everybody sees it, a permission of the
module; only a module declares one (E006), as a list of ``CheckoutStep`` (E009) with a permission of its own (E011),
a snake_case key unique in its list (E013) and the name of a component, never a path (E028). A step the business
may not ask for names the query of its module that says whether it does (E010), its conditions on that query's first
row (E016) and the events that may change it (E012).
"""

import dataclasses

import pytest
from django.apps import apps
from live.meta import CheckoutStep, LiveAppConfig, SetupCheck, Widget
# known and run are the fixtures of the app metadata check: the stand-ins run through it as the installed apps.
from tests.test_checks import ids, known, module, platform, run


def step(key="tip", **overrides):
    return CheckoutStep(**{"key": key, "component": "TipStep", **overrides})


def test_a_module_adds_no_step_to_the_charge_by_default():
    assert LiveAppConfig.checkout == []


def test_a_checkout_step_names_its_component_and_needs_no_permission_by_default():
    declared = CheckoutStep(key="tip", component="TipStep")

    assert (declared.key, declared.component, declared.permission) == ("tip", "TipStep", None)


def test_a_checkout_step_is_asked_in_every_business_by_default():
    declared = CheckoutStep(key="tip", component="TipStep")

    assert (declared.operation, declared.asked_when, declared.refresh_on) == (None, (), ())


def asked(**overrides):
    """A step of stock's that the business asks for while the first row of its query is ``enabled``."""
    fields = {
        "operation": "stock.catalog.status",
        "asked_when": [SetupCheck(field="enabled", truthy=True)],
        "refresh_on": ["stock.item.created"],
    }
    return step("catalog", component="CatalogStep", **{**fields, **overrides})


def test_a_checkout_step_asked_by_a_query_of_its_module_passes(run):
    having_a_row = step("count", component="CountStep", operation="stock.item.count")

    assert run(module("stock", checkout=[asked(), having_a_row])) == []


@pytest.mark.parametrize(
    "operation",
    ["sale.sale.list", "stock.item.archive", "stock.nothing.here", "", 3],
)
def test_a_checkout_step_asked_by_what_is_no_query_of_its_module_is_e010(run, operation):
    [message] = run(module("stock", checkout=[asked(operation=operation)]))

    assert message.id == "live.E010"
    assert "checkout" in message.msg
    assert repr(operation) in message.msg


@pytest.mark.parametrize("overrides", [{"refresh_on": ["stock.item.created"]}, {"asked_when": [SetupCheck(field="enabled", truthy=True)]}])
def test_a_checkout_step_with_conditions_but_no_query_is_e010(run, overrides):
    [message] = run(module("stock", checkout=[step("catalog", component="CatalogStep", **overrides)]))

    assert message.id == "live.E010"
    assert "'catalog'" in message.msg


def test_a_checkout_step_refreshed_on_an_undeclared_event_is_e012(run):
    [message] = run(module("stock", checkout=[asked(refresh_on=["stock.item.gone"])]))

    assert message.id == "live.E012"
    assert "'stock.item.gone'" in message.msg


@pytest.mark.parametrize(
    "asked_when",
    [[SetupCheck(field="enabled")], [SetupCheck(field="", truthy=True)], [{"field": "enabled", "truthy": True}], "enabled"],
)
def test_a_malformed_asked_when_is_e016(run, asked_when):
    [message] = run(module("stock", checkout=[asked(asked_when=asked_when)]))

    assert message.id == "live.E016"
    assert "'catalog'" in message.msg


def test_nothing_of_a_checkout_step_goes_back_with_its_sale_by_default():
    assert step().returned is None


def test_a_checkout_step_that_says_what_goes_back_with_a_query_of_its_module_passes(run):
    assert run(module("stock", checkout=[step("catalog", component="CatalogStep", returned="stock.item.count")])) == []


@pytest.mark.parametrize(
    "returned",
    ["sale.sale.list", "stock.item.archive", "stock.nothing.here", "", 3],
)
def test_a_checkout_step_that_says_what_goes_back_with_what_is_no_query_of_its_module_is_e010(run, returned):
    [message] = run(module("stock", checkout=[step("catalog", component="CatalogStep", returned=returned)]))

    assert message.id == "live.E010"
    assert "'catalog'" in message.msg
    assert "returned" in message.msg
    assert repr(returned) in message.msg


def test_a_checkout_step_is_immutable_like_the_other_hooks():
    with pytest.raises(dataclasses.FrozenInstanceError):
        step().component = "OtherStep"


def test_a_module_with_well_declared_checkout_steps_passes(run):
    tip = module("tip", checkout=[step(permission="tip.view"), step("round_up", component="RoundUp2")])

    assert run(platform(), tip) == []


def test_the_checkout_steps_may_be_a_tuple(run):
    assert run(module("tip", checkout=(step(),))) == []


def test_a_platform_app_declaring_a_checkout_step_is_e006(run):
    messages = run(platform(checkout=[step()]), module("tip"))

    assert ids(messages) == ["live.E006"]
    assert "base" in messages[0].msg
    assert "checkout" in messages[0].msg


@pytest.mark.parametrize(
    "value",
    [
        "TipStep",
        None,
        {"tip": "TipStep"},
        step(),
        [Widget(key="today", title="Today", component="TipStep")],
        [step(), {"key": "tip", "component": "TipStep"}],
    ],
)
def test_checkout_that_is_not_a_list_of_checkout_steps_is_e009(run, value):
    [message] = run(module("tip", checkout=value))

    assert message.id == "live.E009"
    assert "'tip'" in message.msg
    assert "checkout" in message.msg
    assert "CheckoutStep" in message.msg


@pytest.mark.parametrize("permission", ["tip.delete", "sale.view", "view"])
def test_a_checkout_step_whose_permission_is_not_one_of_its_module_is_e011(run, permission):
    [message] = run(module("tip", checkout=[step(permission=permission)]))

    assert message.id == "live.E011"
    assert "checkout" in message.msg
    assert repr(permission) in message.msg


def test_a_checkout_step_repeated_in_its_list_is_e013_once(run):
    [message] = run(module("tip", checkout=[step("tip"), step("tip"), step("tip")]))

    assert message.id == "live.E013"
    assert "'tip'" in message.msg


@pytest.mark.parametrize("key", ["", "Tip", "tip-step", "1tip", "tip.step", None])
def test_a_malformed_checkout_key_is_e013(run, key):
    [message] = run(module("tip", checkout=[step(key=key)]))

    assert message.id == "live.E013"
    assert repr(key) in message.msg


@pytest.mark.parametrize(
    "component",
    [None, "", "tipStep", "TipStep.vue", "components/TipStep", "../sale/Pay", "Tip Step", "Tip-Step", 3],
)
def test_a_checkout_step_that_names_no_component_is_e028(run, component):
    [message] = run(module("tip", checkout=[step(component=component)]))

    assert message.id == "live.E028"
    assert "'tip'" in message.msg
    assert repr(component) in message.msg
    assert "frontend/components/" in message.hint


def test_each_wrong_checkout_step_is_its_own_error(run):
    messages = run(module("tip", checkout=[step("a", component=""), step("b", permission="sale.view")]))

    assert sorted(ids(messages)) == ["live.E011", "live.E028"]


def test_the_testapp_adds_a_step_to_the_charge():
    """So that test_the_installed_apps_pass (test_checks.py) runs the checkout checks over a real declaration, one asked
    by a query of the testapp."""
    [declared] = apps.get_app_config("testapp").checkout

    assert type(declared) is CheckoutStep
    assert declared.operation == "testapp.thing.list"
