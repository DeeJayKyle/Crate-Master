"""Crate Studio: Serato on several drives, "database V2", crates, missing songs,
folders to crates and back, and reorganizing by a sentence. Everything offline."""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cratemate as cm  # noqa: E402
from test_library import chunk, config, mp3, u16  # noqa: E402,F401


def snapshot(*folders):
    """Every file's bytes, without CrateMate's trash."""
    return {str(f): f.read_bytes() for d in folders for f in sorted(Path(d).rglob("*"))
            if f.is_file() and ".cratemate-trash" not in f.parts}


class Drives:
    """Two drives: C with the library and Serato, D external with its own _Serato_."""

    def __init__(self, root):
        self.c, self.d = root / "C", root / "D"
        self.lib = self.c / "Library"
        self.sc, self.sd = self.c / "_Serato_", self.d / "_Serato_"

    def crate(self, name, *files, serato=None):
        s = serato or self.sc
        f = s / "Subcrates" / f"{name}.crate"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(cm.new_serato_crate([cm._serato_path(x, s) for x in files]))
        return f

    def database(self, *files, missing=(), serato=None):
        s = serato or self.sc
        body = chunk("vrsn", u16(cm.DB_VERSION_TEXT))
        for f in files:
            body += chunk("otrk", chunk("ttyp", u16("mp3")) + chunk("pfil", u16(cm._serato_path(f, s)))
                          + chunk("tsng", u16("Old title")) + chunk("tlen", u16("00:01.05"))
                          + chunk("uadd", b"\0\1\2\3") + chunk("sbav", b"\2\1") + chunk("ulbl", b"\0\xff\0\0")
                          + chunk("bmis", b"\1" if f in missing else b"\0") + chunk("zzzz", b"kept"))
        (s / "database V2").write_bytes(body)
        return s / "database V2"


def tracks(crate):
    return cm.parse_serato_crate(Path(crate).read_bytes())


@pytest.fixture
def two(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    for name in dir(cm):
        value = getattr(cm, name)
        if name.isupper() and isinstance(value, Path) and value != cm.CONFIG_DIR and \
                cm.CONFIG_DIR in value.parents:
            monkeypatch.setattr(cm, name, cfg / value.name)
    monkeypatch.setattr(cm, "CONFIG_DIR", cfg)
    t = Drives(tmp_path)
    for d in (t.lib, t.sc / "Subcrates", t.sd / "Subcrates"):
        d.mkdir(parents=True)

    def root(path):
        path = Path(os.path.abspath(path))
        return next((d for d in (t.c, t.d) if d == path or d in path.parents), Path(path.anchor))
    monkeypatch.setattr(cm, "_drive_root", root)
    monkeypatch.setattr(cm, "mounted_drives", lambda: [t.c, t.d])
    cm.save_config({"library_dir": str(t.lib)})
    return t


# ── drives and paths ──

def test_serato_folders_on_every_drive(two):
    assert cm.discover_serato_roots() == [two.sc, two.sd]
    assert cm.serato_dir_for(two.d / "x" / "a.mp3") == two.sd
    assert [p for p in cm.get_scan_roots() if p in (two.lib, two.c, two.d)] == [two.lib, two.c, two.d]
    cm.set_scan_roots(remove=[str(two.d)])
    assert two.d not in cm.get_scan_roots()
    extra = two.d / "More"
    extra.mkdir()
    assert extra in cm.set_scan_roots(add=[str(extra)])
    assert json.loads(cm.CONFIG_FILE.read_text())["scan_roots"] == [str(extra)]
    with pytest.raises(ValueError):
        cm.set_scan_roots(add=[str(two.d / "nope")])


def test_paths_start_at_the_drive_and_are_utf16(two):
    song = mp3(two.d / "Müsik ♪" / "Zoë - Öne.mp3")
    f = two.crate("Set", song, serato=two.sd)
    assert tracks(f) == ["Müsik ♪/Zoë - Öne.mp3"]
    assert "Müsik ♪/Zoë - Öne.mp3".encode("utf-16-be") in f.read_bytes()
    assert cm._serato_path(song, two.sc) is None
    assert cm.crate_files(f) == [song]


# ── database V2 ──

def test_database_round_trip_and_new_records(two):
    a, b = mp3(two.lib / "A - One.mp3", artist="A", title="One", bpm=124, year=2020), two.lib / "gone.mp3"
    db = two.database(a, b, missing=(a, b))
    before = db.read_bytes()
    entries = cm.parse_serato_database(before)
    assert cm.build_serato_database(entries) == before
    row = dict(entries[1][1])
    assert row["pfil"] == "Library/A - One.mp3" and row["bmis"] is True and row["uadd"] == 0x10203
    assert row["zzzz"] == b"kept"
    new = mp3(two.lib / "New.mp3", artist="Nova", title="Fresh", genre="House", bpm=121, year=2024)
    undo = []
    n = cm.sync_serato_database_v2(two.sc, [a, b, new], undo)
    assert n == {"added": 1, "cleared": 2, "dropped": 0}
    after = cm.parse_serato_database(db.read_bytes())
    assert dict(after[1][1])["bmis"] is False and dict(after[1][1])["tsng"] == "Old title"
    rec = dict(after[3][1])
    assert (rec["tart"], rec["tsng"], rec["tgen"], rec["tbpm"], rec["ttyr"], rec["bmis"]) == (
        "Nova", "Fresh", "House", "121.00", "2024", False)
    cm._save_undo("x", undo)
    cm.undo_last_operation()
    assert db.read_bytes() == before


def test_undo_keeps_what_serato_added_since(two):
    a, b = mp3(two.lib / "A.mp3"), mp3(two.lib / "B.mp3")
    db = two.database(a, missing=(a,))
    undo = []
    cm.sync_serato_database_v2(two.sc, [a], undo)
    later = chunk("otrk", chunk("pfil", u16("Library/B.mp3")))
    db.write_bytes(db.read_bytes() + later)
    cm._save_undo("x", undo)
    cm.undo_last_operation()
    rows = cm.parse_serato_database(db.read_bytes())
    assert dict(rows[1][1])["bmis"] is True and dict(rows[2][1])["pfil"] == "Library/B.mp3" and b


def test_tag_edits_and_renames_reach_the_database_and_undo_exactly(two):
    a = mp3(two.lib / "Ann - One.mp3", artist="Ann", title="One")
    new = mp3(two.lib / "Bob - Two.mp3", artist="Bob", title="Two")
    db, crate = two.database(a, missing=(a,)), two.crate("Set", a)
    before = snapshot(two.c)
    cm.edit_tags({str(a): {"title": "Uno", "genre": "House"}, str(new): {"genre": "Techno"}}, rename=True)
    rows = {dict(r)["pfil"]: dict(r) for t, r in cm.parse_serato_database(db.read_bytes()) if t == "otrk"}
    assert rows["Library/Ann - Uno.mp3"]["tsng"] == "Uno" and rows["Library/Ann - Uno.mp3"]["bmis"] is False
    assert rows["Library/Bob - Two.mp3"]["tgen"] == "Techno"          # wasn't in Serato before
    assert tracks(crate) == ["Library/Ann - Uno.mp3"]
    cm.undo_last_operation()
    now = snapshot(two.c)
    for f in (db, crate):
        assert now[str(f)] == before[str(f)], f


def test_nothing_is_written_while_serato_runs(two, monkeypatch):
    a = mp3(two.lib / "A.mp3")
    two.crate("Set", a)
    before = snapshot(two.c, two.d)
    monkeypatch.setattr(cm, "serato_running", lambda: True)
    cm.manage_crate("create", name="New")
    cm.reorganize_crates_by_command("sort Set by title")
    cm.repair_missing_crate_tracks()
    with pytest.raises(ValueError):                             # refused right away, not later
        cm.manage_crate("rename", crate="nowhere", name="X")
    assert [j["job"] for j in cm.serato_jobs()] == [
        "manage_crate", "reorganize_crates_by_command", "repair_missing_crate_tracks"]
    assert cm.serato_queue_size() == 3 and cm.run_serato_jobs() == 0
    assert snapshot(two.c, two.d) == before
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    assert cm.run_serato_jobs() == 3 and not cm.serato_jobs()
    assert any((d / "Subcrates" / "New.crate").exists() for d in (two.sc, two.sd))


# ── crates ──

def test_create_nested_rename_all_and_delete_to_trash(two):
    a, x = mp3(two.lib / "A.mp3"), mp3(two.d / "X.mp3")
    start = snapshot(two.c, two.d)
    for name in ("Afrobeats", "Afrobeats › Ugandan Club", "Afrobeats › Ugandan Club › Peak Hour"):
        cm.manage_crate("create", name=name, paths=[str(a)])
    sub = two.sc / "Subcrates"
    assert (sub / "Afrobeats%%Ugandan Club%%Peak Hour.crate").is_file()
    assert "Library/A.mp3" in (two.sc / "database V2").read_bytes().decode("utf-16-be", "replace") or \
        cm.serato_library_index(two.sc)["library/a.mp3"]
    # a song from the other drive goes into the crate of the same name there
    cm.manage_crate("add", str(sub / "Afrobeats.crate"), paths=[str(x)])
    assert tracks(two.sd / "Subcrates" / "Afrobeats.crate") == ["X.mp3"]
    cm.manage_crate("rename", str(sub / "Afrobeats%%Ugandan Club.crate"), "Africa › Kampala")
    assert sorted(f.name for f in sub.glob("*")) == [
        "Africa%%Kampala%%Peak Hour.crate", "Africa%%Kampala.crate", "Afrobeats.crate"]
    cm.manage_crate("delete", str(sub / "Africa%%Kampala.crate"), cascade=False)
    assert sorted(f.name for f in sub.glob("Afri*")) == ["Africa%%Kampala%%Peak Hour.crate"]
    kept = list((two.lib / ".cratemate-trash").rglob("*.crate"))
    assert [f.name for f in kept] == ["Africa%%Kampala.crate"]
    for _ in range(6):
        cm.undo_last_operation()
    assert snapshot(two.c, two.d) == start
    assert not list((two.lib / ".cratemate-trash").rglob("*.crate"))


def test_edit_tracks(two):
    a, b, c = (mp3(two.lib / f"{n}.mp3", artist=n, title=n, year=y) for n, y in (("A", 2020), ("B", 1999), ("C", 2010)))
    cm.scan_library()
    f, g = two.crate("One", a, b, a, c), two.crate("Two", c)

    def names(x):
        return "".join(Path(r).stem for r in tracks(x))
    cm.manage_crate("dedup", str(f))
    assert names(f) == "ABC"
    cm.manage_crate("arrange", str(f), paths=[str(c), str(a), str(b)])
    assert names(f) == "CAB"
    cm.manage_crate("sort", str(f), order="year")
    assert names(f) == "BCA"
    cm.manage_crate("copy", str(f), into=str(g), paths=[str(a), str(c)])
    assert names(f) == "BCA" and names(g) == "CA"
    cm.manage_crate("move", str(f), into=str(g), paths=[str(b)])
    assert names(f) == "CA" and names(g) == "CAB"


def test_order_of_crates(two):
    one, _ = two.crate("One"), two.crate("Two")
    with pytest.raises(ValueError, match="by name"):
        cm.place_crate(str(two.sc / "Subcrates" / "Two.crate"), str(one))
    pref = two.sc / "neworder.pref"
    pref.write_bytes("[begin record]\n[crate]One\n[crate]Two\n[end record]\n".encode("utf-16-be"))
    cm.place_crate(str(two.sc / "Subcrates" / "Two.crate"), str(one))
    assert cm.crate_order(two.sc) == ["Two", "One"]
    cm.manage_crate("rename", str(one), "Uno")
    assert cm.crate_order(two.sc) == ["Two", "Uno"]
    cm.undo_last_operation()
    cm.undo_last_operation()
    assert cm.crate_order(two.sc) == ["One", "Two"] and one.is_file()


# ── missing songs ──

@pytest.fixture
def broken(two):
    """Four missing songs: one under its own name on D, one renamed there, one with a
    slightly different name and the same length, and one that is nowhere."""
    t = two
    old = two.c / "Old"
    t.paths = {k: old / n for k, n in (("same", "Sets/Ann - One.mp3"), ("song", "02 - Bob_-_Two (Extended Mix).mp3"),
                                       ("near", "Cat Stevenson - Three Little Words.mp3"), ("none", "Dan - Four.mp3"))}
    t.found = {"same": mp3(t.d / "Music" / "Ann - One.mp3", artist="Ann"),
               "song": mp3(t.d / "Music" / "Bob - Two (Extended Mix).mp3"),
               "near": mp3(t.d / "Music" / "Cat Stevensen - Three Litle Words.mp3")}
    mp3(t.d / "Music" / "Bob - Two (Radio Edit).mp3")
    mp3(t.d / "Music" / "Dan - Four (Live).mp3")
    t.set = t.crate("Set", *t.paths.values())
    t.db = t.database(*t.paths.values(), missing=tuple(t.paths.values()))
    return t


def test_missing_songs_are_copied_back(broken):
    before = snapshot(broken.c, broken.d)
    plan = cm.repair_missing_crate_tracks(dry_run=True)
    assert snapshot(broken.c, broken.d) == before
    assert (plan["copied"], plan["missing"]) == (3, 1)
    got = cm.repair_missing_crate_tracks()
    how = {Path(r["path"]).name: r["how"] for r in got["rows"]}
    assert list(how.values()) == ["same file name", "same artist and title", "similar name, same length", ""]
    for k in ("same", "song", "near"):
        assert broken.paths[k].read_bytes() == broken.found[k].read_bytes()
    index = cm.serato_library_index(broken.sc)
    assert [v["missing"] for v in index.values()] == [False, False, False, True]
    assert tracks(broken.set) == [cm._serato_path(p, broken.sc) for p in broken.paths.values()]
    cm.undo_last_operation()
    assert snapshot(broken.c, broken.d) == before and not (broken.c / "Old").exists()


def test_relink_to_the_other_drive(broken):
    before = snapshot(broken.c, broken.d)
    got = cm.repair_missing_crate_tracks(["Set"], [str(broken.d)], relink=True)
    assert (got["relinked"], got["copied"], got["missing"]) == (3, 0, 1)
    assert tracks(broken.set) == ["Old/Dan - Four.mp3"]
    other = broken.sd / "Subcrates" / "Set.crate"
    assert tracks(other) == [f.relative_to(broken.d).as_posix() for f in broken.found.values()]
    assert set(cm.serato_library_index(broken.sd)) == {r.lower() for r in tracks(other)}
    cm.undo_last_operation()
    assert snapshot(broken.c, broken.d) == before


def test_relink_on_the_same_drive_and_another_type(two):
    gone = two.c / "Old" / "Ann - One.mp3"
    here = mp3(two.lib / "Ann - One.mp3")
    f, db = two.crate("Set", gone), two.database(gone, missing=(gone,))
    cm.repair_missing_crate_tracks(relink=True)
    assert tracks(f) == ["Library/Ann - One.mp3"] and not gone.exists()
    row = dict(cm.parse_serato_database(db.read_bytes())[1][1])
    assert row["pfil"] == "Library/Ann - One.mp3" and row["bmis"] is False
    # only a FLAC is left: it is copied under its own type, and Serato follows
    cm.undo_last_operation()
    here.unlink()
    flac = two.d / "Ann - One.flac"
    flac.write_bytes(b"fLaC" + b"\0" * 400)
    cm.repair_missing_crate_tracks()
    assert (two.c / "Old" / "Ann - One.flac").is_file() and not gone.exists()
    assert tracks(f) == ["Old/Ann - One.flac"]


def test_a_name_that_says_nothing_isnt_enough(two):
    gone = two.c / "Old" / "Track 01.mp3"
    mp3(two.d / "Track 01.mp3")
    two.crate("Set", gone)
    got = cm.repair_missing_crate_tracks()
    assert got["missing"] == 1 and got["rows"][0]["maybe"].endswith("Track 01.mp3") and not gone.exists()


def test_cancel_keeps_what_was_done_undoable(broken, monkeypatch):
    before, seen = snapshot(broken.c, broken.d), []

    def cancelled():
        seen.append(1)
        return broken.paths["same"].exists()
    monkeypatch.setattr(cm.HOOKS, "cancelled", cancelled)
    monkeypatch.setattr(cm.HOOKS, "progress", lambda d: None)
    with pytest.raises(cm.OperationCancelled):
        cm.repair_missing_crate_tracks()
    monkeypatch.setattr(cm.HOOKS, "cancelled", None)
    assert broken.paths["same"].exists() and not broken.paths["song"].exists()
    assert not list(cm.serato_library_index(broken.sc).values())[0]["missing"]
    cm.undo_last_operation()
    assert snapshot(broken.c, broken.d) == before


def test_sync_status(two):
    a, b = mp3(two.lib / "A.mp3"), mp3(two.lib / "B.mp3")
    two.crate("Set", a, b, two.lib / "gone.mp3")
    two.database(a, missing=(a,))
    before = snapshot(two.c)
    c = cm.crate_tree()["drives"][0]
    assert (c["missing"], c["db"]["unlisted"], c["db"]["stale"]) == (1, 1, 1)
    assert cm.sync_all_databases() == {"added": 1, "cleared": 1}
    assert cm.crate_tree()["drives"][0]["db"] == {"exists": True, "tracks": 2, "unlisted": 0, "stale": 0}
    cm.undo_last_operation()
    assert snapshot(two.c) == before


# ── folders and crates ──

def test_folders_to_crates(two):
    top = two.d / "Club Sets"
    mp3(top / "Weekend" / "Kidandali" / "A - One.mp3")
    mp3(top / "Weekend" / "B - Two.mp3")
    (top / "Empty").mkdir()
    before = snapshot(two.c, two.d)
    cm.folders_to_crates(top, dry_run=True)
    assert snapshot(two.c, two.d) == before
    cm.folders_to_crates(top)
    sub = two.sd / "Subcrates"
    assert sorted(f.stem for f in sub.glob("*")) == ["Club Sets", "Club Sets%%Weekend", "Club Sets%%Weekend%%Kidandali"]
    assert tracks(sub / "Club Sets%%Weekend%%Kidandali.crate") == ["Club Sets/Weekend/Kidandali/A - One.mp3"]
    assert len(cm.serato_library_index(two.sd)) == 2
    cm.undo_last_operation()
    assert snapshot(two.c, two.d) == before
    cm.folders_to_crates(top, "USB", copy_to_library=True)
    assert tracks(two.sc / "Subcrates" / "USB%%Club Sets%%Weekend.crate") == ["Library/Club Sets/Weekend/B - Two.mp3"]
    cm.undo_last_operation()
    assert snapshot(two.c, two.d) == before and not (two.lib / "Club Sets").exists()


def test_crates_to_folders(two):
    a, b = mp3(two.lib / "b first.mp3", artist="Ann", title="One: Two?"), mp3(two.lib / "07 - a second.mp3")
    two.crate("Set", a, b, two.lib / "gone.mp3")
    two.crate("Set%%Late", b)
    cm.scan_library()
    out = two.d / "USB"
    before = snapshot(two.c, two.d)
    assert cm.crates_to_folders("Set", out, dry_run=True)["files"] == 3 and not out.exists()
    got = cm.crates_to_folders("Set", out, numbered=True)
    assert len(got["missing"]) == 1
    assert sorted(f.relative_to(out).as_posix() for f in out.rglob("*.mp3")) == [
        "Set/01 - Ann - One- Two-.mp3", "Set/02 - a second.mp3", "Set/Late/01 - a second.mp3"]
    assert cm.crates_to_folders("Set", out, numbered=True)["already"] == 3
    cm.undo_last_operation()
    assert snapshot(two.c, two.d) == before
    cm.crates_to_folders("Set › Late", out, hardlink=True)
    assert (out / "Late" / "07 - a second.mp3").is_file()


# ── reorganizing ──

@pytest.fixture
def afro(two):
    songs = [mp3(two.lib / f"{n}.mp3", artist=n, title=n, genre=g, bpm=bpm, initial_key=k,
                 comments=f"[E{e}] [{v}] [16B Intro] x")
             for n, g, bpm, k, e, v in (("A", "Afro", 100, "Am", 3, "Vocal"), ("B", "Afro", 105, "Em", 7, "Inst"),
                                        ("C", "House", 114, "Am", 7, "Vocal"), ("D", "House", 120, "Fm", 9, "Inst"))]
    cm.scan_library()
    two.crate("Afrobeats", *reversed(songs))
    two.crate("Peak Hour", *songs, songs[0], two.lib / "gone.mp3")
    two.songs = songs
    return two


def tree(two):
    return {f.stem: "".join(Path(r).stem for r in tracks(f)) for f in sorted((two.sc / "Subcrates").glob("*"))}


def test_split_by_a_sentence(afro):
    before, start = snapshot(afro.c), tree(afro)
    said = "Split my Afrobeats crate into subcrates by BPM (Under 105, 105-115, 115+) and sort each by Camelot key"
    plan = cm.reorganize_crates_by_command(said, dry_run=True)
    assert snapshot(afro.c) == before
    assert {r["name"]: r["after"] for r in plan["rows"] if r["state"] == "new"} == {
        "Afrobeats › Under 105 BPM": 1, "Afrobeats › 105-115 BPM": 2, "Afrobeats › 115+ BPM": 1}
    cm.reorganize_crates_by_command(plan=plan["plan"])
    assert tree(afro) == {**start, "Afrobeats%%Under 105 BPM": "A", "Afrobeats%%105-115 BPM": "CB", "Afrobeats%%115+ BPM": "D"}
    cm.undo_last_operation()
    assert snapshot(afro.c) == before


def test_other_sentences(afro):
    before = snapshot(afro.c)
    cm.reorganize_crates_by_command("Separate Vocal tracks and Instrumental tracks inside Peak Hour into two subcrates")
    t = tree(afro)
    assert t["Peak Hour%%Vocal"] == "AC" and t["Peak Hour%%Instrumental"] == "BD"
    cm.reorganize_crates_by_command("Remove missing tracks from all crates and deduplicate every crate")
    assert tree(afro)["Peak Hour"] == "ABCD"
    cm.reorganize_crates_by_command("Organize my Library crate into Subcrates by Genre and then by Energy E1-10")
    t = tree(afro)
    assert t["Library%%Afro"] == "AB" and t["Library%%House%%E07"] == "C" and len(t["Library"]) == 4
    cm.reorganize_crates_by_command("rename Peak Hour to Main › Peak")
    assert "Main%%Peak%%Vocal" in tree(afro) and "Peak Hour" not in tree(afro)
    for _ in range(4):
        cm.undo_last_operation()
    assert snapshot(afro.c) == before


def test_sentences_that_arent_understood(afro, monkeypatch):
    before = snapshot(afro.c)
    for bad in ("make it nice", "split Nothing by bpm", "", "split Afrobeats by genre except House"):
        with pytest.raises(ValueError):
            cm.reorganize_crates_by_command(bad)
    seen = []
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(cm, "_gemini_json", lambda p: seen.append(p) or [
        {"do": "filter", "name": "Fast House", "rules": [{"field": "genre", "op": "is", "value": "House"}], "sort": "bpm"}])
    got = cm.reorganize_crates_by_command("everything housey for later please")
    assert got["by"] == "gemini" and tree(afro)["Fast House"] == "CD"
    assert str(afro.lib) not in seen[0] and "gone" not in seen[0]
    cm.undo_last_operation()
    monkeypatch.setattr(cm, "_gemini_json", lambda p: [{"do": "delete", "crate": None}])
    with pytest.raises(ValueError):
        cm.reorganize_crates_by_command("wipe it")
    assert snapshot(afro.c) == before


def test_ambiguous_names_are_asked(afro):
    afro.crate("Club%%Deep")
    afro.crate("Bar%%Deep")
    with pytest.raises(ValueError, match="Which one"):
        cm.reorganize_crates_by_command("sort the Deep crate by bpm")
