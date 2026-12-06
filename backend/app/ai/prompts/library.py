"""Loading templates and choosing a version per feature (Phase 4 Story 3.2).

``PromptLibrary.load`` reads every template file, checks each released
version against ``templates.lock.json``, and resolves the selection: from
``selection.toml``, overridden per purpose by ``RADIO_ATLAS_AI_PROMPTS``. Any
problem raises ``PromptLibraryError``; the API loads the library at startup,
so a bad template or selection fails the deploy, not a visitor's request.

Releasing a version: add its file, then ``python -m app.ai.prompts.lock`` to
record its hash. Released hashes are never rewritten.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError

from app.ai.prompts.models import PromptTemplate, TemplateRef
from app.ai.prompts.rendering import RenderedPrompt, render
from app.config import get_settings

PROMPTS_DIRECTORY = Path(__file__).parent
TEMPLATES = "templates"
SELECTION = "selection.toml"
LOCK = "templates.lock.json"


class PromptLibraryError(ValueError):
    pass


def load_template(path: Path) -> PromptTemplate:
    """One template file; its id and version must match its path."""

    try:
        template = PromptTemplate.model_validate(tomllib.loads(path.read_text("utf-8")))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ValidationError) as error:
        raise PromptLibraryError(f"{path}: {error}") from error
    expected = f"{path.parent.name}/{path.stem}"
    if f"{template.id}/v{template.version}" != expected:
        raise PromptLibraryError(
            f"{path}: id and version ({template.ref}) don't match the path ({expected}.toml)"
        )
    return template


def parse_selection(text: str) -> dict[str, TemplateRef]:
    """``purpose=id@version`` pairs, separated by commas (the setting's format)."""

    selection: dict[str, TemplateRef] = {}
    for pair in filter(None, (part.strip() for part in text.split(","))):
        purpose, separator, ref = pair.partition("=")
        if not separator or not purpose.strip():
            raise PromptLibraryError(f"expected purpose=id@version, got {pair!r}")
        try:
            selection[purpose.strip()] = TemplateRef.parse(ref.strip())
        except ValueError as error:
            raise PromptLibraryError(str(error)) from error
    return selection


@dataclass(frozen=True)
class PromptLibrary:
    templates: Mapping[TemplateRef, PromptTemplate]
    selection: Mapping[str, TemplateRef] = field(default_factory=dict)

    @classmethod
    def load(cls, directory: Path = PROMPTS_DIRECTORY, *, overrides: str = "") -> PromptLibrary:
        templates: dict[TemplateRef, PromptTemplate] = {}
        for path in sorted((directory / TEMPLATES).glob("*/v*.toml")):
            template = load_template(path)
            templates[template.ref] = template

        lock = _read_lock(directory / LOCK)
        for ref, template in templates.items():
            locked = lock.get(str(ref))
            if locked is None:
                raise PromptLibraryError(
                    f"{ref} is not in {LOCK}; run python -m app.ai.prompts.lock to release it"
                )
            if locked != template.content_hash():
                raise PromptLibraryError(
                    f"{ref} was edited after release; add a new version instead"
                )
        missing = sorted(set(lock) - {str(ref) for ref in templates})
        if missing:
            raise PromptLibraryError(
                f"released versions are missing: {', '.join(missing)}; stored outputs may "
                "refer to them"
            )

        selection_path = directory / SELECTION
        try:
            selected = tomllib.loads(selection_path.read_text("utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as error:
            raise PromptLibraryError(f"{selection_path}: {error}") from error
        if not all(isinstance(value, str) for value in selected.values()):
            raise PromptLibraryError(f"{SELECTION} values must be id@version strings")
        selection = parse_selection(",".join(f"{key}={value}" for key, value in selected.items()))
        selection |= parse_selection(overrides)

        for purpose, ref in selection.items():
            chosen = templates.get(ref)
            if chosen is None:
                raise PromptLibraryError(f"{purpose} selects {ref}, which doesn't exist")
            if chosen.purpose != purpose:
                raise PromptLibraryError(f"{purpose} selects {ref}, which serves {chosen.purpose}")
        return cls(templates=templates, selection=selection)

    def get(self, ref: TemplateRef | str) -> PromptTemplate:
        key = TemplateRef.parse(ref) if isinstance(ref, str) else ref
        try:
            return self.templates[key]
        except KeyError:
            raise PromptLibraryError(f"no template {key}") from None

    def for_purpose(self, purpose: str) -> PromptTemplate:
        ref = self.selection.get(purpose)
        if ref is None:
            raise PromptLibraryError(f"no template is selected for {purpose}")
        return self.templates[ref]

    def render(self, purpose: str, values: Mapping[str, object]) -> RenderedPrompt:
        """The selected template for ``purpose``, filled in."""

        return render(self.for_purpose(purpose), values)


def _read_lock(path: Path) -> dict[str, str]:
    try:
        lock = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise PromptLibraryError(f"{path}: {error}") from error
    if not isinstance(lock, dict) or not all(isinstance(value, str) for value in lock.values()):
        raise PromptLibraryError(f"{path}: expected an object of id@version to hash")
    return lock


@lru_cache
def get_prompt_library() -> PromptLibrary:
    return PromptLibrary.load(overrides=get_settings().radio_atlas_ai_prompts)
