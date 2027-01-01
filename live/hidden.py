"""``Hidden``: how an operation with a screen says it is no tool of the assistant, always with its reason; and
``INTERNAL``, the declaration before it, which gives none."""

from dataclasses import dataclass
from typing import Literal, Self

#: Why a person does something on a screen that the assistant does not, and nothing else is a reason: it handles a
#: password, a PIN or a key; it is health data; it is the platform's own task or a public door with no session; it
#: empties the business; it carries an identity document.
REASONS = ("secret", "health", "system", "empties_business", "identity_document")
Reason = Literal["secret", "health", "system", "empties_business", "identity_document"]


@dataclass(frozen=True)
class Hidden:
    """What a screen does and the assistant does not (``reason``, of ``REASONS``). It still says its ``risk``: an
    automation never runs alone what is ``high``, tool or not. Falsy, as ``INTERNAL`` is: nothing for the assistant."""

    reason: Reason
    risk: Literal["normal", "high"] = "normal"

    def __bool__(self) -> bool:
        return False


class Internal:
    """What is not an assistant tool: the platform's reactions, scheduled tasks and doors, a screen's own reads, a file.
    One instance, ``INTERNAL``; falsy, as no declaration is, so ``op.ai or {}`` reads it as nothing for the assistant."""

    _instance: Internal | None = None

    def __new__(cls) -> Self:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "INTERNAL"

    def __bool__(self) -> bool:
        return False

    def __reduce__(self) -> str:
        return "INTERNAL"


INTERNAL = Internal()
