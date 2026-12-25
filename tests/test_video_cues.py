"""Serato cues in M4A, MP4, MKV and WebM, and MP4s made of the videos Serato can't open."""

import base64
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cratemate as cm  # noqa: E402
from test_loudness import config  # noqa: E402,F401

CUES = [{"slot": 1, "sec": 0.254, "name": "Start", "color": "#CC0000"}, {"slot": 2, "sec": 1.5, "name": "Drop é", "color": "#CC8800"},
        {"slot": 7, "sec": 2.25, "name": "", "color": "#00CC88"}]
LOOPS = [{"slot": 1, "sec": 0.5, "end": 1.25, "name": "", "color": "#27AAE1"}]
COMMENT = "[E8] [Vocal] [16B Intro] Intro→Drop"
MADE = {"m4a": ["-c:a", "aac"], "mp4": ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"], "mov": ["-c:v", "libx264", "-c:a", "aac"],
        "mkv": ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"], "webm": ["-c:v", "libvpx", "-c:a", "libopus"]}


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    d = tmp_path_factory.mktemp("videos")
    for ext, args in MADE.items():
        picture = [] if ext == "m4a" else ["-f", "lavfi", "-i", "testsrc=s=161x120:r=25:d=3" if ext == "webm" else "testsrc=s=160x120:r=25:d=3"]
        subprocess.run(["ffmpeg", "-y", "-v", "error", *picture, "-f", "lavfi", "-i", "sine=d=3", *args, "-shortest",
                        str(d / f"s.{ext}")], check=True, stdin=subprocess.DEVNULL)
    return d


@pytest.fixture
def lib(tmp_path, monkeypatch):
    d = tmp_path / "Library"
    d.mkdir()
    monkeypatch.setattr(cm, "get_library_dir", lambda: d)
    return d


def media(path):
    """A checksum of each stream, without FFmpeg's notes ("#…") on the kind of file it is in."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c", "copy", "-f", "streamhash", "-"],
                          capture_output=True, check=True, stdin=subprocess.DEVNULL).stdout
    sums = [x for x in out.splitlines() if not x.startswith(b"#")]
    assert sums
    return sums


@pytest.mark.parametrize("ext", MADE)
def test_cues_go_in_and_out(made, lib, ext):
    f = lib / f"A - Song.{ext}"
    shutil.copy(made / f"s.{ext}", f)
    before = media(f)
    status, action = cm.save_track(f, {"genre": "House"}, CUES, COMMENT, loops=LOOPS)
    assert status == "written" and cm.read_serato_marks(f) == (CUES, LOOPS)
    mf = cm.open_media(f)
    assert (mf.genre, mf.comments) == ("House", COMMENT) and media(f) == before
    assert cm.save_track(f, cues=CUES)[0] == "kept"
    new = [{**CUES[0], "sec": 1.0}]
    _, second = cm.save_track(f, cues=new, overwrite=True)
    assert cm.read_serato_marks(f) == (new, LOOPS)  # the loops stay
    cm._undo_auto_cues(second)
    assert cm.read_serato_marks(f) == (CUES, LOOPS)
    cm._undo_auto_cues(action)
    mf = cm.open_media(f)
    assert cm.read_serato_marks(f) == ([], []) and not mf.genre and not mf.comments and media(f) == before
    if ext in ("m4a", "mp4", "mov"):
        assert not [k for k in mf.mgfile.tags if "serato" in k]


def test_mp4_tags_as_serato_writes_them(made, lib):
    """Lengths, line breaks and the older tag, as in files saved by Serato itself."""
    f = lib / "x.m4a"
    shutil.copy(made / "s.m4a", f)
    cm.save_track(f, cues=CUES, loops=LOOPS)
    tags = cm.open_media(f).mgfile.tags
    v2, v1 = (bytes(tags[f"----:com.serato.dj:{n}"][0]).decode() for n in ("markersv2", "markers"))
    assert (len(v2), len(v1)) == (752, 430) and {len(x) for x in v2.split("\n")[:-1]} == {72}
    raw = base64.b64decode(re.sub(r"\s", "", v1)[:-1])
    at = len(b"application/octet-stream\0\0Serato Markers_\0")
    assert raw[at:at + 6].hex() == "02050000000e" and raw[-4:].hex() == "00ffffff"
    rows = [raw[at + 6 + 19 * i:at + 25 + 19 * i].hex() for i in range(14)]
    none = "f" * 16 + "00" + "f" * 8 + "00" * 4
    assert rows[0] == "000000feffffffff00ffffffff00cc00000100" and rows[1] == "000005dcffffffff00ffffffff00cc88000100"
    assert rows[2:5] == [none + "0000"] * 3 and rows[6:] == [none + "0300"] * 8
    assert rows[5] == "000001f4000004e200ffffffff0027aae10300"


def test_mkv_and_webm_become_mp4(made, lib):
    for ext in ("mkv", "webm"):
        shutil.copy(made / f"s.{ext}", lib / f"A - {ext}.{ext}")
        cm.save_track(lib / f"A - {ext}.{ext}", {"artist": "A", "title": ext, "genre": "House", "year": 2020, "bpm": 124}, CUES, loops=LOOPS)
    shutil.copy(made / "s.mp4", lib / "B.mp4")
    cm.scan_library(quiet=True)
    before = {f.name: f.read_bytes() for f in lib.iterdir()}
    assert cm.batch_convert_videos(lib, dry_run=True)["converted"] == 2 and {f.name for f in lib.iterdir()} == set(before)
    assert cm.batch_convert_videos(lib) == {"converted": 2, "exists": 0, "failed": 0}
    assert {f.name for f in lib.iterdir() if f.is_file()} == {"A - mkv.mp4", "A - webm.mp4", "B.mp4"}
    for ext in ("mkv", "webm"):
        f = lib / f"A - {ext}.mp4"
        mf = cm.open_media(f)
        assert (mf.artist, mf.title, mf.genre, mf.year, mf.bpm) == ("A", ext, "House", 2020, 124)
        assert cm.read_serato_marks(f) == (CUES, LOOPS) and abs(mf.length - 3) < 0.1
        picture, sound, _ = cm.importer._streams(f)
        assert (picture["codec_name"], picture["pix_fmt"], sound["codec_name"]) == ("h264", "yuv420p", "aac")
    assert media(lib / "A - mkv.mp4") == media(made / "s.mkv")  # copied as it is
    cm.undo_last_operation(yes=True)
    assert {f.name: f.read_bytes() for f in lib.iterdir() if f.is_file()} == before


def test_a_bad_video_is_left_alone(lib):
    (lib / "bad.mkv").write_bytes(b"nothing" * 100)
    assert cm.batch_convert_videos(lib)["failed"] == 1 and [f.name for f in lib.iterdir() if f.is_file()] == ["bad.mkv"]


def test_auto_cue_takes_the_videos_of_a_folder(made, lib):
    for ext in ("mkv", "webm", "mp4", "m4a"):
        shutil.copy(made / f"s.{ext}", lib / f"{ext}.{ext}")
    assert len(cm.resolve_cue_targets(str(lib), lib)) == 4
