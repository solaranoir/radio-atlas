"""Snapshots of every shipped template, rendered (Story 3.4).

A released version must never change what it sends. Its file is protected by
the lock hash, but a change to rendering code (how evidence or numbers are
formatted) would change the prompt too. These snapshots catch that.

When a rendering change is intended, regenerate and review the diff:
    UPDATE_PROMPT_SNAPSHOTS=1 pytest tests/unit/ai/prompts/test_snapshots.py
A changed snapshot for a released version needs a reason in the PR.
"""

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.ai.prompts.library import PromptLibrary
from app.ai.prompts.rendering import render
from tests.unit.ai.evidence.test_evidence_models import band_evidence, bundle, solar_evidence

SNAPSHOTS = Path(__file__).parent / "snapshots"
LIBRARY = PromptLibrary.load()
UPDATE = os.environ.get("UPDATE_PROMPT_SNAPSHOTS") == "1"


def qso_story_values() -> dict[str, Any]:
    return {
        "subject": "20m FT8 activity anomaly, 2026-11-20 14:00 to 15:00 UTC",
        "evidence": bundle(
            [band_evidence(), solar_evidence()],
            gaps=[{"kind": "path_activity", "reason": "No spots between the two stations."}],
        ),
    }


# Example values for each template id. Every shipped template needs an entry.
VALUES: dict[str, Callable[[], dict[str, Any]]] = {
    "qso_story": qso_story_values,
}


def snapshot(ref: str) -> dict[str, Any]:
    template = LIBRARY.get(ref)
    rendered = render(template, VALUES[template.id]())
    request = rendered.request
    return {
        "template": str(rendered.template),
        "content_hash": rendered.content_hash,
        "fingerprint": request.fingerprint(),
        "evidence_ids": list(rendered.evidence_ids),
        # template and template_hash are above, as the template and content_hash.
        "request": request.model_dump(mode="json", exclude={"template", "template_hash"}),
    }


@pytest.mark.parametrize("ref", sorted(map(str, LIBRARY.templates)))
def test_rendered_prompts_match_their_snapshots(ref: str) -> None:
    template = LIBRARY.get(ref)
    assert template.id in VALUES, f"add example values for {template.id} to VALUES"
    path = SNAPSHOTS / f"{ref}.json"
    current = snapshot(ref)

    if UPDATE or not path.exists():
        path.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", "utf-8")
        if not UPDATE:
            pytest.fail(f"wrote a new snapshot {path.name}; review and commit it")
    stored = json.loads(path.read_text("utf-8"))

    assert current == stored, (
        f"{ref} renders differently from its snapshot. If intended, regenerate with "
        "UPDATE_PROMPT_SNAPSHOTS=1 and explain the change"
    )


def test_every_snapshot_belongs_to_a_shipped_template() -> None:
    shipped = {f"{ref}.json" for ref in map(str, LIBRARY.templates)}

    assert {path.name for path in SNAPSHOTS.glob("*.json")} <= shipped
