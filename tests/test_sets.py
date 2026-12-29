"""The set builder, what to play next when nothing fits, the Serato test, the problem report,
kept covers and "SA" as South Africa."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cratemate as cm  # noqa: E402
from test_tracksense import club_ts, config, lib, songs  # noqa: E402,F401


def _crate(tmp_path, rows):
    """Songs in the list: (artist, title, bpm, camelot, energy, minutes)."""
    paths = []
    with cm._db() as con:
        for i, (artist, title, bpm, key, energy, minutes) in enumerate(rows):
            p = tmp_path / f"{i}.mp3"
            p.write_bytes(b"x")
            paths.append(str(p))
            cm._put_tracks(con, [{"path": str(p), "pkey": cm._path_key(str(p)), "name": p.name, "artist": artist, "title": title,
                                  "bpm": bpm, "camelot": key, "energy": energy, "duration": minutes * 60, "missing": 0}])
    return paths


def test_a_set_rises_mixes_and_repeats_nothing(config, tmp_path):  # noqa: F811
    rows = [(f"A{i % 11}", f"Song {i}", 100 + i % 24, f"{i * 7 // 3 % 12 + 1}{'AB'[i // 2 % 2]}", i % 9 + 1, 4) for i in range(150)]
    rows += [("A1", "Song 1 (Clean)", 101, "2B", 2, 4), ("A1", "Song 1 (Dirty)", 101, "2B", 2, 4)]
    paths = _crate(tmp_path, rows)
    got = cm.build_set(paths=paths, minutes=60, shape="rise", per_song=3)
    songs_ = got["tracks"]
    assert len(songs_) == 20 and got["minutes"] == 60 and not got["notes"]
    energy = [t["energy"] for t in songs_]
    assert sum(energy[:5]) < sum(energy[7:12]) < sum(energy[-5:])
    assert got["rough"] == 0 and all(t["why"] for t in songs_[1:])
    names = [cm._song_of(t) for t in songs_]
    assert len(set(names)) == len(names)
    assert all(a["artist"] != b["artist"] for a, b in zip(songs_, songs_[1:]))
    peak = [t["energy"] for t in cm.build_set(paths=paths, minutes=60, shape="peak", per_song=3)["tracks"]]
    assert max(peak[10:17]) > peak[0] and peak[-1] < max(peak)


def test_a_set_says_what_it_lacks_and_follows_the_user(config, tmp_path):  # noqa: F811
    paths = _crate(tmp_path, [("A", "One", 100, "8A", 3, 4), ("B", "Two", 101, "8A", None, 4), ("C", "Three", 160, "2B", 9, 4)])
    got = cm.build_set(paths=paths, minutes=60, per_song=0)
    assert got["minutes"] == 12 and len(got["notes"]) == 2 and "12 of the 60 minutes" in got["notes"][0]
    assert "1 song without energy" in got["notes"][1]
    again = cm.set_links([paths[0], paths[2], paths[1]])
    assert [t["title"] for t in again["tracks"]] == ["One", "Three", "Two"] and again["rough"] == 2
    assert not cm.set_links(paths[:2])["tracks"][1]["rough"]
    Path(paths[1]).unlink()
    assert "1 song left out" in cm.build_set(paths=paths, minutes=8, per_song=0)["notes"][0]
    for bad in ({"paths": paths[:1]}, {}, {"paths": paths, "shape": "round"}, {"paths": paths, "minutes": 1}):
        with pytest.raises(ValueError):
            cm.build_set(**bad)


def test_the_nearest_songs_when_nothing_fits(config, tmp_path):  # noqa: F811
    paths = _crate(tmp_path, [("A", "One", 100, "8A", 3, 4), ("B", "Faster", 112, "8A", 3, 4), ("C", "Clash", 100, "3B", 3, 4)])
    got = cm.next_tracks(paths[0])
    assert [t["title"] for t in got] == ["Faster", "Clash"] and all(t["close"] and t["score"] < 40 for t in got)
    assert got[0]["why"][:2] == ["12 BPM faster", "same key"] and "keys clash, 8A to 3B" in got[1]["why"]
    (tmp_path / "x").mkdir()
    more = _crate(tmp_path / "x", [("D", "Fits", 101, "8A", 3, 4)])
    got = cm.next_tracks(paths[0])
    assert got[0]["path"] == more[0] and not got[0]["close"] and got[1]["close"]


@pytest.mark.parametrize("ext", [".mp3", ".flac", ".m4a"])
def test_serato_test_song(lib, songs, ext):  # noqa: F811
    src = lib / f"Artist - Song{ext}"
    if ext in songs:
        shutil.copy(songs[ext], src)
    else:
        subprocess.run([cm._tool_path("ffmpeg"), "-v", "error", "-i", str(songs[".mp3"]), "-vn", str(src)], check=True)
    was = src.read_bytes()
    got = cm.serato_test(src)
    copy = Path(got["file"])
    assert src.read_bytes() == was and copy.parent == cm.CONFIG_DIR / "Serato test"
    assert [c["name"] for c in cm.check_cues(copy)["cues"]] == ["Red", "Green", "Blue"]
    said = cm.serato_test_report(copy, "none", "3.2.1")
    text = Path(said["path"]).read_text(encoding="utf-8")
    assert "Serato showed: no cues" in text and "3.2.1" in text and "2. Green at" in text and "changed the file: no" in text
    assert "Artist" not in text and "hasn't written" in said["advice"]
    assert "Serato reads" in cm.serato_test_report(copy, "all")["advice"]
    with pytest.raises(ValueError):
        cm.serato_test_report(src, "none")
    again = cm.serato_test(src)
    assert len(list(Path(again["folder"]).glob("CrateMate test *"))) == 1


def test_the_report_holds_no_keys_or_names(lib, monkeypatch):  # noqa: F811
    cm.note_error("Import", f"Traceback: {cm.get_library_dir()}/A - B.mp3 key AIzaSyA1234567890abcdef C:\\Users\\someone\\x.py api_key='abcdefgh12345'")
    text = cm.problem_report("It stopped")
    assert "It stopped" in text and cm.VERSION in text and "[library]" in text and "[key]" in text
    assert not any(x in text for x in (str(cm.get_library_dir()), "AIzaSy", "someone", "abcdefgh12345"))
    assert Path(cm.save_report(text)).read_text(encoding="utf-8") == text
    for _ in range(100):
        cm.note_error("x", "y" * 5000)
    assert (cm.CONFIG_DIR / "errors.log").stat().st_size <= 200_000


def test_covers_are_kept_until_the_song_changes(lib, songs, monkeypatch):  # noqa: F811
    p = lib / "a.mp3"
    shutil.copy(songs[".mp3"], p)
    read = []
    monkeypatch.setattr(cm.player, "_cover", lambda path, size, mtime: read.append(path) or "data:x")
    for _ in range(3):
        assert cm.covers([str(p), "gone.mp3"]) == {str(p): "data:x", "gone.mp3": ""}
    assert len(read) == 1
    p.write_bytes(p.read_bytes() + b"0")
    cm.covers([str(p)])
    assert len(read) == 2
    (cm.CONFIG_DIR / "covers.db").write_bytes(b"not a database" * 100)
    assert cm.covers([str(p)]) == {str(p): "data:x"}


def test_sa_is_south_africa_in_front_of_a_genre(config):  # noqa: F811
    assert cm.split_country_genre("SA Amapiano") == ("South Africa", "Amapiano")
    assert cm.normalize_country_genre("SA Amapiano")["genre"] == "Amapiano"
    assert cm.normalize_country_genre("SA House")["genre"] == "South African House"
    assert cm.normalize_country_genre("UG Dancehall")["country"] == "Uganda"
    assert cm.split_country_genre("Saudi Pop")[0] == "Saudi Arabia" and cm.country_named("SA") == "Saudi Arabia"
    assert cm.split_country_genre("Salsa")[0] != "South Africa"
