from typing import Any

from app.analytics.aggregation.persistence import (
    MAX_BIND_PARAMETERS,
    MAX_ROWS_PER_STATEMENT,
    _chunked,
)


def _rows(count: int, columns: int) -> list[dict[str, Any]]:
    return [{f"c{column}": row for column in range(columns)} for row in range(count)]


def test_chunks_are_capped_at_rows_per_statement() -> None:
    rows = _rows(2_500, 10)

    chunks = list(_chunked(rows))

    assert MAX_ROWS_PER_STATEMENT == 1_000
    assert [len(chunk) for chunk in chunks] == [1_000, 1_000, 500]
    assert [row for chunk in chunks for row in chunk] == rows


def test_chunks_stay_within_bind_parameter_limit() -> None:
    rows = _rows(2_000, 100)

    chunks = list(_chunked(rows))

    assert all(len(chunk) * 100 <= MAX_BIND_PARAMETERS for chunk in chunks)
    assert [len(chunk) for chunk in chunks] == [655, 655, 655, 35]
    assert [row for chunk in chunks for row in chunk] == rows


def test_small_input_is_a_single_chunk() -> None:
    rows = _rows(3, 10)

    assert list(_chunked(rows)) == [rows]
