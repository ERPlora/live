"""Runs live queries for the streams of ``/api/live`` and queues their frames.

When a stream opens, every subscription runs once; one added while it stays open (``live.stream_changes``) runs
alone. After an event, the subscriptions it affects (``live.py``) run again, bursts grouped by a debounce, **as the
stream's user**. Each of these passes is one batch (``live.batch``): the stream's context is re-read (permissions
included) once for all its subscriptions, which run on one database connection, released when the batch ends.

Batches run in a small thread pool (``max_workers`` per process) because the ORM is synchronous; at most one batch per
scope at a time, different scopes in parallel. A passing error (``OperationError.retry_after``: a hub busy for a
moment) is its scope's: the pass waits once, outside the scope's turn, and goes on from that subscription, up to three
more times; only then do the subscriptions still unanswered get its error frame. However many subscriptions wait, a
pass waits at most three times ``MAX_RETRY_AFTER``. A cut of the database (``live.database_cut``) is one more passing
error, whether an operation or the re-read of the context met it.

An event of ``settings.LIVE["session_events"]`` (``live.live_registry.session_events``) may have ended the session
the stream was opened with, and no query has to declare it: the stream re-reads its context once (the builder's
``refresh``, in the same thread, language and ``enter`` as a batch) and ends with ``bye`` if it raises
``Unauthorized``; its queries do not re-run for it. A burst is still one pass, and when the same pass re-runs a
query, that batch's refresh is the re-read.
"""

import asyncio
import logging
import secrets
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from django.db import close_old_connections
from django.utils.translation import override
from ninja import Schema

from live import batch
from live.context import OperationContext, Scope, get_builder
from live.errors import OperationError, Unauthorized
from live.live_registry import live_registry, session_events
from live.sse import BYE_FRAME, stream_channel

logger = logging.getLogger(__name__)

#: Frames a stream may hold for a slow client; past it the stream is closed with ``bye``.
QUEUE_MAX = 256
#: What ``Executor._in_thread`` gives when, once the scope was free, the stream was closed or its subscriptions gone.
_SKIPPED = object()
#: How many more times a pass tries again after a passing error (``OperationError.retry_after``), each after its wait,
#: before the subscriptions still unanswered get its error frame.
PASSING_ERROR_RETRIES = 3
#: The longest wait a passing error may ask for: a pass waits at most ``PASSING_ERROR_RETRIES`` times this.
MAX_RETRY_AFTER = 5


def _any_subscribed(stream: Stream, subs: list[Subscription]) -> bool:
    return any(batch.still_subscribed(stream, sub) for sub in subs)


@dataclass(eq=False)
class Subscription:
    id: str
    op: Any  # live.operations.Operation (or anything callable as op(ctx, params) with a .name)
    params: Schema
    last_hash: str | None = None
    rev: int = 0
    #: Set by a run that lost the right to it (permission revoked, app inactive).
    dropped: bool = False
    #: How many runs answered it (a frame, or a result that did not change): a pass that waits for a busy scope sends
    #: its error only to the subscriptions no other pass answered meanwhile.
    answers: int = 0


class Stream:
    """One open ``/api/live`` connection: its context, its subscriptions and its frame queue."""

    def __init__(self, ctx: OperationContext, *, maxsize: int | None = None) -> None:
        self.id = uuid.uuid7().hex
        #: What its client changes its subscriptions with (``hello`` gives it): a secret, unlike the id in the logs.
        self.token = secrets.token_hex(16)
        self.ctx = ctx
        self.scope: Scope = ctx.scope
        self.subs: dict[str, Subscription] = {}
        #: The last revision of each subscription removed: one added back goes on from it, so a client that keeps an
        #: optimistic change until a newer revision never waits for one that went back.
        self.revs: dict[str, int] = {}
        #: The number of the last change applied (``live.stream_changes``), and the ones that came before their turn.
        self.changes_applied = 0
        self.changes_waiting: dict[int, dict] = {}
        self.queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=QUEUE_MAX if maxsize is None else maxsize)
        self.closed = False

    @property
    def channel(self) -> str:
        return self.scope.channel

    @property
    def own_channel(self) -> str:
        """The channel its changes come on, from whichever process their request reached."""
        return stream_channel(self.token)

    def put(self, item: bytes) -> None:
        """Queue a frame; a ``bye`` or an overflow closes the stream."""
        if self.closed:
            return
        if item == BYE_FRAME:
            self.close()
            return
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull:
            logger.warning("Live stream %s overflowed (%d frames queued); closing it.", self.id, self.queue.maxsize)
            self.close()

    def close(self) -> None:
        """End the stream from the server side: drop what is queued and queue a single ``bye``."""
        if self.closed:
            return
        self.closed = True
        while not self.queue.empty():
            self.queue.get_nowait()
        self.queue.put_nowait(BYE_FRAME)


@dataclass(eq=False)
class _Pending:
    sub_ids: set[str]
    first_at: float
    due_at: float
    #: A session event arrived: the stream re-reads its context even if no subscription re-runs.
    reread: bool = False
    task: asyncio.Task | None = None


@dataclass(eq=False)
class _Gate:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    users: int = 0


class Executor:
    def __init__(  # noqa: PLR0913
        self,
        *,
        max_workers: int = 3,
        debounce: float = 0.15,
        max_debounce: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> None:
        self.max_workers = max_workers
        self.debounce = debounce
        self.max_debounce = max_debounce
        self.clock = clock
        self.sleep = sleep
        self._loop = loop
        self._pool: ThreadPoolExecutor | None = None
        self._gates: dict[Scope, _Gate] = {}
        self._pending: dict[Stream, _Pending] = {}
        self._tasks: set[asyncio.Task] = set()
        #: Passes handed to the pool that no thread has started yet.
        self._queued = 0
        self._queued_lock = threading.Lock()

    async def run_all(self, stream: Stream) -> None:
        """Run every subscription of the stream once (initial results, safety re-run)."""
        await self._run_subs(stream, list(stream.subs.values()))

    def run_added(self, stream: Stream, subs: list[Subscription]) -> None:
        """Run the subscriptions just added to an open stream, and only them, as one batch."""
        if subs and not stream.closed:
            self._spawn(self._run_subs(stream, subs))

    async def on_events(self, stream: Stream, names: Iterable[str]) -> None:
        """Schedule the subscriptions affected by ``names`` (and a re-read of the context after a session event); a
        burst within the debounce runs once."""
        if stream.closed:
            return
        names = set(names)
        affected = live_registry.affected(names)
        ids = {sub.id for sub in stream.subs.values() if sub.op.name in affected}
        reread = not names.isdisjoint(session_events())
        if not ids and not reread:
            return
        now = self.clock()
        pending = self._pending.get(stream)
        if pending is None:
            pending = _Pending(sub_ids=ids, first_at=now, due_at=now + self.debounce, reread=reread)
            self._pending[stream] = pending
            pending.task = self._spawn(self._flush(stream, pending))
        else:
            pending.sub_ids |= ids
            pending.reread = pending.reread or reread
            pending.due_at = min(now + self.debounce, pending.first_at + self.max_debounce)

    def forget(self, stream: Stream) -> None:
        """Cancel the pending re-runs of a stream that is going away."""
        pending = self._pending.pop(stream, None)
        if pending is not None and pending.task is not None:
            pending.task.cancel()

    def reset(self) -> None:
        """Forget every pending re-run and scope gate (tests: each test has its own event loop)."""
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()
        self._pending.clear()
        self._gates.clear()

    def shutdown(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None

    async def _flush(self, stream: Stream, pending: _Pending) -> None:
        try:
            while (delay := pending.due_at - self.clock()) > 0:
                await asyncio.sleep(delay)
        finally:
            if self._pending.get(stream) is pending:
                del self._pending[stream]
        subs = [sub for sub in stream.subs.values() if sub.id in pending.sub_ids]
        if not await self._run_subs(stream, subs) and pending.reread:
            # No run re-read the context this pass (the event is no query's, or its query went away before running):
            # one re-read alone.
            await self._reread(stream)

    async def _run_subs(self, stream: Stream, subs: list[Subscription]) -> bool:
        """Run ``subs`` as one batch and queue their frames; whether the batch ran (and so re-read the stream's context).

        Between two queries, a batch that keeps someone waiting (another pass of its scope, or one waiting for a thread)
        gives its turn back and goes on after them, with the context it already read. A passing error is its scope's
        (its hub busy for a moment): the batch stops at that subscription, waits once, outside the scope's turn, and goes
        on from it in a new batch, up to :data:`PASSING_ERROR_RETRIES` more times; then every subscription still
        unanswered gets that error frame. However many subscriptions wait, a pass waits at most
        ``PASSING_ERROR_RETRIES`` × :data:`MAX_RETRY_AFTER`."""
        ran = False
        waiting, ctx = list(subs), None
        answered_before = {sub.id: sub.answers for sub in waiting}
        handoff = batch.Handoff(self._get_loop(), partial(self._deliver, stream))
        busy = partial(self._busy, stream.scope)
        retries_left = PASSING_ERROR_RETRIES
        while True:
            wanted = partial(_any_subscribed, stream, waiting)
            stopped = await self._in_thread(stream, wanted, batch.run, stream, waiting, handoff.post, ctx, busy)
            # Whatever the thread handed over and the loop has not delivered yet, before deciding anything on it.
            handoff.deliver()
            if stopped is _SKIPPED or stopped is None:
                return ran or stopped is None
            ran = True
            if isinstance(stopped, batch.Paused):
                waiting, ctx = stopped.waiting, stopped.ctx
                continue
            (passing, waiting), ctx = stopped, None
            if not retries_left:
                self._give_up(stream, waiting, answered_before, passing)
                return ran
            retries_left -= 1
            await self.sleep(min(passing.retry_after, MAX_RETRY_AFTER))

    def _give_up(self, stream: Stream, waiting: list[Subscription], answered_before: dict, passing: batch.Passing) -> None:
        delivered = False
        for sub in waiting:
            # Not one gone, nor one another pass (an event's) answered while this one waited: it is newer.
            if stream.subs.get(sub.id) is sub and sub.answers == answered_before[sub.id]:
                self._deliver(stream, sub, batch.error(sub, passing.error))
                delivered = True
        if delivered:
            passing.failure.reached_client()

    @staticmethod
    def _deliver(stream: Stream, sub: Subscription, data: bytes | None) -> None:
        """Queue ``sub``'s frame (``None``: its result did not change), and forget it if its error dropped it. The frame
        of a subscription replaced or removed while it ran is dropped: the stream no longer has it."""
        if data == BYE_FRAME:
            stream.put(data)
            return
        if stream.subs.get(sub.id) is not sub:
            return
        sub.answers += 1
        if sub.dropped:
            del stream.subs[sub.id]
        if data is not None:
            stream.put(data)

    async def _reread(self, stream: Stream) -> None:
        data = await self._in_thread(stream, lambda: True, self._reread_one, stream)
        if data is not None and data is not _SKIPPED:
            stream.put(data)

    async def _in_thread(self, stream: Stream, wanted: Callable[[], bool], fn: Callable, *args: Any) -> Any:
        """``fn(*args)`` in a worker thread, one at a time per scope; ``_SKIPPED`` without calling it when, once the
        scope is free, the stream is closed or ``wanted()`` no longer holds."""
        gate = self._gates.get(stream.scope)
        if gate is None:
            gate = self._gates[stream.scope] = _Gate()
        gate.users += 1
        try:
            await gate.lock.acquire()
        except BaseException:
            self._leave(stream.scope, gate)
            raise
        if stream.closed or not wanted():
            self._release(stream.scope, gate)
            return _SKIPPED
        with self._queued_lock:
            self._queued += 1
        try:
            future = self._get_loop().run_in_executor(self._get_pool(), self._started, fn, *args)
        except BaseException:
            with self._queued_lock:
                self._queued -= 1
            self._release(stream.scope, gate)
            raise
        # The scope stays taken until the thread is done, even if the awaiting stream goes away.
        future.add_done_callback(lambda _future: self._release(stream.scope, gate))
        return await asyncio.shield(future)

    def _started(self, fn: Callable, *args: Any) -> Any:
        with self._queued_lock:
            self._queued -= 1
        return fn(*args)

    def _busy(self, scope: Scope) -> bool:
        """Whether a pass of ``scope`` keeps someone waiting: another pass of the same scope, or one waiting for a
        thread. Asked from a batch's thread, between two queries."""
        gate = self._gates.get(scope)
        return (gate is not None and gate.users > 1) or self._queued > 0

    def _reread_one(self, stream: Stream) -> bytes | None:
        """Re-read the stream's context in a worker thread, as a run does before its query: ``bye`` if the stream may
        no longer run (its session ended), else ``None``. A failure is logged and keeps the stream: the next run
        re-reads it again."""
        try:
            with override(stream.ctx.language):
                builder = get_builder()
                with batch.entered(builder, stream.ctx):
                    builder.refresh(stream.ctx)
        except Unauthorized:
            return BYE_FRAME
        except OperationError as exc:
            if exc.retry_after is None:
                logger.exception("Re-reading the context of live stream %s failed.", stream.id)
            else:
                # Its scope is busy for a moment: expected, and the next run re-reads it.
                logger.warning("Re-reading the context of live stream %s found its scope busy: %s", stream.id, exc)
        except Exception:
            logger.exception("Re-reading the context of live stream %s failed.", stream.id)
        finally:
            close_old_connections()
        return None

    def _release(self, scope: Scope, gate: _Gate) -> None:
        gate.lock.release()
        self._leave(scope, gate)

    def _leave(self, scope: Scope, gate: _Gate) -> None:
        gate.users -= 1
        if gate.users == 0 and self._gates.get(scope) is gate:
            del self._gates[scope]

    def _spawn(self, coro) -> asyncio.Task:
        task = self._get_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _get_loop(self) -> asyncio.AbstractEventLoop:
        return self._loop or asyncio.get_running_loop()

    def _get_pool(self) -> ThreadPoolExecutor:
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="live-query")
        return self._pool


executor = Executor()
