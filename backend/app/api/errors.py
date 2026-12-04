from collections.abc import Sequence
from typing import Any, cast

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import (
    RequestValidationError,
    ResponseValidationError,
)
from fastapi.responses import JSONResponse
from psycopg.errors import QueryCanceled
from pydantic import BaseModel
from sqlalchemy.exc import OperationalError


class APIError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message

        super().__init__(message)


class APIErrorDetail(BaseModel):
    code: str
    message: str


class APIErrorResponse(BaseModel):
    error: APIErrorDetail


class ValidationErrorDetail(APIErrorDetail):
    details: list[dict[str, object]]


class ValidationErrorResponse(BaseModel):
    error: ValidationErrorDetail


async def api_error_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    api_error = cast(APIError, exc)

    return JSONResponse(
        status_code=api_error.status_code,
        content={
            "error": {
                "code": api_error.code,
                "message": api_error.message,
            }
        },
    )


async def response_validation_error_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    if not isinstance(exc, ResponseValidationError):
        raise exc

    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "response_validation_error",
                "message": "Response validation failed",
            }
        },
    )


def _json_safe_errors(errors: Sequence[Any]) -> list[Any]:
    """Pydantic errors with their context made JSON-safe.

    A model validator that raises ``ValueError`` puts the exception object in
    ``ctx["error"]``; serializing it as-is turned a 422 into a 500.
    """

    safe = []
    for error in errors:
        error = dict(error)
        if isinstance(error.get("ctx"), dict):
            error["ctx"] = {key: str(value) for key, value in error["ctx"].items()}
        safe.append(error)
    return cast(list[Any], jsonable_encoder(safe))


async def request_validation_error_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        raise exc

    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "validation_error",
                "message": "Request validation failed",
                "details": _json_safe_errors(exc.errors()),
            }
        },
    )


async def database_error_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    """Statements cancelled by the statement timeout become a 503.

    Any other operational error (for example, the database restarting) is
    re-raised and stays a 500.
    """

    error = cast(OperationalError, exc)
    if not isinstance(error.orig, QueryCanceled):
        raise exc

    return JSONResponse(
        status_code=503,
        content={
            "error": {
                "code": "query_timeout",
                "message": "The database query took too long. Try a shorter time range.",
            }
        },
    )
