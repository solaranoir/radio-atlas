from typing import Any

import pytest
from pydantic import SecretStr
from starlette.requests import Request

from app.api.visitors import VisitorSaltMissingError, client_address, visitor_id
from app.config import Settings


def request(forwarded: str | None = None, client: str = "10.0.0.5") -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded is not None else []
    scope: dict[str, Any] = {"type": "http", "headers": headers, "client": (client, 1234)}
    return Request(scope)


def settings(salt: str | None = "a-test-salt-of-some-length", hops: int = 1) -> Settings:
    return Settings(
        radio_atlas_database_url="postgresql://unused/db",
        radio_atlas_visitor_hash_salt=SecretStr(salt) if salt else None,
        radio_atlas_trusted_proxy_hops=hops,
    )


@pytest.mark.parametrize(
    ("forwarded", "hops", "address"),
    [
        (None, 1, "10.0.0.5"),
        ("203.0.113.7", 1, "203.0.113.7"),
        # A client-supplied entry comes first; the proxy appends the real one.
        ("1.2.3.4, 203.0.113.7", 1, "203.0.113.7"),
        ("1.2.3.4, 203.0.113.7, 10.1.1.1", 2, "203.0.113.7"),
        ("203.0.113.7", 3, "203.0.113.7"),
        ("1.2.3.4", 0, "10.0.0.5"),
        (" , ", 1, "10.0.0.5"),
    ],
)
def test_client_address(forwarded: str | None, hops: int, address: str) -> None:
    assert client_address(request(forwarded), trusted_hops=hops) == address


def test_visitors_are_salted_hashes_never_addresses() -> None:
    visitor = visitor_id(request("203.0.113.7"), settings())

    assert len(visitor) == 32 and "203" not in visitor
    assert visitor == visitor_id(request("9.9.9.9, 203.0.113.7"), settings())
    assert visitor != visitor_id(request("203.0.113.8"), settings())
    assert visitor != visitor_id(
        request("203.0.113.7"), settings(salt="another-salt-of-some-length")
    )


def test_no_salt_no_visitor() -> None:
    with pytest.raises(VisitorSaltMissingError):
        visitor_id(request(), settings(salt=None))


def test_short_salts_are_rejected() -> None:
    with pytest.raises(ValueError, match="at least 16"):
        settings(salt="short")
