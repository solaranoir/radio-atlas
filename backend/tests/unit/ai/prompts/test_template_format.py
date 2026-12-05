"""The template file format (Story 3.1). Loading and rendering are Story 3.2."""

import tomllib
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.ai.prompts.models import PromptTemplate, TemplateRef, placeholders

EXAMPLE = Path(__file__).parent / "fixtures" / "qso_story_example" / "v1.toml"


def example(**overrides: Any) -> dict[str, Any]:
    data = tomllib.loads(EXAMPLE.read_text())
    data.update(overrides)
    return data


def test_the_example_file_is_a_valid_template() -> None:
    template = PromptTemplate.model_validate(example())

    assert str(template.ref) == "qso_story_example@1"
    assert list(template.variables) == ["band", "start", "evidence", "visitor_note"]
    assert template.variables["visitor_note"].type == "data"
    assert template.output.format == "json"
    assert template.output.json_schema is not None
    assert template.output.json_schema["required"] == ["story", "citations"]
    assert template.model.max_tokens == 1500 and template.model.model is None


def test_the_content_hash_covers_every_field() -> None:
    template = PromptTemplate.model_validate(example())
    same = PromptTemplate.model_validate(example())
    reworded = PromptTemplate.model_validate(example(system=example()["system"] + " "))

    assert template.content_hash() == same.content_hash()
    assert len(template.content_hash()) == 64
    assert reworded.content_hash() != template.content_hash()


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("Explain {{ band }} at {{start}}.", ["band", "start"]),
        ("No placeholders, braces { } are fine.", []),
        ("Twice: {{ band }} and {{ band }}.", ["band", "band"]),
    ],
)
def test_placeholders(text: str, names: list[str]) -> None:
    assert placeholders(text) == names


@pytest.mark.parametrize(
    "text",
    ["{{ band | upper }}", "{{ Band }}", "{{ band.name }}", "{{ band }", "band }}"],
)
def test_malformed_placeholders_are_rejected(text: str) -> None:
    with pytest.raises(ValueError, match="malformed"):
        placeholders(text)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"system": "Hello {{ band }}"}, "system prompt must not contain placeholders"),
        (
            {"user": "Explain {{ band }} {{ mode }} {{ start }} {{ evidence }} {{ visitor_note }}"},
            "undeclared variables: mode",
        ),
        (
            {"user": "Explain {{ band }} {{ start }} {{ evidence }}"},
            "unused variables: visitor_note",
        ),
        ({"version": 2}, "must say what changed"),
        ({"id": "QSO-story"}, "should match pattern"),
        ({"version": 0}, "greater than or equal to 1"),
        ({"temperature": 0.2}, "Extra inputs"),
        ({"model": {"max_tokens": 0}}, "greater than 0"),
        ({"model": {"max_tokens": 1000, "effort": "high"}}, "Extra inputs"),
        ({"output": {"format": "json"}}, "schema is required"),
        ({"output": {"format": "text", "schema": {"type": "object"}}}, "schema is required"),
    ],
)
def test_invalid_templates_are_rejected(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        PromptTemplate.model_validate(example(**overrides))


@pytest.mark.parametrize(
    ("variable", "message"),
    [
        ({"type": "data", "description": "untrusted"}, "need a max_length"),
        ({"type": "integer", "description": "n", "max_length": 3}, "only to text and data"),
        ({"type": "html", "description": "n"}, "Input should be"),
        ({"type": "text", "description": ""}, "at least 1 character"),
    ],
)
def test_invalid_variables_are_rejected(variable: dict[str, Any], message: str) -> None:
    data = example()
    data["variables"] = {**data["variables"], "band": variable}

    with pytest.raises(ValidationError, match=message):
        PromptTemplate.model_validate(data)


def test_a_later_version_records_its_changes() -> None:
    template = PromptTemplate.model_validate(
        example(version=2, changes="Ask for one citation per sentence.")
    )

    assert str(template.ref) == "qso_story_example@2"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("qso_story@2", ("qso_story", 2)), ("forecast_note@10", ("forecast_note", 10))],
)
def test_template_refs(value: str, expected: tuple[str, int]) -> None:
    ref = TemplateRef.parse(value)

    assert (ref.id, ref.version) == expected
    assert str(ref) == value


@pytest.mark.parametrize("value", ["qso_story", "qso_story@", "qso_story@v2", "@2", "QSO@1"])
def test_bad_template_refs(value: str) -> None:
    with pytest.raises(ValueError):
        TemplateRef.parse(value)
