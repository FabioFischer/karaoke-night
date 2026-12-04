"""The lyrics a package gets from LRCLIB, by the lookup of core.lrclib."""

from dataclasses import dataclass

from core.lrclib import find_lyrics


@dataclass(frozen=True)
class FoundLyrics:
    file: str
    text: str
    synced: bool


def lookup(
    get, track: str, artist: str, album: str | None, duration: float | None
) -> FoundLyrics | None:
    """Synced lyrics as an LRC file, else plain lyrics as text, else None.

    Raises LrclibError on an HTTP failure; a network failure raises OSError.
    """
    found = find_lyrics(get, track, artist, album, duration)
    if found["status"] == "synced":
        return FoundLyrics("lyrics.lrc", found["record"]["syncedLyrics"], True)
    if found["status"] == "plain":
        return FoundLyrics("lyrics.txt", found["record"]["plainLyrics"], False)
    return None
