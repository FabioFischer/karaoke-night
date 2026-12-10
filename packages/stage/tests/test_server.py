import logging
import math
import shutil
import time
from dataclasses import asdict
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from stage.lyrics_check import LyricsChecker
from stage.player import ListenerSilent
from stage.playlist import Playlist
from stage.search import OFFLINE_NOTICE, Found, Result
from stage.search import find as search_find
from stage.server import AddRequest, LyricsRequest, create_app
from stage.session import Session

FIRST = "first-song--artist-name--a1b2c3"
SECOND = "second-song--artist-name--d4e5f6"
STEMS = ("lead", "backing", "drums", "bass", "guitar", "piano", "other")
# Sung after the count's 4 s, so a start plays at once.
LYRICS = "[00:05.00] Line one\r\n[00:07.50][00:10.00] Line two\r\n"
EARLY = "early-song--artist-name--e7f8a9"


class FakeLrclib:
    """LRCLIB's get: the /api/get reply of each track, else 404, and no hits."""

    def __init__(self) -> None:
        self.records: dict[str, tuple[int, object]] = {}
        self.asked: list[tuple[str, dict]] = []

    def __call__(self, path: str, params: dict):
        self.asked.append((path, params))
        if path == "/api/search":
            return 200, []
        return self.records.get(params["track_name"], (404, None))


class Stage:
    """The Stage API over a library of two packages, a fake player and no Studio.

    Its lyrics checker, over a fake LRCLIB, runs once the fixture starts it.
    """

    def __init__(self, packages, player, web: Path | None = None) -> None:
        packages.add(FIRST, title="First Song", duration_s=200.0, lyrics=LYRICS)
        packages.add(SECOND, title="Second Song", duration_s=180.0)
        self.library = packages.path
        self.player = player
        self.playlist = Playlist(packages.path, None)
        self.session = Session(self.playlist, packages.path, player, follow=False)
        self.queries: list[str] = []
        self.found = Found([])
        self.lrclib = FakeLrclib()
        self.checker = LyricsChecker(self.lrclib)
        self.client = TestClient(
            create_app(
                packages.path,
                self.playlist,
                self.session,
                web=web,
                find=self.find,
                lyrics=self.checker,
            )
        )

    def find(self, query: str) -> Found:
        self.queries.append(query)
        return self.found

    def add(self, song_id: str) -> dict:
        response = self.client.post(
            "/api/playlist",
            json={"title": "T", "artist": "A", "origin": "library", "song_id": song_id},
        )
        assert response.status_code == 201, response.text
        return response.json()


@pytest.fixture
def stage(packages, player):
    stage = Stage(packages, player)
    stage.checker.start()
    yield stage
    stage.checker.stop()


def test_state_of_a_new_stage(stage) -> None:
    response = stage.client.get("/api/state")

    assert response.status_code == 200
    assert response.json() == {
        "session": {
            "state": "setup",
            "entry_id": None,
            "muted": ["lead"],
            "key": 0,
            "position_s": None,
            "duration_s": None,
            "error": None,
            "detail": None,
            "paused": False,
            "volumes": None,
            "previewing": False,
            "stems": [],
        },
        "playlist": [],
    }


def test_preview_and_its_stop_answer_the_state(stage, player) -> None:
    entry = stage.add(FIRST)

    previewing = stage.client.post("/api/session/preview")
    stopped = stage.client.post("/api/session/preview/stop")
    again = stage.client.post("/api/session/preview/stop")

    assert previewing.status_code == 200
    session = previewing.json()["session"]
    # LYRICS' first line is at 5 s, so the excerpt starts at 2 s.
    assert (
        session["state"],
        session["entry_id"],
        session["previewing"],
        session["position_s"],
    ) == ("setup", entry["id"], True, 2.0)
    assert "position_at_s" not in session
    assert stopped.status_code == 200
    session = stopped.json()["session"]
    assert (session["previewing"], session["position_s"]) == (False, None)
    # A late click, once the excerpt ended, answers as a stop does.
    assert again.status_code == 200
    assert again.json()["session"]["previewing"] is False
    assert player.names().count("seek") == 1
    assert player.names().count("stop") == 1


def test_preview_refusals_carry_a_code(stage, player) -> None:
    empty = stage.client.post("/api/session/preview")
    stage.add(FIRST)
    player.failures["load"] = ListenerSilent("the karaoke listener did not answer")
    silent = stage.client.post("/api/session/preview")

    assert (empty.status_code, empty.json()["error"]) == (409, "no_song")
    assert (silent.status_code, silent.json()["error"]) == (502, "listener_silent")
    session = stage.client.get("/api/state").json()["session"]
    assert (session["state"], session["previewing"]) == ("setup", False)


def test_pause_and_resume_answer_the_state(stage, player) -> None:
    stage.add(FIRST)
    stage.client.post("/api/session/start")

    paused = stage.client.post("/api/session/pause")
    again = stage.client.post("/api/session/pause")
    resumed = stage.client.post("/api/session/resume")
    not_paused = stage.client.post("/api/session/resume")

    assert paused.status_code == 200
    assert (paused.json()["session"]["state"], paused.json()["session"]["paused"]) == (
        "playing",
        True,
    )
    assert (again.status_code, again.json()["error"]) == (409, "wrong_state")
    assert resumed.json()["session"]["paused"] is False
    assert (not_paused.status_code, not_paused.json()["error"]) == (409, "wrong_state")
    assert player.names().count("pause") == 1
    assert player.names().count("resume") == 1
    assert player.names().count("play") == 1


def test_volumes_are_set_in_db_and_answer_the_state(stage, player) -> None:
    response = stage.client.put(
        "/api/session/volumes", json={"music_db": -12.5, "voice_db": 3}
    )

    assert response.status_code == 200
    assert response.json()["session"]["volumes"] == {
        "music_db": -12.5,
        "voice_db": 3.0,
    }
    assert player.calls == [
        ("set_volume_db", "Music", -12.5),
        ("set_volume_db", "Mic 1", 3.0),
        ("set_volume_db", "Mic 2", 3.0),
    ]
    state = stage.client.get("/api/state").json()["session"]
    assert state["volumes"] == {"music_db": -12.5, "voice_db": 3.0}


@pytest.mark.parametrize(
    "body",
    [
        '{"music_db": -3}',
        '{"music_db": "loud", "voice_db": 0}',
    ],
)
def test_volumes_that_are_not_two_numbers_are_invalid(stage, player, body) -> None:
    response = stage.client.put(
        "/api/session/volumes",
        content=body,
        headers={"content-type": "application/json"},
    )

    assert (response.status_code, response.json()["error"]) == (422, "invalid_request")
    assert player.calls == []


def test_a_reaper_error_on_volumes_answers_502(stage, player) -> None:
    player.failures["set_volume_db"] = ListenerSilent("the listener did not answer")

    response = stage.client.put(
        "/api/session/volumes", json={"music_db": 0, "voice_db": 0}
    )

    assert response.status_code == 502
    assert response.json() == {
        "error": "listener_silent",
        "detail": "the listener did not answer",
    }


def test_move_answers_the_state_with_the_new_order(stage) -> None:
    first = stage.add(FIRST)
    second = stage.add(SECOND)
    third = stage.add(SECOND)

    response = stage.client.post(f"/api/playlist/{third['id']}/move", json={"by": -1})

    assert response.status_code == 200
    assert [entry["id"] for entry in response.json()["playlist"]] == [
        first["id"],
        third["id"],
        second["id"],
    ]
    assert response.json()["session"]["entry_id"] == first["id"]


def test_the_first_entry_moves_in_the_setup(stage) -> None:
    first = stage.add(FIRST)
    second = stage.add(SECOND)

    response = stage.client.post(f"/api/playlist/{first['id']}/move", json={"by": 1})

    assert response.status_code == 200
    assert [entry["id"] for entry in response.json()["playlist"]] == [
        second["id"],
        first["id"],
    ]
    assert response.json()["session"]["entry_id"] == second["id"]


def test_move_refusals(stage) -> None:
    first = stage.add(FIRST)
    second = stage.add(SECOND)
    stage.client.post("/api/session/start")

    current = stage.client.post(f"/api/playlist/{first['id']}/move", json={"by": 1})
    unknown = stage.client.post("/api/playlist/unknown/move", json={"by": 1})
    edge = stage.client.post(f"/api/playlist/{second['id']}/move", json={"by": -1})

    assert (current.status_code, current.json()["error"]) == (409, "entry_current")
    assert (unknown.status_code, unknown.json()["error"]) == (404, "unknown_entry")
    assert edge.status_code == 200
    assert [entry["id"] for entry in edge.json()["playlist"]] == [
        first["id"],
        second["id"],
    ]


@pytest.mark.parametrize("body", [{}, {"by": 2}, {"by": 0}, {"by": True}, {"by": "1"}])
def test_a_move_by_anything_but_one_place_is_invalid(stage, body) -> None:
    stage.add(FIRST)
    second = stage.add(SECOND)
    third = stage.add(SECOND)

    response = stage.client.post(f"/api/playlist/{third['id']}/move", json=body)

    assert (response.status_code, response.json()["error"]) == (422, "invalid_request")
    assert [entry["id"] for entry in stage.client.get("/api/state").json()["playlist"]][
        1:
    ] == [second["id"], third["id"]]


def test_state_lists_the_stems_of_the_song_of_the_session_in_setup(stage) -> None:
    stage.client.post(
        "/api/playlist",
        json={
            "title": "New Song",
            "artist": "Artist Name",
            "origin": "ytmusic",
            "video_id": "YYYYYYYYYYY",
        },
    )
    not_in_library = stage.client.get("/api/state").json()["session"]
    stage.client.post("/api/session/skip")
    stage.add(FIRST)
    in_setup = stage.client.get("/api/state").json()["session"]
    stage.client.post("/api/session/start")
    playing = stage.client.get("/api/state").json()["session"]

    assert not_in_library["stems"] == []
    assert in_setup["stems"] == list(STEMS)
    assert playing["stems"] == []


def test_state_reads_only_the_manifest_of_the_song_of_the_session(
    stage, caplog
) -> None:
    broken = stage.library / "broken-song--artist-name--0a0b0c"
    broken.mkdir()
    (broken / "manifest.json").write_text("{", encoding="utf-8")
    stage.add(FIRST)
    # Adding a song scans the library, which warns about the broken package.
    caplog.clear()

    with caplog.at_level(logging.WARNING, logger="stage"):
        session = stage.client.get("/api/state").json()["session"]

    assert session["stems"] == list(STEMS)
    assert caplog.messages == []


def test_state_has_no_stems_for_a_missing_or_invalid_manifest(stage, caplog) -> None:
    stage.add(FIRST)
    manifest = stage.library / FIRST / "manifest.json"

    with caplog.at_level(logging.WARNING, logger="stage"):
        manifest.write_text("{", encoding="utf-8")
        invalid = stage.client.get("/api/state").json()["session"]
        manifest.unlink()
        missing = stage.client.get("/api/state").json()["session"]

    assert invalid["stems"] == []
    assert missing["stems"] == []
    assert caplog.messages == []


def test_state_reads_no_manifest_outside_the_library(stage) -> None:
    shutil.copytree(stage.library / FIRST, stage.library.parent / FIRST)
    stage.client.post(
        "/api/playlist",
        json={
            "title": "New Song",
            "artist": "Artist Name",
            "origin": "ytmusic",
            "video_id": "YYYYYYYYYYY",
            "song_id": f"../{FIRST}",
        },
    )

    assert stage.client.get("/api/state").json()["session"]["stems"] == []


def test_adding_a_library_song_makes_a_ready_entry(stage) -> None:
    entry = stage.add(FIRST)

    assert entry == {
        "id": entry["id"],
        "state": "ready",
        "step": None,
        "progress": None,
        "error": None,
        "detail": None,
        "song": {
            "title": "First Song",
            "artist": "Artist Name",
            "origin": "library",
            "video_id": "XXXXXXXXXXX",
            "album": None,
            "duration_s": 200.0,
            "thumbnail_url": None,
            "song_id": FIRST,
            "lyrics": "synced",
            "added_at": "2026-11-04T00:00:00Z",
        },
    }
    state = stage.client.get("/api/state").json()
    assert state["playlist"] == [entry]
    assert state["session"]["entry_id"] == entry["id"]
    assert state["session"]["duration_s"] == 200.0


def test_adding_a_new_song_queues_it_and_a_stage_without_studio_fails_it(
    stage,
) -> None:
    response = stage.client.post(
        "/api/playlist",
        json={
            "title": "New Song",
            "artist": "Artist Name",
            "origin": "ytmusic",
            "video_id": "YYYYYYYYYYY",
            "thumbnail_url": "https://example.invalid/thumbnail.jpg",
        },
    )
    assert response.status_code == 201
    assert response.json()["state"] == "queued"

    stage.playlist.advance()

    (entry,) = stage.client.get("/api/state").json()["playlist"]
    assert (entry["state"], entry["error"]) == ("failed", "no_studio")


def test_a_song_that_cannot_be_added_is_refused_with_a_code(stage) -> None:
    unknown = stage.client.post(
        "/api/playlist",
        json={
            "title": "T",
            "artist": "A",
            "origin": "library",
            "song_id": "x--y--000000",
        },
    )
    malformed = stage.client.post("/api/playlist", json={"title": "T"})

    assert unknown.status_code == 422
    assert unknown.json()["error"] == "not_addable"
    assert malformed.status_code == 422
    assert malformed.json()["error"] == "invalid_request"


def test_removing_entries(stage) -> None:
    first = stage.add(FIRST)
    second = stage.add(SECOND)
    stage.client.post("/api/session/start")

    playing = stage.client.delete(f"/api/playlist/{first['id']}")
    removed = stage.client.delete(f"/api/playlist/{second['id']}")
    unknown = stage.client.delete(f"/api/playlist/{second['id']}")

    assert (playing.status_code, playing.json()["error"]) == (409, "entry_playing")
    assert removed.status_code == 204
    assert (unknown.status_code, unknown.json()["error"]) == (404, "unknown_entry")


def test_a_whole_round_through_the_session_routes(stage) -> None:
    first = stage.add(FIRST)
    second = stage.add(SECOND)

    settings = stage.client.put(
        "/api/session/settings", json={"muted": ["lead", "drums"], "key": 2}
    )
    assert settings.status_code == 200
    assert settings.json()["session"]["muted"] == ["drums", "lead"]

    started = stage.client.post("/api/session/start").json()["session"]
    assert (started["state"], started["entry_id"], started["key"]) == (
        "playing",
        first["id"],
        2,
    )
    stopped = stage.client.post("/api/session/stop").json()["session"]
    assert stopped["state"] == "results"

    following = stage.client.post("/api/session/play_next").json()
    assert following["session"]["entry_id"] == second["id"]
    assert following["session"]["muted"] == ["drums", "lead"]
    assert following["session"]["key"] == 0
    assert [entry["id"] for entry in following["playlist"]] == [second["id"]]

    stage.client.post("/api/session/stop")
    after = stage.client.post("/api/session/setup_next").json()
    assert after["session"]["state"] == "setup"
    assert after["playlist"] == []


def test_skip_removes_the_current_song(stage) -> None:
    stage.add(FIRST)
    second = stage.add(SECOND)

    state = stage.client.post("/api/session/skip").json()

    assert [entry["id"] for entry in state["playlist"]] == [second["id"]]


def test_session_refusals_carry_a_code(stage, player) -> None:
    empty = stage.client.post("/api/session/start")
    wrong = stage.client.post("/api/session/stop")
    stage.add(FIRST)
    player.failures["load"] = ListenerSilent("the karaoke listener did not answer")
    silent = stage.client.post("/api/session/start")

    assert (empty.status_code, empty.json()["error"]) == (409, "no_song")
    assert (wrong.status_code, wrong.json()["error"]) == (409, "wrong_state")
    assert silent.status_code == 502
    assert silent.json() == {
        "error": "listener_silent",
        "detail": "the karaoke listener did not answer",
    }
    session = stage.client.get("/api/state").json()["session"]
    assert (session["state"], session["error"]) == ("setup", "listener_silent")


def test_state_shows_the_position_while_playing(stage, player) -> None:
    stage.add(FIRST)
    player.positions = [12.5]
    stage.client.post("/api/session/start")

    stage.session.poll()

    session = stage.client.get("/api/state").json()["session"]
    assert (session["position_s"], session["duration_s"]) == (12.5, 200.0)


def test_a_song_sung_at_once_starts_with_its_count(stage, packages, player) -> None:
    packages.add(EARLY, duration_s=200.0, lyrics="[00:00.50] Line one\r\n")
    stage.add(EARLY)

    started = stage.client.post("/api/session/start")
    paused = stage.client.post("/api/session/pause")

    assert started.status_code == 200
    session = started.json()["session"]
    assert (session["state"], session["position_s"]) == ("playing", -3.5)
    assert "play" not in player.names()
    assert (paused.status_code, paused.json()["error"]) == (409, "wrong_state")


def test_search_wraps_the_stage_search(stage) -> None:
    stage.found = Found(
        [
            Result(
                title="Song", artist="Artist", origin="ytmusic", video_id="ZZZZZZZZZZZ"
            )
        ],
        OFFLINE_NOTICE,
    )

    response = stage.client.get("/api/search", params={"q": "song artist"})

    assert stage.queries == ["song artist"]
    assert response.json() == {
        "results": [
            {
                "title": "Song",
                "artist": "Artist",
                "origin": "ytmusic",
                "video_id": "ZZZZZZZZZZZ",
                "album": None,
                "duration_s": None,
                "thumbnail_url": None,
                "song_id": None,
                "lyrics": None,
                "added_at": None,
            }
        ],
        "notice": "offline",
        "detail": OFFLINE_NOTICE,
    }


def test_search_with_internet_has_no_notice(stage) -> None:
    response = stage.client.get("/api/search", params={"q": "song"})

    assert response.json() == {"results": [], "notice": None, "detail": None}


def test_library_lists_every_song(stage) -> None:
    songs = stage.client.get("/api/library").json()["songs"]

    assert [(song["song_id"], song["title"], song["lyrics"]) for song in songs] == [
        (FIRST, "First Song", "synced"),
        (SECOND, "Second Song", "none"),
    ]


def test_library_songs_carry_the_date_they_were_added(stage) -> None:
    songs = stage.client.get("/api/library").json()["songs"]

    # The placeholder packages hold only created_at: its UTC day stands in.
    assert [song["added_at"] for song in songs] == ["2026-11-04T00:00:00Z"] * 2


def test_the_lyrics_status_of_a_result_comes_from_the_checker(stage) -> None:
    stage.lrclib.records["New Song"] = (200, {"plainLyrics": "Line one"})

    response = stage.client.get(
        "/api/lyrics/status",
        params={
            "title": "New Song",
            "artist": "Artist Name",
            "album": "Album Name",
            "duration_s": 199.6,
        },
    )

    assert response.status_code == 200
    assert response.json() == {"status": "plain"}
    assert stage.lrclib.asked[0] == (
        "/api/get",
        {
            "track_name": "New Song",
            "artist_name": "Artist Name",
            "album_name": "Album Name",
            "duration": 200,
        },
    )


def test_a_result_without_album_or_duration_has_a_status_too(stage) -> None:
    response = stage.client.get(
        "/api/lyrics/status", params={"title": "New Song", "artist": "Artist Name"}
    )

    assert response.json() == {"status": "none"}
    assert stage.lrclib.asked[0] == (
        "/api/get",
        {"track_name": "New Song", "artist_name": "Artist Name"},
    )


def test_a_lyrics_status_whose_time_is_up_is_unknown_and_asks_nothing(
    stage,
) -> None:
    started = time.monotonic()
    response = stage.client.get(
        "/api/lyrics/status",
        params={"title": "New Song", "artist": "Artist Name", "within_s": 0},
    )

    assert time.monotonic() - started < 1.0
    assert response.json() == {"status": "unknown"}
    assert stage.lrclib.asked == []


@pytest.mark.parametrize(
    ("within_s", "waited_s"), [(4.5, 4.5), (60, 10.0), (None, 10.0)]
)
def test_a_lyrics_status_waits_what_the_tv_has_left_at_most_10_s(
    stage, monkeypatch, within_s, waited_s
) -> None:
    asked = []
    ask = stage.checker.ask

    def recorded(queries, seconds):
        asked.append(seconds)
        return ask(queries, seconds)

    monkeypatch.setattr(stage.checker, "ask", recorded)
    params = {"title": "New Song", "artist": "Artist Name"}
    if within_s is not None:
        params["within_s"] = within_s

    stage.client.get("/api/lyrics/status", params=params)

    assert asked == [waited_s]


def test_a_lyrics_status_without_a_title_is_an_invalid_request(stage) -> None:
    response = stage.client.get("/api/lyrics/status", params={"artist": "A"})

    assert (response.status_code, response.json()["error"]) == (422, "invalid_request")


def test_lyrics_of_a_library_song(stage) -> None:
    synced = stage.client.get(f"/api/library/{FIRST}/lyrics").json()
    none = stage.client.get(f"/api/library/{SECOND}/lyrics").json()
    unknown = stage.client.get("/api/library/unknown--song--000000/lyrics")

    assert synced == {
        "status": "synced",
        "lines": [
            {"time_s": 5.0, "text": "Line one"},
            {"time_s": 7.5, "text": "Line two"},
            {"time_s": 10.0, "text": "Line two"},
        ],
    }
    assert none == {"status": "none", "lines": []}
    assert (unknown.status_code, unknown.json()["error"]) == (404, "unknown_song")


@pytest.fixture
def web(tmp_path: Path) -> Path:
    web = tmp_path / "dist"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("<!doctype html><title>index</title>")
    (web / "assets" / "app.js").write_text("console.log('app')")
    (tmp_path / "secret.txt").write_text("outside the web folder")
    return web


def test_the_built_web_is_served_with_a_fallback_to_the_index(
    packages, player, web
) -> None:
    client = Stage(packages, player, web=web).client

    index = client.get("/")
    asset = client.get("/assets/app.js")
    route = client.get("/karaoke/stage/results")
    outside = client.get("/..%2Fsecret.txt")
    api = client.get("/api/unknown")

    assert "<title>index</title>" in index.text
    assert asset.text == "console.log('app')"
    assert "<title>index</title>" in route.text
    assert "outside" not in outside.text
    assert api.status_code == 404


def test_without_a_built_web_only_the_api_is_served(stage) -> None:
    assert stage.client.get("/karaoke").status_code == 404
    assert stage.client.get("/api/state").status_code == 200


@pytest.mark.parametrize("with_web", [False, True])
def test_unknown_paths_and_wrong_methods_answer_the_error_shape(
    packages, player, web, with_web
) -> None:
    client = Stage(packages, player, web=web if with_web else None).client

    unknown = client.get("/api/unknown")
    posted = client.post("/api/unknown")
    wrong_method = client.get("/api/session/start")

    assert (unknown.status_code, unknown.json()) == (
        404,
        {"error": "not_found", "detail": "GET /api/unknown: Not Found"},
    )
    assert (posted.status_code, posted.json()["error"]) == (404, "not_found")
    assert (wrong_method.status_code, wrong_method.json()) == (
        405,
        {
            "error": "method_not_allowed",
            "detail": "GET /api/session/start: Method Not Allowed",
        },
    )
    assert wrong_method.headers["allow"] == "POST"


def test_a_path_outside_the_api_without_a_web_answers_the_error_shape(stage) -> None:
    response = stage.client.get("/karaoke")

    assert response.json() == {
        "error": "not_found",
        "detail": "GET /karaoke: Not Found",
    }


def new_song(**fields: object) -> dict:
    song = {
        "title": "New Song",
        "artist": "Artist Name",
        "origin": "ytmusic",
        "video_id": "YYYYYYYYYYY",
    }
    song.update(fields)
    return song


@pytest.mark.parametrize("field", ["title", "artist", "album"])
def test_playlist_add_accepts_500_characters_unchanged(stage, field: str) -> None:
    value = "x" * 499 + " "

    response = stage.client.post("/api/playlist", json=new_song(**{field: value}))

    assert response.status_code == 201
    assert response.json()["song"][field] == value


@pytest.mark.parametrize("field", ["title", "artist", "album"])
def test_playlist_add_rejects_501_characters(stage, field: str) -> None:
    response = stage.client.post("/api/playlist", json=new_song(**{field: "x" * 501}))

    assert (response.status_code, response.json()["error"]) == (422, "invalid_request")
    assert stage.client.get("/api/state").json()["playlist"] == []


@pytest.mark.parametrize("duration_s", [0, -5])
def test_playlist_add_rejects_a_duration_that_is_not_positive(
    stage, duration_s: float
) -> None:
    response = stage.client.post("/api/playlist", json=new_song(duration_s=duration_s))

    assert (response.status_code, response.json()["error"]) == (422, "invalid_request")
    assert stage.client.get("/api/state").json()["playlist"] == []


@pytest.mark.parametrize(
    ("duration_s", "video_id"),
    [
        (None, "YYYYYYYYYYY"),
        (1.5, "ZZZZZZZZZZZ"),
        (1, "AAAAAAAAAAA"),
        (0.5, "BBBBBBBBBBB"),
    ],
)
def test_playlist_add_keeps_a_missing_or_positive_duration(
    stage, duration_s: float | None, video_id: str
) -> None:
    response = stage.client.post(
        "/api/playlist", json=new_song(duration_s=duration_s, video_id=video_id)
    )

    assert response.status_code == 201
    assert response.json()["song"]["duration_s"] == duration_s


@pytest.mark.parametrize(
    "duration_s",
    [math.inf, math.nan],
    ids=["inf", "nan"],
)
@pytest.mark.parametrize("model", [AddRequest, LyricsRequest])
def test_request_models_reject_an_infinite_or_nan_duration(
    model, duration_s: float
) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(
            {"title": "New Song", "artist": "Artist Name", "duration_s": duration_s}
            if model is LyricsRequest
            else new_song(duration_s=duration_s)
        )


_LYRICS_PARAM = {"title": "track_name", "artist": "artist_name", "album": "album_name"}


@pytest.mark.parametrize("field", ["title", "artist", "album"])
def test_lyrics_status_accepts_500_characters_unchanged(stage, field: str) -> None:
    value = "x" * 499 + " "
    params = {"title": "New Song", "artist": "Artist Name", field: value}

    response = stage.client.get("/api/lyrics/status", params=params)

    assert response.status_code == 200
    assert stage.lrclib.asked[0][1][_LYRICS_PARAM[field]] == value


@pytest.mark.parametrize("field", ["title", "artist", "album"])
def test_lyrics_status_rejects_501_characters(stage, field: str) -> None:
    params = {"title": "New Song", "artist": "Artist Name", field: "x" * 501}

    response = stage.client.get("/api/lyrics/status", params=params)

    assert (response.status_code, response.json()["error"]) == (422, "invalid_request")
    assert stage.lrclib.asked == []


@pytest.mark.parametrize("duration_s", [0, -5])
def test_lyrics_status_rejects_a_duration_that_is_not_positive(
    stage, duration_s: float
) -> None:
    response = stage.client.get(
        "/api/lyrics/status",
        params={"title": "New Song", "artist": "Artist Name", "duration_s": duration_s},
    )

    assert (response.status_code, response.json()["error"]) == (422, "invalid_request")
    assert stage.lrclib.asked == []


# round(0.5) is 0, and the lookup does not send a duration of 0.
@pytest.mark.parametrize(("duration_s", "asked"), [(1.5, 2), (1, 1), (0.5, None)])
def test_lyrics_status_accepts_a_positive_duration(
    stage, duration_s: float, asked: int | None
) -> None:
    response = stage.client.get(
        "/api/lyrics/status",
        params={
            "title": "New Song",
            "artist": "Artist Name",
            "duration_s": duration_s,
        },
    )

    assert response.status_code == 200
    assert response.json() == {"status": "none"}
    if asked is None:
        assert "duration" not in stage.lrclib.asked[0][1]
    else:
        assert stage.lrclib.asked[0][1]["duration"] == asked


def test_lyrics_status_accepts_a_missing_duration(stage) -> None:
    response = stage.client.get(
        "/api/lyrics/status", params={"title": "Other Song", "artist": "Artist Name"}
    )

    assert response.status_code == 200
    assert "duration" not in stage.lrclib.asked[0][1]


def test_adding_a_search_result_whose_duration_is_zero(stage) -> None:
    song = {
        "title": "New Song",
        "artists": [{"name": "Artist Name"}],
        "videoId": "YYYYYYYYYYY",
        "album": {"name": "Album Name"},
        "duration_seconds": 0,
        "thumbnails": [],
    }
    found = search_find("new", stage.library, lambda query: [song], lambda query: [])

    response = stage.client.post("/api/playlist", json=asdict(found.results[0]))

    assert found.results[0].duration_s is None
    assert response.status_code == 201
    assert response.json()["state"] == "queued"
    assert response.json()["song"]["duration_s"] is None


def test_search_accepts_500_characters_unchanged(stage) -> None:
    query = "a" * 499 + " "

    response = stage.client.get("/api/search", params={"q": query})

    assert response.status_code == 200
    assert stage.queries == [query]


def test_search_rejects_501_characters(stage) -> None:
    response = stage.client.get("/api/search", params={"q": "a" * 501})

    assert (response.status_code, response.json()["error"]) == (422, "invalid_request")
    assert stage.queries == []
