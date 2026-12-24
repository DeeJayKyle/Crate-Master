"""Autopilot: what a drop means, the seven stages in order, tags that are tried
until found, and one undo for all of it."""

import base64
import shutil
import sys
from pathlib import Path

import mediafile
import pytest

pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cratemate as cm  # noqa: E402
from test_tracksense import club_ts, config, crate_dir, lib, songs  # noqa: E402,F401


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No source knows anything, unless a test teaches them."""
    known = {}
    asked = []

    def lookup(artist, title, want=cm.TAG_FIELDS, log=None, **about):
        asked.append((artist, title))
        hit = known.get((artist, title))
        if hit is None:
            return None
        return {"source": "YouTube Music", "confidence": 0.95, "canonical_artist": artist,
                "canonical_title": title, "from": {"names": "YouTube Music", "genre": "YouTube Music",
                                                   "year": "Google Search"}, **hit}
    monkeypatch.setattr(cm, "lookup_tags", lookup)
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "")
    monkeypatch.setattr(cm, "can_compare_sound", lambda: False)
    lookup.known, lookup.asked = known, asked
    return lookup


@pytest.fixture
def reports(monkeypatch):
    seen = []
    monkeypatch.setattr(cm.HOOKS, "report", lambda kind, data: seen.append((kind, data)))
    return seen


def tree(*folders):
    return {str(f): f.read_bytes() for d in folders for f in sorted(Path(d).rglob("*"))
            if f.is_file()}


def rel(f):
    """As Serato writes it: from the top of the drive, with /."""
    return f.relative_to(f.anchor).as_posix()


@pytest.fixture
def downloads(tmp_path, songs, lib):  # noqa: F811
    d = tmp_path / "Downloads" / "new"
    d.mkdir(parents=True)
    shutil.copy(songs[".mp3"], d / "124 - 8A - dj_someone - big tune [Clean] (Extended Mix).mp3")
    for f in lib.glob("*"):  # an empty library; the analysis stays cached
        f.unlink()
    return d


def test_drop_a_folder_from_outside(downloads, lib, offline, reports):  # noqa: F811
    offline.known[("DJ Someone", "Big Tune")] = {"genre": "House", "year": "2020"}
    before = tree(downloads)
    made = cm.run_autopilot([str(downloads)])
    assert [r["title"] for r in made["stages"]] == list(cm.STAGES)
    assert {r["status"] for r in made["stages"]} == {"done"}
    running = [d["title"] for k, d in reports if k == "autopilot_stage" and d["status"] == "running"]
    assert running == list(cm.STAGES) and running[0] == "Clean names"
    assert tree(downloads) == before                       # the download is untouched
    assert [f.name for f in lib.glob("*.mp3")] == ["DJ Someone - Big Tune (Extended Mix).mp3"]
    f = next(lib.glob("*.mp3"))
    mf = mediafile.MediaFile(str(f))
    assert (mf.artist, mf.title, mf.genre, mf.year) == \
        ("DJ Someone", "Big Tune (Extended Mix)", "House", 2020)
    assert mf.rg_track_gain is not None and mf.lufs
    assert cm.read_serato_cues(f)
    assert mf.comments.startswith("[E") and "LUFS]" in mf.comments
    crates = {c.stem for c in crate_dir().glob("*.crate")}
    assert any(c.startswith("Genres%%") and c.endswith("House") for c in crates) and any("Energy" in c for c in crates)

    # One step undoes the whole run.
    assert len(cm._load_history()) == 1
    stages = [p["stage"] for p in cm._load_history()[0]["checkpoints"]]
    assert stages == ["Clean names", "Find tags", "Check sound quality", "Set cue points",
                      "Write comments", "Fill Serato crates"]
    cm.undo_last_operation()
    assert not list(lib.glob("*.mp3")) and not list(crate_dir().glob("*.crate"))
    assert tree(downloads) == before and not cm._load_history()


def test_dropping_the_same_folder_again_changes_nothing(downloads, lib, offline):  # noqa: F811
    offline.known[("DJ Someone", "Big Tune")] = {"genre": "House", "year": "2020"}
    cm.run_autopilot([str(downloads)])
    one = tree(lib)
    assert cm.run_autopilot([str(downloads)])["changes"] == 0
    assert tree(lib) == one and len(cm._load_history()) == 1


def test_preview_changes_nothing(downloads, lib, offline):  # noqa: F811
    offline.known[("DJ Someone", "Big Tune")] = {"genre": "House", "year": "2020"}
    before = tree(downloads, lib, crate_dir())
    made = cm.run_autopilot([str(downloads)], dry_run=True)
    assert made["changes"] == 0 and len(made["stages"]) == 7
    assert tree(downloads, lib, crate_dir()) == before and not cm._load_history()


def database(paths):
    return b"vrsn\0\0\0\2\0x" + b"".join(
        cm._serato_chunk("otrk", cm._serato_chunk("pfil", p.encode("utf-16-be"))
                         + cm._serato_chunk("tsng", "x".encode("utf-16-be"))) for p in paths)


def test_a_dropped_crate_is_renamed_in_place_and_serato_follows(lib, offline, tmp_path, songs):  # noqa: F811
    outside = tmp_path / "USB"
    outside.mkdir()
    messy = outside / "01_some artist - some song (dirty).mp3"
    shutil.copy(songs[".mp3"], messy)
    crate = crate_dir() / "Set.crate"
    crate.write_bytes(cm.new_serato_crate([rel(messy)]))
    db = crate_dir().parent / "database V2"
    db.write_bytes(database([rel(messy)]))
    before = tree(outside, crate_dir().parent)

    cm.run_autopilot([str(crate)])
    clean = outside / "Some Artist - Some Song.mp3"
    assert clean.is_file() and not messy.exists()           # renamed where it was, not copied
    assert not list(lib.glob("Some*"))
    assert cm.parse_serato_crate(crate.read_bytes()) == [rel(clean)]
    assert rel(clean).encode("utf-16-be") in db.read_bytes()
    assert rel(messy).encode("utf-16-be") not in db.read_bytes()

    cm.undo_last_operation()
    after = tree(outside, crate_dir().parent)
    assert after.keys() == before.keys() and messy.is_file()
    assert after[str(crate)] == before[str(crate)]
    assert rel(messy).encode("utf-16-be") in after[str(db)]
    assert rel(clean).encode("utf-16-be") not in after[str(db)]
    assert not cm.read_serato_cues(messy)


def test_loose_files_a_crate_points_at_are_not_copied(lib, tmp_path, songs):  # noqa: F811
    d = tmp_path / "Elsewhere"
    d.mkdir()
    for n in ("a - b.mp3", "c - d.mp3"):
        shutil.copy(songs[".mp3"], d / n)
    (crate_dir() / "Set.crate").write_bytes(cm.new_serato_crate([rel(d / "a - b.mp3")]))
    drop = cm.resolve_drop([str(d), str(lib / "DJ - Song.mp3")])
    assert {f.name for f in drop["stay"]} == {"a - b.mp3", "DJ - Song.mp3"}
    assert [f.name for f in drop["copy"]] == ["c - d.mp3"]


@pytest.mark.parametrize("kind,text", [
    (".m3u8", "#EXTM3U\r\n#EXTINF:1,x_y - z\r\nmusic/x_y - z.mp3\r\nhttp://a.b/c.mp3\r\n"),
    (".m3u", "{abs}\n"),
    (".pls", "[playlist]\nFile1={abs}\nTitle1=x\nNumberOfEntries=1\n"),
    (".xspf", "<playlist><trackList><track><location>{url}</location></track></trackList></playlist>"),
    (".csv", 'Title,Location\r\n"x, y",{abs}\r\n'),
])
def test_playlists_are_read_and_follow(tmp_path, kind, text):
    f = tmp_path / "music" / "x_y - z.mp3"
    f.parent.mkdir()
    f.write_bytes(b"x")
    p = tmp_path / f"list{kind}"
    url = "file:///" + f.as_posix().lstrip("/").replace(" ", "%20")
    p.write_bytes(text.format(abs=f, url=url).encode())
    assert cm.read_playlist_file(p) == [f]
    new = f.with_name("Mötley, X & Y - Zed.mp3")
    action = cm.update_playlist_file(p, {cm._path_key(str(f)): new})
    assert cm.read_playlist_file(p) == [new]
    if kind == ".m3u8":
        assert p.read_bytes().decode() == text.replace("music/x_y - z", "music/Mötley, X & Y - Zed")
    if kind == ".xspf":
        assert "&" not in p.read_text(encoding="utf-8").replace("&amp;", "")
    assert cm._undo_one(action) is None
    assert p.read_bytes() == base64.b64decode(action["before"])
    assert cm.update_playlist_file(p, {}) is None


def test_file_links_in_playlists():
    here = Path("list.m3u")
    for link in ("file:///C:/Music/a%20b.mp3", "file://localhost/C:/Music/a b.mp3",
                 "file://C:\\Music\\a b.mp3", "file://C:/Music/a b.mp3"):
        assert str(cm._entry_path(link, here)).replace("\\", "/").endswith("C:/Music/a b.mp3")
    assert cm._entry_path("https://example.com/a.mp3", here) is None


def test_a_dropped_playlist_follows_and_is_undone(lib, tmp_path, songs):  # noqa: F811
    d = tmp_path / "Sets"
    d.mkdir()
    shutil.copy(songs[".mp3"], d / "02 - some_one - tune.mp3")
    p = d / "set.m3u"
    p.write_text("02 - some_one - tune.mp3\ngone - song.mp3\n")
    cm.run_autopilot([str(p)])
    assert p.read_text() == "Some One - Tune.mp3\ngone - song.mp3\n"
    cm.undo_last_operation()
    assert p.read_text().startswith("02 - some_one - tune.mp3\n")


def test_a_better_copy_replaces_the_library_file(lib, tmp_path, songs, club_ts, monkeypatch):  # noqa: F811
    for f in lib.glob("*"):
        f.unlink()
    old = lib / "Some One - Tune.mp3"
    shutil.copy(songs[".mp3"], old)
    d = tmp_path / "Downloads"
    d.mkdir()
    new = d / "some_one - tune.mp3"
    shutil.copy(songs[".mp3"], new)
    new.write_bytes(new.read_bytes() + b"\0" * 4000)        # another encoding of it
    cm.catalog()[cm._tracksense_cached(new)[0]] = {"t": 1, "ts": club_ts}
    (crate_dir() / "Mine.crate").write_bytes(cm.new_serato_crate([rel(old)]))
    monkeypatch.setattr(cm, "quality_rank",
                        lambda f: (-10 if f.stat().st_size > songs[".mp3"].stat().st_size + 3000
                                   and "(2)" in f.name else -4, False))
    made = cm.run_autopilot([str(d)])
    assert made["removed"] == 1
    assert [f.name for f in lib.glob("*.mp3")] == ["Some One - Tune.mp3"]   # "(2)" is gone again
    assert cm.parse_serato_crate((crate_dir() / "Mine.crate").read_bytes()) == [rel(old)]
    cm.undo_last_operation()
    assert old.read_bytes() == songs[".mp3"].read_bytes()
    assert cm.parse_serato_crate((crate_dir() / "Mine.crate").read_bytes()) == [rel(old)]


def test_a_stage_that_cannot_run_does_not_stop_the_rest(downloads, lib, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cm, "find_serato_dirs", lambda near=None: [])
    monkeypatch.setattr(cm, "tag_loudness", lambda *a, **k: (_ for _ in ()).throw(ValueError("no")))
    made = cm.run_autopilot([str(downloads)])
    assert [r["status"] for r in made["stages"]] == ["done", "done", "skipped", "done", "done",
                                                     "done", "skipped"]


def test_open_serato_gets_its_crates_later(downloads, lib, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cm, "serato_running", lambda: True)
    made = cm.run_autopilot([str(downloads)])
    assert made["stages"][6]["status"] == "skipped" and not list(crate_dir().glob("*.crate"))
    assert len(cm.load_config()["autopilot_crates"]) == 1
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    cm.catch_up_crates()
    assert list(crate_dir().glob("*.crate")) and "autopilot_crates" not in cm.load_config()


def test_cancel_keeps_what_was_done_undoable(downloads, lib, monkeypatch):  # noqa: F811
    def stop(*a, **k):
        raise cm.OperationCancelled
    monkeypatch.setattr(cm, "remove_duplicates", stop)
    with pytest.raises(cm.OperationCancelled):
        cm.run_autopilot([str(downloads)])
    assert not cm.core._ASSUME_YES and list(lib.glob("*.mp3"))
    cm.undo_last_operation()
    assert not list(lib.glob("*.mp3"))


def test_undo_back_to_a_stage(downloads, lib):  # noqa: F811
    cm.run_autopilot([str(downloads)])
    cm.undo_last_operation(keep_stages=1)
    f = next(lib.glob("*.mp3"))
    assert not cm.read_serato_cues(f)
    assert [p["stage"] for p in cm._load_history()[0]["checkpoints"]] == ["Clean names"]
    cm.undo_last_operation()
    assert not list(lib.glob("*.mp3")) and not cm._load_history()


# ── tags until found ──

def test_other_spellings_heal_a_track(downloads, lib, offline, reports):  # noqa: F811
    for f in downloads.glob("*"):
        f.rename(downloads / "Tiësto feat. Someone - Red Lights.mp3")
    offline.known[("Tiësto", "Red Lights")] = {"genre": "House", "year": "2013"}
    made = cm.run_autopilot([str(downloads)])
    assert (made["healed"], made["failed"]) == (1, 0) and not cm.failed_tags()
    mf = mediafile.MediaFile(str(next(lib.glob("*.mp3"))))
    assert (mf.genre, mf.year, mf.artist) == ("House", 2013, "Tiësto feat. Someone")
    last = [d for k, d in reports if k == "autopilot_retry"][-1]
    assert last["tries"] >= 1 and last["left"] == 0


def test_what_stays_unknown_is_listed_and_can_be_retried(downloads, lib, offline):  # noqa: F811
    assert cm.run_autopilot([str(downloads)])["failed"] == 1
    listed = cm.failed_tags()
    assert listed[0]["missing"] == ["genre", "year"] and listed[0]["tries"] == 1
    cm.retry_failed()
    assert cm.failed_tags()[0]["tries"] == 2
    offline.known[("DJ Someone", "Big Tune")] = {"genre": "House", "year": "2020"}
    cm.retry_failed()
    assert cm.failed_tags() == []
    assert cm._load_history()[-1]["operation"] == "Retry missing tags"


def test_a_loose_spelling_needs_a_sure_answer(tmp_path, songs, offline):  # noqa: F811
    offline.known[("Someone", "Tune")] = {"genre": "House", "year": "1999", "confidence": 0.7}
    f = tmp_path / "x.mp3"
    shutil.copy(songs[".mp3"], f)
    assert cm.recover(f, ("Someone feat. X", "Tune", ""), ["genre", "year"]) is None


def test_remixer_gives_the_genre(lib, tmp_path, songs):  # noqa: F811
    with cm._db() as con:
        for i in range(3):
            con.execute("INSERT INTO tracks(path,artist,title,mix,genre) VALUES(?,?,?,?,?)",
                        (f"/x{i}", "Skrillex", f"t{i}", "", "Dubstep"))
    f = tmp_path / "x.mp3"
    shutil.copy(songs[".mp3"], f)
    got = cm.recover(f, ("Pop Star", "Hit", "Skrillex Remix"), ["genre"])
    assert got["genre"] == "Dubstep" and "Skrillex" in got["from"]["genre"]
    assert cm.remixer_of("Bob Sinclar's Club Edit") == "Bob Sinclar"
    assert cm.remixer_of("Extended Mix") == cm.remixer_of("Radio Edit") == ""


def test_google_limit_is_waited_out(tmp_path, lib, songs, offline, monkeypatch):  # noqa: F811
    f = lib / "DJ - Song.mp3"
    turns = []

    def recover(path, names, need, count=None):
        turns.append(1)
        if len(turns) == 1:
            cm._catalog_state["google_disabled"] = cm._catalog_state["google_quota"] = True
            return None
        return {"genre": "House", "year": "2001", "confidence": .9, "from": {"names": "G"}}
    monkeypatch.setattr(cm, "recover", recover)
    monkeypatch.setattr(cm, "QUOTA_WAITS", (0.1, 0.1))
    assert cm.heal_tags(lib, [f]) == {"tagged": 0, "healed": 1, "failed": 0}
    assert len(turns) == 2


def test_regional_genres_land_in_the_users_list(monkeypatch):
    assert cm.normalize_genre("3-Step") == "Amapiano"
    assert cm.normalize_genre("Afro Tech") == "Afro House"
    monkeypatch.setattr(cm, "get_genre_list", lambda: ["Baile Funk", "House"])
    assert cm.normalize_genre("Funk Carioca") == "Baile Funk"


def test_small_cover_gives_way_to_a_big_one(tmp_path, songs, monkeypatch):  # noqa: F811
    from io import BytesIO
    from PIL import Image

    def cover(n):
        b = BytesIO()
        Image.effect_noise((n, n), 90).convert("RGB").save(b, "JPEG")
        return b.getvalue()
    f = tmp_path / "A - B.mp3"
    shutil.copy(songs[".mp3"], f)
    mf = mediafile.MediaFile(str(f))
    mf.art = cover(200)
    mf.save()
    monkeypatch.setattr(cm, "fetch_art", lambda url, max_size=0: cover(int(url)))
    match = {"art_url": "300", "covers": [("300", "YouTube"), ("600", "YouTube Music")], "confidence": .9,
             "from": {"names": "YouTube", "art_url": "YouTube"}}
    assert cm._apply_tags(f, ("A", "B", ""), match, False, []) == "updated"
    assert cm.art_size(mediafile.MediaFile(str(f)).art) == 600


@pytest.mark.parametrize("name,want", [
    ("Artist - Title (Extended Mix)", ("Artist", "Title", "Extended Mix")),
    ("Blur - Song 22", ("Blur", "Song 22", "")),            # a clean name isn't "cleaned"
    ("124 - 8A - Artist - Title [Dirty]", ("Artist", "Title", "")),
    ("artist_-_title_(djpool.com)", ("Artist", "Title", "")),
])
def test_known_names(tmp_path, name, want):
    f = tmp_path / f"{name}.mp3"
    f.write_bytes(b"")
    assert cm.known_names([f])[str(f)] == want


def test_command_line(downloads, lib, capsys):  # noqa: F811
    cm.main([str(downloads), "--dry-run"])
    assert "7/7" in capsys.readouterr().out and not list(lib.glob("*.mp3"))
    cm.main([str(downloads), "--import-only"])
    assert list(lib.rglob("*.mp3"))
    with pytest.raises(SystemExit):
        cm.main(["/nowhere/at/all"])


def test_songs_are_listened_to_while_tags_are_searched(downloads, lib, offline, monkeypatch):  # noqa: F811
    offline.known[("DJ Someone", "Big Tune")] = {"genre": "House", "year": "2020"}
    heard = []
    real = cm.tracksense._analyze
    monkeypatch.setattr(cm.tracksense, "_analyze", lambda f, *a: heard.append(f.name) or real(f, *a))
    cm.run_autopilot([str(downloads)])
    ahead = cm.tracksense.ListenAhead()
    f = next(lib.glob("*.mp3"))
    ahead.add(f)
    ahead._pool.shutdown(wait=True)
    assert set(heard) == {f.name}                          # under its final name only
    ahead.close(now=True)
    ahead.add(f)                                           # stopped: takes nothing on
    assert ahead._stop.is_set()
