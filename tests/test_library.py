"""Serato following file changes, the track database, crates, song lists,
the watch folder and the AI helpers."""

import base64
import json
import os
import sys
import threading
import time
from pathlib import Path

import mediafile
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cratemate as cm  # noqa: E402
import cratemate_engine as ce  # noqa: E402

FRAME = b"\xff\xfb\x90\x64" + b"\0" * 413


def mp3(path: Path, **tags) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(FRAME * 40)
    if tags:
        mf = mediafile.MediaFile(str(path))
        for k, v in tags.items():
            setattr(mf, k, v)
        mf.save()
    return path


def chunk(tag, data):
    return cm._serato_chunk(tag, data)


def u16(s):
    return s.encode("utf-16-be")


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    for name in dir(cm):
        value = getattr(cm, name)
        if name.isupper() and isinstance(value, Path) and value != cm.CONFIG_DIR and \
                cm.CONFIG_DIR in value.parents:
            monkeypatch.setattr(cm, name, cfg / value.name)
    monkeypatch.setattr(cm, "CONFIG_DIR", cfg)
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    monkeypatch.setattr(cm, "_confirm", lambda text: True)
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "")
    monkeypatch.setattr(cm.Path, "home", lambda: tmp_path / "home")
    return cfg


class Lib:
    def __init__(self, root):
        self.dir = root / "Library"
        self.serato = root / "_Serato_"
        self.crates = self.serato / "Subcrates"
        self.a = mp3(self.dir / "House" / "Ann - One (Original Mix).mp3", artist="Ann",
                     title="One (Original Mix)", genre="House", year=2019, bpm=122,
                     initial_key="Am")
        self.b = mp3(self.dir / "Ann - One (Original Mix).mp3", artist="Ann",
                     title="One (Original Mix)")
        self.c = mp3(self.dir / "Bob - Two (Extended Mix).mp3", artist="Bob",
                     title="Two (Extended Mix)", genre="Techno", year=2021, bpm=130,
                     initial_key="Em")
        self.d = mp3(self.dir / "Cat - Three.mp3", artist="Cat", title="Three", genre="House",
                     year=1998, bpm=124, initial_key="F#m")

    def rel(self, p):
        return cm._serato_path(p, self.serato)

    def crate(self, name, *files, extra=b""):
        f = self.crates / f"{name}.crate"
        f.write_bytes(cm.new_serato_crate([self.rel(x) for x in files]) + extra)
        return f

    def tracks(self, name):
        return [Path(p).relative_to(Path(self.rel(self.dir))).as_posix() for p in
                cm.parse_serato_crate((self.crates / f"{name}.crate").read_bytes())]

    def database(self, *files):
        body = chunk("vrsn", u16("2.0/Serato Scratch LIVE Database"))
        for f in files:
            body += chunk("otrk", chunk("ttyp", u16("mp3")) + chunk("pfil", u16(self.rel(f)))
                          + chunk("tgen", u16("Old")) + chunk("tbpm", u16("121.00"))
                          + chunk("bcrt", b"\0") + chunk("ulbl", b"\0\xff\0\0"))
        (self.serato / "database V2").write_bytes(body)

    def db(self):
        return cm.read_serato_database(self.serato)


@pytest.fixture
def lib(tmp_path):
    (tmp_path / "_Serato_" / "Subcrates").mkdir(parents=True)
    cm.save_config({"library_dir": str(tmp_path / "Library"),
                    "serato_dir": str(tmp_path / "_Serato_")})
    return Lib(tmp_path)


def names(result):
    return [Path(t["path"]).name for t in result["tracks"]]


# ── Serato follows ──

def test_rename_reaches_crates_and_database_and_back(lib):
    lib.crate("Set", lib.a, lib.c, lib.d, extra=chunk("zzzz", b"keep me"))
    lib.database(lib.a, lib.c)
    crate0 = (lib.crates / "Set.crate").read_bytes()
    db0 = (lib.serato / "database V2").read_bytes()
    cm.edit_tags({str(lib.c): {"title": "Zwei", "genre": "Acid"}}, rename=True)
    new = lib.dir / "Bob - Zwei (Extended Mix).mp3"
    assert new.exists() and not lib.c.exists()
    assert lib.tracks("Set") == ["House/Ann - One (Original Mix).mp3",
                                 "Bob - Zwei (Extended Mix).mp3", "Cat - Three.mp3"]
    assert b"keep me" in (lib.crates / "Set.crate").read_bytes()
    row = lib.db()[cm._path_key(lib.rel(new))]
    assert row["genre"] == "Acid" and row["bpm"] == "121.00" and row["title"] == "Zwei (Extended Mix)"
    assert b"ulbl" in (lib.serato / "database V2").read_bytes()
    assert len(cm.list_serato_backups()) == 1
    cm.undo_last_operation()
    assert lib.c.exists() and (lib.crates / "Set.crate").read_bytes() == crate0
    assert set(lib.db()) == {cm._path_key(lib.rel(lib.a)), cm._path_key(lib.rel(lib.c))}
    assert (lib.serato / "database V2").read_bytes() == db0


def test_duplicates_point_to_the_kept_copy(lib):
    lib.crate("Both", lib.b, lib.c, lib.a)
    lib.crate("One", lib.b)
    before = {f: f.read_bytes() for f in lib.crates.glob("*.crate")}
    cm.remove_duplicates(lib.dir)
    assert not lib.b.exists()
    assert lib.tracks("One") == ["House/Ann - One (Original Mix).mp3"]
    assert lib.tracks("Both") == ["Bob - Two (Extended Mix).mp3",
                                  "House/Ann - One (Original Mix).mp3"]
    cm.undo_last_operation()
    assert {f: f.read_bytes() for f in lib.crates.glob("*.crate")} == before


def test_changes_wait_while_serato_is_open(lib, monkeypatch):
    f = lib.crate("Set", lib.c)
    before = f.read_bytes()
    monkeypatch.setattr(cm, "serato_running", lambda: True)
    cm.edit_tags({str(lib.c): {"title": "Zwei"}}, rename=True)
    cm.edit_tags({str(lib.dir / "Bob - Zwei (Extended Mix).mp3"): {"title": "Drei"}}, rename=True)
    assert f.read_bytes() == before and cm.serato_queue_size() > 0
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    cm.flush_serato_queue()
    assert lib.tracks("Set") == ["Bob - Drei (Extended Mix).mp3"] and cm.serato_queue_size() == 0


def test_damaged_files_are_left_alone(lib):
    bad = lib.crates / "Bad.crate"
    bad.write_bytes(lib.crate("Bad", lib.c).read_bytes()[:-5])
    good = lib.crate("Good", lib.c)
    data, dbdata = bad.read_bytes(), b"otrk\0\0\xff\xff??"
    (lib.serato / "database V2").write_bytes(dbdata)
    cm.edit_tags({str(lib.c): {"title": "Zwei"}}, rename=True)
    assert bad.read_bytes() == data and (lib.serato / "database V2").read_bytes() == dbdata
    assert "Zwei" in cm.parse_serato_crate(good.read_bytes())[0]


def test_follow_can_be_switched_off(lib):
    f = lib.crate("Set", lib.c)
    before = f.read_bytes()
    cm.save_config({**cm.load_config(), "serato_follow": False})
    cm.edit_tags({str(lib.c): {"title": "Zwei"}}, rename=True)
    assert f.read_bytes() == before and not cm.serato_queue_size()


def test_backup_and_restore(lib, monkeypatch):
    f = lib.crate("Set", lib.c)
    before = f.read_bytes()
    cm.backup_serato_now(lib.dir)
    b = cm.list_serato_backups()[0]
    assert b["crates"] == 1 and b["reason"] == "Made by you"
    f.write_bytes(cm.new_serato_crate([]))
    monkeypatch.setattr(cm, "serato_running", lambda: True)
    with pytest.raises(ValueError, match="Close Serato"):
        cm.restore_serato_backup(b["file"])
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    cm.restore_serato_backup(b["file"])
    assert f.read_bytes() == before and len(cm.list_serato_backups()) == 2
    for bad in ("../x.zip", "serato-1.zip"):
        with pytest.raises(ValueError):
            cm.restore_serato_backup(bad)


# ── track database ──

def test_scan_and_search(lib):
    lib.database(lib.a)
    r = cm.scan_library()
    assert (r["total"], r["new"], r["missing"]) == (4, 4, 0)
    assert cm.scan_library()["changed"] == 0
    assert names(cm.library_query({"q": "two bob"})) == [lib.c.name]
    assert cm.library_query({"q": "100%_"})["total"] == 0
    assert names(cm.library_query({"genre": ["house"], "year_min": 2000})) == [lib.a.name]
    a = cm.library_query({"genre": "House", "year_min": 2000})["tracks"][0]
    assert a["bpm"] == 121 and a["camelot"] == "8A"  # Serato's own BPM wins
    assert names(cm.library_query({"bpm_min": 1}, sort="bpm", desc=True))[0] == lib.c.name
    assert cm.library_query({}, sort="year")["tracks"][-1]["year"] is None
    with pytest.raises(ValueError):
        cm.library_query({}, sort="path; DROP TABLE tracks")
    assert dict(cm.library_facets()["genre"]) == {"House": 2, "Techno": 1}


@pytest.mark.parametrize("key,want", [("Am", "8A"), ("C", "8B"), ("8a", "8A"), ("F# minor", "11A"),
                                      ("Dbmaj", "3B"), ("1m", "8A"), ("6d", "1B"), ("Abm", "1A"),
                                      ("E", "12B"), ("", ""), ("Off Key", ""), (None, "")])
def test_camelot(key, want):
    assert cm.camelot_key(key) == want


def test_ratings_and_labels_follow_files(lib):
    cm.scan_library()
    cm.set_track_info([str(lib.c)], rating=4, add_labels=["Peak  time", "peak time", "Vinyl"])
    cm.edit_tags({str(lib.c): {"title": "Zwei"}}, rename=True)
    t = cm.library_query({"label": "peak time"})["tracks"][0]
    assert t["rating"] == 4 and t["labels"] == ["Peak time", "Vinyl"] and "Zwei" in t["path"]
    cm.undo_last_operation()
    assert names(cm.library_query({"rating_min": 4})) == [lib.c.name]
    os.rename(lib.c, lib.dir / "Moved - Outside.mp3")  # outside CrateMate
    assert cm.scan_library()["moved"] == 1
    assert names(cm.library_query({"rating_min": 4})) == ["Moved - Outside.mp3"]
    with pytest.raises(ValueError):
        cm.set_track_info([str(lib.a)], rating=6)


def test_offline_drive_keeps_its_tracks(lib, tmp_path):
    usb = tmp_path / "USB"
    mp3(usb / "Dan - Four.mp3")
    cm.set_music_folders([str(usb)])
    assert cm.scan_library()["total"] == 5
    usb.rename(tmp_path / "gone")
    r = cm.scan_library()
    assert r["total"] == 5 and r["offline"] == [str(usb)] and not r["missing"]
    lib.d.unlink()
    assert cm.scan_library()["missing"] == 1
    assert names(cm.library_query({"issue": "missing"})) == [lib.d.name]
    cm.set_music_folders([])
    assert cm.library_facets()["total"] == 3


def test_health(lib):
    lib.crate("Set", lib.c, lib.dir / "nope.mp3")
    cm.scan_library()
    h = cm.library_health()
    n = {i["id"]: i["count"] for i in h["issues"]}
    assert n["no_genre"] == 1 and n["no_art"] == 4 and n["missing"] == 0
    assert h["crates"] == [{"name": "Set", "file": str(lib.crates / "Set.crate"), "missing": 1}]
    assert 0 <= h["score"] < 100
    for i in n:
        assert cm.library_query({"issue": i})["total"] == n[i]


def test_edit_tags_preview_undo_and_errors(lib):
    before = lib.c.read_bytes()
    assert cm.edit_tags({str(lib.c): {"genre": "Acid"}}, dry_run=True) == 1
    assert lib.c.read_bytes() == before
    cm.edit_tags({str(lib.c): {"genre": "Acid", "year": "", "bpm": "131"},
                  str(lib.d): {"year": "soon"}, str(lib.a): {"path": "x"}})
    mf = mediafile.MediaFile(str(lib.c))
    assert (mf.genre, mf.year, mf.bpm) == ("Acid", None, 131)
    assert mediafile.MediaFile(str(lib.d)).year == 1998
    cm.undo_last_operation()
    mf = mediafile.MediaFile(str(lib.c))
    assert (mf.genre, mf.year) == ("Techno", 2021)


def test_flac_with_cues_is_not_converted(lib, monkeypatch):
    f = lib.dir / "Eve - Five.flac"
    f.write_bytes(b"x")
    monkeypatch.setattr(cm, "check_ffmpeg", lambda: True)
    monkeypatch.setattr(cm, "read_serato_cues", lambda p: [{"slot": 1}])
    monkeypatch.setattr(cm, "convert_flac_to_mp3", lambda s, d: bool(d.write_bytes(FRAME * 9)))
    cm.batch_convert_flac(lib.dir)
    assert f.exists()
    lib.crate("Set", f)
    cm.batch_convert_flac(lib.dir, convert_cued=True)
    assert not f.exists() and lib.tracks("Set") == ["Eve - Five.mp3"]
    cm.undo_last_operation()
    assert f.exists() and lib.tracks("Set") == ["Eve - Five.flac"]


def test_unknown_files_and_videos(lib):
    (lib.dir / "clip.mp4").write_bytes(b"not a video")
    cm.scan_library()
    t = cm.library_query({"kind": "video"})["tracks"][0]
    assert t["name"] == "clip.mp4" and t["error"]
    assert cm.library_query({"issue": "unreadable"})["total"] == 1


# ── crates ──

def test_crate_manager(lib):
    lib.crate("House", lib.a)
    lib.crate("House%%Deep", lib.c, lib.dir / "gone.mp3")
    lib.crate("Other", lib.a, lib.d)
    start = {f.name: f.read_bytes() for f in lib.crates.glob("*.crate")}
    f = lambda n: str(lib.crates / f"{n}.crate")  # noqa: E731
    cm.manage_crate("rename", f("House"), name="Club › House")
    assert {x.stem for x in lib.crates.glob("*.crate")} == {"Club%%House", "Club%%House%%Deep", "Other"}
    cm.manage_crate("clean", f("Club%%House%%Deep"))
    assert lib.tracks("Club%%House%%Deep") == ["Bob - Two (Extended Mix).mp3"]
    cm.manage_crate("merge", f("Other"), into=f("Club%%House"))
    assert len(lib.tracks("Club%%House")) == 2 and not Path(f("Other")).exists()
    cm.manage_crate("add", f("Club%%House"), paths=[str(lib.c), str(lib.a)])
    cm.manage_crate("remove", f("Club%%House"), paths=[str(lib.a)])
    assert lib.tracks("Club%%House") == ["Cat - Three.mp3", "Bob - Two (Extended Mix).mp3"]
    cm.manage_crate("create", name="New", paths=[str(lib.d)])
    assert lib.tracks("New") == ["Cat - Three.mp3"]
    cm.manage_crate("delete", f("Club%%House"), dry_run=True)
    assert Path(f("Club%%House")).exists()
    cm.manage_crate("delete", f("Club%%House"))
    assert [x.stem for x in lib.crates.glob("*.crate")] == ["New"]
    assert lib.a.exists()
    for _ in range(7):
        cm.undo_last_operation()
    assert {x.name: x.read_bytes() for x in lib.crates.glob("*.crate")} == start


def test_crate_manager_refuses(lib, monkeypatch):
    a, b = str(lib.crate("A", lib.a)), str(lib.crate("B", lib.c))
    for kw in ({"action": "rename", "crate": a, "name": "B"},
               {"action": "rename", "crate": a, "name": "A › Sub"},
               {"action": "rename", "crate": a, "name": 'x"y'},
               {"action": "merge", "crate": a, "into": a},
               {"action": "delete", "crate": str(lib.a)},
               {"action": "create", "name": "B"}):
        with pytest.raises(ValueError):
            cm.manage_crate(**kw)
    monkeypatch.setattr(cm, "serato_running", lambda: True)
    cm.manage_crate("delete", b)                                # waits
    assert Path(b).exists()
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    assert cm.run_serato_jobs() == 1 and not Path(b).exists()


def test_harmonic_order():
    def t(k, b):
        return {"camelot": k, "bpm": b, "id": k}
    tracks = [t("8A", 120), t("3B", 121), t("9A", 122), t("4B", 123), t("10A", 123), t("8B", 120)]
    out = [x["id"] for x in cm.harmonic_order(tracks)]
    clash = sum(cm._camelot_distance(a, b) > 1 for a, b in zip(out, out[1:]))
    assert sorted(out) == sorted(x["id"] for x in tracks) and clash <= 1
    assert cm._camelot_distance("12A", "1A") == 1 and cm._camelot_distance("8A", "8B") == 1
    assert cm._camelot_distance("8A", "9B") > 1


def test_sort_crate_writes_the_order(lib):
    f = lib.crate("Set", lib.c, lib.d, lib.a)
    cm.scan_library()
    cm.manage_crate("sort", str(f), order="bpm")
    assert lib.tracks("Set")[0].startswith("House/Ann") and lib.tracks("Set")[-1].startswith("Bob")


def test_smart_crates(lib):
    cm.scan_library()
    c = {"name": "Old House", "match": "all", "order": "bpm", "rules": [
        {"field": "genre", "op": "is", "value": "house"},
        {"field": "year", "op": "at_most", "value": "2005"}]}
    cm.save_smart_crate(c)
    cm.refresh_smart_crates()
    assert lib.tracks("CrateMate%%Smart%%Old House") == ["Cat - Three.mp3"]
    cm.save_smart_crate({**c, "match": "any"})
    cm.refresh_smart_crates()
    assert len(lib.tracks("CrateMate%%Smart%%Old House")) == 2
    cm.undo_last_operation()
    assert len(lib.tracks("CrateMate%%Smart%%Old House")) == 1
    for bad in ([], [{"field": "path", "op": "is", "value": "x"}],
                [{"field": "bpm", "op": "is", "value": "fast"}]):
        with pytest.raises(ValueError):
            cm.save_smart_crate({"name": "Bad", "rules": bad})
    # someone else's crate of that name is never replaced
    mine = lib.crate("CrateMate%%Smart%%Mine", lib.a)
    before = mine.read_bytes()
    cm.save_smart_crate({**c, "name": "Mine"})
    cm.refresh_smart_crates()
    assert mine.read_bytes() == before


def test_template(lib):
    cm.scan_library()
    cm.build_template(["genre", "decade"], dry_run=True)
    assert not list(lib.crates.glob("*.crate"))
    cm.build_template(["genre", "decade"], "Mine")
    assert {f.stem for f in lib.crates.glob("*.crate")} == {
        "Mine%%House%%2010s", "Mine%%House%%90s", "Mine%%Techno%%2020s"}
    cm.undo_last_operation()
    assert not list(lib.crates.glob("*.crate"))


# ── song lists and playlists ──

def test_parse_song_lists():
    assert cm.parse_song_list("1. Ann - One\n[01:02:03] Bob – Two (Remix)\nID - ID\nnotes\nAnn - One") \
        == [("Ann", "One"), ("Bob", "Two (Remix)")]
    assert cm.parse_song_list("50 Cent - In Da Club\n2 Unlimited - No Limit") == [
        ("50 Cent", "In Da Club"), ("2 Unlimited", "No Limit")]
    assert cm.parse_song_list('Track Name,Artist Name(s),Album\n"One, two",Ann;Bob,X') == [
        ("Ann, Bob", "One, two")]
    assert cm.parse_mix_tracklist("Follow me - now\n00:00 Ann - One\n1:02:03 Bob - Two") == [
        ("Ann", "One"), ("Bob", "Two")]


@pytest.mark.parametrize("link,want", [
    ("https://open.spotify.com/intl-de/playlist/37i9dQZF1DX0abcdefgh?si=1", ("spotify", "playlist", "37i9dQZF1DX0abcdefgh")),
    ("https://music.youtube.com/playlist?list=PLabcdefghijkl", ("youtube", "playlist", "PLabcdefghijkl")),
    ("youtu.be/abcdefghijk?t=3", ("youtube", "mix", "abcdefghijk")),
    ("https://www.youtube.com/watch?v=abcdefghijk&list=RDabcdefghijk", ("youtube", "mix", "abcdefghijk"))])
def test_links(link, want):
    assert cm.parse_playlist_link(link) == want


def test_bad_links():
    for bad in ("", "https://evil.com/playlist?list=PLabcdefghijkl", "https://open.spotify.com/track/x"):
        with pytest.raises(ValueError):
            cm.parse_playlist_link(bad)


def test_match_songs(lib, monkeypatch):
    mp3(lib.dir / "Bob - Six (Skrillex Remix).mp3")
    cm.scan_library()
    got = cm.match_songs([("ANN", "One"), ("Bob feat. Zed", "Two"), ("Bob", "Six"),
                          ("Catt", "Thre"), ("Nobody", "Nothing")])
    assert [g["status"] for g in got] == ["have", "have", "unclear", "unclear", "missing"]
    assert "Beatport" in got[4]["links"] and "links" not in got[0]
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(cm, "_gemini_json", lambda *a, **k: [0, 1])
    got = cm.match_songs([("Bob", "Six"), ("Catt", "Thre")], use_gemini=True)
    assert [g["status"] for g in got] == ["missing", "have"]


def test_playlist_fills_its_crate(lib, monkeypatch):
    cm.scan_library()
    songs = [("Ann", "One"), ("Eve", "Later")]
    monkeypatch.setattr(cm, "read_playlist", lambda link: ("My: List", songs))
    link = "https://www.youtube.com/playlist?list=PLabcdefghijkl"
    cm.import_playlist(link, dry_run=True)
    assert not list(lib.crates.glob("*.crate")) and not cm.get_playlists()
    cm.import_playlist(link)
    assert len(lib.tracks("Playlists%%My List")) == 1
    mp3(lib.dir / "Eve - Later (Extended Mix).mp3")
    cm.scan_library()
    cm.refresh_playlists(online=False)
    assert len(lib.tracks("Playlists%%My List")) == 2
    assert cm.get_playlists()[0]["have"] == 2
    assert cm.forget_playlist(cm.get_playlists()[0]["id"]) == []


def test_youtube_playlist_and_mix(monkeypatch):
    class YT:
        def get_playlist(self, pid, limit):
            return {"title": "P", "tracks": [
                {"title": "Ann - One (Official Video)", "artists": [{"name": "Chan"}], "videoType": "UGC"},
                {"title": "Two", "artists": [{"name": "Bob"}], "videoType": "MUSIC_VIDEO_TYPE_ATV"}]}

        def get_song(self, vid):
            return {"videoDetails": {"title": "Mix", "shortDescription": "0:00 Ann - One\n5:00 ID - ID"}}
    monkeypatch.setattr(cm, "_ytmusic_client", YT)
    assert cm.read_playlist("https://youtube.com/playlist?list=PLabcdefghijkl") == (
        "P", [("Ann", "One"), ("Bob", "Two")])
    assert cm.read_playlist("https://youtu.be/abcdefghijk") == ("Mix", [("Ann", "One")])


def test_spotify_pages_and_refresh(monkeypatch):
    cm._save_spotify({"client_id": "c", "access": "old", "refresh": "r", "until": 0})
    calls = []

    class R:
        status_code = 200

        def __init__(self, d):
            self.d = d

        def json(self):
            return self.d

    def get(url, headers, timeout):
        calls.append(headers["Authorization"])
        if "/items" not in url:
            return R({"name": "S"})
        if "offset" in url:
            return R({"items": [{"track": {"name": "Two", "artists": [{"name": "Bob"}]}}], "next": None})
        return R({"items": [{"item": {"name": "One", "artists": [{"name": "Ann"}, {"name": "Al"}]}},
                            {"item": None}], "next": url + "&offset=50"})
    monkeypatch.setattr(cm.requests, "get", get)
    monkeypatch.setattr(cm.requests, "post", lambda *a, **k: R({"access_token": "new", "expires_in": 9999}))
    assert cm.read_playlist("spotify:playlist:abcdefghijkl") == ("S", [("Ann, Al", "One"), ("Bob", "Two")])
    assert set(calls) == {"Bearer new"} and cm._spotify_state()["refresh"] == "r"
    cm.spotify_sign_out()
    with pytest.raises(ValueError, match="Sign in"):
        cm.read_playlist("spotify:playlist:abcdefghijkl")


# ── watch folder and autopilot ──

@pytest.fixture
def watch(lib, tmp_path, monkeypatch):
    d = tmp_path / "Downloads"
    mp3(d / "Old - Song.mp3")
    monkeypatch.setattr(cm, "lookup_tags", lambda *a, **k: None)
    monkeypatch.setattr(cm, "prefetch_google", lambda *a, **k: None)
    cm.set_watch_settings(folders=[str(d)], on=True)
    return d


def test_watch_folder_offers_only_finished_new_songs(watch, lib):
    assert cm.watch_new_files(0) == []  # what was there isn't new
    f = mp3(watch / "Fay - Seven.mp3")
    assert cm.watch_new_files() == []  # may still be downloading
    os.utime(f, (time.time() - 60,) * 2)
    assert cm.watch_new_files() == [f]
    cm.import_watched(dry_run=True)
    assert cm.watch_new_files() == [f]
    assert cm.import_watched() == 1
    assert (lib.dir / "Fay - Seven.mp3").exists() and f.exists() and cm.watch_new_files() == []
    assert not (lib.dir / "Old - Song.mp3").exists()
    assert cm.library_query({"q": "seven"})["total"] == 1
    with pytest.raises(ValueError):
        cm.set_watch_settings(folders=[str(lib.dir)])


class Chan:
    def __init__(self):
        self.out = []

    def send(self, m):
        self.out.append(m)


def test_autopilot_runs_and_stops_after_a_failure(watch, lib, monkeypatch):
    monkeypatch.setattr(cm, "HOOKS", type(cm.HOOKS)())
    ch = Chan()
    e = ce.Engine(ch)
    f = mp3(watch / "Fay - Seven.mp3")
    os.utime(f, (time.time() - 60,) * 2)
    e.background_step()

    def finish():
        for _ in range(200):
            if e.task is None:
                return
            time.sleep(0.05)
        raise AssertionError("still running")
    finish()
    started = next(m for m in ch.out if m.get("event") == "task_started")
    assert started["name"] == "watch_import"
    stages = [m["data"]["title"] for m in ch.out if m.get("kind") == "autopilot_stage" and m["data"]["status"] == "running"]
    assert stages == list(cm.pipeline.STAGES)                           # all seven, not only the import
    assert (lib.dir / "Fay - Seven.mp3").exists() and e.watch_new == 0
    f = mp3(watch / "Gus - Eight.mp3")
    os.utime(f, (time.time() - 60,) * 2)
    monkeypatch.setattr(cm, "run_autopilot", lambda *a, **k: 1 / 0)
    e.background_step()
    finish()
    assert not cm.get_watch_settings()["on"]


def test_waiting_changes_go_out_when_serato_closes(lib, monkeypatch):
    monkeypatch.setattr(cm, "HOOKS", type(cm.HOOKS)())
    lib.crate("Set", lib.c)
    monkeypatch.setattr(cm, "serato_running", lambda: True)
    cm.edit_tags({str(lib.c): {"title": "Zwei"}}, rename=True)
    e = ce.Engine(Chan())
    e.background_step()
    assert cm.serato_queue_size()
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    e.background_step()
    for _ in range(200):
        if e.task is None:
            break
        time.sleep(0.02)
    assert not cm.serato_queue_size() and "Zwei" in lib.tracks("Set")[0]


# ── AI ──

def test_moods(lib, monkeypatch):
    cm.scan_library()
    with pytest.raises(ValueError, match="key"):
        cm.detect_moods()
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(cm, "_mood_clip", lambda p: b"clip")
    sent = []

    def ask(parts, schema=None, timeout=60):
        sent.append(json.dumps(parts))
        return {"mood": "Dark & Club"}
    monkeypatch.setattr(cm, "_gemini_json", ask)
    assert cm.detect_moods() == 4 and cm.detect_moods() == 0
    assert not any("Ann" in s or "Library" in s for s in sent)  # no names leave the computer
    assert base64.b64encode(b"clip").decode() in sent[0]
    assert cm.library_query({"mood": "Dark & Club"})["total"] == 4

    def refuse(*a, **k):
        raise ValueError("limit")
    monkeypatch.setattr(cm, "_gemini_json", refuse)
    with pytest.raises(ValueError, match="limit"):
        cm.detect_moods(again=True)


def test_similar(lib, monkeypatch):
    np = pytest.importorskip("numpy")
    cm.scan_library()
    vecs = {lib.a.name: [1, 0, 0], lib.d.name: [.9, .1, 0], lib.c.name: [0, 1, 5]}
    monkeypatch.setattr(cm, "_sound_vector", lambda p: np.array(vecs[p.name], "<f4"))
    with pytest.raises(ValueError, match="listened"):
        cm.similar_tracks(str(lib.a))
    lib.b.unlink()
    cm.scan_library()
    assert cm.analyze_sound() == 3 and cm.analyze_sound() == 0
    got = cm.similar_tracks(str(lib.a))["tracks"]
    assert [t["name"] for t in got] == [lib.d.name, lib.c.name] and "same genre" in got[0]["why"]
    f = lib.crate("Set", lib.a, lib.d)
    assert [t["name"] for t in cm.similar_tracks(crate=str(f))["tracks"]] == [lib.c.name]


def test_assistant_only_suggests(lib, monkeypatch):
    cm.scan_library()
    answers = [
        {"search": {"genre": "House", "sort": "bpm"}},
        {"reply": "Here you go", "actions": [
            {"type": "crate", "name": "Warm up", "tracks": [1, 2, 99]},
            {"type": "show", "filters": {"genre": "House"}},
            {"type": "smart", "name": "Fast", "rules": [{"field": "bpm", "op": "at_least", "value": "128"}]},
            {"type": "open", "page": "autopilot"}, {"type": "delete", "path": "/"}]}]
    prompts = []

    def ask(p, *a, **k):
        prompts.append(p)
        return answers[len(prompts) - 1]
    monkeypatch.setattr(cm, "_gemini_json", ask)
    r = cm.assistant_chat([{"role": "user", "text": "warm up set"}])
    assert "Cat" in prompts[1] and str(lib.dir) not in prompts[1]
    assert [a["type"] for a in r["actions"]] == ["crate", "show", "smart", "open"]
    assert len(r["actions"][0]["paths"]) == 2 and r["actions"][2]["count"] == 1
    assert not list(lib.crates.glob("*.crate")) and not cm.get_smart_crates()
    for bad in ({"type": "open", "page": "x"}, {"type": "crate", "name": "a", "tracks": [5]}, "x",
                {"type": "show", "filters": {"issue": "zz"}}):
        assert cm._assistant_action(bad, {}) is None


# ── command line and threads ──

def test_command_line(lib, capsys, tmp_path):
    lib.crate("Set", lib.c, lib.a)
    cm.main(["--health"])
    assert "4 track(s)" in capsys.readouterr().out
    before = lib.tracks("Set")
    cm.main(["--sort-crate", "set", "--by", "bpm", "--dry-run"])
    assert lib.tracks("Set") == before
    cm.main(["--sort-crate", "set", "--by", "bpm"])
    assert lib.tracks("Set") == before[::-1]
    f = tmp_path / "list.txt"
    f.write_text("Ann - One\nNobody - Nothing\n")
    cm.main(["--compare", str(f)])
    assert "1 of 2" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cm.main(["--scan", "--health"])


def test_database_from_several_threads(lib):
    cm.scan_library()
    errors = []

    def work(n):
        try:
            for _ in range(15):
                cm.set_track_info([str(lib.a)], add_labels=[f"L{n}"])
                cm.library_query({"q": "ann"})
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=work, args=(i,)) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors
    assert len(cm.library_query({"q": "ann", "genre": "House"})["tracks"][0]["labels"]) == 6
