"""Pydantic's own message of a refused datum never reaches a person.

Pydantic writes its messages in English whatever the person's language, and a validator's own text comes prefixed with
«Value error, ». A screen that reads a query through ``/api/live`` showed «Value error, La fecha de fin no puede ser
anterior a la de inicio.» because the subscription copied that message as it came. ``live.ninja.field_message`` is the
one place that turns a pydantic error into what a person reads, in their language; reading the ``msg`` of an error
anywhere else is a second road to the screen.

The assistant's tool result is the one other reader: the model, not a person, hears it, and pydantic's words carry what
it needs to correct its call (the values a closed list takes).
"""

import ast
from pathlib import Path

LIVE = Path(__file__).resolve().parent.parent / "live"

#: The key of a pydantic error that holds its English message.
MESSAGE_KEY = "msg"

#: The functions allowed to read it: (file under ``live/``, function).
READERS = {
    ("ninja.py", "field_message"),
    ("assistant/running.py", "_validated"),
}


def _is_message_key(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value == MESSAGE_KEY


def _reads_message(node: ast.AST) -> bool:
    if isinstance(node, ast.Subscript):
        return _is_message_key(node.slice)
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and bool(node.args)
        and _is_message_key(node.args[0])
    )


def message_reads(source: str) -> list[tuple[int, str]]:
    """Each read of a pydantic error's message in ``source`` (``error["msg"]``, ``error.get("msg")``): its line and
    the function it is in (empty at module level)."""
    found: list[tuple[int, str]] = []

    def visit(node: ast.AST, function: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            function = node.name
        if _reads_message(node):
            found.append((node.lineno, function))
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(ast.parse(source), "")
    return sorted(found)


def test_the_check_catches_every_way_of_reading_pydantic_s_own_message():
    by_key = 'fields = {error["loc"][0]: error["msg"] for error in invalid.errors()}\n'
    by_get = "def reason(first):\n    return first.get('msg', '')\n"
    in_a_sentence = 'problem = f"{where}: {first[\'msg\']}"\n'
    assert message_reads(by_key) == [(1, "")]
    assert message_reads(by_get) == [(2, "reason")]
    assert message_reads(in_a_sentence) == [(1, "")]


def test_the_check_lets_the_translated_message_and_other_keys_through():
    translated = "from live.ninja import field_message\n\nreason = field_message(invalid.errors()[0])\n"
    other_keys = 'where = error["loc"]\nkind = error.get("type")\nmsg = "a name, not a key"\n'
    assert message_reads(translated) == []
    assert message_reads(other_keys) == []


def test_no_code_of_live_reads_pydantic_s_own_message_but_its_readers():
    offenses = [
        f"live/{relative}:{line}"
        for path in sorted(LIVE.rglob("*.py"))
        if "migrations" not in path.parts
        for relative in [path.relative_to(LIVE).as_posix()]
        for line, function in message_reads(path.read_text())
        if (relative, function) not in READERS
    ]
    assert offenses == [], "say why a datum is refused with live.ninja.field_message:\n" + "\n".join(offenses)
