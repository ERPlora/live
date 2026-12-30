"""The search of the tools a turn did not offer (``live.assistant.found``, ``offered``, ``searched`` and ``called``): a
turn offers only the tools its words name best, so the project gives its model a search of the rest, last in every turn;
the model searches for the task it lacks a tool for, and the next round of the same request offers what it found beside
the tools the model has already called.

The Hub's assistant and the panel of erplora.com use the same search, each with its own search tool and its own words.
"""

import json

from ninja import Schema
from pydantic import Field

from live import assistant
from live.operations import AI, Operation
from tests.assistant_catalogue import CATALOGUE


class FindIn(Schema):
    query: str = Field(min_length=1)


class FoundOut(Schema):
    tools: list[dict]


SEARCH = Operation(
    name="testapp.assistant.find_tools",
    kind="query",
    permission="testapp.view",
    input=FindIn,
    output=FoundOut,
    expose_api=False,
    ai=AI(description="Finds the tools for a task."),
    fn=lambda ctx, data: {"tools": []},
    database=False,
)
ALWAYS = ("customer.customer.list",)


def names(tools: list[Operation]) -> list[str]:
    return [op.name for op in tools]


def found(query: str, language: str = "en", **ranking) -> list[str]:
    return names(assistant.found(CATALOGUE, query, language, **ranking))


def offered(*said: str, searched=(), called=(), places: int = 5, language: str = "en", tools=CATALOGUE) -> list[str]:
    search = assistant.ToolSearch(SEARCH, places, called=called)
    return names(assistant.offered(tools, list(said), language, search=search, searched=searched, always=ALWAYS))


def model_asked(*calls: tuple[str, str]) -> dict:
    """The model's message asking for ``calls`` (tool name → its arguments), as the browser keeps it."""
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {"id": f"c{at}", "type": "function", "function": {"name": name, "arguments": arguments}}
            for at, (name, arguments) in enumerate(calls)
        ],
    }


def search_for(task: str) -> tuple[str, str]:
    return assistant.tool_name(SEARCH.name), json.dumps({"query": task})


def no_calls_of_the_model(name: str, arguments: str) -> list[dict]:
    """Messages that hold no call of the model: the person's message carrying a call to the tool ``name`` with
    ``arguments``, and the model's messages whose calls the browser kept in another shape or that ask for none."""
    call = {"id": "c0", "type": "function", "function": {"name": name, "arguments": arguments}}
    return [
        {"role": "user", "content": "x", "tool_calls": [call]},
        {"role": "assistant", "content": "", "tool_calls": "not a list"},
        {"role": "assistant", "content": "", "tool_calls": ["not a call", {"function": "not a dict"}]},
        {"role": "assistant", "content": "Hello."},
    ]


class TestFound:
    def test_a_search_finds_the_tools_of_the_task_best_first(self):
        assert found("create a reservation")[0] == "reservation.reservation.create"

    def test_it_finds_ten_tools_at_most(self):
        assert assistant.FOUND == 10
        assert len(found("create a thing")) == assistant.FOUND

    def test_it_never_finds_what_every_turn_already_offers(self):
        assert "customer.customer.list" in found("list the customers")
        assert "customer.customer.list" not in found("list the customers", always=ALWAYS)

    def test_what_names_no_tool_finds_nothing(self):
        assert found("hello") == []


class TestOffered:
    def test_the_search_is_offered_last_and_takes_no_place_from_the_tools(self):
        ranked = names(assistant.relevant(CATALOGUE, ["list the tables"], "en", always=ALWAYS))
        assert len(ranked) > 5  # positive control: the words name more tools than fit
        assert offered("list the tables") == [*ranked[:5], SEARCH.name]

    def test_a_turn_whose_words_name_nothing_still_offers_the_search(self):
        assert offered("hello") == [*ALWAYS, SEARCH.name]

    def test_what_the_model_searched_for_goes_right_after_what_is_always_at_hand(self):
        task = "create a reservation"
        got = offered("list the tables", searched=[task])
        searched = found(task, always=ALWAYS)
        assert 0 < len(ALWAYS) + len(searched) < 5  # what was found fits, with room left for the words
        assert got[: len(ALWAYS) + len(searched)] == [*ALWAYS, *searched]
        assert set(offered("list the tables")) <= set(got)
        assert got[-1] == SEARCH.name

    def test_the_latest_search_is_offered_first(self):
        got = offered("hello", searched=["list the customers", "create a product"], places=2)
        assert got == [*ALWAYS, "inventory.product.create", SEARCH.name]

    def test_a_tool_both_named_and_found_is_offered_once(self):
        got = offered("create a reservation", searched=["create a reservation"])
        assert got.count("reservation.reservation.create") == 1


class TestOfferedToolsStay:
    """The person asked for a change and the turn offered its tool; the model searched first for the list that finds
    what to change, and what the search found took the places of that change: it was not offered any more, and the
    model answered that it had no way to do it."""

    SAID = "create a reservation"
    WRITE = "reservation.reservation.create"
    TASK = "list the products"
    #: What a model searches for when its turn lacks a tool: a list, a write, the help, a task no tool does.
    TASKS = ("list the products", "create a product", "list the customers", "charge a sale", "hello")

    def test_a_search_keeps_the_tool_the_words_offered(self):
        assert self.WRITE in offered(self.SAID)
        got = offered(self.SAID, searched=[self.TASK])
        assert self.WRITE in got
        assert found(self.TASK, always=ALWAYS)[0] in got
        assert got[0] == ALWAYS[0]
        assert got[-1] == SEARCH.name

    def test_whatever_the_model_searches_for_every_tool_the_words_offered_stays(self):
        """The class: any phrase, any search. Each tool's own description names it and many more, as a long request
        does, so its words fill the places."""
        full = 0
        for op in CATALOGUE.values():
            said = op.ai.description
            before = offered(said)
            full += len(before) == 5 + 1
            for task in self.TASKS:
                assert set(before) <= set(offered(said, searched=[task])), (said, task)
        assert full > len(CATALOGUE) // 2  # positive control: most fill every place a search could take

    def test_what_a_search_adds_takes_the_places_once_more_at_most(self):
        every = [name for name in CATALOGUE if name not in ALWAYS]
        for searched in ([self.TASK], list(self.TASKS)):
            for called in ((), every[:3], every):
                assert len(offered(self.SAID, searched=searched, called=called)) <= 2 * 5 + 1


class TestCalledToolsStay:
    """The model searched for a change and called it, was refused for a name it does not know and searched for that
    name's list: the change it has to ask for again was pushed out by what the second search found, and it went on with
    other tools."""

    SAID = "hello"
    FIRST = "create a reservation"
    CALLED = "reservation.reservation.create"
    TASK = "list the products"
    SEARCHED = (FIRST, TASK)

    def test_a_search_keeps_the_tool_the_model_had_called(self):
        assert self.CALLED in offered(self.SAID, searched=[self.FIRST])
        assert self.CALLED not in offered(self.SAID, searched=self.SEARCHED)  # positive control: the search pushes it out
        got = offered(self.SAID, searched=self.SEARCHED, called=[self.CALLED])
        assert self.CALLED in got
        assert found(self.TASK, always=ALWAYS)[0] in got
        assert got[0] == ALWAYS[0]
        assert got[-1] == SEARCH.name

    def test_what_stays_takes_no_place_more(self):
        every = [name for name in CATALOGUE if name not in ALWAYS]
        for called in (every[:1], every[:3], every):
            assert len(offered(self.SAID, searched=self.SEARCHED, called=called)) == 5 + 1

    def test_without_a_search_the_words_alone_say_what_is_offered(self):
        assert self.CALLED not in offered(self.TASK)
        assert offered(self.TASK, called=[self.CALLED]) == offered(self.TASK)

    def test_calling_a_tool_already_offered_changes_nothing_of_what_is_offered(self):
        """The tools travel first in each call to the model, so another order would cost reading them all again."""
        for said in (self.SAID, "list the tables"):  # a tool the words offered too
            for earlier in ((), (self.CALLED,)):
                before = offered(said, searched=self.SEARCHED, called=earlier, places=8)
                for name in before[:-1]:
                    assert offered(said, searched=self.SEARCHED, called=[*earlier, name], places=8) == before, name
                    assert offered(said, searched=self.SEARCHED, called=[name, *earlier], places=8) == before, name

    def test_the_called_ones_take_half_the_places_at_most_the_latest_first(self):
        """However many tools a long request used, what the model has just searched for is offered."""
        searched = found(self.TASK, always=ALWAYS)
        called = [name for name in CATALOGUE if name not in (*ALWAYS, *searched)][:6]
        assert len(called) == 6
        got = offered("hello", searched=[self.TASK], called=called, places=6)
        assert [name for name in called if name in got] == called[-3:]
        assert [name for name in got if name in searched] == searched[:2]

    def test_a_tool_called_twice_takes_one_place(self):
        called = ["table.table.list", "customer.customer.create"]
        got = offered("hello", searched=[self.TASK], called=[*called, *[called[1]] * 5], places=8)
        assert set(called) <= set(got)
        assert offered("hello", searched=[self.TASK], called=[*called, called[0]], places=8) == got

    def test_what_is_always_at_hand_takes_no_place_of_the_called_ones(self):
        got = offered(self.SAID, searched=self.SEARCHED, called=[self.CALLED, *ALWAYS], places=3)
        assert self.CALLED in got

    def test_a_tool_the_person_no_longer_holds_does_not_come_back(self):
        held = {name: op for name, op in CATALOGUE.items() if name != self.CALLED}
        assert self.CALLED not in offered(self.SAID, searched=self.SEARCHED, called=[self.CALLED], tools=held)


class TestCalled:
    def test_it_reads_the_tools_the_model_called_in_order(self):
        messages = [
            {"role": "user", "content": "Put Ana at table 4"},
            model_asked(("customer__customer__list", "{}"), ("table__table__list", "{}")),
            {"role": "tool", "tool_call_id": "c0", "content": "{}"},
            model_asked(("reservation__reservation__create", '{"name": "Ana"}')),
        ]
        assert assistant.called(messages, CATALOGUE) == [
            "customer.customer.list", "table.table.list", "reservation.reservation.create",
        ]

    def test_only_the_tools_the_person_holds_count(self):
        """The search is none of them, nor is a tool the model made up or one they may not use any more."""
        held = {name: op for name, op in CATALOGUE.items() if name != "table.table.list"}
        messages = [model_asked(search_for("list the tables"), ("made__up__tool", "{}"), ("table__table__list", "{}"))]
        assert assistant.called(messages, held) == []

    def test_only_the_models_calls_count(self):
        assert assistant.called(no_calls_of_the_model("table__table__list", "{}"), CATALOGUE) == []


class TestSearched:
    def test_it_reads_the_tasks_the_model_searched_for_in_order(self):
        messages = [
            {"role": "user", "content": "The tonic water is new"},
            model_asked(search_for("create a product")),
            {"role": "tool", "tool_call_id": "c0", "content": "{}"},
            model_asked(("base__docs__search", json.dumps({"query": "how do I add a category?"})),
                        search_for("list the categories")),
        ]
        assert assistant.searched(messages, SEARCH) == ["create a product", "list the categories"]

    def test_a_search_its_input_refuses_searched_nothing(self):
        name = assistant.tool_name(SEARCH.name)
        messages = [
            model_asked((name, "list the products")),
            model_asked((name, json.dumps({"query": ""}))),
            model_asked((name, json.dumps({"task": "list the products"}))),
            model_asked((name, "")),
        ]
        assert assistant.searched(messages, SEARCH) == []
        # The search the model writes well after them still counts.
        assert assistant.searched([*messages, model_asked(search_for("list the products"))], SEARCH) == ["list the products"]

    def test_only_the_models_calls_count(self):
        messages = no_calls_of_the_model(assistant.tool_name(SEARCH.name), json.dumps({"query": "x"}))
        assert assistant.searched(messages, SEARCH) == []

