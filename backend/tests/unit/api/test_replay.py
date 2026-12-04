import asyncio
from datetime import UTC, datetime, timedelta
from typing import cast
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect

from app.api.dependencies import (
    get_replay_session_service,
    get_replay_stream_coordinator,
)
from app.api.routes.replay import _stream_frames
from app.infrastructure.database.models import Spot
from app.main import create_app
from app.replay.session.models import ReplaySession, ReplayState
from app.replay.session.service import ReplaySessionService
from app.replay.streaming.coordinator import ReplayStreamCoordinator
from app.replay.streaming.models import ReplayObservationPage
from app.replay.streaming.tick import ReplaySessionGone, ReplayStreamTick


def _client(
    service: ReplaySessionService,
    coordinator: ReplayStreamCoordinator | None = None,
) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_replay_session_service] = lambda: service

    if coordinator is not None:
        app.dependency_overrides[get_replay_stream_coordinator] = lambda: coordinator

    return TestClient(app)


def test_create_replay_session_returns_201() -> None:
    service = Mock(spec=ReplaySessionService)
    service.create_session.return_value = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 11, 0, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )

    client = _client(service)

    response = client.post(
        "/api/v1/replay/sessions",
        json={
            "start_time": "2026-09-01T10:00:00Z",
            "end_time": "2026-09-01T11:00:00Z",
        },
    )

    assert response.status_code == 201
    service.create_session.assert_called_once()

    call = service.create_session.call_args

    assert call.kwargs["start_time"] == datetime(
        2026,
        9,
        1,
        10,
        0,
        tzinfo=UTC,
    )
    assert call.kwargs["end_time"] == datetime(
        2026,
        9,
        1,
        11,
        0,
        tzinfo=UTC,
    )
    assert call.kwargs["now"].tzinfo is UTC
    assert response.json() == {
        "session_id": "test-session",
        "start_time": "2026-09-01T10:00:00Z",
        "end_time": "2026-09-01T11:00:00Z",
        "position": "2026-09-01T10:00:00Z",
        "state": "paused",
        "speed": 1.0,
        "created_at": "2026-09-30T12:00:00Z",
        "updated_at": "2026-09-30T12:00:00Z",
    }


def test_get_replay_session_returns_session() -> None:
    service = Mock(spec=ReplaySessionService)
    service.get_session.return_value = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 11, 0, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )

    client = _client(service)

    response = client.get(
        "/api/v1/replay/sessions/test-session",
    )

    assert response.status_code == 200
    assert response.json()["session_id"] == "test-session"
    service.get_session.assert_called_once_with("test-session")


def test_get_replay_session_returns_404_when_missing() -> None:
    service = Mock(spec=ReplaySessionService)
    service.get_session.return_value = None

    client = _client(service)

    response = client.get(
        "/api/v1/replay/sessions/missing-session",
    )

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "replay_session_not_found",
            "message": "Replay session not found",
        }
    }
    service.get_session.assert_called_once_with(
        "missing-session",
    )


def test_patch_replay_session_plays_session() -> None:
    service = Mock(spec=ReplaySessionService)

    replay_session = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 11, 0, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )
    replay_session.play(
        now=datetime(2026, 9, 30, 12, 1, tzinfo=UTC),
    )
    service.play_session.return_value = replay_session

    client = _client(service)

    response = client.patch(
        "/api/v1/replay/sessions/test-session",
        json={
            "action": "play",
        },
    )

    assert response.status_code == 200
    assert response.json()["state"] == "playing"

    service.play_session.assert_called_once()
    call = service.play_session.call_args

    assert call.args == ("test-session",)
    assert call.kwargs["now"].tzinfo is UTC


def test_patch_replay_session_pauses_session() -> None:
    service = Mock(spec=ReplaySessionService)

    replay_session = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 11, 0, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )
    replay_session.play(
        now=datetime(2026, 9, 30, 12, 1, tzinfo=UTC),
    )
    replay_session.pause(
        now=datetime(2026, 9, 30, 12, 2, tzinfo=UTC),
    )
    service.pause_session.return_value = replay_session

    client = _client(service)

    response = client.patch(
        "/api/v1/replay/sessions/test-session",
        json={
            "action": "pause",
        },
    )

    assert response.status_code == 200
    assert response.json()["state"] == "paused"

    service.pause_session.assert_called_once()
    call = service.pause_session.call_args

    assert call.args == ("test-session",)
    assert call.kwargs["now"].tzinfo is UTC


def test_patch_replay_session_seeks_session() -> None:
    service = Mock(spec=ReplaySessionService)

    replay_session = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 11, 0, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )
    position = datetime(2026, 9, 1, 10, 30, tzinfo=UTC)
    replay_session.seek(
        position,
        now=datetime(2026, 9, 30, 12, 1, tzinfo=UTC),
    )
    service.seek_session.return_value = replay_session

    client = _client(service)

    response = client.patch(
        "/api/v1/replay/sessions/test-session",
        json={
            "action": "seek",
            "position": "2026-09-01T10:30:00Z",
        },
    )

    assert response.status_code == 200
    assert response.json()["position"] == "2026-09-01T10:30:00Z"

    service.seek_session.assert_called_once()
    call = service.seek_session.call_args

    assert call.args == ("test-session",)
    assert call.kwargs["position"] == position
    assert call.kwargs["now"].tzinfo is UTC


def test_patch_replay_session_sets_speed() -> None:
    service = Mock(spec=ReplaySessionService)

    replay_session = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 11, 0, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )
    replay_session.set_speed(
        2.0,
        now=datetime(2026, 9, 30, 12, 1, tzinfo=UTC),
    )
    service.set_session_speed.return_value = replay_session

    client = _client(service)

    response = client.patch(
        "/api/v1/replay/sessions/test-session",
        json={
            "action": "speed",
            "speed": 2.0,
        },
    )

    assert response.status_code == 200
    assert response.json()["speed"] == 2.0

    service.set_session_speed.assert_called_once()
    call = service.set_session_speed.call_args

    assert call.args == ("test-session",)
    assert call.kwargs["speed"] == 2.0
    assert call.kwargs["now"].tzinfo is UTC


def test_patch_replay_session_seek_requires_position() -> None:
    service = Mock(spec=ReplaySessionService)
    client = _client(service)

    response = client.patch(
        "/api/v1/replay/sessions/test-session",
        json={
            "action": "seek",
        },
    )

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert "position is required for seek" in str(body["error"]["details"])
    service.seek_session.assert_not_called()


def test_patch_replay_session_speed_requires_value() -> None:
    service = Mock(spec=ReplaySessionService)
    client = _client(service)

    response = client.patch(
        "/api/v1/replay/sessions/test-session",
        json={
            "action": "speed",
        },
    )

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert "speed is required for speed change" in str(body["error"]["details"])
    service.set_session_speed.assert_not_called()


def test_patch_replay_session_rejects_unsupported_action() -> None:
    service = Mock(spec=ReplaySessionService)
    client = _client(service)

    response = client.patch(
        "/api/v1/replay/sessions/test-session",
        json={
            "action": "rewind",
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"

    service.play_session.assert_not_called()
    service.pause_session.assert_not_called()
    service.seek_session.assert_not_called()
    service.set_session_speed.assert_not_called()


def test_replay_websocket_accepts_valid_session() -> None:
    service = Mock(spec=ReplaySessionService)

    replay_session = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 11, 0, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )
    service.get_session.return_value = replay_session

    client = _client(service)

    with client.websocket_connect("/api/v1/replay/sessions/test-session/stream") as websocket:
        message = websocket.receive_json()

    assert message["type"] == "session"
    assert message["session_id"] == "test-session"
    assert message["state"] == "paused"
    assert message["position"] == "2026-09-01T10:00:00+00:00"

    service.get_session.assert_called_once_with("test-session")


def test_replay_websocket_closes_for_missing_session() -> None:
    service = Mock(spec=ReplaySessionService)
    service.get_session.return_value = None

    client = _client(service)

    with (
        client.websocket_connect("/api/v1/replay/sessions/missing-session/stream") as websocket,
        pytest.raises(WebSocketDisconnect) as exc_info,
    ):
        websocket.receive_json()

    assert exc_info.value.code == 1008
    service.get_session.assert_called_once_with("missing-session")


def test_replay_websocket_streams_playback_tick() -> None:
    service = Mock(spec=ReplaySessionService)
    coordinator = Mock(spec=ReplayStreamCoordinator)

    replay_session = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 11, 0, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )
    replay_session.play(
        now=datetime(2026, 9, 30, 12, 1, tzinfo=UTC),
    )
    service.get_session.return_value = replay_session

    observation = Spot(
        id=42,
        provider_id=1,
        sequence_number=12345,
        sender_station_id=10,
        receiver_station_id=20,
        sender_callsign="KK7QEA",
        receiver_callsign="W1AW",
        sender_grid="DM25",
        receiver_grid="FN31",
        frequency_hz=14_074_000,
        band="20m",
        mode="FT8",
        snr_db=-12,
        observed_at=datetime(2026, 9, 1, 10, 0, 0, 500000, tzinfo=UTC),
        transmitted_at=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        sender_entity_id=None,
        receiver_entity_id=None,
    )
    tick = ReplayStreamTick(
        position=datetime(2026, 9, 1, 10, 0, 1, tzinfo=UTC),
        page=ReplayObservationPage(
            observations=[observation],
            next_cursor=None,
        ),
        state=ReplayState.PLAYING,
    )

    client = _client(service, coordinator)

    with (
        patch(
            "app.api.routes.replay.REPLAY_STREAM_TICK_INTERVAL",
            timedelta(milliseconds=1),
        ),
        patch(
            "app.api.routes.replay.run_replay_stream_tick",
            return_value=tick,
        ),
        client.websocket_connect("/api/v1/replay/sessions/test-session/stream") as websocket,
    ):
        session_message = websocket.receive_json()
        observation_message = websocket.receive_json()

    assert session_message["type"] == "session"

    assert observation_message == {
        "type": "observations",
        "session_id": "test-session",
        "state": "playing",
        "position": "2026-09-01T10:00:01+00:00",
        "observations": [
            {
                "id": 42,
                "provider_id": 1,
                "sequence_number": 12345,
                "sender_station_id": 10,
                "receiver_station_id": 20,
                "sender_callsign": "KK7QEA",
                "receiver_callsign": "W1AW",
                "sender_grid": "DM25",
                "receiver_grid": "FN31",
                "frequency_hz": 14_074_000,
                "band": "20m",
                "mode": "FT8",
                "snr_db": -12,
                "observed_at": "2026-09-01T10:00:00.500000Z",
                "transmitted_at": "2026-09-01T10:00:00Z",
                "sender_entity_id": None,
                "receiver_entity_id": None,
            }
        ],
        "truncated": False,
    }


class _LeavingWebSocket:
    """A client that receives the session message, then disconnects."""

    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []
        self._left = asyncio.Event()

    async def send_json(self, data: dict[str, object]) -> None:
        self.sent.append(data)
        self._left.set()

    async def receive(self) -> dict[str, object]:
        await self._left.wait()
        return {"type": "websocket.disconnect", "code": 1001}


async def test_replay_stream_ends_when_client_leaves_a_paused_session() -> None:
    """A paused stream sends nothing; it must still notice the client leaving (#127).

    Calls the stream loop directly: Starlette's TestClient cancels the handler
    on close, which would hide a loop that never ends.
    """

    replay_session = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 11, 0, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )
    websocket = _LeavingWebSocket()
    with (
        patch("app.api.routes.replay.REPLAY_STREAM_TICK_INTERVAL", timedelta(milliseconds=5)),
        # Paused: every tick sends nothing.
        patch("app.api.routes.replay.run_replay_stream_tick", return_value=None),
    ):
        await asyncio.wait_for(
            _stream_frames(
                cast(WebSocket, websocket),
                "test-session",
                replay_session,
                Mock(spec=ReplaySessionService),
                Mock(spec=ReplayStreamCoordinator),
            ),
            timeout=5,
        )

    assert [message["type"] for message in websocket.sent] == ["session"]


@pytest.mark.parametrize(
    ("method", "call", "body", "message"),
    [
        (
            "post",
            "create_session",
            {"start_time": "2026-09-01T11:00:00Z", "end_time": "2026-09-01T10:00:00Z"},
            "start_time must be before end_time",
        ),
        (
            "patch",
            "seek_session",
            {"action": "seek", "position": "2026-09-02T00:00:00Z"},
            "position must be within replay window",
        ),
        (
            "patch",
            "set_session_speed",
            {"action": "speed", "speed": 0},
            "playback speed must be greater than zero",
        ),
    ],
)
def test_invalid_replay_requests_return_422(
    method: str, call: str, body: dict[str, object], message: str
) -> None:
    service = Mock(spec=ReplaySessionService)
    getattr(service, call).side_effect = ValueError(message)
    client = _client(service)

    url = "/api/v1/replay/sessions" + ("" if method == "post" else "/test-session")
    response = getattr(client, method)(url, json=body)

    assert response.status_code == 422
    assert response.json() == {"error": {"code": "invalid_replay_request", "message": message}}


def test_patch_replay_session_returns_404_envelope_when_missing() -> None:
    service = Mock(spec=ReplaySessionService)
    service.pause_session.return_value = None

    response = _client(service).patch(
        "/api/v1/replay/sessions/missing-session", json={"action": "pause"}
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "replay_session_not_found"


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (
            "/api/v1/replay/sessions",
            {"start_time": "2026-11-29T00:00:00", "end_time": "2026-11-29T03:00:00Z"},
        ),
        (
            "/api/v1/replay/sessions/test-session",
            {"action": "seek", "position": "2026-11-29T01:00:00"},
        ),
    ],
)
def test_replay_rejects_timestamps_without_timezone(path: str, body: dict[str, str]) -> None:
    service = Mock(spec=ReplaySessionService)
    client = _client(service)

    response = (client.post if "action" not in body else client.patch)(path, json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    service.create_session.assert_not_called()
    service.seek_session.assert_not_called()


def test_replay_converts_timestamps_to_utc() -> None:
    service = Mock(spec=ReplaySessionService)
    service.seek_session.return_value = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 11, 29, tzinfo=UTC),
        end_time=datetime(2026, 11, 29, 3, tzinfo=UTC),
        now=datetime(2026, 12, 1, tzinfo=UTC),
    )

    response = _client(service).patch(
        "/api/v1/replay/sessions/test-session",
        json={"action": "seek", "position": "2026-11-29T03:00:00+02:00"},
    )

    assert response.status_code == 200
    position = service.seek_session.call_args.kwargs["position"]
    assert position == datetime(2026, 11, 29, 1, tzinfo=UTC)
    assert position.tzinfo is UTC


class _ClosableWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []
        self.close_code: int | None = None

    async def send_json(self, data: dict[str, object]) -> None:
        self.sent.append(data)

    async def receive(self) -> dict[str, object]:
        await asyncio.Event().wait()  # the client never leaves
        raise AssertionError

    async def close(self, code: int = 1000) -> None:
        self.close_code = code


async def test_replay_stream_closes_1008_when_session_expires_mid_stream() -> None:
    """A session deleted while its socket is open closes it like at connect (#121)."""

    replay_session = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 11, 0, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )
    websocket = _ClosableWebSocket()
    with (
        patch("app.api.routes.replay.REPLAY_STREAM_TICK_INTERVAL", timedelta(milliseconds=5)),
        patch(
            "app.api.routes.replay.run_replay_stream_tick",
            side_effect=ReplaySessionGone("test-session"),
        ),
    ):
        await asyncio.wait_for(
            _stream_frames(
                cast(WebSocket, websocket),
                "test-session",
                replay_session,
                Mock(spec=ReplaySessionService),
                Mock(spec=ReplayStreamCoordinator),
            ),
            timeout=5,
        )

    assert websocket.close_code == 1008
    assert [message["type"] for message in websocket.sent] == ["session"]
