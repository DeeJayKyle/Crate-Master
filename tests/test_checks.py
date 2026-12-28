"""Versions as a filter, the look at a file or crate before the gig, and the library backup."""

import csv
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cratemate as cm  # noqa: E402
from test_tracksense import club_ts, config, lib, songs  # noqa: E402,F401

CUES = [{"slot": 1, "name": "Intro", "sec": 0.5, "color": "#CC0000"}, {"slot": 3, "name": "Drop", "sec": 9.25, "color": "#00CC00"}]


@pytest.fixture
def music(lib, songs):  # noqa: F811
    for f in lib.rglob("*.*"):
        f.unlink()
    for n, ext in (("Kato - Night (Clean)", ".mp3"), ("Kato - Night (Intro - Dirty)", ".mp3"), ("Mina - Day (Extended Mix)", ".flac")):
        shutil.copy(songs[ext], lib / f"{n}{ext}")
    return lib


@pytest.mark.parametrize("name, want", [
    ("Song (Intro) [Dirty]", ["Dirty", "Intro"]), ("Song (Radio Edit)", ["Radio Edit"]), ("Clean Bandit - Rather Be", []),
    ("Song (Someone Remix) (Clean)", ["Clean", "Remix"]), ("Song (Acapella)", ["Acapella"]), ("Song (Original Mix)", []),
])
def test_versions_of_a_name(name, want):
    assert cm.track_versions(name) == want


def test_versions_filter_and_smart_crate(music):
    cm.scan_library(quiet=True)
    names = lambda **f: [t["name"] for t in cm.library_query(f)["tracks"]]  # noqa: E731
    assert names(version="Dirty") == ["Kato - Night (Intro - Dirty).mp3"]
    assert len(names(version=["Clean", "Dirty"])) == 2
    assert dict(cm.library_facets()["version"]) == {"Clean": 1, "Dirty": 1, "Intro": 1, "Extended": 1}
    for text in ("clean versions", "version=clean"):
        rules = cm.read_smart_rules(text)
        assert [t["name"] for t in cm.smart_crate_tracks({"rules": rules})] == ["Kato - Night (Clean).mp3"]
    without = {"rules": [{"field": "version", "op": "is_not", "value": "Dirty"}]}
    assert len(cm.smart_crate_tracks(without)) == 2


def test_versions_are_added_to_an_older_list(music):
    cm.scan_library(quiet=True)
    with sqlite3.connect(cm.LIBRARY_DB) as con:
        con.execute("ALTER TABLE tracks DROP COLUMN versions")
    con.close()
    cm.db._db_ready.clear()
    assert len(cm.library_query({"version": "Intro"})["tracks"]) == 1


def test_other_is_no_genre_to_choose(music):
    a, b, _ = sorted(music.glob("*.*"))
    cm.edit_tags({str(a): {"genre": "Other"}, str(b): {"genre": "Reggae"}})
    cm.scan_library(quiet=True)
    assert [g for g, _ in cm.library_facets()["genre"]] == ["Reggae"]


def test_check_cues(music):
    f = music / "Kato - Night (Clean).mp3"
    assert "no Serato cue tag" in cm.check_cues(f)["notes"][0]
    cm.write_serato_cues(f, CUES)
    got = cm.check_cues(f'"{f}"')
    assert [(c["slot"], c["name"], c["sec"]) for c in got["cues"]] == [(1, "Intro", 0.5), (3, "Drop", 9.25)]
    assert "in the file" in got["notes"][0]
    with pytest.raises(ValueError, match="no file"):
        cm.check_cues(music / "nothing.mp3")


def test_check_crate(music, monkeypatch):
    serato = music.parent / "_Serato_"
    (serato / "Subcrates").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cm, "find_serato_dirs", lambda *a, **k: [serato])
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    cm.scan_library(quiet=True)
    songs_ = sorted(music.glob("*.*"))
    cm.manage_crate(action="create", name="Gig", paths=[str(f) for f in songs_])
    crate = next(c for c in cm.list_serato_crates(music) if c["name"] == "Gig")
    songs_[0].unlink()
    got = cm.check_crate(crate["file"])
    found = {p["id"]: len(p["paths"]) for p in got["problems"]}
    assert got["total"] == 3 and found["missing"] == 1 and found["no_cues"] == 2


def snapshot(f):
    mf = cm.open_media(f)
    return mf.artist, mf.genre, mf.year, [(c["slot"], c["name"], c["sec"]) for c in cm.read_serato_cues(f)]


def test_backup_and_restore(music, songs, tmp_path):  # noqa: F811
    files = sorted(music.glob("*.*"))
    cm.edit_tags({str(f): {"genre": "Zouk", "year": "2014"} for f in files})
    for f in files:
        cm.write_serato_cues(f, CUES)
    cm.set_track_info([str(files[0])], rating=4, add_labels=["Opener"])
    before = [snapshot(f) for f in files]
    saved = cm.backup_library(tmp_path / "all.cratemate")
    assert cm.restore_library(saved)["same"] == 3  # nothing to do

    for f in files:  # new files without anything, one of them in another folder
        shutil.copy(songs[f.suffix], f)
    (music / "New").mkdir()
    moved = files[1].rename(music / "New" / files[1].name)
    files[1] = moved
    bare = [snapshot(f) for f in files]
    assert cm.restore_library(saved, dry_run=True)["restored"] == 3 and [snapshot(f) for f in files] == bare
    assert cm.restore_library(saved)["restored"] == 3
    assert [snapshot(f) for f in files] == before
    cm.undo_last_operation(yes=True)
    assert [snapshot(f) for f in files] == bare


def test_restore_leaves_what_is_there(music, tmp_path):
    f = sorted(music.glob("*.mp3"))[0]
    cm.edit_tags({str(f): {"genre": "Zouk"}})
    saved = cm.backup_library(tmp_path / "all.cratemate")
    cm.edit_tags({str(f): {"genre": "Reggae"}})
    cm.restore_library(saved)
    assert cm.open_media(f).genre == "Reggae"
    cm.restore_library(saved, overwrite=True)
    assert cm.open_media(f).genre == "Zouk"


def test_restore_refuses_other_files(tmp_path):
    for data in (b"hello", b""):
        (tmp_path / "x").write_bytes(data)
        with pytest.raises(ValueError, match="isn't a library backup"):
            cm.restore_library(tmp_path / "x")
    with pytest.raises(ValueError, match="Choose"):
        cm.restore_library("")


def test_csv_is_safe_for_excel(lib):  # noqa: F811
    out = cm.save_csv("My: list", ["Song", "Year"], [["=cmd()", 2020], ["Été", None]])
    rows = list(csv.reader(open(out, encoding="utf-8-sig", newline="")))
    assert out.parent.name == "_CrateMate" and rows == [["Song", "Year"], ["'=cmd()", "2020"], ["Été", ""]]


# ── the trash and the keys ──

def test_trash_can_keep_what_is_new(music):
    a, b = sorted(music.glob("*.mp3"))
    trash = music / cm.TRASH_DIRNAME
    for f, name in ((a, "20200101-120000"), (b, cm.undo._new_trash_session(music).name)):
        dest = cm.undo.move_to_trash(f, music, trash / name)
        cm._save_undo("Remove", [{"type": "move", "src": str(f), "dest": str(dest)}])
    assert cm.undo_left() == {}
    cm.empty_trash(music, older_than=30)
    assert [f.name for f in trash.rglob("*.mp3")] == [b.name]
    assert len(cm._load_history()) == 1
    cm.undo_last_operation(yes=True)
    assert b.exists()


def test_history_says_what_cannot_come_back(music):
    a, b = sorted(music.glob("*.mp3"))
    cm.edit_tags({str(a): {"genre": "Soca"}, str(b): {"genre": "Soca"}})
    step = cm._load_history()[0]["id"]
    a.unlink()
    assert cm.undo_left() == {step: 1}


def test_a_refused_key_is_not_saved(monkeypatch):
    class Answer:
        status_code, ok = 400, False
    monkeypatch.delenv("CRATEMATE_OFFLINE", raising=False)
    monkeypatch.setattr(cm.taggers.requests, "get", lambda *a, **k: Answer)
    with pytest.raises(ValueError, match="doesn't accept"):
        cm.check_gemini_key("AIza" + "x" * 30)
    Answer.status_code, Answer.ok = 200, True
    assert cm.check_gemini_key("AIza" + "x" * 30) is True
    with pytest.raises(ValueError, match="look like"):
        cm.check_gemini_key("not-a-key")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own protection")
def test_keys_are_unreadable_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(cm.core, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cm.core, "_SCRIPT_DIR", tmp_path / "none")
    (tmp_path / ".env").write_text("GEMINI_API_KEY=plain-old-key\nGEMINI_MODEL=x\n", encoding="utf-8")
    cm.core.protect_saved_keys()
    text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "plain-old-key" not in text and "GEMINI_MODEL=x" in text
    assert cm.core._read_env_file()["GEMINI_API_KEY"] == "plain-old-key"


def test_a_key_from_another_pc_counts_as_none():
    assert cm.core._unprotect("dpapi:AAAA") == "" and cm.core._unprotect("plain") == "plain"


def test_forget_only_what_cannot_be_undone(tmp_path):
    here = tmp_path / "b.mp3"
    here.write_bytes(b"x")
    cm._write_history([
        {"id": "gone", "operation": "A", "actions": [{"type": "rename", "src": str(tmp_path / "x"), "dest": str(tmp_path / "y")}]},
        {"id": "fine", "operation": "B", "actions": [{"type": "rename", "src": str(tmp_path / "a"), "dest": str(here)}]}])
    assert not cm.forget_step("fine") and cm.forget_step("gone")
    assert [e["id"] for e in cm._load_history()] == ["fine"]


def test_gemini_names_keep_the_version(monkeypatch):
    class Answer:
        def raise_for_status(self): pass

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": json.dumps([{"artist": "Ada", "title": "Glow", "mix": ""}])}]}}]}
    monkeypatch.setattr(cm.taggers, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(cm.taggers, "gemini_post", lambda *a, **k: Answer())
    assert cm.gemini_fix_names(["ada glow (Intro) [Dirty].mp3"]) == {"ada glow (Intro) [Dirty].mp3": ("Ada", "Glow", "Intro Dirty")}


def test_clean_names_skips_what_was_unticked(tmp_path, monkeypatch):
    lib = tmp_path / "Lib"
    lib.mkdir()
    files = [lib / f"01_ada_one-glow_{n}_320.mp3" for n in ("north", "south")]
    for f in files:
        f.write_bytes((b"\xff\xfb\x90\x64" + bytes(413)) * 40)
    cm.clean_names(lib, skip=[str(files[0])])
    assert files[0].exists() and not files[1].exists()


def test_undone_import_uses_the_trash_of_its_own_library(tmp_path):
    lib, src = tmp_path / "Other lib", tmp_path / "gone.mp3"  # not the library in the settings
    song = lib / "Sub" / "Ada - Glow.mp3"
    song.parent.mkdir(parents=True)
    song.write_bytes(b"x")
    a = {"type": "copy", "src": str(src), "dest": str(song), "library": str(lib)}
    assert cm._undo_one(a) is None
    assert [p.name for p in (lib / cm.TRASH_DIRNAME).rglob("*.mp3")] == [song.name] and not song.parent.exists()
    assert cm._undo_one(a) is None  # taken out already: nothing left to do
    assert "Not found" in cm._undo_one({**a, "library": str(tmp_path / "unplugged")})


def test_sound_quality_remembers_what_it_measured(tmp_path, monkeypatch, capsys):
    pytest.importorskip("numpy")
    if not shutil.which("ffmpeg"):
        pytest.skip("needs FFmpeg")
    for i in range(3):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"anoisesrc=d=20:seed={i}:r=44100", "-b:a", "128k",
                        str(tmp_path / f"song {i}.mp3")], check=True)
    q = sys.modules["cratemate.audio_quality"]
    real, seen = q.detect_spectral_cutoff, []
    monkeypatch.setattr(q, "detect_spectral_cutoff", lambda f, np: seen.append(f) or real(f, np))
    said = []
    for _ in range(2):
        cm.analyze_bitrate_quality(tmp_path)
        said.append([x for x in capsys.readouterr().out.splitlines() if "cutoff" in x and "/3" in x])
    assert len(seen) == 3 and len(said[0]) == 3 and said[0] == said[1]
