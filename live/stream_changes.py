"""The subscriptions of an open ``/api/live`` stream, declared when it opens and changed while it stays open.

A change (``POST /api/live``, :func:`live.sse.parse_change`) comes from whoever opened the stream, signed in as the
stream was: its :func:`notice` carries a fingerprint of that person, their session and the scope, and :func:`receive`
applies only the one that matches the stream's. The process that holds the stream receives it itself; another one
hands it over with :func:`send`, on the stream's own channel of the control database, where the holder listens
(``live.broker``). The changes of a stream are applied in the order its client numbered them, whichever way each came.
The subscriptions a change removes stop running; the ones it adds are built as the ones the stream opened with
(:func:`build`) and are the only ones that run for it.
"""

import json
import logging
from hashlib import blake2b

import pydantic
from django.core.exceptions import NON_FIELD_ERRORS
from django.utils.translation import gettext, override

from live import outbox, sse
from live.context import OperationContext
from live.executor import Stream, Subscription
from live.live_registry import live_registry
from live.ninja import field_message, refusal_message
from live.operations import registry
from live.sse import ERROR, frame

logger = logging.getLogger(__name__)

#: Revisions a stream keeps of the subscriptions it dropped (a search makes one per search), the oldest forgotten first.
MAX_REMEMBERED_REVS = 256
_NOTICE_KEYS = frozenset({"seq", "owner", "add", "remove"})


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
            fields.setdefault(".".join(str(part) for part in error["loc"]) or NON_FIELD_ERRORS, field_message(error))
        return None, error_frame(sub_id, "invalid_payload", refusal_message(fields), fields=fields)
    return Subscription(id=sub_id, op=op, params=params), None


def too_many_message(language: str) -> str:
    """What a person reads when a stream would follow more than :data:`live.sse.MAX_SUBS` subscriptions."""
    with override(language):
        return gettext("There is too much open at once to keep it up to date. Reload the page.")


def error_frame(sub_id: str, code: str, message: str, *, fields: dict[str, str] | None = None) -> bytes:
    error = {"code": code, "message": message}
    if fields:
        error["fields"] = fields
    return frame(ERROR, {"id": sub_id, "error": error})


def owner_of(ctx: OperationContext) -> str:
    """A fingerprint of who works with ``ctx``: the scope, the person and their session."""
    session = getattr(getattr(ctx.request, "session", None), "session_key", None) or ""
    who = "\0".join((ctx.scope.channel, str(ctx.actor), session))
    return blake2b(who.encode(), digest_size=16).hexdigest()


def notice(change: dict, ctx: OperationContext) -> dict:
    """What a change tells the stream: what it adds and removes, its number and who sends it, never the token."""
    return {"seq": change["seq"], "owner": owner_of(ctx), "add": change["add"], "remove": change["remove"]}


def send(token: str, notice: dict) -> None:
    """Hand a change to the process that holds its stream; nobody hears it if no stream has that token."""
    outbox.notify_channel(sse.stream_channel(token), json.dumps(notice, separators=(",", ":")))


def decode(payload: str) -> dict | None:
    """The notice a notification on a stream's channel carries, or ``None`` if it is none."""
    try:
        notice = json.loads(payload)
    except (ValueError, RecursionError):
        return None
    return notice if isinstance(notice, dict) and notice.keys() == _NOTICE_KEYS else None


def receive(stream: Stream, notice: dict) -> list[Subscription]:
    """Apply ``notice`` to ``stream`` in its turn, and the ones that waited for it: the subscriptions they add, to run
    now. One that cannot be built, or would take the stream past :data:`live.sse.MAX_SUBS`, gets its ``error`` frame
    instead. A notice from someone else, or one already applied, changes nothing."""
    if notice["owner"] != owner_of(stream.ctx):
        logger.warning("Live stream %s got a change from someone who did not open it; it is not applied.", stream.id)
        return []
    if notice["seq"] > stream.changes_applied:
        stream.changes_waiting[notice["seq"]] = notice
    if len(stream.changes_waiting) > sse.MAX_SUBS:
        logger.error("Live stream %s waits for a change that never came; it ends so its client opens it again.", stream.id)
        stream.close()
        return []
    added = []
    while (waited := stream.changes_waiting.pop(stream.changes_applied + 1, None)) is not None:
        stream.changes_applied += 1
        for sub_id in waited["remove"]:
            _remove(stream, sub_id)
        added.extend(sub for item in waited["add"] if (sub := _add(stream, item)) is not None)
    return added


def _remove(stream: Stream, sub_id: str) -> None:
    sub = stream.subs.pop(sub_id, None)
    if sub is None:
        return
    stream.revs.pop(sub_id, None)
    stream.revs[sub_id] = sub.rev
    if len(stream.revs) > MAX_REMEMBERED_REVS:
        del stream.revs[next(iter(stream.revs))]


def _add(stream: Stream, item: dict) -> Subscription | None:
    sub, error = build(item)
    if sub is not None and sub.id not in stream.subs and len(stream.subs) >= sse.MAX_SUBS:
        sub, error = None, error_frame(item["id"], "too_many_subscriptions", too_many_message(stream.ctx.language))
    if sub is None:
        stream.put(error)
        return None
    # One the stream already has is replaced, and answered again: the client asked for it.
    replaced = stream.subs.get(sub.id)
    sub.rev = replaced.rev if replaced is not None else stream.revs.pop(sub.id, 0)
    stream.subs[sub.id] = sub
    return sub
