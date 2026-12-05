"""The rule that closes every assistant's instructions (``live.assistant.language_rule``): everything the model writes
in the person's language, also the sentence it writes before or between its tools, which otherwise follows the English
of the instructions and results it has just read; and its whole answer in its last message, the one that calls no tool."""

from live import assistant


def test_in_spanish_everything_it_writes_is_in_spanish_and_what_it_reads_in_english_is_told_in_spanish():
    rule = assistant.language_rule("es")

    assert rule.startswith("- Write everything you say in Spanish, also what you say before or between your tools")
    assert "These instructions, your tools and their results are in English: tell what they say in Spanish" in rule
    assert "with no word of another language or alphabet" in rule


def test_in_english_there_is_nothing_in_another_language_to_tell():
    rule = assistant.language_rule("en")

    assert rule.startswith("- Write everything you say in English, also what you say before or between your tools")
    assert "with no word of another language or alphabet" in rule
    assert "tell what they say" not in rule


def test_a_language_django_does_not_know_is_named_by_its_code():
    assert assistant.language_name("es") == "Spanish"
    assert assistant.language_name("xx") == "xx"
    assert assistant.language_rule("xx").startswith("- Write everything you say in xx,")


def test_only_its_last_message_reaches_the_person_so_the_whole_answer_goes_there():
    """The panel shows as the answer only the model's last message: what it writes beside a tool it asks for leaves."""
    for language in ("es", "en"):
        rule = assistant.language_rule(language)

        assert rule.endswith(" Only your last message, the one that calls no tool, reaches the person: write your whole answer there.")
