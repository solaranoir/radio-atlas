from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.errors import QueryCanceled
from pydantic import BaseModel, model_validator
from sqlalchemy.exc import OperationalError

from app.api.errors import APIError
from app.api.router import api_router
from app.main import create_app


def test_create_app_returns_fastapi_application() -> None:
    app = create_app()

    assert isinstance(app, FastAPI)


def test_health_endpoint_returns_200() -> None:
    app = create_app()
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200


def test_openapi_is_available() -> None:
    app = create_app()
    client = TestClient(app)

    response = client.get("/openapi.json")

    assert response.status_code == 200

    body = response.json()

    assert body["info"]["title"] == "SolaraSphere: Radio Atlas API"
    assert body["info"]["version"] == "0.1.0"


def test_swagger_docs_are_available() -> None:
    app = create_app()
    client = TestClient(app)

    response = client.get("/docs")

    assert response.status_code == 200


def test_api_router_uses_v1_prefix() -> None:
    assert api_router.prefix == "/api/v1"


def test_request_id_middleware_generates_request_id() -> None:
    app = create_app()
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert "X-Request-ID" in response.headers
    assert response.headers["X-Request-ID"]


def test_request_id_middleware_preserves_supplied_request_id() -> None:
    app = create_app()
    client = TestClient(app)

    response = client.get(
        "/health",
        headers={
            "X-Request-ID": "radio-atlas-test-request",
        },
    )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "radio-atlas-test-request"


def test_api_error_uses_standard_error_response() -> None:
    app = create_app()

    @app.get("/test-error")
    async def test_error() -> None:
        raise APIError(
            status_code=409,
            code="test_conflict",
            message="Test conflict",
        )

    client = TestClient(app)

    response = client.get("/test-error")

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "test_conflict",
            "message": "Test conflict",
        }
    }


def test_cancelled_query_returns_503_query_timeout() -> None:
    app = create_app()

    @app.get("/test-timeout")
    async def test_timeout() -> None:
        raise OperationalError(
            "SELECT 1", {}, QueryCanceled("canceling statement due to statement timeout")
        )

    response = TestClient(app).get("/test-timeout")

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "query_timeout",
            "message": "The database query took too long. Try a shorter time range.",
        }
    }


def test_other_database_errors_stay_500() -> None:
    app = create_app()

    @app.get("/test-db-down")
    async def test_db_down() -> None:
        raise OperationalError("SELECT 1", {}, Exception("server closed the connection"))

    response = TestClient(app, raise_server_exceptions=False).get("/test-db-down")

    assert response.status_code == 500


def test_validation_error_from_a_model_validator_is_a_422() -> None:
    """A model validator's ValueError used to make the error body unserializable."""

    class Window(BaseModel):
        start: int
        end: int

        @model_validator(mode="after")
        def ordered(self) -> "Window":
            if self.end <= self.start:
                raise ValueError("end must be after start")
            return self

    app = create_app()

    @app.post("/test-window")
    async def test_window(window: Window) -> None:
        return None

    response = TestClient(app).post("/test-window", json={"start": 2, "end": 1})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["details"][0]["ctx"] == {"error": "end must be after start"}
