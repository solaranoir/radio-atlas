"""Record the content hash of new template versions: ``python -m app.ai.prompts.lock``.

Only adds hashes. A released version whose file changed is reported and left
alone: the fix is a new version, not a new hash.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.ai.prompts.library import LOCK, PROMPTS_DIRECTORY, TEMPLATES, load_template


def release(directory: Path = PROMPTS_DIRECTORY) -> tuple[list[str], list[str]]:
    """Add hashes for unreleased versions; returns (added, edited after release)."""

    path = directory / LOCK
    lock: dict[str, str] = json.loads(path.read_text("utf-8")) if path.exists() else {}
    added: list[str] = []
    edited: list[str] = []
    for file in sorted((directory / TEMPLATES).glob("*/v*.toml")):
        template = load_template(file)
        key, digest = str(template.ref), template.content_hash()
        if key not in lock:
            lock[key] = digest
            added.append(key)
        elif lock[key] != digest:
            edited.append(key)
    path.write_text(json.dumps(dict(sorted(lock.items())), indent=2) + "\n", "utf-8")
    return added, edited


def main() -> int:
    added, edited = release()
    for key in added:
        print(f"released {key}")
    for key in edited:
        print(f"{key} was edited after release; restore it and add a new version", file=sys.stderr)
    return 1 if edited else 0


if __name__ == "__main__":
    sys.exit(main())
