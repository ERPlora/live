"""``Confirm``: what is settled before an operation runs on a person's yes, declared beside it
(``@operation(confirm=Confirm(…))``): how dangerous it is, what is read first and who else may say the yes."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from typing import Any, Literal

from live.errors import LiveMisuse


@dataclass(frozen=True)
class Confirm:
    """``risk``: ``high`` asks to type a word, and an automation never runs it alone. ``preview``: the read of its own app
    that shows what it will do (``{"operation": <a query>, "fields": [<data of its answer>]}``). The rest is read by the
    project: ``check``, the read or reads of its own app that refuse its data before anyone is asked; ``approved_as``,
    the command that does the same with someone else's approval; ``summary`` and ``items``, who says in the app's words
    its data and each line of its lists; ``in_person``, a thing done face to face; ``yes_permission``, what giving the
    yes takes when it is not the operation's own permission."""

    risk: Literal["normal", "high"] = "normal"
    check: str | tuple[str, ...] | None = None
    preview: dict | None = None
    approved_as: str | None = None
    summary: Callable[..., list[dict]] | None = None
    items: Mapping[str, Callable[..., list[str] | None]] | None = None
    in_person: bool = False
    yes_permission: str | None = None


KEYS = tuple(field.name for field in fields(Confirm))


def confirm_in(ai: Any) -> Confirm:
    """What an ``ai=`` says of it, in the operations that do not declare ``confirm=``."""
    if isinstance(ai, dict):
        return Confirm(**{key: ai[key] for key in KEYS if key in ai})
    return Confirm(**{key: getattr(ai, key) for key in KEYS if hasattr(ai, key)})


def risk_said(confirm: Confirm) -> Literal["normal", "high"]:
    """``high`` only when it says exactly that: what no check has read yet may hold anything."""
    return "high" if confirm.risk == "high" else "normal"


def refuse_twice(name: str, ai: Any, confirm: Confirm | None, not_for_models: str | None) -> None:
    """A declaration that says the same in ``ai=`` and out of it is refused: one of the two would be lost."""
    if confirm is not None and confirm_in(ai) != Confirm():
        raise LiveMisuse(f"Operation {name!r}: say its risk, its check and its preview once, in confirm= or in ai=.")
    if not_for_models is not None and ai is not None:
        raise LiveMisuse(f"Operation {name!r}: say it once: what is not_for_models= takes no ai=.")
