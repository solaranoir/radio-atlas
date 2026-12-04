from datetime import datetime, timedelta

from app.replay.session.models import ReplaySession
from app.replay.streaming.models import ReplayObservationPage
from app.replay.streaming.source import ReplayObservationSource

# Most observations in one stream frame: the newest in the frame's window.
# The frontend draws only its newest 500 buffered observations (REPLAY_BUFFER_LIMIT
# in frontend/src/replay/replayBuffer.ts), so a larger frame is fetched,
# serialized and sent only to be discarded. At 60x during a busy hour a window
# holds about 16,000 observations (6 MB of JSON); see issue #126.
MAX_FRAME_OBSERVATIONS = 500


class ReplayStreamCoordinator:
    def __init__(
        self,
        *,
        source: ReplayObservationSource,
    ) -> None:
        self._source = source

    def advance(
        self,
        replay_session: ReplaySession,
        *,
        elapsed: timedelta,
        now: datetime,
    ) -> ReplayObservationPage:
        window_start = replay_session.position

        replay_session.advance(
            elapsed,
            now=now,
        )

        window_end = replay_session.position

        if window_end == window_start:
            return ReplayObservationPage(
                observations=[],
                next_cursor=None,
            )

        return self.fetch_window(
            start_time=window_start,
            end_time=window_end,
        )

    def fetch_window(
        self,
        *,
        start_time: datetime,
        end_time: datetime,
    ) -> ReplayObservationPage:
        """The newest ``MAX_FRAME_OBSERVATIONS`` observations in the window."""

        return self._source.fetch_latest(
            start_time=start_time,
            end_time=end_time,
            limit=MAX_FRAME_OBSERVATIONS,
        )
