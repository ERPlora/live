"""``Hidden``: how an operation with a screen says it is no tool of the assistant, always with its reason."""

from dataclasses import dataclass
from typing import Literal

#: Why a person does something on a screen that the assistant does not, and nothing else is a reason: it handles a
#: password, a PIN or a key; it is health data; it is the platform's own task or a public door with no session; it
#: empties the business; it carries an identity document.
REASONS = ("secret", "health", "system", "empties_business", "identity_document")


@dataclass(frozen=True)
class Hidden:
    """What a screen does and the assistant does not (``reason``, of ``REASONS``). It still says its ``risk``: an
    automation never runs alone what is ``high``, tool or not. Falsy, as ``INTERNAL`` is: nothing for the assistant."""

    reason: Literal["secret", "health", "system", "empties_business", "identity_document"]
    risk: Literal["normal", "high"] = "normal"

    def __bool__(self) -> bool:
        return False
