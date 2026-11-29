"""Minimal app used only by the test suite: a module (``kind = "app"``) with its metadata.

It declares one step, one panel and one counter of the Home, and one step of the charge, so that the ``live`` checks
run over real declarations (its query ``testapp.thing.list``, its permission, its event).
"""

from live.meta import BellCounter, Category, CheckoutStep, Help, LiveAppConfig, Nav, SetupCheck, SetupStep, Widget


class TestAppConfig(LiveAppConfig):
    name = "tests.testapp"
    label = "testapp"
    kind = "app"
    icon = "ion:cube-outline"
    category = Category.ORGANIZATION
    summary = "Things to test the live package with."
    description = "A module of the test suite: its models, operations and live queries."
    verticals = ["restaurant"]
    help = Help(
        videos={"es": "dQw4w9WgXcQ"}, flow_videos={"TESTAPP-F01": {"es": ["dQw4w9WgXcQ"], "en": ["aqz-KE-bpKQ"]}}
    )
    navigation = [Nav(id="testapp", label="Things", icon="ion:cube-outline", path="/testapp", permission="testapp.view")]
    permissions = {"testapp.view": "See the things", "testapp.manage": "Add, change and remove things"}
    role_permissions = {"admin": ["testapp.*"]}
    setup = [
        SetupStep(
            key="things",
            operation="testapp.thing.list",
            configured_when=[SetupCheck(field="name", truthy=True)],
            title="Add your first thing",
            route="/testapp",
            permission="testapp.manage",
            refresh_on=["testapp.thing.created"],
        )
    ]
    widgets = [
        Widget(
            key="things",
            title="Things",
            kind="bar-list",
            operation="testapp.thing.list",
            map={"label": "name"},
            permission="testapp.view",
            refresh_on=["testapp.thing.created"],
        )
    ]
    bell = [
        BellCounter(
            key="things",
            operation="testapp.thing.list",
            route="/testapp",
            label="Things",
            permission="testapp.view",
            refresh_on=["testapp.thing.created"],
        )
    ]
    checkout = [
        CheckoutStep(
            key="things",
            component="ThingsStep",
            permission="testapp.manage",
            operation="testapp.thing.list",
            refresh_on=["testapp.thing.created"],
        )
    ]
