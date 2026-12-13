"""A required value left empty says it is required, whatever kind of value it is: never the words of a length rule."""

from typing import Annotated

import pytest
from django.utils import translation
from pydantic import BaseModel, Field, SecretBytes, SecretStr, ValidationError

from live.ninja import field_message


class Required(BaseModel):
    text: Annotated[str, Field(min_length=1)] = "x"
    password: Annotated[SecretStr, Field(min_length=1)] = SecretStr("x")
    raw: Annotated[bytes, Field(min_length=1)] = b"x"
    sealed: Annotated[SecretBytes, Field(min_length=1)] = SecretBytes(b"x")
    items: Annotated[list[int], Field(min_length=1)] = [1]
    unique: Annotated[set[int], Field(min_length=1)] = {1}
    pairs: Annotated[dict[str, int], Field(min_length=1)] = {"a": 1}
    two: Annotated[list[int], Field(min_length=2)] = [1, 2]


def refusal(field: str, value: object) -> dict:
    with pytest.raises(ValidationError) as refused:
        Required.model_validate({field: value})
    [error] = refused.value.errors()
    return error


@pytest.mark.parametrize(
    ("field", "empty"),
    [
        ("text", ""),
        ("password", ""),
        ("raw", b""),
        ("sealed", b""),
        ("items", []),
        ("unique", []),
        ("pairs", {}),
    ],
)
def test_an_empty_required_value_of_any_kind_says_it_is_required(field, empty):
    error = refusal(field, empty)
    with translation.override("en"):
        english = field_message(error)
    with translation.override("es"):
        spanish = field_message(error)
    assert (english, spanish) == ("This field is required.", "Este campo es obligatorio.")


def test_a_minimum_above_one_keeps_saying_how_many():
    with translation.override("en"):
        assert field_message(refusal("two", [1])) == "Ensure this value has at least 2 items."
