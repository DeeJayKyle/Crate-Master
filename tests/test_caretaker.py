"""What CrateMate fixes by itself: damaged files, empty tags, songs Serato lost.
It never changes what is there, never repeats what didn't help, and can be undone."""

import shutil
import subprocess
import time
from pathlib import Path

import mediafile
import pytest

from test_autopilot import offline, tree  # noqa: F401
from test_crate_studio import cm, mp3, tracks, two  # noqa: F401
from test_tracksense import club_ts, config, lib, songs  # noqa: F401

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def tone(path, seconds=8, *extra):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                    *extra, str(path)], check=True)
    return path


@pytest.fixture
def shelf(lib, offline):  # noqa: F811
    for f in lib.glob("*"):
        f.unlink()
    return lib


def tag(f, **tags):
    mf = mediafile.MediaFile(str(f))
    for k, v in tags.items():
        setattr(mf, k, v)
    mf.save()
    return f


@needs_ffmpeg
def test_empty_tags_are_filled_and_the_rest_stays(shelf, offline):  # noqa: F811
    offline.known[("Ann", "One")] = {"genre": "House", "year": "2020", "artist": "ANN!", "title": "Uno"}
    f = tag(tone(shelf / "Ann - One.mp3"), genre="My Own Genre", artist="Ann", title="One")
    cm.scan_library(quiet=True)
    before = tree(shelf)
    assert cm.problems()["tags"] == [f]
    cm.look_after(dry_run=True)
    assert tree(shelf) == before and not cm._load_history()

    assert cm.look_after()["tagged"] == 1
    mf = mediafile.MediaFile(str(f))
    assert (mf.genre, mf.year, mf.artist, mf.title) == ("My Own Genre", 2020, "Ann", "One")
    assert not any(cm.problems().values())                       # no cover anywhere: not asked for ever
    assert cm._load_history()[-1]["operation"] == cm.CARE

    # Undone means not wanted: it isn't done again.
    cm.undo_last_operation(yes=True)
    assert tree(shelf) == before
    cm.scan_library(quiet=True)
    assert not any(cm.problems().values())


@needs_ffmpeg
def test_later_fixes_join_the_same_step(shelf, offline):  # noqa: F811
    for n in ("One", "Two"):
        offline.known[("Ann", n)] = {"genre": "House", "year": "2020"}
        tone(shelf / f"Ann - {n}.mp3")
        cm.scan_library(quiet=True)
        cm.look_after()
    assert len(cm._load_history()) == 1
    cm.undo_last_operation(yes=True)
    assert mediafile.MediaFile(str(shelf / "Ann - One.mp3")).year is None


@needs_ffmpeg
def test_damaged_files_are_repaired_or_left_with_a_reason(shelf):
    good = tone(shelf / "x.flac").read_bytes()
    (shelf / "x.flac").unlink()
    noise = b"\x00\x01garbage!" * 50                              # rubbish in front of the sound
    holed = shelf / "Cat - Three.flac"
    holed.write_bytes(noise + good)
    hopeless = shelf / "Dan - Four.mp3"
    hopeless.write_bytes(b"<html>404 not found</html>" * 200)
    cm.scan_library(quiet=True)
    with cm._db() as con:
        bad = [r[0] for r in con.execute("SELECT name FROM tracks WHERE error<>'' ORDER BY name")]
    assert bad == [holed.name, hopeless.name]
    before = tree(shelf)
    cm.look_after()
    cm.scan_library(quiet=True)
    with cm._db() as con:
        left = [r[0] for r in con.execute("SELECT name FROM tracks WHERE error<>'' AND missing=0")]
    assert left == ["Dan - Four.mp3"] and hopeless.is_file()
    assert 7 < mediafile.MediaFile(str(holed)).length < 9
    assert not cm.problems()["damaged"]                           # nothing more to try
    cm.undo_last_operation(yes=True)
    now = {k: v for k, v in tree(shelf).items() if cm.TRASH_DIRNAME not in k}
    assert now == before


@needs_ffmpeg
def test_a_wrong_ending_is_corrected(shelf):
    wrong, undo = shelf / "Bob - Two.mp3", []
    tone(shelf / "x.wav").replace(wrong)                          # a WAV called .mp3
    assert "wrong ending" in cm.caretaker.repair_file(wrong, shelf / "trash", undo)
    assert not wrong.exists() and (shelf / "Bob - Two.wav").is_file()
    assert [a["type"] for a in undo] == ["rename"]


def test_searches_are_repeated_later_and_later(config, tmp_path, monkeypatch):  # noqa: F811
    f = mp3(tmp_path / "Ann - One.mp3", artist="Ann")
    clock = [time.time()]
    monkeypatch.setattr(cm.healing.time, "time", lambda: clock[0])

    def due_after(hours):
        clock[0] += hours * 3600
        return bool(cm.retry_due())
    cm._remember_failed(f, ["genre"], "Google's limit was reached")
    assert not due_after(0.1) and due_after(0.5)
    cm._remember_failed(f, ["genre"], cm.NOT_KNOWN)
    assert not due_after(20) and due_after(5)
    for _ in range(3):
        cm._remember_failed(f, ["genre"], cm.NOT_KNOWN)
    assert not due_after(10000)                                   # tried enough: only by hand now


@pytest.fixture
def lost(two):  # noqa: F811
    t = two
    t.gone = t.c / "Old" / "07 last last burna (naijaloaded).mp3"
    t.here = mp3(t.d / "Music" / "Burna Boy - Last Last.mp3", artist="Burna Boy")
    mp3(t.d / "Music" / "Burna Boy - City Boys.mp3", artist="Burna Boy")
    t.set = t.crate("Set", t.gone)
    t.database(t.gone, missing=(t.gone,))
    return t


def test_gemini_decides_between_unclear_names(lost, monkeypatch):  # noqa: F811
    asked = []

    def gemini(prompt, *a, **k):
        import json
        songs = json.loads(prompt[prompt.index("]\n") + 2:])
        asked.append(songs)
        return [{"n": 0, "file": songs[0]["files"].index("Burna Boy - Last Last")}, {"n": 9, "file": 0}, "x"]
    monkeypatch.setattr(cm.crate_manager, "_gemini_json", gemini)
    assert cm.repair_missing_crate_tracks(dry_run=True)["missing"] == 1 and not asked   # no key
    monkeypatch.setattr(cm.core, "GEMINI_API_KEY", "key")
    got = cm.repair_missing_crate_tracks(relink=True)
    assert got["relinked"] == 1 and "Gemini" in got["rows"][0]["how"]
    assert tracks(lost.sd / "Subcrates" / "Set.crate") == ["Music/Burna Boy - Last Last.mp3"]

    # A song of another length is never offered, however alike the names are.
    cm.undo_last_operation(yes=True)
    lost.here.unlink()
    asked.clear()
    monkeypatch.setattr(cm.crate_manager._Finder, "_fits", lambda *a, **k: False)
    assert cm.repair_missing_crate_tracks(relink=True)["missing"] == 1 and not asked


def test_lost_songs_are_found_once_and_not_searched_for_ever(lost, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cm.core, "GEMINI_API_KEY", "key")
    monkeypatch.setattr(cm.crate_manager, "_gemini_json", lambda *a, **k: [{"n": 0, "file": -1}])
    assert cm.problems()["crates"]
    assert cm.look_after()["found"] == 0
    assert not cm.problems()["crates"]                            # nothing changed: no new search
    mp3(lost.d / "Music" / lost.gone.name)                        # the song turns up
    cm.catalog()["care:crates"] = {"t": 0, "is": ""}
    assert cm.look_after()["found"] == 1 and not cm.problems()["crates"]


def test_the_engine_does_it_alone_and_makes_room(tmp_path, monkeypatch):
    import cratemate_engine as eng
    monkeypatch.setattr(eng, "cm", cm)
    said, ran = [], []

    class Ch:
        def send(self, m):
            said.append(m)
    e = eng.Engine(Ch())
    monkeypatch.setattr(cm, "problems", lambda: {"tags": [1]})
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    monkeypatch.setattr(cm, "watch_new_files", lambda: [])

    def slow(o):
        ran.append("care")
        while True:
            time.sleep(0.02)
            cm._hook_progress(cm.InlineProgress(1, "x"))
    monkeypatch.setitem(eng.TASKS, "look_after", (slow, "Fixing problems"))
    monkeypatch.setitem(eng.TASKS, "scan", (lambda o: ran.append("scan"), "Scan"))
    e.background_step()
    assert not ran                                               # the app only just started
    e._look_at = 0
    monkeypatch.setattr(cm, "serato_running", lambda: True)
    e.background_step()
    assert not ran                                               # not while Serato plays
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    e.background_step()
    for _ in range(100):
        if ran:
            break
        time.sleep(0.02)
    e.m_run_task({"task": "scan"})                                # the user goes first
    for _ in range(100):
        if e.task is None:
            break
        time.sleep(0.02)
    assert ran == ["care", "scan"]
    assert [j["name"] for j in cm.waiting_tasks()] == ["look_after"]
    e.background_step()
    time.sleep(0.2)
    assert ran == ["care", "scan", "care"] and e.task["resumed"]
    e.m_set_look_after({"on": False})
    for _ in range(100):
        if e.task is None:
            break
        time.sleep(0.02)
    assert e.task is None and cm.waiting_tasks() == [] and not cm.get_look_after()
    cm.set_look_after(True)
