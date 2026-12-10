"""The subscriptions of an open ``/api/live`` stream, declared when it opens and changed while it stays open.

A change (``POST /api/live``, :func:`live.sse.parse_change`) may reach any process of the project, and the stream
lives in one of them: :func:`send` hands it to the stream's own channel on the control database, where the process
that holds the stream listens (``live.broker``), and :func:`apply` changes the stream there. The subscriptions it
removes stop running; the ones it adds are built as the ones the stream opened with (:func:`build`) and are the only
ones that run for it.
"""

import json
import logging

import pydantic
from django.core.exceptions import NON_FIELD_ERRORS

from live import outbox, sse
from live.executor import Stream, Subscription
from live.live_registry import live_registry
from live.operations import registry
from live.sse import ERROR, frame

logger = logging.getLogger(__name__)


def build(item: dict) -> tuple[Subscription | None, bytes | None]:
    """The subscription ``{id, op, params}`` asks for, or the ``error`` frame that says why it cannot be."""
    sub_id, op_name = item["id"], item["op"]
    op = registry.get(op_name)
    if op is None:
        return None, error_frame(sub_id, "unknown_operation", f"Unknown operation {op_name!r}.")
    if op.kind != "query" or not live_registry.is_subscribable(op_name):
        return None, error_frame(sub_id, "not_subscribable", f"{op_name} is not a live query.")
    try:
        params = op.input.model_validate(item["params"])
    except pydantic.ValidationError as exc:
        fields = {}
        for error in exc.errors():
            fields.setdefault(".".join(str(part) for part in error["loc"]) or NON_FIELD_ERRORS, error["msg"])
        return None, error_frame(sub_id, "invalid_payload", "Invalid parameters.", fields=fields)
    return Subscription(id=sub_id, op=op, params=params), None


def too_many_message() -> str:
    return f"A stream accepts at most {sse.MAX_SUBS} subscriptions."


def error_frame(sub_id: str, code: str, message: str, *, fields: dict[str, str] | None = None) -> bytes:
    error = {"code": code, "message": message}
    if fields:
        error["fields"] = fields
    return frame(ERROR, {"id": sub_id, "error": error})


def send(change: dict) -> None:
    """Hand a parsed change to the process that holds its stream; nobody hears it if no stream has its token."""
    outbox.notify_channel(sse.stream_channel(change["token"]), json.dumps(change, separators=(",", ":")))


def apply(stream: Stream, payload: str) -> list[Subscription]:
    """Change ``stream`` as the notification ``payload`` says: the subscriptions it adds, to run now. One that cannot
    be built, or would take the stream past :data:`live.sse.MAX_SUBS`, gets its ``error`` frame instead."""
    try:
        change = sse.parse_change(payload)
    except ValueError:
        change = None
    if change is None or change["token"] != stream.token:
        # Only this package sends on the stream's channel: the client opens the stream again with everything.
        logger.error("Live stream %s got a change it cannot read; it ends so its client opens it again.", stream.id)
        stream.close()
        return []
    for sub_id in change["remove"]:
        _remove(stream, sub_id)
    return [sub for item in change["add"] if (sub := _add(stream, item)) is not None]


def _remove(stream: Stream, sub_id: str) -> None:
    sub = stream.subs.pop(sub_id, None)
    if sub is not None:
        stream.revs[sub_id] = sub.rev


def _add(stream: Stream, item: dict) -> Subscription | None:
    sub, error = build(item)
    if sub is not None and sub.id not in stream.subs and len(stream.subs) >= sse.MAX_SUBS:
        sub, error = None, error_frame(item["id"], "too_many_subscriptions", too_many_message())
    if sub is None:
        stream.put(error)
        return None
    # One the stream already has is replaced, and answered again: the client asked for it.
    replaced = stream.subs.get(sub.id)
    sub.rev = replaced.rev if replaced is not None else stream.revs.pop(sub.id, 0)
    stream.subs[sub.id] = sub
    return sub
