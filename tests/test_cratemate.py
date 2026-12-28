"""Offline tests for CrateMate. Network lookups are stubbed out, and test MP3s
are generated in pure Python, so these run anywhere (incl. Windows CI)."""

import importlib
import json
import os
import sys
from pathlib import Path

import mediafile
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

MP3_FRAME = b"\xff\xfb\x90\x64" + b"\x00" * 413  # MPEG1 L3 128kbps 44.1kHz


def make_mp3(path: Path, title: str | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(MP3_FRAME * 40)
    if title:
        mf = mediafile.MediaFile(str(path))
        mf.title = title
        mf.save()
    return path


@pytest.fixture
def cm(tmp_path, monkeypatch):
    """Import cratemate with an isolated config dir and no network."""
    monkeypatch.setenv("CRATEMATE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    import cratemate
    mod = importlib.reload(cratemate)
    monkeypatch.setattr(mod, "GEMINI_API_KEY", "")
    for name in ("ytmusic_search", "youtube_search"):
        monkeypatch.setattr(mod, name, lambda *a, **k: None)
    mod._disable_colors()
    return mod


# ── Filename parsing ────────────────────────────────────────────────────────

@pytest.mark.parametrize("name, expected", [
    ("Artist - Title (Extended Mix).mp3", ("Artist", "Title", "Extended Mix")),
    ("01 - Artist - Title.flac", ("Artist", "Title", "")),
    ("01-mall_grab-you_thought-e55b3645.flac", ("Mall Grab", "You Thought", "")),
    ("Peggy Gou - 1+1=11 (Spray Remix) [FREE DOWNLOAD].mp3",
     ("Peggy Gou", "1+1=11", "Spray Remix")),
    ("green wide open.flac", ("", "Green Wide Open", "")),
])
def test_parse_filename(cm, name, expected):
    assert cm.parse_filename(name) == expected


def test_parse_library_filename(cm):
    assert cm.parse_library_filename("A - B (C Remix).mp3") == ("A", "B", "C Remix")
    assert cm.parse_library_filename("Just A Title.mp3") == ("", "Just A Title", "")


# ── Safe filenames ──────────────────────────────────────────────────────────

def test_safe_filename_strips_invalid_and_control_chars(cm):
    assert cm.safe_filename('a<b>c:"d|e?f*g\\h') == "abcdefgh"
    assert cm.safe_filename("AC/DC") == "AC, DC"
    assert cm.safe_filename("tab\there\x01") == "tab here"
    assert cm.safe_filename("trailing dots...") == "trailing dots"


def test_safe_filename_truncates(cm):
    assert len(cm.safe_filename("x" * 500)) <= cm.SAFE_NAME_MAX


def test_safe_component_avoids_windows_device_names(cm):
    assert cm.safe_component("CON") == "_CON"
    assert cm.safe_component("nul") == "_nul"
    assert cm.safe_component("Techno") == "Techno"
    # artist names are name *parts*, never renamed
    assert cm.safe_filename("Aux") == "Aux"


def test_clean_path_input(cm):
    assert cm._clean_path_input('  "C:\\Music\\My Downloads"  ') == "C:\\Music\\My Downloads"
    assert cm._clean_path_input("'/tmp/x'") == "/tmp/x"


# ── Duplicate detection keys ────────────────────────────────────────────────

@pytest.mark.parametrize("mix, key", [
    ("", ""), ("Original Mix", ""), ("Extended", ""), ("Radio Edit", ""),
    ("Club Mix", ""), ("Remastered 2012", ""),
    ("Skrillex Remix", "skrillex remix"), ("VIP", "vip"), ("Acapella", "acapella"),
])
def test_dedup_remix_key(cm, mix, key):
    assert cm._dedup_remix_key(mix) == key


def _dupe_setup(cm, lib, names, monkeypatch):
    for n in names:
        make_mp3(lib / n)
    monkeypatch.setattr(cm, "_ASSUME_YES", True)
    cm.remove_duplicates(lib)
    return sorted(p.name for p in cm.find_audio_files(lib))


def test_remove_dupes_keeps_distinct_remixes(cm, tmp_path, monkeypatch):
    left = _dupe_setup(cm, tmp_path / "lib", [
        "Artist - Song (Original Mix).mp3",
        "Artist - Song (Skrillex Remix).mp3",
        "Artist - Song (Acapella).mp3",
    ], monkeypatch)
    assert len(left) == 3


def test_remove_dupes_numbered_parts_not_fuzzy_matched(cm, tmp_path, monkeypatch):
    left = _dupe_setup(cm, tmp_path / "lib", [
        "Deadmau5 - Strobe Part 1.mp3", "Deadmau5 - Strobe Part 2.mp3",
    ], monkeypatch)
    assert len(left) == 2


def test_remove_dupes_removes_generic_versions(cm, tmp_path, monkeypatch):
    left = _dupe_setup(cm, tmp_path / "lib", [
        "Artist - Song (Original Mix).mp3", "Artist - Song (Extended Mix).mp3",
    ], monkeypatch)
    assert len(left) == 1


def test_remove_dupes_requires_confirmation(cm, tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    make_mp3(lib / "A - Song.mp3")
    make_mp3(lib / "A - Song (Original Mix).mp3")
    monkeypatch.setattr("builtins.input", lambda *_: "no")
    cm.remove_duplicates(lib)
    assert len(list(lib.glob("*.mp3"))) == 2


# ── Clean source folder ─────────────────────────────────────────────────────

def test_clean_source_never_deletes_library_inside_source(cm, tmp_path, monkeypatch):
    src = tmp_path / "Music"
    lib = src / "DJ_Library"
    in_lib = make_mp3(lib / "Artist - Song (Original Mix).mp3")
    other_remix = make_mp3(src / "Artist - Song (Bob Remix).mp3")
    same_track = make_mp3(src / "Artist - Song (Original Mix).mp3")
    monkeypatch.setattr(cm, "_ASSUME_YES", True)
    cm.clean_source_folder(src, lib)
    assert in_lib.exists(), "library file must never be deleted"
    assert other_remix.exists(), "a remix that isn't in the library must be kept"
    assert not same_track.exists(), "a true copy should be cleaned up"


def test_clean_source_refuses_source_inside_library(cm, tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    f = make_mp3(lib / "sub" / "A - B.mp3")
    monkeypatch.setattr(cm, "_ASSUME_YES", True)
    cm.clean_source_folder(lib / "sub", lib)
    assert f.exists()


# ── Import + undo ───────────────────────────────────────────────────────────

def test_import_copies_tags_skips_junk_and_undoes(cm, tmp_path):
    src = tmp_path / "downloads"
    lib = tmp_path / "lib"
    orig = make_mp3(src / "01 - mall_grab - you_thought (Extended Mix).mp3")
    make_mp3(src / "._mall_grab - you_thought.mp3")  # AppleDouble junk
    cm.process_folder(src, lib)

    out = lib / "Mall Grab - You Thought (Extended Mix).mp3"
    assert out.exists() and orig.exists()
    assert len(list(lib.rglob("*.mp3"))) == 1
    mf = mediafile.MediaFile(str(out))
    assert mf.artist == "Mall Grab"
    assert mf.title == "You Thought (Extended Mix)"

    undo = json.loads(cm.UNDO_FILE.read_text(encoding="utf-8"))["history"][-1]
    assert undo["operation"] == "Import" and len(undo["actions"]) == 1

    cm._ASSUME_YES = True
    try:
        cm.undo_last_operation()
    finally:
        cm._ASSUME_YES = False
    assert not out.exists() and orig.exists()


def test_import_keeps_existing_artwork_when_no_new_art(cm, tmp_path):
    src = tmp_path / "in"
    f = make_mp3(src / "A - B.mp3")
    mf = mediafile.MediaFile(str(f))
    art = b"\xff\xd8\xff\xe0" + b"0" * 9000
    mf.art = art
    mf.save()
    cm.process_folder(src, tmp_path / "lib")
    assert mediafile.MediaFile(str(tmp_path / "lib" / "A - B.mp3")).art == art


def test_import_into_library_inside_source_does_not_recurse(cm, tmp_path):
    src = tmp_path / "Music"
    lib = src / "Lib"
    make_mp3(lib / "X - Y.mp3")
    make_mp3(src / "A - B.mp3")
    cm.process_folder(src, lib)
    assert sorted(p.name for p in lib.rglob("*.mp3")) == ["A - B.mp3", "X - Y.mp3"]


def test_safe_rename_case_only(cm, tmp_path):
    f = make_mp3(tmp_path / "dj x - song.mp3")
    new = cm._safe_rename(f, "DJ X - Song.mp3")
    assert new is not None and new.name == "DJ X - Song.mp3"
    assert [p.name for p in tmp_path.iterdir()] == ["DJ X - Song.mp3"]


# ── AI genres ───────────────────────────────────────────────────────────────

def test_ai_genres_failed_batches_change_nothing(cm, tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    f = make_mp3(lib / "A - B.mp3")
    mf = mediafile.MediaFile(str(f))
    mf.genre = "Techno"
    mf.save()
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "x")
    monkeypatch.setattr(cm.waterfall, "ask_gemini", lambda songs: (_ for _ in ()).throw(cm.Unanswered("down")))
    cm.ai_genre_tag(lib, organize=True)
    assert f.exists()
    assert mediafile.MediaFile(str(f)).genre == "Techno"


# ── Config / CLI ────────────────────────────────────────────────────────────

def test_config_roundtrip_unicode(cm, tmp_path):
    p = cm.set_library_dir(str(tmp_path / "Músic ♪"))
    assert cm.get_library_dir() == p


def test_api_keys_saved_and_cleared(cm):
    cm._save_api_keys({"GEMINI_API_KEY": "abc123"})
    assert cm._read_env_file()["GEMINI_API_KEY"] == "abc123"
    assert cm.GEMINI_API_KEY == "abc123"
    cm._save_api_keys({"GEMINI_API_KEY": ""})
    assert "GEMINI_API_KEY" not in cm._read_env_file()
    assert cm.GEMINI_API_KEY == ""


def test_cli_version(cm, capsys):
    with pytest.raises(SystemExit) as e:
        cm.main(["--version"])
    assert e.value.code == 0
    assert cm.VERSION in capsys.readouterr().out


def test_cli_rejects_conflicting_operations(cm):
    with pytest.raises(SystemExit) as e:
        cm.main(["--fix-tags", "--remove-dupes"])
    assert e.value.code == 2


def test_cli_rejects_orphan_option(cm):
    with pytest.raises(SystemExit):
        cm.main(["--organize"])


def test_menu_quits_on_eof(cm, monkeypatch, capsys, tmp_path):
    cm.set_library_dir(str(tmp_path / "lib"))
    monkeypatch.setattr("builtins.input", lambda *_: (_ for _ in ()).throw(EOFError))
    cm.main([])
    assert "See you next session" in capsys.readouterr().out


# ── Trash, undo history, tag undo ───────────────────────────────────────────

def _undo(cm):
    cm._ASSUME_YES = True
    try:
        cm.undo_last_operation()
    finally:
        cm._ASSUME_YES = False


def test_remove_dupes_goes_to_trash_and_undo_restores(cm, tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    keep = make_mp3(lib / "sub" / "A - Song (Original Mix).mp3")  # organized copy wins
    dupe = make_mp3(lib / "A - Song (Extended Mix).mp3")
    monkeypatch.setattr(cm, "_ASSUME_YES", True)
    cm.remove_duplicates(lib)
    assert not dupe.exists() and keep.exists()
    trashed = list((lib / cm.TRASH_DIRNAME).rglob("*.mp3"))
    assert len(trashed) == 1
    assert cm.find_audio_files(lib) == [keep]  # trash is not part of the library
    _undo(cm)
    assert dupe.exists()


def test_clean_source_undo_restores(cm, tmp_path, monkeypatch):
    lib, src = tmp_path / "lib", tmp_path / "dl"
    make_mp3(lib / "A - B.mp3")
    f = make_mp3(src / "A - B.mp3")
    monkeypatch.setattr(cm, "_ASSUME_YES", True)
    cm.clean_source_folder(src, lib)
    assert not f.exists()
    _undo(cm)
    assert f.exists()


def test_empty_trash(cm, tmp_path, monkeypatch):
    lib, src = tmp_path / "lib", tmp_path / "dl"
    make_mp3(lib / "A - B.mp3")
    make_mp3(lib / "A - B (Original Mix).mp3")
    make_mp3(src / "A - B.mp3")
    monkeypatch.setattr(cm, "_ASSUME_YES", True)
    cm.remove_duplicates(lib)
    cm.clean_source_folder(src, lib)
    assert (lib / cm.TRASH_DIRNAME).exists() and (src / cm.TRASH_DIRNAME).exists()
    cm.empty_trash(lib)
    assert not (lib / cm.TRASH_DIRNAME).exists()
    assert not (src / cm.TRASH_DIRNAME).exists()


def test_undo_history_is_multi_step(cm, tmp_path):
    for n in range(3):
        src = make_mp3(tmp_path / f"in{n}" / f"A - Track {n}.mp3")
        cm.process_folder(src.parent, tmp_path / "lib")
    assert len(cm._load_history()) == 3
    _undo(cm)
    _undo(cm)
    left = sorted(p.name for p in cm.find_audio_files(tmp_path / "lib"))
    assert left == ["A - Track 0.mp3"]
    assert len(cm._load_history()) == 1


def test_operation_that_changes_nothing_adds_no_history(cm, tmp_path):
    src = make_mp3(tmp_path / "in" / "A - B.mp3")
    cm.process_folder(src.parent, tmp_path / "lib")
    cm.process_folder(src.parent, tmp_path / "lib")  # all "already exists"
    assert len(cm._load_history()) == 1


def test_legacy_single_entry_undo_file_still_works(cm, tmp_path):
    copy = make_mp3(tmp_path / "lib" / "X - Y.mp3")
    cm.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    cm.UNDO_FILE.write_text(json.dumps({"operation": "Old", "timestamp": "",
        "actions": [{"type": "copy", "src": "x", "dest": str(copy)}]}), encoding="utf-8")
    _undo(cm)
    assert not copy.exists()


def test_fix_tags_writes_genre_and_year_and_nothing_else(cm, tmp_path, monkeypatch):
    f = make_mp3(tmp_path / "lib" / "mall grab - you thought (Extended Mix).mp3")
    mine = {"artist": "mall grab", "title": "you thought (Extended Mix)", "album": "Mine", "bpm": 124,
            "art": b"\xff\xd8\xff\xe0 my cover"}
    mf = mediafile.MediaFile(str(f))
    mf.update({**mine, "genre": "Old"})
    mf.save()
    monkeypatch.setattr(cm.requests, "get", lambda *a, **k: pytest.fail("something was downloaded"))
    monkeypatch.setattr(cm, "youtube_search", lambda a, t: _src(
        "YouTube", genre="House", year="2019", canonical_artist="Mall Grab", canonical_title="You Thought",
        art_url="https://x/cover.jpg", album_name="Theirs", mood="Chill"))
    cm.fix_tags(f.parent)
    assert cm.find_audio_files(f.parent) == [f]             # not renamed
    mf = mediafile.MediaFile(str(f))
    assert (mf.genre, mf.year) == ("Australian House", 2019)
    assert {k: getattr(mf, k) for k in mine} == mine
    _undo(cm)
    mf = mediafile.MediaFile(str(f))
    assert mf.genre == "Old" and mf.year in (0, None)


@pytest.mark.skipif(__import__("shutil").which("ffmpeg") is None, reason="needs ffmpeg")
def test_convert_flac_keeps_original_in_trash_and_undoes(cm, tmp_path):
    import subprocess
    lib = tmp_path / "lib"
    lib.mkdir()
    flac = lib / "A - B.flac"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=1", str(flac)], check=True)
    cm.batch_convert_flac(lib)
    assert not flac.exists() and (lib / "A - B.mp3").exists()
    _undo(cm)
    assert flac.exists() and not (lib / "A - B.mp3").exists()


# ── Speed / paths ───────────────────────────────────────────────────────────

def test_import_skips_existing_before_online_lookup(cm, tmp_path, monkeypatch):
    lib, src = tmp_path / "lib", tmp_path / "in"
    make_mp3(lib / "A - B.mp3")
    make_mp3(src / "A - B.mp3")
    calls = []
    monkeypatch.setattr(cm, "lookup_tags", lambda *a, **k: calls.append(a))
    cm.process_folder(src, lib)
    assert calls == []


def test_long_names_fit_windows_path_limit(cm, tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "IS_WINDOWS", True)
    # a folder path of ~150 chars, whatever the temp dir's own length is
    deep = tmp_path / ("d" * max(1, 150 - len(str(tmp_path.resolve())) - 1))
    assert len(str(deep.resolve())) <= 151
    name = cm._library_filename("Artist", "T" * 150, "Some Remix", ".mp3", deep)
    assert len(str(deep.resolve() / name)) <= cm.WINDOWS_PATH_BUDGET
    assert name.startswith("Artist - TTTT") and name.endswith(".mp3")


def test_catalog_results_cached_on_disk(cm, monkeypatch):
    monkeypatch.setattr(cm, "_catalog_cache", {})
    cm._catalog_cache_put("youtube:a b", [{"trackName": "B", "artistName": "A", "x": 1}])
    cm.save_catalog_cache()
    monkeypatch.setattr(cm, "_catalog_cache", {})
    cm.catalog().close()
    assert cm._catalog_cache_get("youtube:a b") == [{"trackName": "B", "artistName": "A"}]


def test_json_cache_moves_to_the_database(cm):
    old = cm.CONFIG_DIR / "catalog_cache.json"
    old.parent.mkdir(parents=True, exist_ok=True)
    now = int(cm.time.time())
    old.write_text(json.dumps({"youtube:a b": {"t": now, "r": [{"trackName": "B"}]},
                               "tracksense:1:x": {"t": 1, "ts": {"bpm": 124}}, "junk": 5}))
    assert cm._catalog_cache_get("youtube:a b") == [{"trackName": "B"}]
    assert cm.catalog().get("tracksense:1:x")["ts"] == {"bpm": 124}
    assert "junk" not in cm.catalog()
    assert not old.exists() and old.with_suffix(".json.bak").exists()
    assert cm.catalog().run("PRAGMA journal_mode") == [("wal",)]


def test_broken_cache_file_is_not_fatal(cm):
    cm.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    (cm.CONFIG_DIR / "catalog.db").write_bytes(b"not a database" * 100)
    assert cm._catalog_cache_get("youtube:a b") is None
    cm._catalog_cache_put("youtube:a b", [{"trackName": "B"}])
    cm.save_catalog_cache()


def test_empty_trash_drops_undo_steps_that_need_it(cm, tmp_path, monkeypatch):
    lib, src = tmp_path / "lib", tmp_path / "in"
    make_mp3(src / "A - B.mp3")
    cm.process_folder(src, lib)                       # undo step 1: import
    make_mp3(lib / "A - B (Original Mix).mp3")
    monkeypatch.setattr(cm, "_ASSUME_YES", True)
    cm.remove_duplicates(lib)                         # undo step 2: trash
    cm.empty_trash(lib)
    history = cm._load_history()
    assert [e["operation"] for e in history] == ["Import"]


# ── Built-in (release) API keys ─────────────────────────────────────────────

def test_builtin_keys_are_defaults_never_saved(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "cratemate_defaults.env").write_text(
        "GEMINI_API_KEY=builtin-gemini-0123456789\n",
        encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setenv("CRATEMATE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    import cratemate
    try:
        mod = importlib.reload(cratemate)
        assert mod.GEMINI_API_KEY == "builtin-gemini-0123456789"
        assert mod._mask_key(mod.GEMINI_API_KEY) == "built in"

        # The user's own key wins; removing it falls back to the built-in one
        mod._save_api_keys({"GEMINI_API_KEY": "my-own-key"})
        assert mod.GEMINI_API_KEY == "my-own-key"
        assert "builtin" not in (tmp_path / "config" / ".env").read_text(encoding="utf-8")
        mod._save_api_keys({"GEMINI_API_KEY": ""})
        assert mod.GEMINI_API_KEY == "builtin-gemini-0123456789"
        assert "GEMINI" not in (tmp_path / "config" / ".env").read_text(encoding="utf-8")
    finally:
        os.environ.pop("GEMINI_API_KEY", None)
        monkeypatch.undo()
        importlib.reload(cratemate)


# ── Tag sources: YouTube Music and YouTube (all of them together: test_waterfall.py) ──

def _src(source, **kw):
    base = {"source": source, "genre": "", "year": "", "canonical_artist": "", "canonical_title": "",
            "confidence": 1.0}
    base.update(kw)
    return base


def test_youtube_music_lookup(cm, monkeypatch):
    class FakeYT:
        def search(self, q, filter=None, limit=None):
            assert filter == "songs"
            return [{"title": "Losing It", "artists": [{"name": "FISHER", "id": "x"}],
                     "album": {"name": "Losing It", "id": "MPREb_1"}, "year": None,
                     "thumbnails": [{"url": "https://lh3/abc=w60-h60-l90-rj", "width": 60},
                                    {"url": "https://lh3/abc=w120-h120-l90-rj", "width": 120}]}]

        def get_album(self, browse_id):
            assert browse_id == "MPREb_1"
            return {"year": "2018"}

    monkeypatch.setitem(cm._catalog_state, "ytmusic_client", FakeYT())
    m = cm._catalog_lookup(
        "YouTube Music", cm._ytmusic_query, "Fisher", "Losing It",
        details=lambda r: {"releaseDate": cm._ytmusic_album_year(r.get("albumId"))})
    assert (m["canonical_artist"], m["canonical_title"], m["year"]) == ("FISHER", "Losing It", "2018")
    assert m["genre"] == ""                             # YouTube Music has no genres


class _FakeVideos:
    def __init__(self, videos, songs):
        self.videos, self.songs = videos, songs

    def search(self, q, filter=None, limit=None):
        assert filter == "videos"
        return self.videos

    def get_song(self, vid):
        return self.songs[vid]


def _song(tags=(), desc="", published="2016-05-07T14:00:21-07:00"):
    return {"videoDetails": {"shortDescription": desc},
            "microformat": {"microformatDataRenderer": {"tags": list(tags),
                                                        "publishDate": published}}}


def test_youtube_reads_genre_from_video_tags(cm, monkeypatch):
    yt = _FakeVideos(
        [{"title": "Ben Klock - Subzero", "videoId": "u1", "artists": [{"name": "Save Techno"}],
          "videoType": "MUSIC_VIDEO_TYPE_UGC"},
         {"title": "Funny cat", "videoId": "u2", "artists": [{"name": "x"}],
          "videoType": "MUSIC_VIDEO_TYPE_UGC"}],
        {"u1": _song(["ben klock", "subzero", "techno", "vinyl", "minimal techno",
                      "techno"])})
    monkeypatch.setitem(cm._catalog_state, "ytmusic_client", yt)
    m = cm._catalog_lookup("YouTube", cm._youtube_query, "Ben Klock", "Subzero",
                           details=cm._youtube_details)
    assert m["genre"] == "Techno"
    assert m["year"] == ""                    # an upload's date isn't the release year
    assert m["canonical_artist"] == m["canonical_title"] == ""   # uploads never rename


def test_youtube_official_video_gives_names_and_year(cm, monkeypatch):
    yt = _FakeVideos(
        [{"title": "Losing It (Official Video)", "videoId": "o1",
          "artists": [{"name": "FISHER"}], "videoType": "MUSIC_VIDEO_TYPE_OMV"},
         {"title": "Fisher - Losing It", "videoId": "u1", "artists": [{"name": "fan"}],
          "videoType": "MUSIC_VIDEO_TYPE_UGC"}],
        {"o1": _song(["FISHER"], published="2018-07-13T00:00:00-07:00"),
         "u1": _song(["tech house", "fisher"])})
    monkeypatch.setitem(cm._catalog_state, "ytmusic_client", yt)
    m = cm._catalog_lookup("YouTube", cm._youtube_query, "Fisher", "Losing It",
                           details=cm._youtube_details)
    assert (m["canonical_artist"], m["canonical_title"]) == ("FISHER", "Losing It")
    assert m["year"] == "2018"
    assert m["genre"] == "Tech House"          # from another video of the same track


@pytest.mark.parametrize("tags, genre", [
    (["dnb", "drum and bass", "liquid"], "Drum & Bass"),
    (["house", "tech house"], "Tech House"),
    (["best tech house 2024", "tech house mix"], "Tech House"),
    (["techno", "minimal", "techno"], "Techno"),
    (["deep-house", "deep_house", "house music"], "Deep House"),
    (["joshua baraka", "afrobeats", "afro pop", "naija"], "Afrobeats"),
    (["vlog", "funny"], ""),
    (["housewarming party"], ""),
])
def test_genre_from_youtube_tags(cm, tags, genre):
    assert cm.genre_from_words(tags) == genre


def test_unreachable_youtube_is_skipped_for_the_rest_of_the_run(cm, monkeypatch):
    calls = []

    class Down:
        def search(self, *a, **k):
            calls.append(a)
            raise cm.requests.ConnectionError("offline")

    monkeypatch.setitem(cm._catalog_state, "ytmusic_client", Down())
    assert cm._ytmusic_query("A", "B") == []
    assert cm._youtube_query("C", "D") == [] and cm._ytmusic_query("E", "F") == []
    assert len(calls) == 1


def test_a_different_artist_with_the_same_title_is_rejected(cm):
    recs = [{"trackName": "Vortex", "artistName": "John Lead", "collectionName": "Vortex"}]
    assert cm._catalog_lookup("YouTube", lambda a, t: recs, "Leod", "Vortex") is None
    recs[0].update(artistName="Leon Seidel", trackName="Veiled Vortex")
    assert cm._catalog_lookup("YouTube", lambda a, t: recs, "Leod", "Vortex") is None
    recs[0].update(artistName="Tiësto", trackName="Vortex")      # spelling variant: fine
    assert cm._catalog_lookup("YouTube", lambda a, t: recs, "Tiesto", "Vortex")
    recs[0]["artistName"] = "LEOD"
    assert cm._catalog_lookup("YouTube", lambda a, t: recs, "Leod", "Vortex")["confidence"] == 1


def test_import_writes_genre_and_year_and_nothing_else(cm, tmp_path, monkeypatch):
    reports = []
    monkeypatch.setattr(cm.HOOKS, "report", lambda kind, data: reports.append((kind, data)))
    monkeypatch.setattr(cm, "youtube_search", lambda a, t: _src(
        "YouTube", canonical_artist="FISHER", canonical_title="Losing It", genre="Tech House", year="2018"))
    lib, src = tmp_path / "lib", tmp_path / "in"
    make_mp3(src / "fisher - losing it (Extended Mix).mp3")
    cm.process_folder(src, lib)
    files = cm.find_audio_files(lib)
    assert [f.name for f in files] == ["Fisher - Losing It (Extended Mix).mp3"]   # the file's own name
    mf = mediafile.MediaFile(str(files[0]))
    assert (mf.artist, mf.title, mf.genre, mf.year, mf.album, mf.art) == (
        "Fisher", "Losing It (Extended Mix)", "Australian Tech House", 2018, None, None)
    imp = [d for k, d in reports if k == "import_file"][-1]
    assert imp["sources"]["genre"] == "YouTube"


def test_files_already_in_the_library_cost_no_lookup(cm, tmp_path, monkeypatch):
    lib, src = tmp_path / "lib", tmp_path / "in"
    make_mp3(lib / "A - Old.mp3")
    for name in ("A - Old.mp3", "A - New 1.mp3", "A - New 2.mp3"):
        make_mp3(src / name)
    asked = []
    monkeypatch.setattr(cm, "youtube_search", lambda a, t: asked.append(t))
    cm.process_folder(src, lib)
    assert "Old" not in asked and {"New 1", "New 2"} <= set(asked)


@pytest.mark.parametrize("raw, genre", [
    ("Afrobeats / Afro-Pop", "Afrobeats"),
    ("tech house", "Tech House"),
    ("Melodic Techno", "Techno"),
    ("DnB", "Drum & Bass"),
    ("Polka", ""),
])
def test_genres_always_come_from_the_list(cm, raw, genre):
    assert cm.normalize_genre(raw) == genre


def test_custom_genre_list(cm, monkeypatch):
    assert cm.get_genre_settings() == {"list": cm.DEFAULT_GENRES, "default": True}
    st = cm.set_genre_list(["Amapiano", "Gqom", "Techno", "Techno", " "])
    assert st == {"list": ["Amapiano", "Gqom", "Techno"], "default": False}
    assert cm.normalize_genre("Tech House") == ""            # not on my list
    assert cm.normalize_genre("Minimal Techno") == "Techno"
    assert cm.genre_from_words(["amapiano", "log drum"]) == "Amapiano"
    assert cm.genre_names() == "Amapiano, Gqom, Techno"           # what Gemini may choose from
    assert cm.set_genre_list([])["default"] is True             # reset


@pytest.mark.parametrize("name, expected", [
    ("124 - 8A - Artist - Title [https://pool.com].mp3", ("Artist", "Title", "")),
    ("8A - 124 - Artist - Title (Extended Mix) [Clean].mp3", ("Artist", "Title", "Extended Mix, Clean")),
    ("03 - 128 - 5B - Fisher - Losing It [Promo] www.djpool.net.mp3", ("Fisher", "Losing It", "")),
    ("Artist - Title [Extended].mp3", ("Artist", "Title", "Extended")),
    ("Drake - Hotline Bling (Dirty) [Intro].mp3", ("Drake", "Hotline Bling", "Dirty Intro")),
    ("50 Cent - In Da Club (Clean).mp3", ("50 Cent", "In Da Club", "Clean")),
    ("01 50 Cent - In Da Club.mp3", ("50 Cent", "In Da Club", "")),
    ("U2 - One.mp3", ("U2", "One", "")),
    ("112 - Peaches & Cream.mp3", ("112", "Peaches & Cream", "")),
    ("Will.i.am - Scream.mp3", ("Will.i.am", "Scream", "")),
    ("12 - Artist - Title.mp3", ("Artist", "Title", "")),
])
def test_names_without_pool_marks(cm, name, expected):
    assert cm.parse_filename(name) == expected


def test_files_are_looked_up_ahead_several_at_once(cm, tmp_path, monkeypatch):
    import threading
    import time
    lock, now, peak = threading.Lock(), [0], [0]

    def slow(artist, title):
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
        time.sleep(0.1)
        with lock:
            now[0] -= 1
        return None
    monkeypatch.setattr(cm, "ytmusic_search", slow)
    for i in range(9):
        make_mp3(tmp_path / "in" / f"Artist {i} - Song {i}.mp3")
    cm.process_folder(tmp_path / "in", tmp_path / "lib")
    assert len(list((tmp_path / "lib").glob("*.mp3"))) == 9 and peak[0] >= 5
