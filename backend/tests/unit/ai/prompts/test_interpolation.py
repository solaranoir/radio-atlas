"""Placeholder substitution edge cases (Story 3.4)."""

import tomllib
from pathlib import Path
from typing import Any

import pytest

from app.ai.prompts.models import PromptTemplate, placeholders
from app.ai.prompts.rendering import render

EXAMPLE = Path(__file__).parent / "fixtures" / "qso_story_example" / "v1.toml"


def template(user: str, variables: dict[str, dict[str, Any]]) -> PromptTemplate:
    data = tomllib.loads(EXAMPLE.read_text())
    data.update(user=user, variables=variables, output={"format": "text"})
    return PromptTemplate.model_validate(data)


TEXT = {"type": "text", "description": "Some text."}
DATA = {"type": "data", "description": "Outside text.", "max_length": 500}


def user_text(user: str, values: dict[str, object], variables: Any = None) -> str:
    names = variables or {name: TEXT for name in values}
    return render(template(user, names), values).request.messages[0].content


@pytest.mark.parametrize(
    ("user", "expected"),
    [
        ("{{a}}{{b}}", "AB"),
        ("{{ a }} and {{a}} again", "A and A again"),
        ("{{  a  }}!", "A!"),
        ("[{{ a }}]({{ b }})", "[A](B)"),
        ("Single braces {stay} {{ a }}", "Single braces {stay} A"),
    ],
)
def test_placement(user: str, expected: str) -> None:
    variables = {name: TEXT for name in placeholders(user)}
    values = {"a": "A", "b": "B"}

    assert (
        user_text(user, {k: v for k, v in values.items() if k in variables}, variables) == expected
    )


@pytest.mark.parametrize(
    "value",
    [
        r"\1 \g<0> \n $1",  # Regex replacement syntax is inserted literally.
        "Línea 1\nLínea 2 — 東京 📡",
        "{{ b }}",
        "}} {{",
    ],
)
def test_values_are_inserted_literally(value: str) -> None:
    assert user_text("Say: {{ a }}", {"a": value}) == f"Say: {value}"


def test_data_keeps_newlines_and_quotes_inside_its_fence() -> None:
    content = user_text("Note: {{ note }}", {"note": "Line \"one\"\nLine 'two'"}, {"note": DATA})

    assert content == 'Note: <data name="note">Line "one"\nLine \'two\'</data>'


def test_surrounding_whitespace_is_trimmed_but_inner_layout_kept() -> None:
    content = user_text("\n\n  {{ a }}\n\n  indented\n\n", {"a": "A"})

    assert content == "A\n\n  indented"


def test_a_value_at_its_length_limit_is_accepted() -> None:
    variables = {"a": {**TEXT, "max_length": 3}}

    assert user_text("{{ a }}", {"a": "abc"}, variables) == "abc"


def test_empty_strings_are_values_not_missing() -> None:
    variables = {"a": {**TEXT, "required": False}}

    assert user_text("[{{ a }}]", {"a": ""}, variables) == "[]"
    assert user_text("[{{ a }}]", {}, variables) == "[(none)]"
