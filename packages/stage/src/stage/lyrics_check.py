"""Whether a search result has lyrics on LRCLIB: the badge of B5.

The TV and the phones share one checker (docs/PLAN.md section 5.8). One
worker looks songs up one at a time, in the order asked, with the Studio's
lookup rule (core.lrclib), and keeps every answer for the life of the
process. A badge waits at most until its ceiling; past it, or when LRCLIB
fails, it is unknown.
"""

import http.client
import logging
import random
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Literal

from core.lrclib import (
    PAUSE_S,
    LrclibError,
    Paced,
    RateLimited,
    find_lyrics,
    lrclib_get,
)

log = logging.getLogger(__name__)

Status = Literal["synced", "plain", "none", "unknown"]

# The longest a badge waits from its request: BADGES_WITHIN_MS in
# web/src/lyrics-badges.ts, which the TV counts from the search's answer.
CEILING_S = 10.0
# urllib's timeout, which bounds each socket operation, not a whole request:
# a reply that trickles in never ends it, and the name lookup has none. The
# badge's ceiling is what bounds the wait; this only frees the worker sooner
# than the Studio's 15 s would.
LOOKUP_TIMEOUT_S = 3.0
# A 429 without a Retry-After in seconds pauses the lookups this long.
DEFAULT_RETRY_AFTER_S = 60.0
# LRCLIB suggests waiting up to 30% longer than Retry-After.
RETRY_JITTER = 0.3
FAILURES = (LrclibError, OSError, ValueError, http.client.HTTPException)


@dataclass(frozen=True)
class LyricsQuery:
    """What a search result gives the lookup."""

    title: str
    artist: str
    album: str | None = None
    duration_s: float | None = None

    def duration(self) -> int | None:
        """Rounded, as the Studio sends it."""
        return None if self.duration_s is None else round(self.duration_s)

    def key(self) -> tuple:
        """What the lookup sends: an empty album or a duration of 0 is not sent."""
        return (self.title, self.artist, self.album or None, self.duration() or None)


class _Lookup:
    def __init__(self, query: LyricsQuery, deadline: float) -> None:
        self.query = query
        self.deadline = deadline
        self.status: Status = "unknown"
        self.done = threading.Event()

    def finish(self, status: Status) -> None:
        self.status = status
        self.done.set()


def _finished(status: Status) -> _Lookup:
    lookup = _Lookup(LyricsQuery("", ""), 0.0)
    lookup.finish(status)
    return lookup


class Ticket:
    """The statuses of one ask, in its order."""

    def __init__(
        self, lookups: list[_Lookup], deadline: float, clock: Callable[[], float]
    ) -> None:
        self._lookups = lookups
        self._deadline = deadline
        self._clock = clock

    def wait(self) -> list[Status]:
        """Blocks until every status is known or the ceiling passed."""
        for lookup in self._lookups:
            remaining = self._deadline - self._clock()
            if remaining > 0:
                lookup.done.wait(remaining)
        return [
            lookup.status if lookup.done.is_set() else "unknown"
            for lookup in self._lookups
        ]


class LyricsChecker:
    """Call ask(), then step() in tests or start() for the worker thread.

    get(path, params) is LRCLIB's, paced by the caller. clock is the
    checker's own: a ceiling is given in seconds from the ask.
    """

    def __init__(
        self,
        get: Callable,
        *,
        clock: Callable[[], float] = time.monotonic,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._get = get
        self._clock = clock
        self._jitter = jitter
        self._cache: dict[tuple, Status] = {}
        self._queue: deque[_Lookup] = deque()
        self._pending: dict[tuple, _Lookup] = {}
        self._paused_until = float("-inf")
        self._failing = False
        self._stopping = False
        self._changed = threading.Condition()

    def ask(self, queries: list[LyricsQuery], within_s: float) -> Ticket:
        """Queue the lookups of queries; the ticket waits at most within_s."""
        deadline = self._clock() + within_s
        lookups = []
        with self._changed:
            for query in queries:
                key = query.key()
                lookup = self._pending.get(key)
                if key in self._cache:
                    lookup = _finished(self._cache[key])
                elif self._paused_until >= deadline:
                    lookup = _finished("unknown")
                elif lookup is None:
                    lookup = _Lookup(query, deadline)
                    self._pending[key] = lookup
                    self._queue.append(lookup)
                else:
                    lookup.deadline = max(lookup.deadline, deadline)
                lookups.append(lookup)
            self._changed.notify()
        return Ticket(lookups, deadline, self._clock)

    def step(self) -> bool:
        """Run the next lookup someone still waits for.

        False when there is none, or while LRCLIB asked to slow down.
        """
        with self._changed:
            if self._clock() < self._paused_until:
                return False
            self._drop_due_by(self._clock())
            if not self._queue:
                return False
            lookup = self._queue.popleft()
        status = self._look_up(lookup.query)
        with self._changed:
            key = lookup.query.key()
            del self._pending[key]
            if status != "unknown":
                self._cache[key] = status
        lookup.finish(status)
        return True

    def start(self) -> None:
        threading.Thread(target=self._run, name="stage-lyrics", daemon=True).start()

    def stop(self) -> None:
        with self._changed:
            self._stopping = True
            self._changed.notify()

    def _run(self) -> None:
        while True:
            with self._changed:
                while not self._stopping and not self._due():
                    self._changed.wait(self._wait_s())
                if self._stopping:
                    return
            self.step()

    def _due(self) -> bool:
        return bool(self._queue) and self._clock() >= self._paused_until

    def _wait_s(self) -> float | None:
        return None if not self._queue else self._paused_until - self._clock()

    def _drop_due_by(self, moment: float) -> None:
        """Answer unknown, unlooked, the lookups nobody waits for after moment."""
        for lookup in [lookup for lookup in self._queue if lookup.deadline <= moment]:
            self._queue.remove(lookup)
            del self._pending[lookup.query.key()]
            lookup.finish("unknown")

    def _look_up(self, query: LyricsQuery) -> Status:
        try:
            found = find_lyrics(
                self._get, query.title, query.artist, query.album, query.duration()
            )
        except RateLimited as error:
            self._pause(error.retry_after_s)
            return "unknown"
        except FAILURES as error:
            if not self._failing:
                self._failing = True
                log.warning(
                    "LRCLIB lookups fail (%s); new results show no lyrics badge "
                    "until it answers",
                    error,
                )
            return "unknown"
        except Exception:
            # The worker must outlive a bug, or every badge waits its ceiling.
            log.exception("the lyrics lookup of %r failed", query.title)
            return "unknown"
        if self._failing:
            self._failing = False
            log.warning("LRCLIB answers again")
        return "none" if found["status"] == "instrumental" else found["status"]

    def _pause(self, retry_after_s: float | None) -> None:
        wait_s = (retry_after_s or DEFAULT_RETRY_AFTER_S) * (
            1 + RETRY_JITTER * self._jitter()
        )
        log.warning("LRCLIB asked to slow down; lookups pause for %.1f s", wait_s)
        with self._changed:
            self._paused_until = self._clock() + wait_s
            self._drop_due_by(self._paused_until)


def lrclib_checker(sleep: Callable[[float], None] = time.sleep) -> LyricsChecker:
    """The checker of stage serve: LRCLIB itself, paced, with a short timeout."""
    get = partial(lrclib_get, timeout_s=LOOKUP_TIMEOUT_S)
    return LyricsChecker(Paced(get, PAUSE_S, sleep=sleep))
