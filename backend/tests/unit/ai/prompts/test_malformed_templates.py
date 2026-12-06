"""Template files that must fail to load, each with a useful message (Story 3.4)."""

from pathlib import Path

import pytest

from app.ai.prompts.library import PromptLibraryError, load_template

EXAMPLE = Path(__file__).parent / "fixtures" / "qso_story_example" / "v1.toml"


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "qso_story_example" / "v1.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def edited(old: str, new: str) -> str:
    text = EXAMPLE.read_text()
    assert old in text
    return text.replace(old, new, 1)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "Field required"),
        ("id = ", "Invalid value"),
        (edited("version = 1", "version = 1\nversion = 2"), "Cannot overwrite a value"),
        (edited("version = 1", 'version = "one"'), "valid integer"),
        (edited("max_tokens = 1500", "max_tokens = 50000"), "less than or equal to 32000"),
        (edited("max_tokens = 1500", 'max_tokens = 1500\nstop_sequences = "END"'), "valid tuple"),
        (edited("created = 2026-12-05", 'created = "last week"'), "valid date"),
        (edited('purpose = "qso_story"', f'purpose = "{"x" * 65}"'), "at most 64 characters"),
        (
            edited(
                '[variables.band]\ntype = "text"',
                '[variables.band]\ntype = "text"\ndefault = "20m"',
            ),
            "Extra inputs",
        ),
        (edited("[variables.band]", "[variables.Band]"), "variable name 'Band'"),
        (edited('format = "json"', 'format = "yaml"'), "'text' or 'json'"),
        (edited("{{ band }}", "{{ band }"), "malformed placeholder"),
        (edited("{{ start }}", "{% start %}"), "unused variables: start"),
        (edited("Use only the evidence", "Use only {{ band }} evidence"), "system prompt must not"),
    ],
)
def test_malformed_files_fail_with_their_path_and_reason(
    tmp_path: Path, text: str, message: str
) -> None:
    path = write(tmp_path, text)

    with pytest.raises(PromptLibraryError) as raised:
        load_template(path)

    assert str(path) in str(raised.value)
    assert message in str(raised.value)


def test_an_unreadable_encoding_fails(tmp_path: Path) -> None:
    path = tmp_path / "qso_story_example" / "v1.toml"
    path.parent.mkdir()
    path.write_bytes(b'id = "\xff"')

    with pytest.raises(PromptLibraryError, match=r"v1\.toml: 'utf-8' codec"):
        load_template(path)
