"""``POST /api/live`` only changes a stream for whoever opened it, and its secret never leaves the browser and the
process: not in a log, not in the text of a statement Postgres keeps."""

import json
import logging
from types import SimpleNamespace

import pytest
from live import sse, stream_changes
from live.broker import broker
from live.context import OperationContext, Scope
from live.executor import Stream, Subscription

from tests.live_helpers import StreamReader, encode_subs, eventually
from tests.test_live_view import (  # noqa: F401 - live_settings and clean_live, autouse fixtures, set these tests up too
    LIST,
    clean_live,
    client,
    headers_for,
    live_settings,
    pg,
    readers,
)
from tests.test_stream_changes import (  # noqa: F401 - the fixtures
    from_another_process,
    listing,
    open_with_token,
    post_change,
    requests_release_their_connection,
)

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def notified(monkeypatch):
    calls = []
    monkeypatch.setattr(stream_changes.outbox, "notify_channel", lambda channel, payload: calls.append((channel, payload)))
    return calls


# Who may change a stream


async def test_a_change_from_nobody_signed_in_is_refused_and_tells_no_process(client, readers, notified):
    reader, token = await open_with_token(client, readers, [LIST])

    response = await post_change(client, token, add=[listing("l1", 1)], user=None)

    assert (response.status_code, response.json()["error"]["code"]) == (401, "unauthorized")
    assert notified == []
    assert await reader.nothing_within(0.3) == []


@pytest.mark.usefixtures("from_another_process")
async def test_a_change_from_another_person_with_the_token_is_not_applied(client, readers, caplog):
    reader, token = await open_with_token(client, readers, [LIST])
    (stream,) = broker.streams_for("live_host_a")

    assert (await post_change(client, token, add=[listing("l1", 1)], user="bob")).status_code == 202

    await eventually(lambda: any(stream.id in record.getMessage() for record in caplog.records))
    assert set(stream.subs) == {"list"}
    assert await reader.nothing_within(0.3) == []


def _context(session_key, actor="ana", key="a"):
    request = SimpleNamespace(session=SimpleNamespace(session_key=session_key))
    return OperationContext(scope=Scope("host", key), actor=actor, permissions=frozenset(), request=request)


def test_whoever_changes_a_stream_is_its_scope_its_person_and_their_session():
    mine = stream_changes.owner_of(_context("one"))

    assert stream_changes.owner_of(_context("one")) == mine
    assert stream_changes.owner_of(_context("two")) != mine
    assert stream_changes.owner_of(_context("one", actor="bob")) != mine
    assert stream_changes.owner_of(_context("one", key="b")) != mine


# What a change may be


async def test_a_body_past_the_limit_is_refused_before_it_is_read(client):
    body = "[" * 1_000_000 + "]" * 1_000_000

    response = await client.post("/api/live", body, content_type="application/json", headers=headers_for())

    assert (response.status_code, response.json()["error"]["code"]) == (413, "change_too_large")


def test_a_change_nested_deeper_than_the_decoder_goes_is_an_invalid_change(monkeypatch):
    def too_deep(body):
        raise RecursionError("maximum recursion depth exceeded while decoding a JSON array")

    monkeypatch.setattr(sse.json, "loads", too_deep)

    with pytest.raises(ValueError, match="^invalid_change$"):
        sse.parse_change(json.dumps({"token": "0" * 32, "seq": 1, "add": [], "remove": []}))


# A stream that cannot hear its changes


async def test_a_stream_whose_channel_is_not_heard_yet_gives_no_token(client, readers, monkeypatch, caplog):
    async def not_heard(*channels, timeout=None):
        return False

    monkeypatch.setattr(broker.listener, "wait_listening", not_heard)
    response = await client.get("/api/live", {"s": encode_subs([LIST])}, headers=headers_for())
    reader = StreamReader(response).start()
    readers.append(reader)

    hello = await reader.next()
    assert hello.event == "hello"
    assert "token" not in hello.data
    (stream,) = broker.streams_for("live_host_a")
    warnings = [record.getMessage() for record in caplog.records if record.name == "live.broker"]
    assert any(stream.id in message for message in warnings)
    assert all(stream.token not in message for message in warnings)


# The secret stays secret


@pytest.mark.usefixtures("from_another_process")
async def test_the_token_is_in_no_log_and_no_statement_postgres_keeps(client, readers, caplog, pg, monkeypatch):
    caplog.set_level(logging.DEBUG)
    sent = []
    send = stream_changes.outbox.notify_channel
    monkeypatch.setattr(stream_changes.outbox, "notify_channel", lambda channel, payload: sent.append((channel, payload)) or send(channel, payload))
    reader, token = await open_with_token(client, readers, [LIST])

    await post_change(client, token, add=[listing("l1", 1)])
    await reader.next_data_frame()

    cursor = await pg.execute("SELECT coalesce(query, '') FROM pg_stat_activity WHERE application_name = %s", ["live-listener"])
    statements = [query for (query,) in await cursor.fetchall()]
    assert statements and all(token not in query for query in statements)
    assert sent and all(token not in channel and token not in payload for channel, payload in sent)
    assert all(token not in record.getMessage() for record in caplog.records)


def test_a_streams_channel_is_named_by_a_fingerprint_of_its_token():
    channel = sse.stream_channel("0123456789abcdef0123456789abcdef")

    assert channel.startswith(sse.STREAM_CHANNEL_PREFIX)
    assert "0123456789abcdef" not in channel


# What a stream remembers


def test_a_stream_remembers_the_revisions_of_a_bounded_number_of_subscriptions_it_dropped():
    stream = Stream(_context("one"))
    for n in range(stream_changes.MAX_REMEMBERED_REVS + 50):
        stream.subs[f"s{n}"] = Subscription(id=f"s{n}", op=None, params=None, rev=n)
        stream_changes.receive(stream, {"seq": n + 1, "owner": stream_changes.owner_of(stream.ctx), "add": [], "remove": [f"s{n}"]})

    assert len(stream.revs) == stream_changes.MAX_REMEMBERED_REVS
    assert f"s{stream_changes.MAX_REMEMBERED_REVS + 49}" in stream.revs
    assert "s0" not in stream.revs
