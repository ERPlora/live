"""``/api/live``: one Server-Sent Events stream per browser tab.

``GET /api/live?s=…`` opens the stream with its subscriptions (``s`` = base64url JSON ``[{id, op, params}]``).
While it stays open, ``POST /api/live`` changes them (``{token, seq, add, remove}``, ``token`` being the one its
``hello`` gave), for the person, session and scope that opened it: the stream runs only what was added and the rest keep
going untouched. The change may reach any process; it travels to the one holding the stream through Postgres
(``live.stream_changes``). Frames: ``hello {stream, token}`` (with ``retry: 3000``; without ``token`` while the stream
cannot hear its changes yet, and then the client opens it again for each change), then ``result {id, data, rev}`` or ``error {id, error}`` per subscription, ``heartbeat`` after
:data:`HEARTBEAT_EVERY` idle seconds and ``bye`` when the server ends the stream. A request that cannot become a stream
(a Host that is no scope, no actor, a malformed ``s``) gets the JSON error envelope instead.

Every subscription runs once when the stream opens (or when it is added), again after an event of its ``live.py``,
and every :data:`SAFETY_RERUN_EVERY` seconds in case a notification was lost.
"""

import asyncio
import logging
import time
from contextlib import aclosing

from asgiref.sync import sync_to_async
from django.http import Http404, JsonResponse, StreamingHttpResponse

from live import sse, stream_changes
from live.broker import broker
from live.context import OperationContext, get_builder
from live.database_cut import marked
from live.errors import OperationError, signed_out
from live.executor import BYE_FRAME, Stream, executor
from live.sse import HEARTBEAT, HELLO, RETRY_MS, frame, parse_change, parse_subscriptions

logger = logging.getLogger(__name__)

HEARTBEAT_EVERY = sse.HEARTBEAT_EVERY
SAFETY_RERUN_EVERY = 300.0
#: Monotonic clock of the safety re-run (tests inject their own).
clock = time.monotonic

_INVALID_S_MESSAGES = {
    "invalid_subscriptions": "The s parameter must be base64url JSON [{id, op, params}] with unique ids.",
}
_INVALID_CHANGE = {
    "invalid_change": (400, "A change must be JSON {token, add: [{id, op, params}], remove: [id]} with unique ids."),
    "change_too_large": (413, f"A change carries at most {sse.MAX_CHANGE_BYTES} bytes: open the stream again."),
}


async def live_stream(request) -> StreamingHttpResponse | JsonResponse:
    if request.method == "GET":
        return await _open(request)
    if request.method == "POST":
        return await _change(request)
    response = _envelope(405, "method_not_allowed", "Open a live stream with GET and change it with POST.")
    response["Allow"] = "GET, POST"
    return response


async def _context(request) -> OperationContext | JsonResponse:
    """Who opens or changes a stream, as the project's builder reads the request; the error envelope when nobody may."""
    try:
        ctx = await sync_to_async(get_builder().from_request)(request)
    except OperationError as exc:
        exc.reached_client()
        return marked(JsonResponse(exc.envelope(), status=exc.status), exc)
    except Http404:
        # The builder rejects the Host (in the Hub: not a hub's slug), as the ninja routes answer it.
        return _envelope(404, "not_found", "Not found.")
    if ctx is None or ctx.actor is None:
        refused = signed_out()
        return _envelope(refused.status, refused.code, refused.message)
    return ctx


async def _open(request) -> StreamingHttpResponse | JsonResponse:
    ctx = await _context(request)
    if isinstance(ctx, JsonResponse):
        return ctx
    try:
        items = parse_subscriptions(request.GET.get("s", ""))
    except ValueError as exc:
        code = str(exc)
        message = stream_changes.too_many_message(ctx.language) if code == "too_many_subscriptions" else None
        return _envelope(400, code, message or _INVALID_S_MESSAGES.get(code, "Invalid subscriptions."))

    stream = Stream(ctx)
    rejected = []
    for item in items:
        sub, error = stream_changes.build(item)
        if sub is None:
            rejected.append(error)
        else:
            stream.subs[sub.id] = sub
    response = StreamingHttpResponse(_LiveBody(stream, rejected), content_type="text/event-stream")
    response["Cache-Control"] = "no-store"
    response["X-Accel-Buffering"] = "no"  # nginx and friends must not buffer the stream
    return response


async def _change(request) -> JsonResponse:
    """Change an open stream's subscriptions, for whoever opened it (the same person, session and scope): applied here
    when this process holds the stream, else handed to the process that does through Postgres. The body is measured
    before it is read, and the person checked before anything is sent."""
    try:
        change = parse_change(request.body)
    except ValueError as exc:
        status, message = _INVALID_CHANGE[str(exc)]
        return _envelope(status, str(exc), message)
    ctx = await _context(request)
    if isinstance(ctx, JsonResponse):
        return ctx
    notice = stream_changes.notice(change, ctx)
    stream = broker.stream_on(sse.stream_channel(change["token"]))
    if stream is not None:
        broker.change(stream, notice)
    else:
        await sync_to_async(stream_changes.send)(change["token"], notice)
    return JsonResponse({}, status=202)


class _LiveBody:
    """The body of one stream. Django calls ``close()`` once the response is over (client gone)."""

    def __init__(self, stream: Stream, rejected: list[bytes]) -> None:
        self.stream = stream
        self._rejected = rejected
        self._loop: asyncio.AbstractEventLoop | None = None
        self._released = False

    def __aiter__(self):
        return self._frames()

    async def _frames(self):
        self._loop = asyncio.get_running_loop()
        stream = self.stream
        try:
            if self._released:
                return
            # Its token comes only once the stream hears its own channel: no change the client sends with it is missed.
            hello = {"stream": stream.id}
            if await broker.register(stream):
                hello["token"] = stream.token
            yield frame(HELLO, hello, retry_ms=RETRY_MS)
            for rejected in self._rejected:
                yield rejected
            if self._released:
                return
            async with aclosing(self._served()) as frames:
                async for item in frames:
                    yield item
        finally:
            # A disconnect cancels the response task, so the CancelledError lands here: nothing
            # may be yielded any more, only released.
            self._release()

    async def _served(self):
        """The frames of the open stream, up to a ``bye``.

        A pass (the opening one, a safety re-run) runs beside the stream: while it lasts, a heartbeat goes out every
        HEARTBEAT_EVERY, so a slow pass (a hub busy for a moment waits and tries again) never leaves the client's
        watchdog in silence; its frames follow, in order, once it ends."""
        stream = self.stream
        running: asyncio.Task | None = asyncio.ensure_future(executor.run_all(stream))
        last_full_run = clock()
        try:
            while True:
                if running is not None and await _ended(running):
                    running, last_full_run = None, clock()
                    continue
                item = frame(HEARTBEAT) if running is not None else await _next_or_heartbeat(stream)
                yield item
                if item == BYE_FRAME:
                    return
                if running is None and clock() - last_full_run >= SAFETY_RERUN_EVERY:
                    running = asyncio.ensure_future(executor.run_all(stream))
        finally:
            if running is not None and not running.done():
                running.cancel()

    def close(self) -> None:
        """Release the stream; Django may call this from a worker thread."""
        loop = self._loop
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if loop is None or running is loop:
            self._release()
        elif not loop.is_closed():
            loop.call_soon_threadsafe(self._release)

    def _release(self) -> None:
        if self._released:
            return
        self._released = True
        self.stream.closed = True
        broker.unregister(self.stream)
        executor.forget(self.stream)


async def _ended(running: asyncio.Task) -> bool:
    """Whether the pass ``running`` ends within a heartbeat's wait (its failure raised here)."""
    done, _ = await asyncio.wait({running}, timeout=HEARTBEAT_EVERY)
    if done:
        running.result()
    return bool(done)


async def _next_or_heartbeat(stream: Stream) -> bytes:
    try:
        return await asyncio.wait_for(stream.queue.get(), HEARTBEAT_EVERY)
    except TimeoutError:
        return frame(HEARTBEAT)


def _envelope(status: int, code: str, message: str) -> JsonResponse:
    return JsonResponse({"error": {"code": code, "message": message}}, status=status)
