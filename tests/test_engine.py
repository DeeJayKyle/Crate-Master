"""End-to-end tests of the desktop engine protocol (cratemate_engine.py --serve).

The engine runs as a real subprocess, exactly as the Windows app starts it.
Only offline operations are exercised (duplicates, trash, undo)."""

import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_cratemate import make_mp3  # noqa: E402


class EngineClient:
    def __init__(self, config_dir: Path):
        env = dict(os.environ, CRATEMATE_CONFIG_DIR=str(config_dir), NO_COLOR="1", CRATEMATE_OFFLINE="1",
                   PYTHONIOENCODING="utf-8")
        for key in ("GEMINI_API_KEY",):
            env.pop(key, None)
        self.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "cratemate_engine.py"), "--serve"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, cwd=str(config_dir.parent), text=True, encoding="utf-8")
        self.messages: "queue.Queue[dict]" = queue.Queue()
        self.events: list[dict] = []
        self._backlog: list[dict] = []
        self._id = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.messages.put(json.loads(line))

    def next(self, pred, timeout=20):
        """First unclaimed message matching pred (events can arrive before
        the reply to the request that caused them)."""
        for i, msg in enumerate(self._backlog):
            if pred(msg):
                return self._backlog.pop(i)
        while True:
            msg = self.messages.get(timeout=timeout)
            self.events.append(msg)
            if pred(msg):
                return msg
            self._backlog.append(msg)

    def call(self, method, **params):
        self._id += 1
        rid = self._id
        self.proc.stdin.write(json.dumps({"id": rid, "method": method,
                                          "params": params}) + "\n")
        self.proc.stdin.flush()
        msg = self.next(lambda m: m.get("id") == rid)
        if "error" in msg:
            raise RuntimeError(msg["error"])
        return msg["result"]

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=20)


@pytest.fixture
def engine(tmp_path):
    client = EngineClient(tmp_path / "config")
    client.next(lambda m: m.get("event") == "ready")
    yield client
    client.close()


def logs(client):
    return "\n".join(e["text"] for e in client.events if e.get("event") == "log")


def test_ping_and_state(engine, tmp_path):
    assert engine.call("ping")["pong"] is True
    lib = tmp_path / "Library"
    assert engine.call("set_library_dir", path=str(lib), create=True)["library_dir"] == str(lib.resolve())
    make_mp3(lib / "House" / "Artist - Track.mp3")
    state = engine.call("get_state")
    assert state["library_dir"] == str(lib.resolve())
    assert state["track_count"] == 1
    assert state["keys"]["GEMINI_API_KEY"]["set"] is False
    assert state["task"] is None and state["history"] == []





def test_genre_world_and_crate_trees(engine):
    w = engine.call("genre_world")
    assert w["default"] and "Gengetone" in w["tree"]["Kenya"] and len(w["countries"]) > 220
    w = engine.call("genre_world", set={"tree": {**w["tree"], "Zambia": ["Zed Beats"]}, "grouping": "both"})
    assert w["tree"]["Zambia"] == ["Zed Beats"] and w["grouping"] == "both" and not w["default"]
    assert engine.call("genre_world", set={"reset": True})["default"] is True
    a = engine.call("set_crate_axes", mood=False, live=False)
    assert a["on"]["mood"] is False and a["on"]["decades"] and a["live"] is False
    assert engine.call("read_rules", text="90s Ugandan Reggae")[0]["field"] == "decade"
    assert set(engine.call("crates_discover_roots")) == {"drives", "scan_roots"}


def test_genre_rules_and_when_to_search(engine):
    r = engine.call("genre_rules")
    rule = next(x for x in r["rules"] if x["genre"] == "Kidandali")
    assert r["default"] and rule["country"] == "Uganda" and "david lutalo" in rule["seed_artists"] and rule["builtin"]
    r = engine.call("genre_rules", set={"Zed Beats": {"country": "zambia", "keywords": "zed beats, kalindula", "seed_artists": ["Yo Maps"]}})
    rule = next(x for x in r["rules"] if x["genre"] == "Zed Beats")
    assert (rule["country"], rule["keywords"], rule["changed"], rule["builtin"]) == ("Zambia", ["zed beats", "kalindula"], True, False)
    r = engine.call("genre_rules", remove="Kidandali")
    assert "Kidandali" not in [x["genre"] for x in r["rules"]] and not r["default"]
    assert engine.call("genre_rules", reset=True)["default"]
    s = engine.call("get_state")["search"]
    assert (s["mode"], s["threshold"], s["locked"]) == ("balanced", 0.8, False)
    assert engine.call("set_search", mode="strict")["threshold"] == engine.call("get_state")["search"]["threshold"] == 0.92
    assert engine.call("set_search", threshold=0.7)["mode"] == "custom"
    with pytest.raises(RuntimeError):
        engine.call("set_search", threshold=7)


def test_api_key_is_saved_masked(engine, tmp_path):
    engine.call("set_api_key", name="GEMINI_API_KEY", value="AIzaSyTESTKEY1234567890")
    key = engine.call("get_state")["keys"]["GEMINI_API_KEY"]
    assert key["set"] and "TESTKEY" not in key["masked"]
    saved = (tmp_path / "config" / ".env").read_text(encoding="utf-8")
    if sys.platform == "win32":  # only this Windows user can read it
        assert "GEMINI_API_KEY=" in saved and "TESTKEY" not in saved
    else:
        assert "GEMINI_API_KEY=AIzaSyTESTKEY1234567890" in saved
    with pytest.raises(RuntimeError):
        engine.call("set_api_key", name="PATH", value="x")


def run_task(engine, task, confirm=None, **options):
    engine.call("run_task", task=task, options=options)
    while True:
        msg = engine.next(lambda m: m.get("event") in ("confirm", "task_finished"))
        if msg["event"] == "task_finished":
            return msg
        assert confirm is not None, f"unexpected confirm: {msg['text']}"
        engine.call("confirm_reply", cid=msg["cid"], ok=confirm)


def test_a_mistyped_library_folder_is_refused(engine, tmp_path):
    before = engine.call("get_state")["library_dir"]
    with pytest.raises(RuntimeError, match="no folder"):
        engine.call("set_library_dir", path=str(tmp_path / "Musci"))
    assert not (tmp_path / "Musci").exists()
    assert engine.call("get_state")["library_dir"] == before


def test_dedup_confirm_trash_and_undo(engine, tmp_path):
    lib = tmp_path / "Library"
    engine.call("set_library_dir", path=str(lib), create=True)
    keep = make_mp3(lib / "House" / "Artist - Song.mp3")
    dupe = make_mp3(lib / "Artist - Song.mp3")

    # Declining the dialog changes nothing
    done = run_task(engine, "dedup", confirm=False)
    assert done["status"] == "done" and dupe.exists()
    plan = [e for e in engine.events if e.get("kind") == "dedup_plan"][-1]["data"]
    assert plan["groups"][0]["keep"] == str(Path("House") / "Artist - Song.mp3")

    done = run_task(engine, "dedup", confirm=True)
    assert done["status"] == "done"
    assert keep.exists() and not dupe.exists()
    assert any(e.get("event") == "progress" for e in engine.events)

    state = engine.call("get_state")
    assert state["history"][0]["operation"] == "Remove duplicates"
    assert state["trash"]["files"] == 1

    done = run_task(engine, "undo", confirm=True)
    assert done["status"] == "done" and dupe.exists()
    assert engine.call("get_state")["history"] == []


def test_errors_and_busy(engine, tmp_path):
    done = run_task(engine, "import", folder=str(tmp_path / "missing"))
    assert done["status"] == "error" and "not found" in done["error"]
    with pytest.raises(RuntimeError):
        engine.call("run_task", task="nope")
    assert "Error:" in logs(engine)


def test_cancel_while_waiting_for_confirmation(engine, tmp_path):
    lib = tmp_path / "Library"
    engine.call("set_library_dir", path=str(lib), create=True)
    make_mp3(lib / "A - B.mp3")
    dupe = make_mp3(lib / "x" / "A - B.mp3")
    engine.call("run_task", task="dedup", options={})
    engine.next(lambda m: m.get("event") == "confirm")
    engine.call("cancel")
    done = engine.next(lambda m: m.get("event") == "task_finished")
    assert done["status"] in ("done", "cancelled")
    assert dupe.exists() or (lib / "A - B.mp3").exists()
    assert len(list(lib.rglob("*.mp3"))) == 2


def test_replies_even_when_input_closes_immediately(tmp_path):
    env = dict(os.environ, CRATEMATE_CONFIG_DIR=str(tmp_path / "config"), PYTHONIOENCODING="utf-8")
    out = subprocess.run([sys.executable, str(ROOT / "cratemate_engine.py"), "--serve"],
                         input='{"id": 7, "method": "get_state"}\n', capture_output=True,
                         text=True, encoding="utf-8", env=env, timeout=60)
    replies = [json.loads(line) for line in out.stdout.splitlines()]
    assert any(m.get("id") == 7 and "result" in m for m in replies)


def test_inspect_dropped_paths(engine, tmp_path):
    f = make_mp3(tmp_path / "drop" / "A - B.mp3")
    res = engine.call("inspect_paths", paths=[str(tmp_path / "drop"), str(f), str(tmp_path / "nope")])
    assert [r["is_dir"] for r in res] == [True, False, False]
    assert [r["exists"] for r in res] == [True, True, False]
    assert res[1]["parent"] == str(tmp_path / "drop")
