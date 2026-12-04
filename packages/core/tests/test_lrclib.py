import io
import urllib.error
import urllib.request
from email.message import Message
from importlib import metadata

import pytest
from core.lrclib import (
    USER_AGENT,
    LrclibError,
    Paced,
    RateLimited,
    classify,
    find_lyrics,
    lrclib_get,
)

SYNCED = {"syncedLyrics": "[00:01.00] Line one", "plainLyrics": "Line one"}
PLAIN = {"syncedLyrics": None, "plainLyrics": "Line one\nLine two"}
INSTRUMENTAL = {"instrumental": True, "syncedLyrics": None, "plainLyrics": None}
EMPTY = {"syncedLyrics": "", "plainLyrics": " "}


def test_classify_in_status_order() -> None:
    assert classify(None) == "none"
    assert classify(INSTRUMENTAL | SYNCED) == "instrumental"
    assert classify(SYNCED) == "synced"
    assert classify(PLAIN) == "plain"
    assert classify(EMPTY) == "none"


def test_find_lyrics_answers_the_status_and_the_record_that_won() -> None:
    def get(path: str, params: dict):
        return {"/api/get": (200, EMPTY), "/api/search": (200, [PLAIN])}[path]

    assert find_lyrics(get, "Song Title", "Artist Name", None, None) == {
        "status": "plain",
        "record": PLAIN,
    }


def test_paced_waits_between_requests_only() -> None:
    waits: list[float] = []
    paced = Paced(lambda path, params: (200, path), 0.3, sleep=waits.append)

    assert paced("/a", {}) == (200, "/a")
    assert paced("/b", {}) == (200, "/b")

    assert waits == [0.3]


def test_user_agent_names_the_project_and_version() -> None:
    assert USER_AGENT == (
        f"karaoke-night/{metadata.version('core')} "
        "(https://github.com/FabioFischer/karaoke-night)"
    )


class FakeUrlopen:
    """urllib.request.urlopen answering one reply, recording each request."""

    def __init__(self, reply) -> None:
        self.reply = reply
        self.requests: list[tuple[urllib.request.Request, float]] = []

    def __call__(self, request: urllib.request.Request, timeout: float):
        self.requests.append((request, timeout))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


class Reply(io.BytesIO):
    status = 200


def http_error(code: int, headers: dict[str, str]) -> urllib.error.HTTPError:
    message = Message()
    for name, value in headers.items():
        message[name] = value
    return urllib.error.HTTPError("https://lrclib.net", code, "", message, None)


def test_get_answers_the_status_and_the_body_with_the_user_agent(monkeypatch) -> None:
    urlopen = FakeUrlopen(Reply(b'{"id": 1}'))
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)

    assert lrclib_get("/api/get", {"track_name": "A B"}, timeout_s=3.0) == (
        200,
        {"id": 1},
    )

    request, timeout = urlopen.requests[0]
    assert request.full_url == "https://lrclib.net/api/get?track_name=A+B"
    assert request.get_header("User-agent") == USER_AGENT
    assert timeout == 3.0


def test_get_answers_an_error_status_without_a_body(monkeypatch) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", FakeUrlopen(http_error(404, {})))

    assert lrclib_get("/api/get", {}) == (404, None)


@pytest.mark.parametrize(
    ("headers", "retry_after_s"),
    [({"Retry-After": "30"}, 30.0), ({}, None), ({"Retry-After": "soon"}, None)],
    ids=["seconds", "missing", "unreadable"],
)
def test_a_429_raises_rate_limited_with_its_retry_after(
    monkeypatch, headers, retry_after_s
) -> None:
    monkeypatch.setattr(
        urllib.request, "urlopen", FakeUrlopen(http_error(429, headers))
    )

    with pytest.raises(RateLimited) as raised:
        lrclib_get("/api/get", {})

    assert raised.value.retry_after_s == retry_after_s
    assert isinstance(raised.value, LrclibError)
