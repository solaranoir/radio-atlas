"""Identifying visitors for AI rate limits without storing who they are (Story 4.4).

A visitor is a salted SHA-256 of their IP address, truncated. The raw address
is never stored or logged. The salt is a secret
(``RADIO_ATLAS_VISITOR_HASH_SALT``): without it, a hash of the small IPv4
space could be reversed, so the API refuses AI requests rather than fall
back to an unsalted hash.

Behind a proxy the client's address is in ``X-Forwarded-For``. A client can
put anything in that header, but each trusted proxy appends the address it
saw, so the entry ``RADIO_ATLAS_TRUSTED_PROXY_HOPS`` from the right is the
one the outermost trusted proxy recorded. Render runs one proxy.
"""

from __future__ import annotations

import hashlib
import hmac

from fastapi import Request

from app.config import Settings


class VisitorSaltMissingError(RuntimeError):
    pass


def client_address(request: Request, *, trusted_hops: int) -> str:
    forwarded = [
        part.strip()
        for part in request.headers.get("x-forwarded-for", "").split(",")
        if part.strip()
    ]
    if trusted_hops > 0 and forwarded:
        return forwarded[max(len(forwarded) - trusted_hops, 0)]
    return request.client.host if request.client else "unknown"


def visitor_id(request: Request, settings: Settings) -> str:
    salt = settings.radio_atlas_visitor_hash_salt
    if salt is None:
        raise VisitorSaltMissingError("RADIO_ATLAS_VISITOR_HASH_SALT is not set")
    address = client_address(request, trusted_hops=settings.radio_atlas_trusted_proxy_hops)
    digest = hmac.new(salt.get_secret_value().encode(), address.encode(), hashlib.sha256)
    return digest.hexdigest()[:32]
