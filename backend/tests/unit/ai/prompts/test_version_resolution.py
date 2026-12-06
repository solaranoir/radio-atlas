"""Which version a purpose gets, across several templates (Story 3.4)."""

import shutil
from pathlib import Path

import pytest

from app.ai.prompts.library import PromptLibrary, PromptLibraryError
from app.ai.prompts.lock import release

FIXTURE = Path(__file__).parent / "fixtures" / "qso_story_example" / "v1.toml"


def add(directory: Path, template_id: str, version: int, purpose: str) -> None:
    text = (
        FIXTURE.read_text()
        .replace('id = "qso_story_example"', f'id = "{template_id}"')
        .replace("version = 1", f'version = {version}\nchanges = "Version {version}."')
        .replace('purpose = "qso_story"', f'purpose = "{purpose}"')
    )
    folder = directory / "templates" / template_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"v{version}.toml").write_text(text)


@pytest.fixture
def prompts(tmp_path: Path) -> Path:
    """Two purposes; qso_story has a story template (v1, v2, v10) and an alternative."""

    for version in (1, 2, 10):
        add(tmp_path, "story", version, "qso_story")
    add(tmp_path, "story_brief", 1, "qso_story")
    add(tmp_path, "caption", 1, "replay_caption")
    add(tmp_path, "caption", 2, "replay_caption")
    (tmp_path / "templates.lock.json").write_text("{}")
    (tmp_path / "selection.toml").write_text(
        'qso_story = "story@2"\nreplay_caption = "caption@1"\n'
    )
    release(tmp_path)
    return tmp_path


def selected(library: PromptLibrary) -> dict[str, str]:
    return {purpose: str(ref) for purpose, ref in library.selection.items()}


def test_the_selection_file_decides(prompts: Path) -> None:
    library = PromptLibrary.load(prompts)

    assert selected(library) == {"qso_story": "story@2", "replay_caption": "caption@1"}
    assert library.for_purpose("qso_story").version == 2


def test_versions_are_numbers_not_names(prompts: Path) -> None:
    library = PromptLibrary.load(prompts, overrides="qso_story=story@10")

    assert library.for_purpose("qso_story").version == 10
    assert library.get("story@10").version == 10


def test_an_override_changes_only_its_purpose(prompts: Path) -> None:
    library = PromptLibrary.load(prompts, overrides="replay_caption=caption@2")

    assert selected(library) == {"qso_story": "story@2", "replay_caption": "caption@2"}


def test_an_override_can_switch_template_or_roll_back(prompts: Path) -> None:
    switched = PromptLibrary.load(prompts, overrides="qso_story=story_brief@1")
    rolled_back = PromptLibrary.load(prompts, overrides="qso_story=story@1")

    assert switched.for_purpose("qso_story").id == "story_brief"
    assert rolled_back.for_purpose("qso_story").version == 1


def test_an_override_can_select_a_purpose_the_file_doesnt(prompts: Path) -> None:
    (prompts / "selection.toml").write_text('qso_story = "story@2"\n')

    library = PromptLibrary.load(prompts, overrides="replay_caption=caption@2")

    assert selected(library)["replay_caption"] == "caption@2"


def test_the_last_override_for_a_purpose_wins(prompts: Path) -> None:
    library = PromptLibrary.load(prompts, overrides="qso_story=story@1,qso_story=story@10")

    assert selected(library)["qso_story"] == "story@10"


def test_unselected_versions_still_load_for_stored_outputs(prompts: Path) -> None:
    library = PromptLibrary.load(prompts)

    assert library.get("story@1").version == 1
    assert library.get("caption@2").purpose == "replay_caption"


@pytest.mark.parametrize(
    ("selection", "message"),
    [
        ("qso_story = 2\n", "values must be id@version strings"),
        ('qso_story = "story@2"\nqso_story = "story@1"\n', "Cannot overwrite a value"),
        ('qso_story = "caption@1"\n', "which serves replay_caption"),
    ],
)
def test_bad_selection_files(prompts: Path, selection: str, message: str) -> None:
    (prompts / "selection.toml").write_text(selection)

    with pytest.raises(PromptLibraryError, match=message):
        PromptLibrary.load(prompts)


@pytest.mark.parametrize("missing", ["selection.toml", "templates.lock.json"])
def test_missing_files_fail(prompts: Path, missing: str) -> None:
    (prompts / missing).unlink()

    with pytest.raises(PromptLibraryError, match=missing):
        PromptLibrary.load(prompts)


def test_an_empty_library_loads(tmp_path: Path) -> None:
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates.lock.json").write_text("{}")
    (tmp_path / "selection.toml").write_text("")

    library = PromptLibrary.load(tmp_path)

    assert library.templates == {} and library.selection == {}


def test_files_outside_the_layout_are_ignored(prompts: Path) -> None:
    shutil.copy(FIXTURE, prompts / "templates" / "story" / "draft.toml")
    (prompts / "templates" / "story" / "notes.md").write_text("ideas")

    assert len(PromptLibrary.load(prompts).templates) == 6
