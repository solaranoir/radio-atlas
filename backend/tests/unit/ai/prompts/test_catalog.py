"""The shipped templates and their catalog (Story 3.3)."""

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from app.ai.guard.pricing import PRICES
from app.ai.prompts.library import PromptLibrary
from app.ai.prompts.models import PromptTemplate
from tests.unit.ai.evidence.test_evidence_models import (
    START,
    band_evidence,
    bundle,
    solar_evidence,
)

CATALOG = Path(__file__).parents[4] / "docs" / "architecture" / "Prompt_Catalog.md"
LIBRARY = PromptLibrary.load()
TEMPLATES = list(LIBRARY.templates.values())


def test_every_shipped_version_and_purpose_is_cataloged() -> None:
    catalog = CATALOG.read_text()

    for template in TEMPLATES:
        assert f"## {template.id}\n" in catalog, f"{template.id} has no catalog section"
        row = f"| `{template.ref}` | `{template.content_hash()[:12]}` |"
        assert row in catalog, f"{template.ref} history row missing or hash out of date"
    for purpose, ref in LIBRARY.selection.items():
        assert f"| `{purpose}` | `{ref}` |" in catalog, f"{purpose} selection not cataloged"


def test_every_template_names_its_consumers_and_limitations() -> None:
    catalog = CATALOG.read_text()

    for template in LIBRARY.templates.values():
        section = catalog.split(f"## {template.id}\n", 1)[1].split("\n## ", 1)[0]
        assert "### Used by" in section, f"{template.id} doesn't say what uses it"
        assert "### Known limitations" in section, f"{template.id} has no known limitations"


def _objects(schema: dict[str, Any], path: str = "schema") -> list[tuple[str, dict[str, Any]]]:
    found = [(path, schema)] if schema.get("type") == "object" else []
    for name, child in schema.get("properties", {}).items():
        found += _objects(child, f"{path}.{name}")
    if isinstance(schema.get("items"), dict):
        found += _objects(schema["items"], f"{path}[]")
    return found


@pytest.mark.parametrize("template", TEMPLATES, ids=str)
def test_output_schemas_are_strict(template: PromptTemplate) -> None:
    schema = template.output.json_schema
    if schema is None:
        return
    for path, node in _objects(schema):
        assert node.get("additionalProperties") is False, f"{path} allows extra fields"
        assert sorted(node.get("required", [])) == sorted(node["properties"]), (
            f"{path} must require every property"
        )
    keywords = json.dumps(schema)
    for unsupported in ("minLength", "maxLength", "minItems", "maxItems", "pattern", "$ref"):
        assert f'"{unsupported}"' not in keywords


def hour(n: int) -> dict[str, Any]:
    """A distinct band fact for the n-th hour before the window."""

    start, end = START - timedelta(hours=n + 1), START - timedelta(hours=n)
    return band_evidence(
        statement=f"Band fact {n}.",
        window_start=start,
        window_end=end,
        source={
            "type": "rollup",
            "table": "analytics_band_hourly",
            "bucket_start": start,
            "bucket_end": end,
        },
        observations={"kind": "spots", "start_time": start, "end_time": end, "retained": True},
    )


def test_the_qso_story_renders_from_a_full_bundle() -> None:
    items = [hour(n) for n in range(39)] + [solar_evidence()]
    full = bundle(items, gaps=[{"kind": "path_activity", "reason": "No path spots."}])

    rendered = LIBRARY.render(
        "qso_story",
        {"subject": "20m FT8 activity anomaly, 2026-11-20 14:00 to 15:00 UTC", "evidence": full},
    )

    request = rendered.request
    content = request.messages[0].content
    assert content.startswith("Event: 20m FT8 activity anomaly")
    assert "[40] Kp reached 7" in content
    assert len(rendered.evidence_ids) == 40
    assert request.json_schema is not None
    assert request.purpose == "qso_story"
    # Within the guard's budget many times over (ADR-011).
    assert PRICES["claude-haiku-5-5"].worst_case(request) < 0.002


def test_the_qso_story_prompt_states_its_rules() -> None:
    system = LIBRARY.for_purpose("qso_story").system

    for rule in (
        "cite",
        "<data>",
        "UTC",
        "no links",
        '"observation"',
        '"explanation"',
        '"context"',
    ):
        assert rule in system
