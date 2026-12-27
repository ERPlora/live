"""What the model hears of a write whose card the person answered without a yes (``live.assistant.declined``): nothing
ran, and why — their no on a card that is closed, «Cancel all», or a dangerous write that names no record."""

import json
from dataclasses import dataclass

from live import assistant


@dataclass(frozen=True)
class Decision:
    accepted: bool = True
    typed: str = ""
    stop: bool = False


def card(*, word: str = "", blocked: bool = False) -> dict:
    return {"confirm_word": word, "blocked": blocked}


def heard(outcome: assistant.ToolOutcome) -> tuple[str, dict]:
    return outcome.outcome, json.loads(outcome.content)["error"]


def test_a_cancel_is_the_persons_no_on_this_calls_card_alone():
    """«Not confirmed by the person» read as a yes that never arrived, or as a card still waiting to be confirmed; and a
    bare «nothing was done» as a no to the whole request: after a yes to a menu and to its course and a no to the
    course's choices, the model said the course had not been added either."""
    outcome, error = heard(assistant.declined(card(), Decision(accepted=False)))

    assert (outcome, error["code"]) == ("cancelled", "base.assistant_not_confirmed")
    assert error["message"] == (
        "The person said no on this call's card, and the card is closed: this call did nothing. What the calls before "
        "it did is done and stays done. Say this was not done because they said no, and do not tell them to confirm it."
    )


def test_the_word_of_a_dangerous_card_typed_wrong_is_a_no_as_well():
    no = assistant.declined(card(), Decision(accepted=False))

    assert assistant.declined(card(word="CONFIRM"), Decision(typed="CONFIRMA")) == no


def test_a_yes_leaves_nothing_undone():
    assert assistant.declined(card(), Decision()) is None
    assert assistant.declined(card(word="CONFIRM"), Decision(typed=" confirm ")) is None


def test_cancel_all_stops_the_request():
    outcome, error = heard(assistant.declined(card(), Decision(accepted=False, stop=True)))

    assert (outcome, error["code"]) == ("cancelled", "base.assistant_stopped")
    assert "The person stopped this request" in error["message"]
    assert "nothing more was done" in error["message"]
    assert assistant.declined(card(), Decision(stop=True)) == assistant.stopped()


def test_a_dangerous_write_that_names_no_record_is_not_done_from_the_chat_whatever_the_answer():
    for decision in (Decision(typed="CONFIRM"), Decision(accepted=False), Decision(stop=True)):
        outcome, error = heard(assistant.declined(card(word="CONFIRM", blocked=True), decision))
        assert (outcome, error["code"]) == ("cancelled", "base.assistant_not_from_chat")
        assert "cannot be done from the chat" in error["message"]
        assert "nothing was done" in error["message"]
        assert "Say where it is done" in error["message"]


def test_a_refusal_goes_in_the_envelope_of_an_operations_error():
    told = assistant.refusal("refused", "not_available", "Not here.")

    assert (told.outcome, told.code) == ("refused", "not_available")
    assert json.loads(told.content) == {"error": {"code": "not_available", "message": "Not here."}}
