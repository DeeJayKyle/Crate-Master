"""djay Pro link: cues from djay's own database into the files Serato reads."""

import hashlib
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cratemate as cm  # noqa: E402
import cratemate_engine  # noqa: E402
from djay_fixture import Blob, encode, write_library  # noqa: E402
from test_loudness import config, tune, write  # noqa: E402,F401

CUES = [[1, 1.5, "Intro", 2], [2, 9.25, "Verse", 10], [3, 20.0, "Chorus", 14]]


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    d = tmp_path_factory.mktemp("songs")
    return {ext: write(d / f"a.{ext}", tune(3, 12), *args) for ext, args in
            {"mp3": ("-write_xing", "0"), "info.mp3": (), "flac": (), "m4a": ("-b:a", "128k"), "wav": ()}.items()}


@pytest.fixture
def place(tmp_path, made, monkeypatch):
    lib = tmp_path / "Library"
    (tmp_path / "_Serato_" / "Subcrates").mkdir(parents=True)
    lib.mkdir()
    monkeypatch.setattr(cm, "get_library_dir", lambda: lib)
    monkeypatch.setattr(cm, "find_serato_dirs", lambda near=None: [tmp_path / "_Serato_"])

    class Place:
        db = tmp_path / "Music" / "djay" / "djay Media Library" / "MediaLibrary.db"

        def song(self, name, kind="mp3", **tags):
            f = lib / name
            shutil.copy(made[kind], f)
            mf = cm.open_media(f)
            for k, v in {"title": f.stem, "artist": "Someone", **tags}.items():
                setattr(mf, k, v)
            mf.save()
            return f

        def crate(self, *files):
            s = tmp_path / "_Serato_"
            (s / "Subcrates" / "Party.crate").write_bytes(cm.new_serato_crate([cm._serato_path(f, s) for f in files]))

        def djay(self, *songs, lists=None):
            write_library(self.db, [{"cues": CUES, "duration": 12.0, "artist": "Someone", **s} for s in songs], lists)
            cm.djay_database(str(tmp_path / "Music"))
    return Place()


def address(f):
    return cm.djay_address(str(f))


def code(f):
    return "third-party:serato:track:" + hashlib.md5(address(f).encode()).hexdigest()


def pads(f):
    return [(c["slot"], c["sec"], c["name"], c["color"]) for c in cm.read_serato_cues(f)]


WANTED = [(1, 1.5, "Intro", "#007EFF"), (2, 9.25, "Verse", "#00E586"), (3, 20.0, "Chorus", "#FF3377")]


def test_address_and_code_as_djay_makes_them():
    a = cm.djay_address("D:/MUSIC/Party & Co/Nova Reyes - Night Signal (MP3 320K).mp3")
    assert a == "file:///D:/MUSIC/Party%20&%20Co/Nova%20Reyes%20-%20Night%20Signal%20(MP3%20320K).mp3"
    assert hashlib.md5(a.encode()).hexdigest() == "b4de7a95f5e10beda673b7ae4afe9ae1"


def test_records():
    got = cm.read_djay_record(encode(Blob("A", x="é", n=7, f=1.5, l=[Blob("B", y="é"), Blob("B", y="z")], e=[])))
    assert got == {"": "A", "x": "é", "n": 7, "f": 1.5, "l": [{"": "B", "y": "é"}, {"": "B", "y": "z"}], "e": []}


def test_from_the_address_the_crate_and_the_title(place):
    a, b, c = place.song("A é #1.mp3"), place.song("B.flac", "flac"), place.song("C.mp3")
    place.crate(b)
    place.djay({"title": "x", "addresses": [address(a)]}, {"title": "y", "addresses": [code(b)]},
               {"title": "C", "addresses": [code(Path("/moved/C.mp3"))]}, {"title": "Gone", "addresses": [code(Path("/no.mp3"))]})
    cm.scan_library(quiet=True)
    before = {f: f.read_bytes() for f in (a, b, c)}
    assert cm.link_djay(dry_run=True)["written"] == 3
    assert before == {f: f.read_bytes() for f in (a, b, c)} and not cm._load_history()
    n = cm.link_djay()
    assert (n["written"], n["missing"], n["failed"]) == (3, 1, 0)
    assert pads(a) == pads(b) == pads(c) == WANTED
    assert cm.link_djay()["same"] == 3
    cm.undo_last_operation(yes=True)
    assert not pads(a) and not pads(b) and not pads(c)


def test_two_songs_of_one_name_are_not_guessed(place):
    place.song("C.mp3"), place.song("C2.mp3", title="C")
    place.djay({"title": "C", "addresses": [code(Path("/moved/C.mp3"))]})
    cm.scan_library(quiet=True)
    assert cm.link_djay()["missing"] == 1


def test_cues_of_the_user_stay_and_cratemates_make_room(place):
    mine, ours = place.song("Mine.mp3"), place.song("Ours.flac", "flac")
    old = [{"slot": 1, "sec": 3.0, "name": "Intro", "color": "#CC0000"}]
    cm.write_serato_cues(mine, old)
    cm.write_serato_cues(ours, old)
    cm.note_our_cues(ours, old)
    place.djay({"title": "1", "addresses": [address(mine)]}, {"title": "2", "addresses": [address(ours)]})
    n = cm.link_djay()
    assert (n["written"], n["kept"]) == (1, 1) and pads(ours) == WANTED and pads(mine)[0][1] == 3.0
    assert cm.link_djay(replace=True)["written"] == 1 and pads(mine) == WANTED


def test_loops_and_what_has_no_place_in_serato(place):
    f, m4a, wav = place.song("F.mp3"), place.song("M.m4a", "m4a"), place.song("W.wav", "wav")
    place.djay({"title": "F", "addresses": [address(f)], "cues": [*CUES, [4, 5.0, "Loop", 1, 7.0], [9, 6.0, "Ninth", 1]]},
               {"title": "M", "addresses": [address(m4a)], "cues": [*CUES, [4, 5.0, "Loop", 1, 7.0]]},
               {"title": "W", "addresses": [address(wav)]})
    n = cm.link_djay()
    loop = [{"slot": 1, "sec": 5.0, "end": 7.0, "name": "Loop", "color": "#27AAE1"}]
    assert pads(f) == pads(m4a) == WANTED and n["left_out"] == 1 and n["no_place"] == 1
    assert cm.read_serato_marks(f)[1] == cm.read_serato_marks(m4a)[1] == loop
    assert cm.link_djay()["same"] == 2
    mine = [{**loop[0], "sec": 1.0, "name": "Mine"}]
    cm.save_track(f, loops=mine, overwrite=True)  # a loop of the user stays
    assert cm.link_djay()["kept"] == 1 and cm.read_serato_marks(f) == (cm.read_serato_cues(f), mine) and pads(f) == WANTED


def test_only_a_missing_bpm_and_key(place):
    a, b = place.song("A.mp3"), place.song("B.mp3", bpm=90, initial_key="Am")
    place.djay({"title": "A", "addresses": [address(a)], "bpm": 98, "key": 15, "cues": []},
               {"title": "B", "addresses": [address(b)], "bpm": 98, "key": 2})
    assert cm.link_djay()["tags"] == 1
    assert [(cm.open_media(f).bpm, cm.open_media(f).initial_key) for f in (a, b)] == [(98, "Em"), (90, "Am")]


def crates(tmp_path):
    return {f.stem: [r.rpartition("/")[2] for r in cm.parse_serato_crate(f.read_bytes())]
            for f in (tmp_path / "_Serato_" / "Subcrates").glob("djay*.crate")}


def test_playlists_and_history_become_crates(place, tmp_path, monkeypatch):
    a, b = place.song("A.mp3"), place.song("B.mp3")
    k = [f"{i:032x}" for i in range(2)]

    def entry(i, **more):
        return Blob("ADCItem", titleID=Blob("ADCMediaItemTitleID", uuid=k[i], title="x"), **more)
    root = "mediaItemPlaylist-root"
    lists = {"mediaItemPlaylists": {
        root: Blob("P", uuid=root, name="Playlists", type=1, childUUIDs=["dir", "smart"]),
        "dir": Blob("P", uuid="dir", name="Party: 1", parentUUID=root, type=1, childUUIDs=["by-entry", "by-key", "back"]),
        "by-entry": Blob("P", uuid="by-entry", name="Entries", parentUUID="dir", type=0, itemUUIDs=["e1", "e0"]),
        "by-key": Blob("P", uuid="by-key", name="Keys", parentUUID="dir", type=0, songs=[k[0]]),
        "back": Blob("P", uuid="back", name="Back", parentUUID="dir", type=0),
        "smart": Blob("P", uuid="smart", name="Smart", parentUUID=root, type=2, filterSet=Blob("F", uuid="f"))},
        "mediaItemPlaylistItems": {"e0": entry(0), "e1": entry(1), "e2": entry(1, playlistUUID="back")},
        "historySessions": {"h": Blob("S", uuid="h", startDate=819897291.5, itemUUIDs=["s0", "s1", "s0"])},
        "historySessionItems": {"s0": entry(0, sessionUUID="h"), "s1": entry(1, sessionUUID="h")}}
    place.djay({"title": "A", "addresses": [address(a)]}, {"title": "B", "addresses": [address(b)], "cues": []}, lists=lists)
    assert cm.read_djay_library(place.db)["empty"] == ["Smart"]
    assert cm.link_djay(dry_run=True)["crates"] == 4 and not crates(tmp_path)

    monkeypatch.setattr(cm, "serato_running", lambda: True)  # cues go in, crates wait
    assert (n := cm.link_djay())["written"] == 1 and n["crates"] == 0 and not crates(tmp_path)
    cm.set_djay_auto(True)
    os.utime(place.db, (time.time() - 60,) * 2)
    assert cm.djay_has_news()
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    assert cm.link_djay(auto=True)["crates"] == 4 and not cm.djay_has_news()
    got = crates(tmp_path)
    history = next(x for x in got if x.startswith("djay%%History%%2026-12-2"))
    assert got.pop(history) == ["A.mp3", "B.mp3"]
    assert got == {"djay%%Party- 1%%Entries": ["B.mp3", "A.mp3"], "djay%%Party- 1%%Keys": ["A.mp3"], "djay%%Party- 1%%Back": ["B.mp3"]}
    cm.undo_last_operation(yes=True)
    assert not crates(tmp_path) and cm.link_djay(auto=True)["crates"] == 0  # what was undone stays that way
    assert cm.link_djay(crates=False)["crates"] == 0


def test_mp3_with_an_info_frame_is_50_ms_later(place):
    f, plain = place.song("I.mp3", "info.mp3"), place.song("P.mp3")
    assert cm.starts_with_info_frame(f) and not cm.starts_with_info_frame(plain)
    place.djay({"title": "I", "addresses": [address(f)]})
    cm.link_djay()
    assert [p[1] for p in pads(f)] == [1.55, 9.3, 20.05]


def test_the_older_tag_is_written_and_completed(place):
    """Serato takes an MP3's first five cues from "Serato Markers_"."""
    f = place.song("A.mp3")
    place.djay({"title": "A", "addresses": [address(f)], "cues": [*CUES, [6, 2.0, "Six", 1], [4, 5.0, "Loop", 1, 7.0]]})
    cm.link_djay()
    old = cm._RawTags(f).get("Serato Markers_")
    rows = [old[6 + 22 * i:28 + 22 * i] for i in range(14)]
    assert len(old) == 318 and [r[0] for r in rows] == [0, 0, 0, 127, 127, 0] + [127] * 8
    assert rows[0].hex() == "0000000b5c7f7f7f7f7f007f7f7f7f7f" + "00017d7f" + "0100" and rows[5][20] == 3
    tags = cm._RawTags(f)
    tags.drop("Serato Markers_")  # as v3.6.0 left it
    tags.save()
    assert not cm.older_cues_match(f) and cm.link_djay()["written"] == 1 and cm.older_cues_match(f)
    assert cm._RawTags(f).get("Serato Markers_") == old and cm.link_djay()["same"] == 1
    cm.undo_last_operation(yes=True)
    assert cm._RawTags(f).get("Serato Markers_") is None and pads(f)
    cm.undo_last_operation(yes=True)
    assert not pads(f)


def test_by_itself_only_what_changed_in_djay(place, monkeypatch):
    a, b = place.song("A.mp3"), place.song("B.mp3")
    songs = [{"title": "A", "addresses": [address(a)]}, {"title": "B", "addresses": [address(b)]}]

    def rest():  # as if djay wrote a while ago
        t = time.time() - 60
        os.utime(place.db, (t, t))
    place.djay(*songs)
    rest()
    assert not cm.djay_has_news()  # switched off
    cm.set_djay_auto(True)
    engine = cratemate_engine.Engine(type("C", (), {"send": lambda self, m: None})())
    monkeypatch.setattr(cm, "get_look_after", lambda: False)
    engine.background_step()
    until = time.time() + 20
    while (engine.task or not pads(b)) and time.time() < until:
        time.sleep(0.05)
    assert pads(a) == pads(b) == WANTED and not cm.djay_has_news()
    cm.undo_last_operation(yes=True)
    songs[1]["cues"] = [[1, 4.0, "Drop", 7]]
    place.djay(*songs)
    assert not cm.djay_has_news()  # djay is still writing
    rest()
    assert cm.djay_has_news()
    cm.link_djay(auto=True)
    assert not pads(a) and [p[1] for p in pads(b)] == [4.0]


def test_an_unknown_format_changes_nothing(place):
    import sqlite3
    f = place.song("A.mp3")
    place.djay({"title": "A", "addresses": [address(f)]})
    with sqlite3.connect(place.db) as con:
        con.execute("UPDATE database2 SET data = CAST('NEW1cuePoints' AS BLOB)")
    with pytest.raises(ValueError, match="doesn't know yet"):
        cm.link_djay()
    place.db.write_bytes(b"not a database, but long enough to look like something" * 20)
    with pytest.raises(ValueError, match="couldn't be read"):
        cm.link_djay()
    assert not pads(f)


def test_command_line(place):
    f = place.song("A.mp3")
    place.djay({"title": "A", "addresses": [address(f)]})
    cm.main(["--djay", "--dry-run"])
    assert not pads(f)
    cm.main(["--djay"])
    assert pads(f) == WANTED
