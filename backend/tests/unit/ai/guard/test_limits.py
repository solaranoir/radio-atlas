from app.ai.guard.limits import RateLimiter, RateLimits, SlidingWindow


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_window_allows_its_limit_then_waits_for_the_oldest_to_expire() -> None:
    clock = Clock()
    window = SlidingWindow(2, 60, clock=clock)

    window.record("a")
    clock.now += 10
    window.record("a")

    assert window.retry_after("a") == 50
    clock.now += 50
    assert window.retry_after("a") is None


def test_keys_are_independent_and_forgotten_when_idle() -> None:
    clock = Clock()
    window = SlidingWindow(1, 60, clock=clock)

    window.record("a")

    assert window.retry_after("b") is None
    clock.now += 61
    assert window.retry_after("a") is None
    assert window._events == {}


def test_memory_is_bounded() -> None:
    clock = Clock()
    window = SlidingWindow(1, 60, clock=clock, max_keys=3)

    for key in "abcde":
        clock.now += 1
        window.record(key)

    assert len(window._events) <= 3
    assert window.retry_after("e") is not None


def test_the_limiter_names_the_limit_that_blocks() -> None:
    limiter = RateLimiter(RateLimits(visitor_calls=5, regenerations=1), clock=Clock())

    limiter.record("v1", "story")

    assert limiter.check("v1", None) is None
    blocked = limiter.check("v2", "story")
    assert blocked is not None and blocked[0] == "regeneration"
