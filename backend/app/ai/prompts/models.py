"""The prompt template file format (Phase 4 Story 3.1).

One TOML file per template version, at
``app/ai/prompts/templates/<id>/v<version>.toml``. A version is never edited
once released; a change is a new version. Which version each feature uses
is chosen outside the files (Story 3.2), so versions can be swapped without
code changes.

Placeholders are ``{{ name }}``: a declared variable name and nothing else.
No expressions, filters, loops or conditionals; anything that needs logic is
formatted in code before rendering. Substitution is a single pass, so a
value is never scanned for placeholders. The system prompt has no
placeholders: it stays byte-identical across calls, which keeps it
cacheable and makes the template easy to review.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TEMPLATE_ID = r"^[a-z][a-z0-9_]{0,63}$"
VARIABLE_NAME = r"[a-z][a-z0-9_]{0,63}"

# Anything that opens a placeholder.
_OPENING = re.compile(r"\{\{")
_PLACEHOLDER = re.compile(r"\{\{ *(" + VARIABLE_NAME + r") *\}\}")
_CLOSING = re.compile(r"\}\}")

VariableType = Literal[
    # Text our own code writes. Inserted as is.
    "text",
    # Text from outside: spot comments, station names, anything a stranger
    # could write. Fenced and escaped when rendered, so it reads as data.
    "data",
    "integer",
    "number",
    # UTC, rendered as ISO 8601 ("2026-12-05T14:00:00Z").
    "datetime",
    # An EvidenceBundle, rendered by its formatter as numbered, fenced items.
    "evidence",
]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Variable(_Frozen):
    type: VariableType
    description: str = Field(min_length=1)
    required: bool = True
    # Characters, for text and data; longer values are refused, not cut.
    max_length: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _length_applies(self) -> Variable:
        if self.max_length is not None and self.type not in ("text", "data"):
            raise ValueError("max_length applies only to text and data variables")
        if self.type == "data" and self.max_length is None:
            raise ValueError("data variables need a max_length")
        return self


class ModelOptions(_Frozen):
    """Passed to ``CompletionRequest``. No model: the configured default is used."""

    max_tokens: int = Field(gt=0, le=32_000)
    stop_sequences: tuple[str, ...] = ()
    model: str | None = None


class OutputSpec(_Frozen):
    format: Literal["text", "json"] = "text"
    # A JSON Schema, written as a TOML table, when format is json.
    json_schema: dict[str, Any] | None = Field(default=None, alias="schema")

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    @model_validator(mode="after")
    def _schema_matches_format(self) -> OutputSpec:
        if (self.format == "json") != (self.json_schema is not None):
            raise ValueError("a schema is required for json output and only allowed with it")
        return self


def placeholders(text: str) -> list[str]:
    """Variable names in ``text``, in order; malformed braces are an error."""

    names = [match.group(1) for match in _PLACEHOLDER.finditer(text)]
    stripped = _PLACEHOLDER.sub("", text)
    if _OPENING.search(stripped) or _CLOSING.search(stripped):
        raise ValueError(
            "malformed placeholder: use {{ name }} with a declared lower-case name, "
            "and no other '{{' or '}}'"
        )
    return names


class TemplateRef(_Frozen):
    """``qso_story@2``: a template id and version."""

    id: str = Field(pattern=TEMPLATE_ID)
    version: int = Field(ge=1)

    @classmethod
    def parse(cls, value: str) -> TemplateRef:
        id_, separator, version = value.partition("@")
        if not separator or not version.isdigit():
            raise ValueError(f"expected <id>@<version>, got {value!r}")
        return cls(id=id_, version=int(version))

    def __str__(self) -> str:
        return f"{self.id}@{self.version}"


class PromptTemplate(_Frozen):
    id: str = Field(pattern=TEMPLATE_ID)
    version: int = Field(ge=1)
    # CompletionRequest.purpose: the feature, for logs and spend.
    purpose: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1)
    created: date
    # What changed from the previous version, and why. Required from v2.
    changes: str = ""
    system: str = Field(min_length=1)
    user: str = Field(min_length=1)
    variables: dict[str, Variable] = Field(default_factory=dict)
    model: ModelOptions
    output: OutputSpec = OutputSpec()

    @field_validator("variables")
    @classmethod
    def _variable_names(cls, variables: dict[str, Variable]) -> dict[str, Variable]:
        for name in variables:
            if not re.fullmatch(VARIABLE_NAME, name):
                raise ValueError(f"variable name {name!r} must match {VARIABLE_NAME}")
        return variables

    @model_validator(mode="after")
    def _consistent(self) -> PromptTemplate:
        if self.version > 1 and not self.changes.strip():
            raise ValueError("versions after the first must say what changed")
        if placeholders(self.system):
            raise ValueError("the system prompt must not contain placeholders")
        used = placeholders(self.user)
        undeclared = sorted(set(used) - set(self.variables))
        unused = sorted(set(self.variables) - set(used))
        if undeclared:
            raise ValueError(f"undeclared variables: {', '.join(undeclared)}")
        if unused:
            raise ValueError(f"declared but unused variables: {', '.join(unused)}")
        return self

    @property
    def ref(self) -> TemplateRef:
        return TemplateRef(id=self.id, version=self.version)

    def content_hash(self) -> str:
        """SHA-256 of everything in the file; recorded with each generated output."""

        payload = self.model_dump(mode="json", by_alias=True)
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode()).hexdigest()
