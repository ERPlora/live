"""The search of the tools a turn did not offer. A turn offers only the tools its words name best (``relevant``), so a
project gives its model, last in every turn, a search tool of its own: an operation whose input takes the task as
``query`` and whose answer is what ``found`` finds. The model searches for the task it lacks a tool for, and the next
round of the same request offers what it found (``offered``, with what the model ``searched`` for), beside the tools it
has already ``called``.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from pydantic import ValidationError

from live.assistant.ranking import relevant
from live.assistant.tools import operation_of, tool_name
from live.operations import Operation

#: The tools a search finds at most.
FOUND = 10


@dataclass(frozen=True)
class ToolSearch:
    """A project's search of the tools a turn did not offer: its operation (``op``), the places a turn gives the person's
    tools before it, and the tools the model has ``called`` in the request, in order, which what it finds never takes
    out."""

    op: Operation
    places: int
    called: Iterable[str] = ()


def found(tools: dict[str, Operation], query: str, language: str, **ranking) -> list[Operation]:
    """The tools of ``tools`` that do the task ``query`` describes, best first, at most ``FOUND``: ranked as a turn
    ranks the person's words (``ranking``: what ``relevant`` takes), without what every turn offers anyway (its
    ``always``)."""
    always = set(ranking.get("always", ()))
    ranked = relevant(tools, [query], language, **{**ranking, "always": ()})
    return [op for op in ranked if op.name not in always][:FOUND]


def offered(
    tools: dict[str, Operation],
    texts: Iterable[str],
    language: str,
    *,
    search: ToolSearch,
    searched: Iterable[str] = (),
    **ranking,
) -> list[Operation]:
    """The tools of what ``texts`` ask, best first, in the ``places`` of the project's ``search`` (``relevant``, as
    ``ranking`` says), and its search last: it never ranks, so no tool loses its place to it. What the model
    ``searched`` for goes right after ``always``, the latest search first, so the tool it found is never left out.
    What a search finds is offered besides the tools the words offered, never in their place: the model often searches
    for the list that finds what to change before it calls the change the words brought, so the places can grow to
    twice as many. Nor does it take out the tools the model has called (``search.called``), which it may have to call
    again: the latest ones, in half the places at most, so what it found always has room. They keep the order they had,
    so calling a tool that was offered changes nothing of what is offered, and the provider's cache still holds."""
    always = set(ranking.get("always", ()))
    ranked = relevant(tools, texts, language, **ranking)
    searches = [op for query in reversed(list(searched)) for op in found(tools, query, language, **ranking)]
    first = [op for op in ranked if op.name in always]
    every = {op.name: op for op in [*first, *searches, *ranked]}
    words = {op.name for op in ranked[: search.places]}
    in_use = [name for name in search.called if name in tools and name not in always | words] if searches else []
    latest = list(dict.fromkeys(reversed(in_use)))[: search.places // 2]
    kept = words | set(list(dict.fromkeys([*(op.name for op in first), *latest, *every]))[: search.places])
    every |= {name: tools[name] for name in in_use if name in kept}
    return [*(op for name, op in every.items() if name in kept), search.op]


def called(messages: Iterable[dict], tools: dict[str, Operation]) -> list[str]:
    """The tools among ``tools`` the model called in ``messages``, by their operation's name, in order."""
    calls = (operation_of(name, tools) for name, _ in _calls(messages))
    return [op.name for op in calls if op is not None]


def searched(messages: Iterable[dict], search: Operation) -> list[str]:
    """The tasks the model searched for with ``search`` in ``messages``, in order: the ``query`` its input takes. A call
    whose arguments that input refuses searched nothing."""
    queries = []
    for name, arguments in _calls(messages):
        if name != tool_name(search.name):
            continue
        try:
            queries.append(search.input.model_validate_json(arguments).query)
        except ValidationError:
            continue
    return queries


def _calls(messages: Iterable[dict]) -> Iterator[tuple[str, str]]:
    """Each call of the model to a tool in ``messages``: the tool's name and its arguments, as the model wrote them; what
    the browser kept in another shape is no call."""
    for message in messages:
        calls = message.get("tool_calls") if message.get("role") == "assistant" else None
        for call in calls if isinstance(calls, list) else ():
            function = call.get("function") if isinstance(call, dict) else None
            if isinstance(function, dict):
                yield str(function.get("name")), str(function.get("arguments") or "{}")
