import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from core.manifest import FileSource, Manifest, YouTubeMusicSource
from pydantic import ValidationError

FIXTURES = Path(__file__).parent / "fixtures"
WITH_LYRICS = FIXTURES / "manifest_with_lyrics.json"
WITHOUT_LYRICS = FIXTURES / "manifest_without_lyrics.json"
WITH_MELODY = FIXTURES / "manifest_with_melody.json"


def manifest_data(path: Path = WITH_LYRICS) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_valid_full_manifest() -> None:
    manifest = Manifest.model_validate(manifest_data())

    assert manifest.schema_version == 1
    assert manifest.pipeline_version == 1
    assert manifest.id == "song-title--artist-name--a1b2c3"
    assert manifest.title == "Song Title"
    assert manifest.artist == "Artist Name"
    assert manifest.duration_s == 245.3
    assert manifest.source == YouTubeMusicSource(
        type="youtube_music", video_id="XXXXXXXXXXX"
    )
    assert manifest.gain_db == -2.5
    assert list(manifest.stems) == [
        "lead",
        "backing",
        "drums",
        "bass",
        "guitar",
        "piano",
        "other",
    ]
    assert manifest.stems["lead"].file == "stems/lead.flac"
    assert manifest.stems["lead"].sha256 == "0123456789abcdef" * 4
    assert manifest.lyrics is not None
    assert manifest.lyrics.provider == "lrclib"
    assert manifest.lyrics.file == "lyrics.lrc"
    assert manifest.lyrics.synced is True
    assert manifest.lyrics.offset_ms == 0
    assert manifest.models.vocals == "vocals-model.ckpt"
    assert manifest.models.karaoke == "karaoke-model.ckpt"
    assert manifest.models.instrumental == "htdemucs_6s"
    assert manifest.created_at == datetime(2026, 11, 4, 20, 0, 0, tzinfo=UTC)


def test_valid_manifest_without_lyrics() -> None:
    manifest = Manifest.model_validate(manifest_data(WITHOUT_LYRICS))

    assert manifest.lyrics is None


def test_lyrics_offset_defaults_to_zero() -> None:
    data = manifest_data()
    del data["lyrics"]["offset_ms"]

    manifest = Manifest.model_validate(data)

    assert manifest.lyrics is not None
    assert manifest.lyrics.offset_ms == 0


def test_unknown_fields_are_accepted_and_dropped() -> None:
    data = manifest_data()
    data["alignment"] = {"file": "alignment.json"}
    data["stems"]["lead"]["peak_dbfs"] = -0.3
    data["source"]["channel"] = "Artist Name"

    manifest = Manifest.model_validate(data)
    written = manifest.model_dump(mode="json", by_alias=True)

    assert "alignment" not in written
    assert "peak_dbfs" not in written["stems"]["lead"]
    assert "channel" not in written["source"]


def test_melody_is_optional() -> None:
    assert Manifest.model_validate(manifest_data()).melody is None


def test_melody_holds_its_file_and_sha256() -> None:
    manifest = Manifest.load(WITH_MELODY)

    assert manifest.pipeline_version == 2
    assert manifest.melody is not None
    assert manifest.melody.file == "melody.json"
    assert manifest.melody.sha256 == "7" * 64


@pytest.mark.parametrize("fixture", [WITH_LYRICS, WITHOUT_LYRICS, WITH_MELODY])
def test_round_trip_matches_the_s2_format(fixture: Path, tmp_path: Path) -> None:
    loaded = Manifest.load(fixture)
    out = tmp_path / "manifest.json"

    loaded.write(out)

    assert Manifest.load(out) == loaded
    assert out.read_bytes() == fixture.read_bytes()


def test_utc_created_at_is_written_with_a_z_suffix(tmp_path: Path) -> None:
    data = manifest_data()
    data["created_at"] = "2026-11-04T20:00:00+00:00"
    out = tmp_path / "manifest.json"

    Manifest.model_validate(data).write(out)

    assert json.loads(out.read_text(encoding="utf-8"))["created_at"] == (
        "2026-11-04T20:00:00Z"
    )


def test_created_at_is_truncated_to_seconds(tmp_path: Path) -> None:
    data = manifest_data()
    data["created_at"] = datetime(2026, 11, 12, 21, 52, 37, 208076, tzinfo=UTC)
    out = tmp_path / "manifest.json"

    manifest = Manifest.model_validate(data)
    manifest.write(out)

    assert manifest.created_at == datetime(2026, 11, 12, 21, 52, 37, tzinfo=UTC)
    assert json.loads(out.read_text(encoding="utf-8"))["created_at"] == (
        "2026-11-12T21:52:37Z"
    )
    assert Manifest.load(out) == manifest


def test_created_at_with_fractional_seconds_in_json_is_truncated() -> None:
    data = manifest_data()
    data["created_at"] = "2026-11-12T21:52:37.208076Z"

    manifest = Manifest.model_validate_json(json.dumps(data))

    assert manifest.created_at == datetime(2026, 11, 12, 21, 52, 37, tzinfo=UTC)


def test_created_at_in_another_time_zone_is_converted_to_utc(tmp_path: Path) -> None:
    data = manifest_data()
    data["created_at"] = "2026-11-04T22:00:00+02:00"
    out = tmp_path / "manifest.json"

    manifest = Manifest.model_validate(data)
    manifest.write(out)

    assert manifest.created_at == datetime(2026, 11, 4, 20, 0, 0, tzinfo=UTC)
    assert json.loads(out.read_text(encoding="utf-8"))["created_at"] == (
        "2026-11-04T20:00:00Z"
    )


@pytest.mark.parametrize(
    "created_at",
    ["2026-11-04T20:00:00", datetime(2026, 11, 4, 20, 0, 0)],
    ids=["json", "python"],
)
def test_created_at_without_time_zone_is_rejected(created_at: Any) -> None:
    data = manifest_data()
    data["created_at"] = created_at

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)


def test_added_at_is_optional_and_not_written_when_absent(tmp_path: Path) -> None:
    out = tmp_path / "manifest.json"

    manifest = Manifest.model_validate(manifest_data())
    manifest.write(out)

    assert manifest.added_at is None
    assert "added_at" not in json.loads(out.read_text(encoding="utf-8"))


def test_added_at_is_stored_in_utc_with_whole_seconds(tmp_path: Path) -> None:
    data = manifest_data()
    data["added_at"] = "2026-11-04T22:00:00.75+02:00"
    out = tmp_path / "manifest.json"

    manifest = Manifest.model_validate_json(json.dumps(data))
    manifest.write(out)

    assert manifest.added_at == datetime(2026, 11, 4, 20, 0, 0, tzinfo=UTC)
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["added_at"] == "2026-11-04T20:00:00Z"
    assert list(written)[-2:] == ["created_at", "added_at"]
    assert Manifest.load(out) == manifest


def test_the_date_added_is_added_at_to_the_second() -> None:
    data = manifest_data()
    data["added_at"] = "2026-10-01T18:30:15Z"

    added = Manifest.model_validate(data).added_date()

    assert added == datetime(2026, 10, 1, 18, 30, 15, tzinfo=UTC)


def test_without_added_at_the_date_added_is_the_utc_day_of_created_at() -> None:
    data = manifest_data()
    # 02:30 UTC of the 29th, though still the 28th where it was written.
    data["created_at"] = "2026-11-28T23:30:00-03:00"

    added = Manifest.model_validate(data).added_date()

    assert added == datetime(2026, 11, 29, tzinfo=UTC)


@pytest.mark.parametrize(
    "added_at",
    ["2026-11-04T20:00:00", datetime(2026, 11, 4, 20, 0, 0), "not a date"],
    ids=["json", "python", "not a date"],
)
def test_added_at_without_time_zone_or_invalid_is_rejected(added_at: Any) -> None:
    data = manifest_data()
    data["added_at"] = added_at

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)


@pytest.mark.parametrize("schema_kwarg", ["schema_version", "schema"])
def test_manifest_can_be_built_by_field_name_or_alias(
    schema_kwarg: str, tmp_path: Path
) -> None:
    data = manifest_data()
    del data["schema"]
    out = tmp_path / "manifest.json"

    manifest = Manifest(**{schema_kwarg: 1}, **data)
    manifest.write(out)

    assert manifest.schema_version == 1
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["schema"] == 1
    assert "schema_version" not in written


@pytest.mark.parametrize("field", ["gain_db", "duration_s"])
@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_number_in_json_is_rejected(
    field: str, literal: str, tmp_path: Path
) -> None:
    data = manifest_data()
    data[field] = "PLACEHOLDER"
    path = tmp_path / "manifest.json"
    path.write_text(
        json.dumps(data).replace('"PLACEHOLDER"', literal), encoding="utf-8"
    )

    with pytest.raises(ValidationError):
        Manifest.load(path)


@pytest.mark.parametrize("field", ["gain_db", "duration_s"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_number_in_python_is_rejected(field: str, value: float) -> None:
    data = manifest_data()
    data[field] = value

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)


@pytest.mark.parametrize(
    "field",
    [
        "schema",
        "pipeline_version",
        "id",
        "title",
        "artist",
        "duration_s",
        "source",
        "gain_db",
        "stems",
        "models",
        "created_at",
    ],
)
def test_missing_required_field_is_rejected(field: str) -> None:
    data = manifest_data()
    del data[field]

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)


def test_schema_2_is_rejected() -> None:
    data = manifest_data()
    data["schema"] = 2

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)


def test_unknown_source_type_is_rejected() -> None:
    data = manifest_data()
    data["source"] = {"type": "unknown_service", "video_id": "XXXXXXXXXXX"}

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)


FILE_SHA256 = "89abcdef01234567" * 4


def test_file_source_is_accepted(tmp_path: Path) -> None:
    data = manifest_data()
    data["source"] = {"type": "file", "sha256": FILE_SHA256}

    manifest = Manifest.model_validate(data)
    path = tmp_path / "manifest.json"
    manifest.write(path)

    assert manifest.source == FileSource(type="file", sha256=FILE_SHA256)
    assert json.loads(path.read_text(encoding="utf-8"))["source"] == {
        "type": "file",
        "sha256": FILE_SHA256,
    }


@pytest.mark.parametrize(
    "source",
    [
        {"type": "file"},
        {"type": "file", "sha256": FILE_SHA256.upper()},
        {"type": "file", "sha256": FILE_SHA256[:63]},
        {"type": "file", "video_id": "XXXXXXXXXXX"},
        {"type": "youtube_music", "sha256": FILE_SHA256},
    ],
    ids=["no-sha256", "uppercase", "63-chars", "video-id", "youtube-sha256"],
)
def test_invalid_source_is_rejected(source: dict[str, str]) -> None:
    data = manifest_data()
    data["source"] = source

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)


INVALID_PATHS = [
    "",
    "/stems/lead.flac",
    "C:\\stems\\lead.flac",
    "C:/stems/lead.flac",
    "c:/stems/lead.flac",
    "C:stems\\lead.flac",
    "\\stems\\lead.flac",
    "\\\\server\\share\\lead.flac",
    "//server/share/lead.flac",
    "../lead.flac",
    "..\\lead.flac",
    "stems/../../lead.flac",
    "stems\\..\\..\\lead.flac",
    "stems/..",
]


@pytest.mark.parametrize("path", INVALID_PATHS)
def test_stem_file_outside_the_package_is_rejected(path: str) -> None:
    data = manifest_data()
    data["stems"]["lead"]["file"] = path

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)


def test_stem_file_with_dots_inside_a_name_is_accepted() -> None:
    data = manifest_data()
    data["stems"]["lead"]["file"] = "stems/a..b.flac"

    manifest = Manifest.model_validate(data)

    assert manifest.stems["lead"].file == "stems/a..b.flac"


@pytest.mark.parametrize("path", INVALID_PATHS)
def test_lyrics_file_outside_the_package_is_rejected(path: str) -> None:
    data = manifest_data()
    data["lyrics"]["file"] = path

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)


@pytest.mark.parametrize("path", INVALID_PATHS)
def test_melody_file_outside_the_package_is_rejected(path: str) -> None:
    data = manifest_data(WITH_MELODY)
    data["melody"]["file"] = path

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)


def test_melody_with_an_invalid_sha256_is_rejected() -> None:
    data = manifest_data(WITH_MELODY)
    data["melody"]["sha256"] = "7" * 63

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)


@pytest.mark.parametrize(
    "sha256",
    [
        "0123456789abcdef" * 4 + "0",
        ("0123456789abcdef" * 4)[:63],
        "0123456789abcdef" * 3,
        "0123456789ABCDEF" * 4,
        "0123456789abcdeg" * 4,
    ],
    ids=["too-long", "63-chars", "short", "uppercase", "not-hex"],
)
def test_invalid_sha256_is_rejected(sha256: str) -> None:
    data = manifest_data()
    data["stems"]["lead"]["sha256"] = sha256

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)


@pytest.mark.parametrize("created_at", ["not a date", "2026-13-01T00:00:00Z"])
def test_invalid_created_at_is_rejected(created_at: str) -> None:
    data = manifest_data()
    data["created_at"] = created_at

    with pytest.raises(ValidationError):
        Manifest.model_validate(data)
