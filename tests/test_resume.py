"""Nothing is lost when the app is paused, closed, killed or the power fails:
the work goes on where it stopped, and all of it can still be undone."""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_cratemate import cm  # noqa: E402,F401
from test_engine import EngineClient, logs  # noqa: E402

WORDS = ("amber", "bravo", "cobalt", "delta", "ember", "falcon", "garnet", "harbor", "indigo", "jasper",
         "kestrel", "lagoon", "marble", "nectar")
SONGS = len(WORDS)


def tone(path, hz):
    """Every song has a sound of its own, or they would count as doubles."""
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={hz}:duration=3",
                    "-b:a", "64k", str(path)], check=True)


needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setenv("CRATEMATE_OFFLINE", "1")
    down = tmp_path / "Downloads"
    for i in range(SONGS):
        tone(down / f"{WORDS[i]} singer - {WORDS[-i - 1]} tune (Extended Mix) [320].mp3", 200 + 45 * i)
    lib = tmp_path / "Library"
    lib.mkdir()
    opened = []

    def start():
        e = EngineClient(tmp_path / "config")
        opened.append(e)
        e.next(lambda m: m.get("event") == "ready")
        return e
    e = start()
    e.call("set_library_dir", path=str(lib))
    start.first, start.lib, start.down, start.config = e, lib, down, tmp_path / "config"
    yield start
    for e in opened:
        if e.proc.poll() is None:
            e.close()


def at(e, stage, current):
    """Wait until Autopilot is at this song of this stage."""
    def when(pred):
        m = e.next(lambda m: pred(m) or m.get("event") == "task_finished", 60)
        assert m.get("event") != "task_finished", (m["status"], m["error"], logs(e)[-3000:])
    when(lambda m: m.get("kind") == "autopilot_stage" and m["data"]["n"] == stage
         and m["data"]["status"] == "running")
    when(lambda m: m.get("event") == "progress" and (m.get("current") or 0) >= current)


def finished(e, status="done"):
    m = e.next(lambda m: m.get("event") == "task_finished", 90)
    assert m["status"] == status, (m["error"], logs(e)[-1500:])
    return m


def songs_in(folder):
    return sorted(f.name for f in folder.rglob("*.mp3"))


def check_whole_and_undo(e, place):
    want = sorted(f"{WORDS[i].title()} Singer - {WORDS[-i - 1].title()} Tune (Extended Mix).mp3" for i in range(SONGS))
    assert songs_in(place.lib) == want                                    # each once, none half
    size = {f.stat().st_size > 1000 for f in place.lib.glob("*.mp3")}
    assert size == {True} and not list(place.lib.glob(".__cmtmp__*"))
    assert len(songs_in(place.down)) == SONGS
    history = e.call("get_state")["history"]
    assert len(history) == 1                                              # still one step
    e.call("run_task", task="undo", options={"yes": True})
    finished(e)
    assert songs_in(place.lib) == [] and e.call("get_state")["history"] == []
    assert e.call("get_state")["waiting_tasks"] == [] and not list(place.config.glob("undo_pending/*"))


@needs_ffmpeg
@pytest.mark.parametrize("stops", [[(1, 5)], [(3, 3)], [(1, 3), (1, 8), (3, 6)]])
def test_goes_on_after_being_killed(place, stops):
    e = place.first
    e.call("run_task", task="autopilot", options={"targets": [str(place.down)]})
    for stop in stops:
        at(e, *stop)
        e.proc.kill()
        e.proc.wait()
        e = place()
        started = e.next(lambda m: m.get("event") == "task_started", 20)   # by itself
        assert started["name"] == "autopilot" and started["resumed"]
    finished(e)
    check_whole_and_undo(e, place)


@needs_ffmpeg
def test_closing_the_app_keeps_the_task_for_next_time(place):
    e = place.first
    e.call("run_task", task="autopilot", options={"targets": [str(place.down)]})
    at(e, 1, 4)
    e.call("suspend")
    assert finished(e, "cancelled")["name"] == "autopilot"
    e.close()
    e = place()
    finished(e)
    check_whole_and_undo(e, place)


@needs_ffmpeg
def test_pause_holds_and_goes_on(place):
    e = place.first
    e.call("run_task", task="autopilot", options={"targets": [str(place.down)]})
    at(e, 1, 2)
    assert e.call("pause", on=True)["ok"]
    time.sleep(0.6)                                                       # the song in hand is finished
    e.call("ping")
    n = len(e.events)
    time.sleep(1)
    e.call("ping")
    assert [m for m in e.events[n:] if "event" in m] == []                # and then nothing moves
    assert e.call("get_state")["task"]["paused"]

    # Paused and killed: it stays paused until the user goes on.
    e.proc.kill()
    e.proc.wait()
    e = place()
    time.sleep(3)
    state = e.call("get_state")
    assert state["task"] is None and state["waiting_tasks"][0]["paused"]
    e.call("continue_task", id=state["waiting_tasks"][0]["id"])
    finished(e)
    check_whole_and_undo(e, place)


@needs_ffmpeg
def test_a_paused_task_can_be_cancelled_or_dropped(place):
    e = place.first
    e.call("run_task", task="autopilot", options={"targets": [str(place.down)]})
    at(e, 1, 2)
    e.call("pause", on=True)
    e.call("cancel")
    finished(e, "cancelled")
    assert e.call("get_state")["waiting_tasks"] == [] and not (place.config / "tasks.json").exists()


def test_a_task_that_keeps_crashing_waits_for_a_click(cm):  # noqa: F811
    job = cm.begin_task("scan", {}, "Scan library")
    for _ in range(2):
        cm.jobs._running["job"] = None                                    # the app died
        assert not cm.waiting_tasks()[0]["stuck"]
        job = cm.begin_task("scan", {}, "Scan library", cm.waiting_tasks()[0])
    cm.jobs._running["job"] = None
    assert cm.waiting_tasks()[0]["stuck"]
    cm.drop_waiting_task(job["id"])
    assert cm.waiting_tasks() == []


def test_undo_log_survives_a_crash(cm, tmp_path):  # noqa: F811
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    b.write_text("x")
    log = cm.UndoLog("Import")
    log.append({"type": "copy", "src": str(a), "dest": str(b)})
    assert cm.recover_undo() == 0                                         # in use: left alone
    log._file.write('{"type": "co')                                       # the power fails
    log._file.close()
    assert cm.recover_undo() == 1 and cm.recover_undo() == 0
    entry = cm._load_history()[-1]
    assert entry["operation"] == "Import" and len(entry["actions"]) == 1
    cm.undo_last_operation(yes=True)
    assert not b.exists()


def test_saved_actions_are_not_kept_twice(cm, tmp_path):  # noqa: F811
    log = cm.UndoLog("Import")
    log += [{"type": "copy", "src": "a", "dest": str(tmp_path / "b")}]
    cm._save_undo("Import", log)
    assert cm.recover_undo() == 0 and len(cm._load_history()) == 1
    assert json.loads(json.dumps(cm._load_history()))[0]["actions"] == list(log)
