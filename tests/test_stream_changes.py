"""``POST /api/live``: an open stream changes its subscriptions without being opened again, and runs only the new ones.

The process that holds the stream applies a change it receives itself; one that reaches another process travels on the
stream's own channel, through Postgres. These tests go through the real broker and its one LISTEN connection."""

import itertools
import json
import re
from collections import defaultdict
from dataclasses import replace

import pytest
from django.db import connections
from live import sse, stream_changes
from live.broker import broker
from live.executor import executor
from live.operations import registry

from tests.live_helpers import StreamReader, create_thing, encode_subs, eventually
from tests.test_live_view import (  # noqa: F401 - live_settings and clean_live, autouse fixtures, set these tests up too
    LIST,
    clean_live,
    client,
    headers_for,
    live_settings,
    names,
    readers,
    run_create,
)
from tests.testapp import queries as _testapp_queries  # noqa: F401  (registers testapp operations)
from tests.testapp.live_context import LiveTestContextBuilder

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def requests_release_their_connection(monkeypatch):
    """What the ASGI handler does when a request ends, and the test client switches off: the connection the change
    was notified on is closed in the request's own thread, so none outlives the test."""
    send = stream_changes.send

    def send_and_release(token, notice):
        try:
            send(token, notice)
        finally:
            connections.close_all()

    monkeypatch.setattr(stream_changes, "send", send_and_release)


def listing(sub_id: str, limit: int) -> dict:
    return {"id": sub_id, "op": "testapp.thing.list", "params": {"limit": limit}}


class Counted:
    """The list operation, counting its runs by limit."""

    def __init__(self, op):
        self._op = op
        self.runs: list[int] = []

    def __getattr__(self, name):
        return getattr(self._op, name)

    def __call__(self, ctx, params):
        self.runs.append(params.limit)
        return self._op(ctx, params)


@pytest.fixture
def counted(monkeypatch):
    op = Counted(registry["testapp.thing.list"])
    monkeypatch.setitem(registry, "testapp.thing.list", op)
    return op


#: The next change number of each token, as the client counts them from its stream's hello.
_seqs: defaultdict[str, itertools.count] = defaultdict(lambda: itertools.count(1))


async def post_change(client, token: str, *, add=(), remove=(), **who):
    body = json.dumps({"token": token, "seq": next(_seqs[token]), "add": list(add), "remove": list(remove)})
    return await client.post("/api/live", body, content_type="application/json", headers=headers_for(**who))


@pytest.fixture
def from_another_process(monkeypatch):
    """The change reaches a process that does not hold the stream: it travels through Postgres."""
    monkeypatch.setattr(broker, "stream_on", lambda channel: None)


async def open_with_token(client, readers, subs):
    """Open a stream, read its hello and its first results; the reader and the hello's token."""
    response = await client.get("/api/live", {"s": encode_subs(subs)}, headers=headers_for())
    assert response.status_code == 200, response.content
    reader = StreamReader(response).start()
    readers.append(reader)
    hello = await reader.next()
    assert hello.event == "hello"
    initial = [await reader.next_data_frame() for _ in subs]
    assert {frame.data["id"] for frame in initial} == {sub["id"] for sub in subs}
    return reader, hello.data["token"]


# The hello's token


async def test_the_hello_gives_a_token_to_change_the_stream_that_is_not_its_id(client, readers):
    reader, token = await open_with_token(client, readers, [LIST])

    (stream,) = broker.streams_for("live_host_a")
    assert re.fullmatch(r"[0-9a-f]{32}", token)
    assert token == stream.token != stream.id


# Adding, removing and changing a subscription


@pytest.mark.usefixtures("from_another_process")
async def test_adding_a_subscription_runs_only_that_one(client, readers, counted):
    await create_thing("one")
    reader, token = await open_with_token(client, readers, [listing("l1", 1), listing("l2", 2), listing("l3", 3)])
    assert sorted(counted.runs) == [1, 2, 3]

    response = await post_change(client, token, add=[listing("l4", 4)])

    assert response.status_code == 202
    frame = await reader.next_data_frame()
    assert (frame.event, frame.data["id"], frame.data["rev"], names(frame)) == ("result", "l4", 1, ["one"])
    assert sorted(counted.runs) == [1, 2, 3, 4]
    assert await reader.nothing_within(0.3) == []
    assert len(broker.streams_for("live_host_a")) == 1


async def test_a_removed_subscription_is_not_run_again(client, readers, counted):
    reader, token = await open_with_token(client, readers, [listing("l1", 1), listing("l2", 2)])

    assert (await post_change(client, token, remove=["l1"])).status_code == 202
    (stream,) = broker.streams_for("live_host_a")
    await eventually(lambda: "l1" not in stream.subs)
    counted.runs.clear()
    await run_create("a", "new")

    frame = await reader.next_data_frame()
    assert (frame.data["id"], names(frame)) == ("l2", ["new"])
    assert counted.runs == [2]
    assert await reader.nothing_within(0.3) == []


async def test_changing_the_params_of_a_subscription_runs_only_the_new_one(client, readers, counted):
    await create_thing("one")
    await create_thing("two")
    reader, token = await open_with_token(client, readers, [listing("other", 5), listing("old", 2)])
    counted.runs.clear()

    await post_change(client, token, add=[listing("new", 1)], remove=["old"])

    frame = await reader.next_data_frame()
    assert (frame.data["id"], names(frame)) == ("new", ["one"])
    assert counted.runs == [1]
    (stream,) = broker.streams_for("live_host_a")
    assert set(stream.subs) == {"other", "new"}


async def test_a_subscription_added_back_goes_on_with_its_revisions(client, readers):
    reader, token = await open_with_token(client, readers, [LIST])
    await run_create("a", "one")
    assert (await reader.next_data_frame()).data["rev"] == 2

    await post_change(client, token, remove=["list"])
    await post_change(client, token, add=[LIST])

    frame = await reader.next_data_frame()
    assert (frame.event, frame.data["id"], frame.data["rev"], names(frame)) == ("result", "list", 3, ["one"])


async def test_an_added_subscription_that_cannot_run_gets_its_error_frame(client, readers):
    reader, token = await open_with_token(client, readers, [LIST])

    await post_change(client, token, add=[{"id": "ghost", "op": "testapp.ghost.list", "params": {}}])

    frame = await reader.next_data_frame()
    assert (frame.event, frame.data["id"], frame.data["error"]["code"]) == ("error", "ghost", "unknown_operation")


async def test_an_added_subscription_past_the_limit_is_refused(client, readers, monkeypatch):
    monkeypatch.setattr(sse, "MAX_SUBS", 1)
    reader, token = await open_with_token(client, readers, [LIST])

    await post_change(client, token, add=[listing("more", 1)])

    frame = await reader.next_data_frame()
    assert (frame.event, frame.data["id"], frame.data["error"]["code"]) == ("error", "more", "too_many_subscriptions")
    (stream,) = broker.streams_for("live_host_a")
    assert set(stream.subs) == {"list"}


@pytest.mark.parametrize(
    ("language", "message"),
    [
        ("en", "There is too much open at once to keep it up to date. Reload the page."),
        ("es", "Hay demasiado abierto a la vez para tenerlo al día. Recarga la página."),
    ],
)
async def test_a_subscription_past_the_limit_tells_the_person_what_to_do_in_their_language(
    client, readers, monkeypatch, language, message
):
    monkeypatch.setattr(sse, "MAX_SUBS", 1)
    from_request = LiveTestContextBuilder.from_request
    monkeypatch.setattr(
        LiveTestContextBuilder, "from_request", lambda self, request: replace(from_request(self, request), language=language)
    )
    reader, token = await open_with_token(client, readers, [LIST])

    await post_change(client, token, add=[listing("more", 1)])

    frame = await reader.next_data_frame()
    assert frame.data["error"] == {"code": "too_many_subscriptions", "message": message}


async def test_a_change_runs_its_new_subscriptions_with_the_context_read_once(client, readers):
    reader, token = await open_with_token(client, readers, [LIST])
    before = LiveTestContextBuilder.refreshes

    await post_change(client, token, add=[listing("l1", 1), listing("l2", 2)])

    assert {(await reader.next_data_frame()).data["id"] for _ in range(2)} == {"l1", "l2"}
    assert LiveTestContextBuilder.refreshes - before == 1


# What a change answers


async def test_a_malformed_change_is_a_400(client):
    response = await client.post("/api/live", "not json", content_type="application/json", headers=headers_for())

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_change"


async def test_a_change_too_large_for_one_notification_is_a_413(client):
    big = [listing(f"s{n}", 1) | {"params": {"limit": 1, "pad": "x" * 300}} for n in range(30)]

    response = await post_change(client, "0" * 32, add=big)

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "change_too_large"


async def test_a_change_for_a_stream_nobody_holds_is_accepted_and_changes_nothing(client, readers):
    reader, token = await open_with_token(client, readers, [LIST])

    response = await post_change(client, "f" * 32, add=[listing("l1", 1)])

    assert response.status_code == 202
    assert await reader.nothing_within(0.3) == []
    (stream,) = broker.streams_for("live_host_a")
    assert set(stream.subs) == {"list"}


async def test_any_other_method_is_a_405_that_names_both(client):
    response = await client.put("/api/live", headers=headers_for())

    assert response.status_code == 405
    assert response["Allow"] == "GET, POST"


async def test_the_executor_and_broker_are_left_clean(client, readers):
    reader, token = await open_with_token(client, readers, [LIST])
    await reader.disconnect()

    await eventually(lambda: broker.listener.channels == {})
    assert executor._pending == {}


async def test_adding_a_subscription_the_stream_has_runs_it_again_and_answers_it_unchanged(client, readers, counted):
    reader, token = await open_with_token(client, readers, [listing("l1", 1), listing("l2", 2)])
    counted.runs.clear()

    await post_change(client, token, add=[listing("l1", 1)])

    frame = await reader.next_data_frame()
    assert (frame.event, frame.data["id"], frame.data["rev"]) == ("result", "l1", 2)
    assert counted.runs == [1]
    assert await reader.nothing_within(0.3) == []


async def test_the_process_that_holds_the_stream_applies_a_change_itself_without_a_notification(
    client, readers, counted, monkeypatch
):
    notified = []
    monkeypatch.setattr(stream_changes.outbox, "notify_channel", lambda *args: notified.append(args))
    reader, token = await open_with_token(client, readers, [listing("l1", 1)])

    assert (await post_change(client, token, add=[listing("l2", 2)])).status_code == 202

    frame = await reader.next_data_frame()
    assert (frame.data["id"], notified) == ("l2", [])


async def test_changes_are_applied_in_the_order_the_client_numbered_them(client, readers):
    reader, token = await open_with_token(client, readers, [LIST])
    (stream,) = broker.streams_for("live_host_a")
    owner = stream_changes.owner_of(stream.ctx)

    stream_changes.receive(stream, {"seq": 2, "owner": owner, "add": [], "remove": ["l1"]})
    assert set(stream.subs) == {"list"}
    added = stream_changes.receive(stream, {"seq": 1, "owner": owner, "add": [listing("l1", 1)], "remove": []})
    stream_changes.receive(stream, {"seq": 1, "owner": owner, "add": [listing("l1", 1)], "remove": []})

    assert [sub.id for sub in added] == ["l1"]
    assert set(stream.subs) == {"list"}
