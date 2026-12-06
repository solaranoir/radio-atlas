"""Loading, locking and selecting templates (Story 3.2)."""

import json
import shutil
from pathlib import Path

import pytest

from app.ai.prompts import library as library_module
from app.ai.prompts.library import (
    PromptLibrary,
    PromptLibraryError,
    get_prompt_library,
    parse_selection,
)
from app.ai.prompts.lock import release
from app.ai.prompts.models import TemplateRef
from tests.unit.ai.prompts.test_rendering import values

FIXTURE = Path(__file__).parent / "fixtures" / "qso_story_example" / "v1.toml"


@pytest.fixture
def prompts(tmp_path: Path) -> Path:
    """A prompts directory with the example as v1 and a v2, both released."""

    folder = tmp_path / "templates" / "qso_story_example"
    folder.mkdir(parents=True)
    shutil.copy(FIXTURE, folder / "v1.toml")
    v2 = FIXTURE.read_text().replace("version = 1", 'version = 2\nchanges = "Shorter."')
    (folder / "v2.toml").write_text(v2.replace("max_tokens = 1500", "max_tokens = 800"))
    (tmp_path / "templates.lock.json").write_text("{}")
    (tmp_path / "selection.toml").write_text('qso_story = "qso_story_example@1"\n')
    release(tmp_path)
    return tmp_path


def test_a_library_loads_and_renders_the_selected_version(prompts: Path) -> None:
    library = PromptLibrary.load(prompts)

    assert sorted(map(str, library.templates)) == ["qso_story_example@1", "qso_story_example@2"]
    assert library.for_purpose("qso_story").version == 1
    assert library.render("qso_story", values()).request.max_tokens == 1500
    assert library.get("qso_story_example@2").model.max_tokens == 800


def test_the_setting_swaps_the_version_without_code_changes(prompts: Path) -> None:
    library = PromptLibrary.load(prompts, overrides="qso_story=qso_story_example@2")

    rendered = library.render("qso_story", values())

    assert str(rendered.template) == "qso_story_example@2"
    assert rendered.request.max_tokens == 800


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ("qso_story=qso_story_example@3", "selects qso_story_example@3, which doesn't exist"),
        ("forecast_note=qso_story_example@1", "which serves qso_story"),
        ("qso_story", "expected purpose=id@version"),
        ("qso_story=qso_story_example", "expected <id>@<version>"),
    ],
)
def test_bad_selections_fail_at_load(prompts: Path, overrides: str, message: str) -> None:
    with pytest.raises(PromptLibraryError, match=message):
        PromptLibrary.load(prompts, overrides=overrides)


def test_an_edited_release_fails_at_load(prompts: Path) -> None:
    path = prompts / "templates" / "qso_story_example" / "v1.toml"
    path.write_text(path.read_text().replace("max_tokens = 1500", "max_tokens = 1600"))

    with pytest.raises(PromptLibraryError, match="qso_story_example@1 was edited after release"):
        PromptLibrary.load(prompts)


def test_formatting_only_edits_are_not_changes(prompts: Path) -> None:
    path = prompts / "templates" / "qso_story_example" / "v1.toml"
    path.write_text("# A new comment.\n" + path.read_text())

    PromptLibrary.load(prompts)


def test_an_unreleased_version_fails_at_load(prompts: Path) -> None:
    (prompts / "templates.lock.json").write_text(
        json.dumps(
            {
                "qso_story_example@1": PromptLibrary.load(prompts)
                .get("qso_story_example@1")
                .content_hash()
            }
        )
    )

    with pytest.raises(PromptLibraryError, match="qso_story_example@2 is not in"):
        PromptLibrary.load(prompts)


def test_a_deleted_release_fails_at_load(prompts: Path) -> None:
    (prompts / "templates" / "qso_story_example" / "v2.toml").unlink()

    with pytest.raises(PromptLibraryError, match="missing: qso_story_example@2"):
        PromptLibrary.load(prompts)


def test_a_file_must_match_its_path(prompts: Path) -> None:
    folder = prompts / "templates" / "qso_story_example"
    (folder / "v2.toml").rename(folder / "v3.toml")

    with pytest.raises(PromptLibraryError, match=r"don't match the path \(qso_story_example/v3"):
        PromptLibrary.load(prompts)


def test_an_invalid_file_names_itself(prompts: Path) -> None:
    (prompts / "templates" / "qso_story_example" / "v1.toml").write_text("id = [")

    with pytest.raises(PromptLibraryError, match="v1.toml"):
        PromptLibrary.load(prompts)


def test_release_only_adds_hashes(prompts: Path) -> None:
    folder = prompts / "templates" / "qso_story_example"
    v3 = (folder / "v2.toml").read_text().replace("version = 2", "version = 3")
    (folder / "v3.toml").write_text(v3)
    v1 = folder / "v1.toml"
    v1.write_text(v1.read_text().replace("max_tokens = 1500", "max_tokens = 1"))
    before = json.loads((prompts / "templates.lock.json").read_text())

    added, edited = release(prompts)

    after = json.loads((prompts / "templates.lock.json").read_text())
    assert added == ["qso_story_example@3"]
    assert edited == ["qso_story_example@1"]
    assert after["qso_story_example@1"] == before["qso_story_example@1"]


def test_unselected_purposes_are_an_error(prompts: Path) -> None:
    library = PromptLibrary.load(prompts)

    with pytest.raises(PromptLibraryError, match="no template is selected for forecast_note"):
        library.for_purpose("forecast_note")
    with pytest.raises(PromptLibraryError, match="no template qso_story_example@9"):
        library.get(TemplateRef(id="qso_story_example", version=9))


def test_parse_selection() -> None:
    assert parse_selection(" qso_story = qso_story@2 , forecast_note=forecast_note@1,") == {
        "qso_story": TemplateRef(id="qso_story", version=2),
        "forecast_note": TemplateRef(id="forecast_note", version=1),
    }
    assert parse_selection("") == {}


def test_the_shipped_library_loads() -> None:
    get_prompt_library.cache_clear()
    try:
        library = get_prompt_library()
    finally:
        get_prompt_library.cache_clear()

    assert library.templates.keys() >= set(library.selection.values())
    assert library_module.PROMPTS_DIRECTORY.name == "prompts"
