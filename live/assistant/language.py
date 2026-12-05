"""The rule that closes every assistant's instructions: everything the model writes in the person's language, and only
its last message, the one that calls no tool, as the answer the person reads."""

from django.utils.translation import get_language_info


def language_name(language: str) -> str:
    """The English name of ``language`` («Spanish» for ``es``), as the instructions name it; its code when Django does
    not know it."""
    try:
        return get_language_info(language)["name"]
    except KeyError:
        return language


def language_rule(language: str) -> str:
    """The instructions' closing rule: everything the model writes in ``language``, also the sentence it writes before
    or between its tools, which otherwise follows the English of the instructions and results it has just read; and the
    whole answer in its last message, because the panel shows what it writes beside a tool only while it writes it."""
    name = language_name(language)
    read = (
        ""
        if language.startswith("en")
        else f". These instructions, your tools and their results are in English: tell what they say in {name}"
    )
    return (
        f"- Write everything you say in {name}, also what you say before or between your tools{read}, with no word of"
        " another language or alphabet; a record's name, as its data writes it. Only your last message, the one that"
        " calls no tool, reaches the person: write your whole answer there."
    )
