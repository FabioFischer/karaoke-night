"""The Stage API behind the TV screens (docs/PLAN.md section 5.8).

Every route answers JSON under /api. A refusal carries a stable code for the
screen to put into words and an English detail for the logs:
{"error": code, "detail": text}. When a built web is given, a GET of any
path outside /api that no route matches serves it, with index.html for the
client routes such as /karaoke/stage.
"""

from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

from core.manifest import Manifest
from core.studio_api import REQUEST_TEXT_LIMIT, PositiveDuration
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field, StrictInt, ValidationError
from starlette.exceptions import HTTPException

from stage import library as lib
from stage.lyrics import song_lyrics
from stage.lyrics_check import CEILING_S, LyricsChecker, LyricsQuery
from stage.playlist import Entry, NotAddable, Playlist
from stage.search import Found, Origin, Result, library_results
from stage.session import Session, SessionError, SessionView

STATUS = {
    "unknown_entry": 404,
    "unknown_song": 404,
    "no_song": 409,
    "not_ready": 409,
    "wrong_state": 409,
    "entry_playing": 409,
    "entry_current": 409,
    "not_addable": 422,
    "invalid_request": 422,
    "reaper_unreachable": 502,
    "listener_silent": 502,
    "reaper_failed": 502,
}
# The codes of the errors the routing itself answers.
HTTP_CODES = {404: "not_found", 405: "method_not_allowed"}


class AddRequest(BaseModel):
    """A search or library result, as GET /api/search and /api/library give it."""

    title: Annotated[str, Field(max_length=REQUEST_TEXT_LIMIT)]
    artist: Annotated[str, Field(max_length=REQUEST_TEXT_LIMIT)]
    origin: Origin
    video_id: str | None = None
    album: Annotated[str, Field(max_length=REQUEST_TEXT_LIMIT)] | None = None
    duration_s: PositiveDuration | None = None
    thumbnail_url: str | None = None
    song_id: str | None = None


class LyricsRequest(BaseModel):
    """What the lyrics lookup of a search result uses."""

    title: Annotated[str, Field(max_length=REQUEST_TEXT_LIMIT)]
    artist: Annotated[str, Field(max_length=REQUEST_TEXT_LIMIT)]
    album: Annotated[str, Field(max_length=REQUEST_TEXT_LIMIT)] | None = None
    duration_s: PositiveDuration | None = None

    def query(self) -> LyricsQuery:
        return LyricsQuery(self.title, self.artist, self.album, self.duration_s)


class LyricsStatusRequest(LyricsRequest):
    """within_s is what the TV has left of the 10 s it gives its badges."""

    within_s: float = CEILING_S


class Settings(BaseModel):
    muted: list[str]
    key: int


class VolumesRequest(BaseModel):
    """Any number, as the contract says; the screen keeps the range."""

    music_db: float
    voice_db: float


class MoveRequest(BaseModel):
    """by is -1 or 1, which the session checks: a Literal takes true as 1."""

    by: StrictInt


def refusal(code: str, detail: str) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail}, status_code=STATUS[code])


def entry_json(entry: Entry) -> dict:
    return {
        "id": entry.id,
        "state": entry.state,
        "step": entry.step,
        "progress": None if entry.progress is None else asdict(entry.progress),
        "error": entry.error,
        "detail": entry.detail,
        "song": asdict(entry.song),
    }


def create_app(
    library: Path,
    playlist: Playlist,
    session: Session,
    *,
    web: Path | None,
    find: Callable[[str], Found],
    lyrics: LyricsChecker,
) -> FastAPI:
    """web is the built web folder (holding index.html), or None for the API only."""
    app = FastAPI(
        title="karaoke-night Stage",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )

    @app.exception_handler(RequestValidationError)
    def invalid_request(request: Request, error: RequestValidationError) -> Response:
        return refusal("invalid_request", str(error.errors()))

    @app.exception_handler(HTTPException)
    def http_refused(request: Request, error: HTTPException) -> Response:
        if error.status_code == 404 and web is not None and _wants_web(request):
            return _web_file(web.resolve(), request.url.path.lstrip("/"))
        return JSONResponse(
            {
                "error": HTTP_CODES.get(error.status_code, "http_error"),
                "detail": f"{request.method} {request.url.path}: {error.detail}",
            },
            status_code=error.status_code,
            headers=error.headers,
        )

    @app.exception_handler(SessionError)
    def session_refused(request: Request, error: SessionError) -> Response:
        return refusal(error.code, error.detail)

    def stems(view: SessionView) -> list[str]:
        """The stems the setup offers to mute: those of the entry's manifest.

        Only the setup shows them, and the screens poll often, so only the
        manifest of that entry is read, and only in setup. None while its
        package is not in the library or its manifest is invalid.
        """
        if view.state != "setup" or view.entry_id is None:
            return []
        entry = playlist.get(view.entry_id)
        if entry is None or entry.song.song_id is None:
            return []
        if not lib.is_song_id(entry.song.song_id):
            return []
        try:
            raw = (library / entry.song.song_id / "manifest.json").read_bytes()
            return list(Manifest.model_validate_json(raw).stems)
        except (OSError, ValidationError):
            return []

    def state() -> dict:
        view = session.view()
        fields = asdict(view)
        # The session's own clock means nothing to a screen; the public anchor
        # carries the time in the store's clock.
        del fields["position_at_s"]
        return {
            "session": {
                **fields,
                "muted": list(view.muted),
                "stems": stems(view),
            },
            "playlist": [entry_json(entry) for entry in playlist.entries()],
        }

    @app.get("/api/state")
    def get_state() -> dict:
        return state()

    @app.get("/api/search")
    def search(q: Annotated[str, Query(max_length=REQUEST_TEXT_LIMIT)]) -> dict:
        found = find(q)
        return {
            "results": [asdict(result) for result in found.results],
            "notice": None if found.notice is None else "offline",
            "detail": found.notice,
        }

    @app.get("/api/library")
    def list_library() -> dict:
        return {"songs": [asdict(result) for result in library_results(library)]}

    @app.get("/api/lyrics/status")
    def lyrics_status(request: Annotated[LyricsStatusRequest, Query()]) -> dict:
        """Whether a result not in the library has lyrics.

        Blocks up to within_s, never past CEILING_S; with no time left the
        status is unknown at once.
        """
        within_s = min(CEILING_S, request.within_s)
        (status,) = lyrics.ask([request.query()], within_s).wait()
        return {"status": status}

    @app.get("/api/library/{song_id}/lyrics")
    def get_lyrics(song_id: str) -> Response:
        song = lib.scan(library).get(song_id)
        if song is None:
            return refusal("unknown_song", f"no song {song_id} in the library")
        lyrics = song_lyrics(song)
        return JSONResponse(
            {"status": lyrics.status, "lines": [asdict(line) for line in lyrics.lines]}
        )

    @app.post("/api/playlist", status_code=201)
    def add_entry(request: AddRequest) -> Response:
        try:
            entry = playlist.add(Result(**request.model_dump()))
        except NotAddable as error:
            return refusal("not_addable", str(error))
        return JSONResponse(entry_json(entry), status_code=201)

    @app.delete("/api/playlist/{entry_id}", status_code=204)
    def remove_entry(entry_id: str) -> None:
        session.remove(entry_id)

    @app.post("/api/playlist/{entry_id}/move")
    def move_entry(entry_id: str, request: MoveRequest) -> dict:
        session.move(entry_id, request.by)
        return state()

    @app.put("/api/session/settings")
    def configure(settings: Settings) -> dict:
        session.configure(settings.muted, settings.key)
        return state()

    @app.put("/api/session/volumes")
    def set_volumes(volumes: VolumesRequest) -> dict:
        session.set_volumes(volumes.music_db, volumes.voice_db)
        return state()

    actions = {
        "start": session.start,
        "stop": session.stop,
        "play_next": session.play_next,
        "setup_next": session.setup_next,
        "skip": session.skip,
        "pause": session.pause,
        "resume": session.resume,
        "preview": session.preview,
        "preview/stop": session.preview_stop,
    }
    for name, action in actions.items():
        app.add_api_route(f"/api/session/{name}", _run(action, state), methods=["POST"])

    return app


def _run(action: Callable[[], None], state: Callable[[], dict]) -> Callable[[], dict]:
    def run() -> dict:
        action()
        return state()

    return run


def _wants_web(request: Request) -> bool:
    path = request.url.path
    api = path == "/api" or path.startswith("/api/")
    return request.method in ("GET", "HEAD") and not api


def _web_file(root: Path, path: str) -> Response:
    target = (root / path).resolve()
    if path and target.is_relative_to(root) and target.is_file():
        return FileResponse(target)
    # A client route: the web app reads the path itself.
    return FileResponse(root / "index.html")
