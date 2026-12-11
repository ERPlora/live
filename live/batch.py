"""A batch: the subscriptions of one stream that a pass runs together, in one worker thread.

The batch enters the context the project's builder gives (``ContextBuilder.enter``; the Hub: ``use_hub`` of the
stream's hub) and re-reads the stream's context (``refresh``: session, registry, permissions) once for all of them,
runs each one in order as the stream's user, in the stream's language, and hands each frame over as soon as it is
ready. Its database connections serve the whole batch and are released when it ends (``close_old_connections``),
never kept from one batch to the next. A context that cannot be entered or re-read is what every subscription of the
batch hears; ``Unauthorized`` ends the stream with ``bye``. A passing error (``OperationError.retry_after``, a cut of
the database) stops the batch at that subscription, so the pass can wait and go on from it in another batch.

A result frame goes out only when the serialised result changed (``blake2b`` hash), with a ``rev`` that grows per
subscription.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import queue
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from functools import partial
from hashlib import blake2b
from typing import TYPE_CHECKING, Any

from django.db import close_old_connections
from django.utils.translation import gettext, override

from live.context import OperationContext, get_builder
from live.database_cut import DatabaseCut, is_cut
from live.errors import AppInactive, OperationError, PermissionDenied, Unauthorized
from live.sse import BYE_FRAME, ERROR, MAX_RESULT_BYTES, RESULT, frame

if TYPE_CHECKING:
    from live.executor import Stream, Subscription

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Passing:
    """A run that failed with a passing error: try again after ``retry_after`` seconds, or send ``failure``'s ``error``."""

    retry_after: float
    error: dict
    failure: OperationError


@dataclass(frozen=True)
class Paused:
    """A batch that gave its turn back between two queries: the context it read, to go on with ``waiting`` without
    reading it again."""

    ctx: OperationContext
    waiting: list[Subscription]


#: Where a batch stopped: the passing error it met and the subscriptions still to answer, that one first.
Stopped = tuple[Passing, list["Subscription"]]
#: How a batch hands a subscription's frame over (``None``: its result did not change).
Post = Callable[["Subscription", bytes | None], None]


def still_subscribed(stream: Stream, sub: Subscription) -> bool:
    return stream.subs.get(sub.id) is sub


def _idle() -> bool:
    return False


def run(
    stream: Stream, subs: list[Subscription], post: Post, ctx: OperationContext | None = None, busy: Callable = _idle
) -> Stopped | Paused | None:
    """Run ``subs`` as one batch in the calling thread and ``post`` each frame as it is ready: ``None`` when every
    subscription still subscribed was answered, where a passing error stopped it, or where it gave its turn back
    because ``busy()`` said someone waits. ``ctx``: the context a batch that gave its turn back already read."""
    try:
        with override(stream.ctx.language):
            return _run_in_language(stream, subs, post, ctx, busy)
    finally:
        close_old_connections()


def _run_in_language(
    stream: Stream, subs: list[Subscription], post: Post, ctx: OperationContext | None, busy: Callable
) -> Stopped | Paused | None:
    builder = get_builder()
    with contextlib.ExitStack() as context:
        try:
            context.enter_context(entered(builder, stream.ctx))
            ctx = builder.refresh(stream.ctx) if ctx is None else ctx
        except Exception as exc:
            # The context could not be entered or re-read: every subscription of the batch hears why.
            return _answer_each(stream, subs, partial(failure, stream, exc), post)
        left = _answer_each(stream, subs, partial(answer, stream, ctx), post, busy)
        return Paused(ctx, left) if isinstance(left, list) else left


def _answer_each(
    stream: Stream, subs: list[Subscription], answering: Callable, post: Post, busy: Callable = _idle
) -> Stopped | list[Subscription] | None:
    """``post`` each answer in turn; the subscriptions left when ``busy()`` asks for the turn between two queries."""
    for index, sub in enumerate(subs):
        if stream.closed:
            return None
        if not still_subscribed(stream, sub):
            continue
        if index and busy():
            return subs[index:]
        data = answering(sub)
        if isinstance(data, Passing):
            return data, subs[index:]
        post(sub, data)
        if data == BYE_FRAME:
            return None
    return None


def entered(builder, ctx: OperationContext) -> AbstractContextManager:
    """The context the project's builder enters for a run of ``ctx`` (``ContextBuilder.enter``), if it has one.

    The worker thread starts without the request's context vars, so a project whose operations need one (the Hub:
    ``use_hub`` of the stream's hub) enters it here, before the refresh and the runs."""
    enter = getattr(builder, "enter", None)
    return nullcontext() if enter is None else enter(ctx)


def answer(stream: Stream, ctx: OperationContext, sub: Subscription) -> bytes | Passing | None:
    """Run ``sub`` as ``ctx``: its frame, ``None`` if its result did not change, or a passing error."""
    try:
        data = sub.op(ctx, sub.params).model_dump(mode="json")
    except Exception as exc:
        return failure(stream, exc, sub)
    return _result(stream, sub, data)


def failure(stream: Stream, exc: Exception, sub: Subscription) -> bytes | Passing:
    """What ``sub`` hears when its run (or the context its batch needed) raised ``exc``."""
    if isinstance(exc, Unauthorized):
        return BYE_FRAME
    if isinstance(exc, (PermissionDenied, AppInactive)):
        sub.dropped = True
    elif isinstance(exc, OperationError) and exc.retry_after is not None:
        return Passing(exc.retry_after, exc.envelope()["error"], exc)
    if isinstance(exc, OperationError):
        exc.reached_client()
        return error(sub, exc.envelope()["error"])
    if is_cut(exc):
        # No operation to say so: the context is re-read before it runs.
        cut = DatabaseCut(repeatable=True)
        return Passing(cut.retry_after, cut.envelope()["error"], cut)
    logger.error("Live query %s failed (stream %s, subscription %s).", sub.op.name, stream.id, sub.id, exc_info=exc)
    message = gettext(
        "This information could not be loaded. Try again in a few seconds, and tell an administrator if it"
        " keeps happening."
    )
    return error(sub, {"code": "internal_error", "message": message})


def error(sub: Subscription, envelope: dict) -> bytes:
    """The ``error`` frame of ``sub``; ``dropped`` says the stream let it go, so its client asks for it again with its
    next change."""
    # After an error the client shows it; the next result must be sent even if it is the old one.
    sub.last_hash = None
    data = {"id": sub.id, "error": envelope}
    if sub.dropped:
        data["dropped"] = True
    return frame(ERROR, data)


def _result(stream: Stream, sub: Subscription, data: Any) -> bytes | None:
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    digest = blake2b(body, digest_size=16).hexdigest()
    if digest == sub.last_hash:
        return None
    sub.last_hash = digest
    if len(body) > MAX_RESULT_BYTES:
        logger.warning(
            "Live query %s answered %d bytes, over the limit of %d (stream %s, subscription %s).",
            sub.op.name, len(body), MAX_RESULT_BYTES, stream.id, sub.id,
        )
        return frame(ERROR, {"id": sub.id, "error": {
            "code": "result_too_large",
            "message": gettext("There is too much to show at once. Narrow it down with a search or a filter."),
        }})
    sub.rev += 1
    return frame(RESULT, {"id": sub.id, "data": data, "rev": sub.rev})


class Handoff:
    """The frames a batch's thread hands to the event loop as soon as each is ready. The loop delivers them in order;
    the pass delivers what is left once the thread is done, so nothing it decides next misses a frame."""

    def __init__(self, loop: asyncio.AbstractEventLoop, deliver: Post) -> None:
        self._loop = loop
        self._deliver = deliver
        self._frames: queue.SimpleQueue = queue.SimpleQueue()

    def post(self, sub: Subscription, data: bytes | None) -> None:
        """In the batch's thread."""
        self._frames.put((sub, data))
        # A closed loop is a server shutting down: nobody reads the stream any more.
        with contextlib.suppress(RuntimeError):
            self._loop.call_soon_threadsafe(self.deliver)

    def deliver(self) -> None:
        """In the event loop."""
        while True:
            try:
                sub, data = self._frames.get_nowait()
            except queue.Empty:
                return
            self._deliver(sub, data)
