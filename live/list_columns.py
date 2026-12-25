"""Which columns of a list's PDF keep their words in one piece.

A column whose words can be cut anywhere gives way until a number reads in two lines while a long text beside it has
room to spare. One whose words are never cut takes the room of its longest word, and enough of them push the table out
of the page, where nothing is printed. So the room of the page is shared out: every column gets that of its header, and
those with the shortest words keep them whole while there is room left. The words of the others are cut where needed.
What a text takes is what it prints in, measured in the list's own font (``live.pdf.character_widths``): a count of its
characters would give a column of capitals and digits the room of one of narrow letters."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

#: The room between the margins of an A4 page, in millimetres (live/list_file.css).
PORTRAIT_ROOM, LANDSCAPE_ROOM = 186, 273
#: The space at both sides of a cell, in millimetres.
SIDES = 3

Width = Callable[[str], float]


@dataclass(frozen=True)
class Printed:
    """A cell, or a column's header, as it is printed: a ``figure`` is never split, and a ``moment`` is not split at
    its spaces while its column keeps its words whole."""

    text: str
    figure: bool = False
    moment: bool = False

    @property
    def shown(self) -> str:
        """Its text as a page prints it, its spaces joined into one."""
        return " ".join(self.text.split())

    def wanted(self, width: Width) -> float:
        """The room it needs side by side to be read in one piece."""
        if self.figure or self.moment:
            return width(self.shown)
        return max(map(width, self.text.split()), default=0)

    def look(self, *, whole: bool) -> str:
        """Its class in live/list_file.css, in a column that keeps its words ``whole`` or not."""
        if self.figure:
            return "num"
        if not whole:
            return ""
        return "line" if self.moment else "whole"


def kept_whole(
    headers: Sequence[Printed], rows: Sequence[Sequence[Printed]], *, landscape: bool, width: Width
) -> list[bool]:
    """Whether each column keeps its words whole, with ``width`` the millimetres a text prints in. The room of its
    header and of its figures, never cut, it always has."""
    columns = [[row[at] for row in rows] for at in range(len(headers))]
    least = [
        max([header.wanted(width), *(cell.wanted(width) for cell in cells if cell.figure)])
        for header, cells in zip(headers, columns, strict=True)
    ]
    wanted = [
        max([taken, *(cell.wanted(width) for cell in cells)]) for taken, cells in zip(least, columns, strict=True)
    ]
    left = (LANDSCAPE_ROOM if landscape else PORTRAIT_ROOM) - SIDES * len(headers) - sum(least)
    whole = [False] * len(headers)
    for at in sorted(range(len(headers)), key=wanted.__getitem__):
        left -= wanted[at] - least[at]
        if left < 0:
            break
        whole[at] = True
    return whole
