import io
import logging
import time
import urllib.request

import pytest
from core.lrclib import PAUSE_S, RateLimited
from stage.lyrics_check import (
    CEILING_S,
    LOOKUP_TIMEOUT_S,
    LyricsChecker,
    LyricsQuery,
    lrclib_checker,
)

SYNCED = {"syncedLyrics": "[00:01.00] Line one", "plainLyrics": "Line one"}
PLAIN = {"syncedLyrics": None, "plainLyrics": "Line one"}
INSTRUMENTAL = {"instrumental": True, "syncedLyrics": None, "plainLyrics": None}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeLrclib:
    """LRCLIB's get by track name: a record, None for no lyrics, or an error."""

    def __init__(self, records: dict | None = None) -> None:
        self.records = records or {}
        self.asked: list[tuple[str, dict]] = []

    def __call__(self, path: str, params: dict):
        self.asked.append((path, params))
        record = self.records.get(params["track_name"])
        if isinstance(record, Exception):
            raise record
        if path == "/api/search":
            return 200, []
        return (404, None) if record is None else (200, record)

    def tracks(self) -> list[str]:
        """The track of each lookup, in order: /api/get starts every lookup."""
        return [
            params["track_name"] for path, params in self.asked if path == "/api/get"
        ]


def query(title: str, **fields) -> LyricsQuery:
    return LyricsQuery(title=title, artist="Artist Name", **fields)


@pytest.fixture
def clock() -> Clock:
    return Clock()


def checker_of(lrclib: FakeLrclib, clock: Clock, jitter: float = 0.0) -> LyricsChecker:
    return LyricsChecker(lrclib, clock=clock, jitter=lambda: jitter)


def run(checker: LyricsChecker) -> None:
    while checker.step():
        pass


def at_once(ticket) -> list[str]:
    """The statuses, known before any wait: the fake clock never moves a real
    wait on, which takes the ceiling's seconds."""
    started = time.monotonic()
    statuses = ticket.wait()
    assert time.monotonic() - started < 1.0
    return statuses


def test_each_status_of_lrclib_becomes_a_badge_status(clock) -> None:
    lrclib = FakeLrclib({"Synced": SYNCED, "Plain": PLAIN, "Instr": INSTRUMENTAL})
    checker = checker_of(lrclib, clock)
    names = ["Synced", "Plain", "Instr", "Missing"]
    ticket = checker.ask([query(name) for name in names], CEILING_S)

    run(checker)

    assert ticket.wait() == ["synced", "plain", "none", "none"]


def test_the_lookup_sends_what_the_studio_sends(clock) -> None:
    lrclib = FakeLrclib({"Song Title": SYNCED})
    checker = checker_of(lrclib, clock)
    checker.ask([query("Song Title", album="Album Name", duration_s=199.6)], CEILING_S)

    run(checker)

    assert lrclib.asked == [
        (
            "/api/get",
            {
                "track_name": "Song Title",
                "artist_name": "Artist Name",
                "album_name": "Album Name",
                "duration": 200,
            },
        )
    ]


def test_lookups_run_one_at_a_time_in_the_order_asked(clock) -> None:
    lrclib = FakeLrclib()
    checker = checker_of(lrclib, clock)
    checker.ask([query("A")], CEILING_S)
    checker.ask([query("B"), query("C")], CEILING_S)
    checker.ask([query("D")], CEILING_S)

    assert checker.step() is True
    assert lrclib.tracks() == ["A"]
    run(checker)

    assert lrclib.tracks() == ["A", "B", "C", "D"]


def test_a_known_song_answers_from_the_cache_without_a_lookup(clock) -> None:
    lrclib = FakeLrclib({"A": PLAIN})
    checker = checker_of(lrclib, clock)
    checker.ask([query("A", duration_s=200.2)], CEILING_S)
    run(checker)

    ticket = checker.ask([query("A", duration_s=199.8)], CEILING_S)

    assert ticket.wait() == ["plain"]
    assert checker.step() is False
    assert lrclib.tracks() == ["A"]


def test_the_cache_tells_apart_what_the_lookup_uses(clock) -> None:
    lrclib = FakeLrclib()
    checker = checker_of(lrclib, clock)
    checker.ask([query("A", album="One", duration_s=200)], CEILING_S)
    run(checker)

    checker.ask(
        [
            query("A", album="Two", duration_s=200),
            query("A", album="One", duration_s=210),
            LyricsQuery(title="A", artist="Other", album="One", duration_s=200),
        ],
        CEILING_S,
    )
    run(checker)

    assert lrclib.tracks() == ["A", "A", "A", "A"]


def test_a_song_asked_twice_while_waiting_is_looked_up_once(clock) -> None:
    lrclib = FakeLrclib({"A": SYNCED})
    checker = checker_of(lrclib, clock)
    first = checker.ask([query("A")], CEILING_S)
    second = checker.ask([query("A")], CEILING_S)

    run(checker)

    assert first.wait() == second.wait() == ["synced"]
    assert lrclib.tracks() == ["A"]


@pytest.mark.parametrize(
    "error",
    [OSError("network down"), TimeoutError("timed out"), ValueError("not JSON")],
    ids=["network", "timeout", "unreadable"],
)
def test_a_failed_lookup_is_unknown_and_tried_again_next_time(clock, error) -> None:
    lrclib = FakeLrclib({"A": error})
    checker = checker_of(lrclib, clock)
    ticket = checker.ask([query("A")], CEILING_S)
    run(checker)
    assert ticket.wait() == ["unknown"]

    lrclib.records["A"] = SYNCED
    again = checker.ask([query("A")], CEILING_S)
    run(checker)

    assert again.wait() == ["synced"]


def test_an_http_error_answer_is_unknown(clock) -> None:
    checker = checker_of(lambda path, params: (500, None), clock)
    ticket = checker.ask([query("A")], CEILING_S)

    run(checker)

    assert ticket.wait() == ["unknown"]


def test_past_the_ceiling_an_answer_not_found_yet_is_unknown(clock) -> None:
    lrclib = FakeLrclib({"A": SYNCED, "B": SYNCED})
    checker = checker_of(lrclib, clock)
    ticket = checker.ask([query("A"), query("B")], CEILING_S)
    checker.step()

    clock.now += CEILING_S

    assert ticket.wait() == ["synced", "unknown"]


def test_a_lookup_nobody_waits_for_any_more_is_skipped(clock) -> None:
    lrclib = FakeLrclib()
    checker = checker_of(lrclib, clock)
    checker.ask([query("A")], CEILING_S)
    clock.now += 5
    checker.ask([query("B")], CEILING_S)

    clock.now += CEILING_S - 5
    run(checker)

    assert lrclib.tracks() == ["B"]


def test_a_song_asked_again_waits_until_the_later_ceiling(clock) -> None:
    lrclib = FakeLrclib()
    checker = checker_of(lrclib, clock)
    checker.ask([query("A")], CEILING_S)
    clock.now += 5
    later = checker.ask([query("A")], CEILING_S)

    clock.now += CEILING_S - 5
    run(checker)

    assert lrclib.tracks() == ["A"]
    assert later.wait() == ["none"]


def test_a_429_pauses_the_lookups_for_its_retry_after_and_some(clock, caplog) -> None:
    lrclib = FakeLrclib({"A": RateLimited(30.0)})
    # The jitter adds up to 30% of the wait: half of it here.
    checker = checker_of(lrclib, clock, jitter=0.5)
    ticket = checker.ask([query("A")], CEILING_S)
    behind = checker.ask([query("B")], 60.0)

    with caplog.at_level(logging.WARNING, logger="stage"):
        assert checker.step() is True

    assert ticket.wait() == ["unknown"]
    assert caplog.messages == ["LRCLIB asked to slow down; lookups pause for 34.5 s"]
    clock.now += 34.4
    assert checker.step() is False
    clock.now += 0.1
    run(checker)
    assert lrclib.tracks() == ["A", "B"]
    assert behind.wait() == ["none"]


def test_during_a_pause_a_badge_it_would_outlast_is_unknown_at_once(clock) -> None:
    lrclib = FakeLrclib({"A": RateLimited(30.0)})
    checker = checker_of(lrclib, clock)
    checker.ask([query("A")], CEILING_S)
    waiting = checker.ask([query("B")], CEILING_S)
    checker.step()

    asked = checker.ask([query("C")], CEILING_S)

    assert at_once(waiting) == ["unknown"]
    assert at_once(asked) == ["unknown"]
    clock.now += 30
    run(checker)
    assert lrclib.tracks() == ["A"]


@pytest.mark.parametrize("within_s", [0.0, -3.0])
def test_a_badge_whose_time_is_up_is_unknown_at_once_and_asks_nothing(
    clock, within_s
) -> None:
    lrclib = FakeLrclib({"Known": PLAIN})
    checker = checker_of(lrclib, clock)
    checker.ask([query("Known")], CEILING_S)
    run(checker)

    ticket = checker.ask([query("Known"), query("New")], within_s)

    assert at_once(ticket) == ["plain", "unknown"]
    assert checker.step() is False
    assert lrclib.tracks() == ["Known"]


def test_a_429_without_a_readable_retry_after_pauses_60_s(clock) -> None:
    lrclib = FakeLrclib({"A": RateLimited(None)})
    checker = checker_of(lrclib, clock)
    checker.ask([query("A")], CEILING_S)
    checker.step()
    checker.ask([query("B")], 120.0)

    clock.now += 59.9
    assert checker.step() is False
    clock.now += 0.1
    assert checker.step() is True


def test_failures_are_logged_once_until_lrclib_answers_again(clock, caplog) -> None:
    lrclib = FakeLrclib({"A": OSError("down"), "B": OSError("down"), "C": SYNCED})
    checker = checker_of(lrclib, clock)
    checker.ask([query("A"), query("B"), query("C")], CEILING_S)

    with caplog.at_level(logging.WARNING, logger="stage"):
        run(checker)

    assert caplog.messages == [
        "LRCLIB lookups fail (down); new results show no lyrics badge until it answers",
        "LRCLIB answers again",
    ]


def test_a_bug_in_a_lookup_answers_unknown_and_the_next_ones_run(clock, caplog) -> None:
    lrclib = FakeLrclib({"A": KeyError("broken"), "B": SYNCED})
    checker = checker_of(lrclib, clock)
    ticket = checker.ask([query("A"), query("B")], CEILING_S)

    with caplog.at_level(logging.ERROR, logger="stage"):
        run(checker)

    assert ticket.wait() == ["unknown", "synced"]
    assert "the lyrics lookup of 'A' failed" in caplog.messages


def test_the_worker_thread_looks_up_and_stops() -> None:
    checker = LyricsChecker(FakeLrclib({"A": SYNCED}))
    checker.start()
    try:
        assert checker.ask([query("A")], 5.0).wait() == ["synced"]
    finally:
        checker.stop()


class Reply(io.BytesIO):
    status = 200


def test_lrclib_is_asked_with_a_short_timeout_and_the_pause_between(
    monkeypatch,
) -> None:
    timeouts: list[float] = []

    def urlopen(request, timeout):
        timeouts.append(timeout)
        return Reply(b'{"syncedLyrics": "[00:01.00] Line"}')

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    sleeps: list[float] = []
    checker = lrclib_checker(sleep=sleeps.append)
    ticket = checker.ask([query("A"), query("B")], CEILING_S)

    run(checker)

    assert ticket.wait() == ["synced", "synced"]
    assert timeouts == [LOOKUP_TIMEOUT_S, LOOKUP_TIMEOUT_S]
    assert sleeps == [PAUSE_S]
