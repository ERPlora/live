"""Executor of live queries: a pass runs its subscriptions as one batch, with the stream's context read once and one
database connection, and sends each result as soon as it is ready."""

import asyncio
import threading

import pytest
from django.db.backends.signals import connection_created
from live import executor as executor_module
from live.errors import OperationError, Unauthorized
from live.executor import BYE_FRAME
from live.operations import registry

from tests.live_helpers import drain, eventually, next_queued, parse_frame
from tests.test_executor import (  # noqa: F401 - live_builder, its autouse fixture, sets these tests up too
    SCOPE_A,
    SCOPE_B,
    FakeOp,
    live_builder,
    make_stream,
    subscribe,
    thing,
)
from tests.test_executor_context import EnteringBuilder, entering_builder  # noqa: F401 - the fixture
from tests.testapp import queries as _testapp_queries  # noqa: F401  (registers testapp operations)
from tests.testapp.live_context import LiveTestContextBuilder
from tests.testapp.schemas import ThingListIn, ThingListOut


class Busy(OperationError):
    status = 503
    code = "testapp.busy"


def three_subscriptions(stream):
    return [subscribe(stream, FakeOp(rows=[thing(n)]), f"s{n}") for n in (1, 2, 3)]


@pytest.mark.usefixtures("entering_builder")
async def test_a_pass_enters_and_reads_the_context_once_for_all_its_subscriptions(make_executor):
    executor = make_executor()
    stream = make_stream()
    ops = [sub.op for sub in three_subscriptions(stream)]

    await executor.run_all(stream)

    assert EnteringBuilder.order == ["enter", "refresh"]
    assert [op.calls for op in ops] == [1, 1, 1]
    assert [(f.event, f.data["id"]) for f in await drain(stream.queue)] == [
        ("result", "s1"),
        ("result", "s2"),
        ("result", "s3"),
    ]


@pytest.mark.django_db(transaction=True)
async def test_a_pass_opens_one_database_connection_for_all_its_queries(make_executor):
    executor = make_executor()
    stream = make_stream()
    op = registry["testapp.thing.list"]
    for limit in (1, 2, 3):
        stream.subs[f"s{limit}"] = executor_module.Subscription(id=f"s{limit}", op=op, params=ThingListIn(limit=limit))
    opened = []

    def count(sender, connection, **kwargs):
        opened.append(connection.alias)

    connection_created.connect(count)
    try:
        await executor.run_all(stream)
    finally:
        connection_created.disconnect(count)

    assert [f.event for f in await drain(stream.queue)] == ["result", "result", "result"]
    assert opened == ["default"]


async def test_a_pass_sends_each_result_as_soon_as_it_is_ready(make_executor):
    executor = make_executor()
    stream = make_stream()
    first_seen = threading.Event()

    def after_the_first_is_out(ctx, params):
        assert first_seen.wait(2.0), "the first result was held back until the pass ended"
        return ThingListOut(rows=[thing(2)])

    subscribe(stream, FakeOp(rows=[thing(1)]), "s1")
    subscribe(stream, FakeOp(body=after_the_first_is_out), "s2")

    running = asyncio.ensure_future(executor.run_all(stream))
    first = await next_queued(stream.queue)
    first_seen.set()
    await running

    assert (first.event, first.data["id"]) == ("result", "s1")
    assert [(f.event, f.data["id"]) for f in await drain(stream.queue)] == [("result", "s2")]


async def test_a_context_that_cannot_be_read_answers_every_subscription_of_the_pass(make_executor, monkeypatch):
    executor = make_executor()
    stream = make_stream()
    subs = three_subscriptions(stream)

    def refuse(self, ctx):
        raise OperationError("The registry could not be read.", code="testapp.unreadable", status=500)

    monkeypatch.setattr(LiveTestContextBuilder, "refresh", refuse)

    await executor.run_all(stream)

    frames = await drain(stream.queue)
    assert [(f.event, f.data["id"], f.data["error"]["code"]) for f in frames] == [
        ("error", "s1", "testapp.unreadable"),
        ("error", "s2", "testapp.unreadable"),
        ("error", "s3", "testapp.unreadable"),
    ]
    assert [sub.op.calls for sub in subs] == [0, 0, 0]
    assert set(stream.subs) == {"s1", "s2", "s3"}


async def test_a_signed_out_session_ends_the_stream_once_without_running_a_query(make_executor):
    executor = make_executor()
    stream = make_stream(actor="ana")
    subs = three_subscriptions(stream)
    LiveTestContextBuilder.signed_out.add("ana")

    await executor.run_all(stream)

    assert stream.closed
    assert await drain(stream.queue) == [parse_frame(BYE_FRAME)]
    assert [sub.op.calls for sub in subs] == [0, 0, 0]


async def test_a_busy_scope_while_reading_the_context_retries_the_whole_pass(make_executor, monkeypatch):
    executor = make_executor()
    waits = []

    async def no_wait(seconds):
        waits.append(seconds)

    executor.sleep = no_wait
    stream = make_stream()
    subs = three_subscriptions(stream)
    original = LiveTestContextBuilder.refresh
    busy_once = [True]

    def busy_then_fine(self, ctx):
        if busy_once.pop() if busy_once else False:
            raise Busy("Busy for a moment.", retry_after=1)
        return original(self, ctx)

    monkeypatch.setattr(LiveTestContextBuilder, "refresh", busy_then_fine)

    await executor.run_all(stream)

    assert waits == [1]
    assert [sub.op.calls for sub in subs] == [1, 1, 1]
    assert [f.event for f in await drain(stream.queue)] == ["result", "result", "result"]


async def test_a_query_that_signs_the_stream_out_stops_the_pass(make_executor):
    executor = make_executor()
    stream = make_stream()

    def signed_out(ctx, params):
        raise Unauthorized("The session was revoked.")

    first = subscribe(stream, FakeOp(body=signed_out), "s1")
    second = subscribe(stream, FakeOp(rows=[thing(2)]), "s2")

    await executor.run_all(stream)

    assert (first.op.calls, second.op.calls) == (1, 0)
    assert stream.closed
    assert await drain(stream.queue) == [parse_frame(BYE_FRAME)]


# A subscription replaced or removed while it runs


async def test_a_run_of_a_subscription_replaced_meanwhile_sends_nothing_and_no_revision_repeats(make_executor):
    executor = make_executor()
    stream = make_stream()
    release = threading.Event()
    rows = [[thing(1)]]

    def slow_then_new(ctx, params):
        if len(rows) > 1:
            assert release.wait(2.0)
        return ThingListOut(rows=rows[-1])

    old = subscribe(stream, FakeOp(body=slow_then_new), "s1")
    await executor.run_all(stream)
    assert [(f.data["id"], f.data["rev"]) for f in await drain(stream.queue)] == [("s1", 1)]

    rows.append([thing(1), thing(2)])
    running = asyncio.ensure_future(executor.run_all(stream))
    await asyncio.sleep(0.05)  # the old object's run is waiting in its thread
    new = executor_module.Subscription(id="s1", op=old.op, params=old.params, rev=old.rev)
    stream.subs["s1"] = new
    executor.run_added(stream, [new])
    release.set()
    await running
    await eventually(lambda: new.answers == 1)

    frames = await drain(stream.queue)
    assert [(f.event, f.data["id"], f.data["rev"]) for f in frames] == [("result", "s1", 2)]


# A pass gives its turn back to whoever waits


def _recorded(order, label, gate=None):
    def body(ctx, params):
        order.append(label)
        if gate is not None:
            assert gate.wait(2.0)
        return ThingListOut(rows=[])

    return FakeOp(body=body)


async def test_a_long_pass_lets_another_stream_of_its_scope_in_between_two_queries(make_executor):
    executor = make_executor()
    order = []
    first_started = threading.Event()
    go_on = threading.Event()
    long = make_stream(actor="ana")

    def first(ctx, params):
        order.append("A1")
        first_started.set()
        assert go_on.wait(2.0)
        return ThingListOut(rows=[])

    subscribe(long, FakeOp(body=first), "a1")
    subscribe(long, _recorded(order, "A2"), "a2")
    subscribe(long, _recorded(order, "A3"), "a3")
    short = make_stream(actor="bo")
    subscribe(short, _recorded(order, "B1"), "b1")

    running = asyncio.ensure_future(executor.run_all(long))
    await asyncio.get_running_loop().run_in_executor(None, first_started.wait, 2.0)
    waiting = asyncio.ensure_future(executor.run_all(short))
    await asyncio.sleep(0.05)  # B waits for the scope
    go_on.set()
    await asyncio.gather(running, waiting)

    assert order == ["A1", "B1", "A2", "A3"]
    assert LiveTestContextBuilder.refreshes == 2  # one per pass, the long one's too


async def test_a_long_pass_lets_another_scope_have_a_thread_in_between_two_queries(make_executor):
    executor = make_executor(max_workers=1)
    order = []
    first_started = threading.Event()
    go_on = threading.Event()
    long = make_stream(SCOPE_A)

    def first(ctx, params):
        order.append("A1")
        first_started.set()
        assert go_on.wait(2.0)
        return ThingListOut(rows=[])

    subscribe(long, FakeOp(body=first), "a1")
    subscribe(long, _recorded(order, "A2"), "a2")
    other = make_stream(SCOPE_B)
    subscribe(other, _recorded(order, "B1"), "b1")

    running = asyncio.ensure_future(executor.run_all(long))
    await asyncio.get_running_loop().run_in_executor(None, first_started.wait, 2.0)
    waiting = asyncio.ensure_future(executor.run_all(other))
    await asyncio.sleep(0.05)  # B waits for a thread
    go_on.set()
    await asyncio.gather(running, waiting)

    assert order == ["A1", "B1", "A2"]
