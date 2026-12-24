"""Static rollback safety audit for Alembic migrations (Story 3.4, #205)."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_DESTRUCTIVE_UPGRADE_OPS = frozenset({"drop_table", "drop_column"})
_ROLLBACK_SAFE_MARKER = "rollback-safe:"


@dataclass(frozen=True)
class MigrationSafetyIssue:
    filename: str
    revision: str | None
    code: str
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "revision": self.revision,
            "code": self.code,
            "message": self.message,
        }


@dataclass(frozen=True)
class MigrationSafetyReport:
    directory: str
    migration_count: int
    heads: tuple[str, ...]
    passed: bool
    issues: tuple[MigrationSafetyIssue, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "directory": self.directory,
            "migration_count": self.migration_count,
            "heads": list(self.heads),
            "passed": self.passed,
            "issues": [issue.as_dict() for issue in self.issues],
        }


def _extract_string_constant(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _extract_down_revisions(node: ast.AST | None) -> list[str]:
    if node is None:
        return []
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            return [node.value]
        return []
    if isinstance(node, (ast.Tuple, ast.List)):
        return [val for elt in node.elts if (val := _extract_string_constant(elt)) is not None]
    return []


def _is_effectively_empty_function(fn: ast.FunctionDef) -> bool:
    statements = list(fn.body)
    if (
        statements
        and isinstance(statements[0], ast.Expr)
        and isinstance(statements[0].value, ast.Constant)
        and isinstance(statements[0].value.value, str)
    ):
        statements = statements[1:]
    if not statements:
        return True
    if len(statements) == 1:
        stmt = statements[0]
        if isinstance(stmt, ast.Pass):
            return True
        if (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Constant)
            and stmt.value.value is Ellipsis
        ):
            return True
        if isinstance(stmt, ast.Raise):
            return True
    return False


def _line_has_safe_marker(lines: list[str], lineno: int) -> bool:
    idx = max(0, lineno - 1)
    window = lines[max(0, idx - 1) : min(len(lines), idx + 1)]
    return any(_ROLLBACK_SAFE_MARKER in text.lower() for text in window)


def audit_migrations_directory(versions_dir: Path) -> MigrationSafetyReport:
    """Audit all Alembic revision scripts for linear history and rollback safety."""

    files = sorted(
        path
        for path in versions_dir.glob("*.py")
        if path.name != "__init__.py" and not path.name.startswith(".")
    )
    issues: list[MigrationSafetyIssue] = []
    revisions: dict[str, str] = {}
    referenced_parents: set[str] = set()

    for path in files:
        source = path.read_text(encoding="utf-8")
        lines = source.splitlines()
        try:
            tree = ast.parse(source, filename=str(path))
        except SyntaxError as exc:
            issues.append(
                MigrationSafetyIssue(
                    filename=path.name,
                    revision=None,
                    code="syntax_error",
                    message=f"failed to parse migration: {exc}",
                )
            )
            continue

        revision: str | None = None
        down_revisions: list[str] = []
        functions: dict[str, ast.FunctionDef] = {}

        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "revision":
                        revision = _extract_string_constant(node.value)
                    elif isinstance(target, ast.Name) and target.id == "down_revision":
                        down_revisions = _extract_down_revisions(node.value)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if node.target.id == "revision":
                    revision = _extract_string_constant(node.value)
                elif node.target.id == "down_revision":
                    down_revisions = _extract_down_revisions(node.value)
            elif isinstance(node, ast.FunctionDef):
                functions[node.name] = node

        if not revision:
            issues.append(
                MigrationSafetyIssue(
                    filename=path.name,
                    revision=None,
                    code="missing_revision",
                    message="migration missing revision identifier",
                )
            )
        elif revision in revisions:
            issues.append(
                MigrationSafetyIssue(
                    filename=path.name,
                    revision=revision,
                    code="duplicate_revision",
                    message=f"duplicate revision {revision!r} (also in {revisions[revision]})",
                )
            )
        else:
            revisions[revision] = path.name

        referenced_parents.update(down_revisions)

        upgrade_fn = functions.get("upgrade")
        downgrade_fn = functions.get("downgrade")

        if upgrade_fn is None:
            issues.append(
                MigrationSafetyIssue(
                    filename=path.name,
                    revision=revision,
                    code="missing_upgrade",
                    message="migration missing upgrade() function",
                )
            )
        else:
            for subnode in ast.walk(upgrade_fn):
                if (
                    isinstance(subnode, ast.Call)
                    and isinstance(subnode.func, ast.Attribute)
                    and subnode.func.attr in _DESTRUCTIVE_UPGRADE_OPS
                    and not _line_has_safe_marker(lines, subnode.lineno)
                ):
                    issues.append(
                        MigrationSafetyIssue(
                            filename=path.name,
                            revision=revision,
                            code="destructive_upgrade_op",
                            message=(
                                f"op.{subnode.func.attr}() at line {subnode.lineno} breaks "
                                "zero-downtime rollback unless annotated with '# rollback-safe:'"
                            ),
                        )
                    )

        if downgrade_fn is None:
            issues.append(
                MigrationSafetyIssue(
                    filename=path.name,
                    revision=revision,
                    code="missing_downgrade",
                    message="migration missing downgrade() function",
                )
            )
        elif _is_effectively_empty_function(downgrade_fn) and not _line_has_safe_marker(
            lines, downgrade_fn.lineno
        ):
            issues.append(
                MigrationSafetyIssue(
                    filename=path.name,
                    revision=revision,
                    code="empty_downgrade",
                    message=(
                        "downgrade() is empty or raises without '# rollback-safe:' justification"
                    ),
                )
            )

    heads = tuple(sorted(rev for rev in revisions if rev not in referenced_parents))
    if revisions and len(heads) != 1:
        issues.append(
            MigrationSafetyIssue(
                filename="<graph>",
                revision=None,
                code="non_linear_heads",
                message=f"expected exactly 1 migration head, found {len(heads)}: {list(heads)}",
            )
        )

    return MigrationSafetyReport(
        directory=str(versions_dir),
        migration_count=len(files),
        heads=heads,
        passed=not issues,
        issues=tuple(issues),
    )
