"""Writes that are whole or not at all, work that waits for Serato, Gig Snapshots, hot
folders, crates that follow changes, what to play next, and a quick start."""

import json
import os
import sqlite3
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cratemate as cm  # noqa: E402
from test_crate_studio import mp3, snapshot, two  # noqa: E402,F401
from test_multi_axis_crates import crates, world  # noqa: E402,F401

ROOT = Path(__file__).resolve().parent.parent


# ── start and speed ─────────────────────────────────────────────────────────

def test_a_quick_start_without_heavy_libraries():
    code = ("import time,sys;t=time.perf_counter();import cratemate;d=time.perf_counter()-t;"
            "print(d, [m for m in ('numpy','scipy','onnxruntime','PIL.JpegImagePlugin','PIL.ImageMode','urllib3','ytmusicapi') if m in sys.modules])")
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    runs = [subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True).stdout.split(" ", 1)
            for _ in range(4)]
    assert all(r[1].strip() == "[]" for r in runs)
    limit = 0.25 if not os.environ.get("CI") else 1.5  # shared CI machines are slow
    assert min(float(r[0]) for r in runs) < limit


def test_unchanged_files_cost_next_to_nothing(world):
    cm.scan_library(quiet=True)
    opened = []
    real = cm.open_media
    cm.open_media = lambda *a, **k: opened.append(a) or real(*a, **k)
    try:
        start = time.perf_counter()
        cm.scan_library(quiet=True)
        took = time.perf_counter() - start
    finally:
        cm.open_media = real
    assert not opened and took < 1


def test_an_old_database_keeps_its_ratings(world):
    p = str(world.files["Majje"])
    cm.set_track_info([p], rating=5, mood="Chill & Afrosoul")
    db = cm.LIBRARY_DB
    con = sqlite3.connect(db)
    have = {r[1] for r in con.execute("PRAGMA table_info(tracks)")}
    for col in ("country", "decade", "heard_mood"):  # as v2 had it
        if col in have:
            con.execute(f"ALTER TABLE tracks DROP COLUMN {col}")
    con.execute("PRAGMA user_version=0")
    con.commit()
    con.close()
    cm.db._db_ready.clear()  # as after a restart
    cm.scan_library(quiet=True)
    t = next(t for t in cm.library_query({})["tracks"] if t["path"] == p)
    assert (t["rating"], t["mood"], t["country"], t["decade"]) == (5, "Chill & Afrosoul", "Uganda", "2020s")


# ── whole or not at all ─────────────────────────────────────────────────────

def test_a_failed_write_leaves_the_old_file(tmp_path, monkeypatch):
    f = tmp_path / "database V2"
    f.write_bytes(b"old")
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("power cut")))
    with pytest.raises(OSError):
        cm._write_atomic(f, b"new")
    assert f.read_bytes() == b"old" and [x.name for x in tmp_path.iterdir()] == ["database V2"]


def test_tags_are_written_to_a_copy_first(tmp_path, monkeypatch):
    f = mp3(tmp_path / "a.mp3", artist="A")
    before = f.read_bytes()
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("power cut")))
    m = cm.open_media(f)
    m.title = "New"
    with pytest.raises(Exception):
        m.save()
    assert f.read_bytes() == before and [x.name for x in tmp_path.iterdir()] == ["a.mp3"]


# ── waiting for Serato ──────────────────────────────────────────────────────

def test_work_waits_until_serato_is_closed(world, monkeypatch):
    import cratemate_engine as ce
    monkeypatch.setattr(cm, "HOOKS", type(cm.HOOKS)())
    before = snapshot(world.c, world.d)
    monkeypatch.setattr(cm, "serato_running", lambda: True)
    cm.organize_library_crates()
    cm.manage_crate("create", name="Later")
    assert snapshot(world.c, world.d) == before and cm.serato_job_count() == 2 == cm.serato_queue_size()

    class Out:
        got = []

        def send(self, m):
            self.got.append(m)
    e = ce.Engine(Out())
    e.background_step()
    assert snapshot(world.c, world.d) == before
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    e.background_step()
    for _ in range(300):
        if e.task is None and not cm.serato_job_count():
            break
        time.sleep(0.02)
    c = crates(world)
    assert "Later" in {f.stem for d in (world.sc, world.sd) for f in (d / "Subcrates").glob("*.crate")}
    assert c["Genres%%Uganda%%Ugandan Reggae"] and not cm.serato_job_count()


# ── Gig Snapshot ────────────────────────────────────────────────────────────

def test_gig_snapshot_and_back(world, tmp_path, monkeypatch):
    world.crate("Tonight", world.files["Majje"], world.files["Kiwani"])
    world.crate("Stick", world.d / "x.mp3", serato=world.sd)
    world.database(world.files["Majje"])
    before = snapshot(world.sc, world.sd)
    f = cm.gig_backup()
    with zipfile.ZipFile(f) as z:
        names = z.namelist()
        assert {"0/Subcrates/Tonight.crate", "0/database V2", "library.db"} <= set(names)
        assert len(json.loads(z.read("cratemate-backup.json"))["sources"]) == 2
    b = cm.list_serato_backups()[0]
    assert b["gig"] and b["crates"] == 2 and b["database"]
    (world.sc / "Subcrates" / "Tonight.crate").unlink()
    (world.sc / "database V2").write_bytes(b"broken")
    cm.restore_serato_backup(b["file"])
    assert snapshot(world.sc, world.sd) == before
    assert cm.gig_backup(tmp_path / "usb").parent == tmp_path / "usb"
    for bad in ("gig-../x.zip", "gig-1.zip", "other.zip"):
        with pytest.raises(ValueError):
            cm.restore_serato_backup(bad)


# ── crates follow ───────────────────────────────────────────────────────────

def test_crates_follow_a_change_without_a_step_in_the_history(world):
    cm.organize_library_crates()
    cm.create_smart_rule_crate("Nineties", "decade=90s")
    steps = len(cm._load_history())
    p = world.files["Champion"]
    cm.edit_tags({str(p): {"year": 2003, "genre": "Jamaican Reggae"}})
    new = mp3(world.lib / "Eddy Kenzo - Sitya Loss.mp3", artist="Eddy Kenzo", title="Sitya Loss", genre="Kidandali", year=2014)
    cm.scan_library(quiet=True)
    cm.refresh_own_crates()
    c = crates(world)
    assert "Champion" in c["Decades%%2000s%%2003"] and "Champion" not in c["CrateMate%%Smart%%Nineties"]
    assert c["Genres%%Uganda%%Kidandali"] == {"Sitya Loss"} and len(cm._load_history()) == steps + 1
    assert sum(b["reason"] == cm.AUTO_REFRESH for b in cm.list_serato_backups()) == 1
    new.unlink()
    cm.undo_last_operation()                                  # the edit
    cm.scan_library(quiet=True)
    cm.refresh_own_crates()
    assert "Champion" in crates(world)["Decades%%90s%%1995"]
    cm.undo_last_operation()                                  # the smart crate
    cm.undo_last_operation()                                  # the whole tree
    cm.refresh_own_crates()                                   # doesn't bring it back
    assert not crates(world)


def test_crates_stay_as_they_are_when_following_is_off(world):
    cm.organize_library_crates()
    cm.save_config({**cm.load_config(), "crates_live": False})
    was = crates(world)
    cm.edit_tags({str(world.files["Champion"]): {"year": 2003}})
    cm.scan_library(quiet=True)
    cm.refresh_own_crates()
    assert crates(world) == was


# ── hot folders ─────────────────────────────────────────────────────────────

def test_several_hot_folders_wait_for_whole_files(world, tmp_path, monkeypatch):
    a, b = tmp_path / "Downloads", tmp_path / "Record pool"
    mp3(a / "Old - One.mp3")
    b.mkdir()
    cm.set_watch_settings(folders=[str(a), str(b), str(a / "")], on=True)
    assert cm.get_watch_settings()["folders"] == [str(a), str(b)] and cm.watch_new_files(0) == []
    x, y = mp3(a / "New - Two.mp3"), mp3(b / "New - Three.mp3")
    os.utime(x, (time.time() - 20,) * 2)
    os.utime(y, (time.time() - 600,) * 2)
    assert cm.watch_new_files(5) == [y]                       # x was written to just now: look again
    monkeypatch.setitem(cm.pipeline._arriving, str(x), (cm.pipeline._arriving[str(x)][0], time.time() - 6))
    assert set(cm.watch_new_files(5)) == {x, y}
    with open(x, "ab") as f:                                  # grows again
        f.write(b"\0" * 100)
    os.utime(x, (time.time() - 20,) * 2)
    assert cm.watch_new_files(5) == [y]
    (b / "New - Three.mp3.part").write_bytes(b"")
    assert cm.watch_new_files(5) == []
    cm.save_config({**cm.load_config(), "watch": {"folder": str(b), "on": True}})     # from version 2
    assert cm.get_watch_settings()["folders"] == [str(b)]
    with pytest.raises(ValueError):
        cm.set_watch_settings(folders=[str(world.lib / "sub")])


def test_many_can_open_the_library_list_at_once(tmp_path, monkeypatch):
    """The first opening makes the file; nobody may be told that it is locked."""
    import threading
    for r in range(40):
        monkeypatch.setattr(cm, "CONFIG_DIR", tmp_path / str(r))
        monkeypatch.setattr(cm, "LIBRARY_DB", tmp_path / str(r) / "library.db")
        gate, errors = threading.Barrier(6), []

        def go():
            gate.wait()
            try:
                with cm._db() as con:
                    con.execute("SELECT shape FROM tracks").fetchone()
            except Exception as e:  # noqa: BLE001
                errors.append(e)
        workers = [threading.Thread(target=go) for _ in range(6)]
        for w in workers:
            w.start()
        for w in workers:
            w.join()
        assert not errors


# ── what next ───────────────────────────────────────────────────────────────

def test_next_tracks(world):
    p = str(world.files["Majje"])                             # Am (8A), 92 BPM, energy 3
    got = cm.next_tracks(p)
    assert got and all(t["path"] != p and t["why"] and 0 < t["score"] <= 100 for t in got)
    assert got[0]["title"] == "Free Mind" and got[0]["why"] == ["-2.2% tempo", "key one down", "energy -1"]
    assert "key one up" in next(t for t in got if t["title"] == "Kiwani")["why"]
    assert "Original Nuttah" not in {t["title"] for t in got if not t["close"]}
    assert [t["score"] for t in got] == sorted((t["score"] for t in got), reverse=True)
    with pytest.raises(ValueError):
        cm.next_tracks("nowhere.mp3")


def test_next_tracks_go_by_the_blend_too(world):
    """A long outro over a long intro counts for a song, two voices at once against it."""
    p = str(world.files["Majje"])
    was = {t["title"]: t for t in cm.next_tracks(p)}
    quiet, sings = "0" * 16, "1" * 16

    def shape(title, start, end, intro, outro):
        with cm._db() as con:
            con.execute("UPDATE tracks SET shape=?, intro=?, outro=? WHERE path=?", (
                json.dumps({"parts": [["Intro", 0, 30, 16]], "in": start, "out": end}), intro, outro, str(world.files[title])))
    shape("Majje", quiet, sings, 16, 16)
    shape("Free Mind", sings, quiet, 0, 0)
    shape("Kiwani", quiet, quiet, 16, 16)
    now = {t["title"]: t for t in cm.next_tracks(p)}
    assert now["Free Mind"]["score"] < was["Free Mind"]["score"] and "vocals overlap" in now["Free Mind"]["why"]
    assert now["Kiwani"]["score"] > was["Kiwani"]["score"] and "16-bar outro into 16-bar intro" in now["Kiwani"]["why"]
    a = {"shape": {"out": "0" * 8 + "1" * 8, "in": quiet}, "outro": 0}
    b = {"shape": {"out": quiet, "in": "0" * 4 + "1" * 4 + "0" * 8}, "intro": 0}
    assert cm.audio_quality._blend(a, b, 1)[0] == 0          # one sings after the other
    assert cm.audio_quality._blend(a, b, 2)[1] == "vocals overlap"   # at half tempo its bars last twice as long


# ── countries ───────────────────────────────────────────────────────────────

def test_genres_get_their_country(world):
    p = mp3(world.lib / "Sheebah - Nkwatako.mp3", artist="Sheebah", title="Nkwatako", genre="Dancehall")
    cm.scan_library(quiet=True)
    assert cm.link_countries(dry_run=True) == 1 and cm.open_media(p).genre == "Dancehall"
    cm.link_countries()
    assert cm.open_media(p).genre == "Ugandan Dancehall"
    cm.scan_library(quiet=True)
    todo = cm.countries_to_choose()
    assert [a["artist"] for a in todo] == ["Unknown"]
    q = str(world.files["Dub Plate"])
    cm.edit_tags({q: {"artist": "Little Known"}})
    cm.scan_library(quiet=True)
    cm.link_countries([q], "JM")
    assert cm.open_media(q).genre == "Jamaican Reggae" and cm.artist_country("Little Known") == "Jamaica"
    for args in (([q], "Atlantis"), ([], "Kenya")):
        with pytest.raises(ValueError):
            cm.link_countries(*args)


# ── command line ────────────────────────────────────────────────────────────

def test_commands(world, tmp_path, capsys):
    def run(*argv):
        cm.main([*argv, "-y"])
        return capsys.readouterr().out
    run("--crate-create", "Party/Warm up")
    assert "Warm up" in run("--crate-list")
    run("--crate-rename", "Party/Warm up", "Party/Opening")
    f = world.sc / "Subcrates" / "Party%%Opening.crate"
    f = f if f.exists() else world.sd / "Subcrates" / "Party%%Opening.crate"
    assert f.exists()
    run("--crate-delete", "Party/Opening")
    assert not f.exists()
    before = snapshot(world.c, world.d)
    run("--organize-crates", "--dry-run")
    run("--smart-crate", "Isle", "90s Jamaican Dancehall", "--dry-run")
    assert snapshot(world.c, world.d) == before
    run("--smart-crate", "Isle", "90s Jamaican Dancehall")
    assert crates(world)["CrateMate%%Smart%%Isle"] == {"Champion"}
    run("--crates-to-folders", "CrateMate/Smart/Isle", "--out", str(tmp_path / "usb"), "--numbered")
    assert [x.name for x in (tmp_path / "usb").rglob("*.mp3")] == ["01 - Buju Banton - Champion.mp3"]
    run("--folders-to-crates", str(world.lib), "--parent-crate", "Folders")
    assert any(k.startswith("Folders") for k in crates(world))
    run("--crate-command", "sort Isle by bpm", "--dry-run")
    run("--crate-sync")
    assert "Gig Snapshot" in run("--gig-backup", str(tmp_path / "usb"))
    for bad in (["--cascade"], ["--crate-list", "--health"], ["--crates-to-folders", "x"], ["--crate-delete", "nope"]):
        with pytest.raises(SystemExit):
            cm.main(bad)


@pytest.mark.parametrize("name, safe", [("CON", "_CON"), ("Name...", "Name"), ("a/b:c", "a-b-c"), ("...", "Track"), ("x" * 300, "x" * 150)])
def test_names_every_drive_takes(name, safe):
    assert cm.crate_manager._file_part(name) == safe


def test_files_too_big_for_fat32_are_left_out(world, tmp_path, monkeypatch):
    world.crate("Big", world.files["Majje"], world.files["Kiwani"])
    monkeypatch.setattr(cm, "is_fat32", lambda p: True)
    with open(world.files["Majje"], "ab") as f:
        f.write(b"\0" * 5000)
    monkeypatch.setattr(cm, "FAT32_MOST", world.files["Kiwani"].stat().st_size + 100)
    cm.crates_to_folders("Big", tmp_path / "usb")
    assert [x.name for x in (tmp_path / "usb").rglob("*.mp3")] == ["Bobi Wine - Kiwani.mp3"]


def test_a_file_is_not_replaced_while_it_is_read(tmp_path):
    import threading
    from cratemate.safety import alone, changing, reading
    order, f = [], tmp_path / "a.mp3"
    started = threading.Event()

    def write():
        started.set()
        with changing(f):
            order.append("written")
    with reading(f), reading(f):
        t = threading.Thread(target=write)
        t.start()
        started.wait(5)
        t.join(0.1)
        with changing(tmp_path / "b.mp3"):
            order.append("another file")
        order.append("read")
    t.join(5)
    assert order == ["another file", "read", "written"]

    results: dict = {}

    def measure():
        with alone("x"):
            if "x" not in results:
                results["x"] = results.get("n", 0) + 1
                results["n"] = results["x"]
    many = [threading.Thread(target=measure) for _ in range(8)]
    [t.start() for t in many]
    [t.join(5) for t in many]
    assert results["n"] == 1
