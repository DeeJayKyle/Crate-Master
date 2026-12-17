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
    for key in ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "DISCOGS_USER_TOKEN", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    import cratemate
    mod = importlib.reload(cratemate)
    for name in ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "DISCOGS_USER_TOKEN", "GEMINI_API_KEY"):
        monkeypatch.setattr(mod, name, "")
    for name in ("deezer_search", "spotify_lookup", "ytmusic_search", "discogs_lookup",
                 "musicbrainz_lookup", "spotify_search"):
        monkeypatch.setattr(mod, name, lambda *a, **k: None)
    monkeypatch.setattr(mod, "fetch_art", lambda *a, **k: None)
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
    monkeypatch.setattr(cm, "gemini_classify_genres", lambda t, hints=None: [None] * len(t))
    cm.ai_genre_tag(lib, organize=True)
    assert f.exists()
    assert mediafile.MediaFile(str(f)).genre == "Techno"


# ── Config / CLI ────────────────────────────────────────────────────────────

def test_config_roundtrip_unicode(cm, tmp_path):
    p = cm.set_library_dir(str(tmp_path / "Músic ♪"))
    assert cm.get_library_dir() == p


def test_api_keys_saved_and_cleared(cm):
    cm._save_api_keys({"SPOTIFY_CLIENT_SECRET": "abc123"})
    assert cm._read_env_file()["SPOTIFY_CLIENT_SECRET"] == "abc123"
    assert cm.SPOTIFY_CLIENT_SECRET == "abc123"
    cm._save_api_keys({"SPOTIFY_CLIENT_SECRET": ""})
    assert "SPOTIFY_CLIENT_SECRET" not in cm._read_env_file()
    assert cm.SPOTIFY_CLIENT_SECRET == ""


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


def test_fix_tags_writes_only_genre_and_year_and_undoes(cm, tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    f = make_mp3(lib / "mall grab - you thought (Extended Mix).mp3")
    mf = mediafile.MediaFile(str(f))
    mf.artist, mf.title, mf.genre, mf.album = "mall grab", "you thought (Extended Mix)", "Old", "Mine"
    mf.save()
    monkeypatch.setattr(cm, "deezer_search", lambda a, t: _src(
        "Deezer", genre="House", year="2019", album_name="Single", album_artist="Mall Grab",
        canonical_artist="Mall Grab", canonical_title="You Thought"))
    cm.fix_tags(lib)
    assert [p.name for p in cm.find_audio_files(lib)] == [f.name]   # never renamed
    mf = mediafile.MediaFile(str(f))
    assert (mf.artist, mf.genre, mf.year, mf.album) == ("mall grab", "House", 2019, "Mine")
    _undo(cm)
    mf = mediafile.MediaFile(str(f))
    assert (mf.genre, mf.year) == ("Old", 0) or (mf.genre, mf.year) == ("Old", None)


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
    cm._catalog_cache_put("deezer:a b", [{"trackName": "B", "artistName": "A", "x": 1}])
    cm.save_catalog_cache()
    monkeypatch.setattr(cm, "_catalog_cache", {})
    cm._catalog_disk.update(loaded=False, data={})
    assert cm._catalog_cache_get("deezer:a b") == [{"trackName": "B", "artistName": "A"}]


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
        "GEMINI_API_KEY=builtin-gemini-0123456789\nSPOTIFY_CLIENT_ID=builtin-id\n",
        encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setenv("CRATEMATE_CONFIG_DIR", str(tmp_path / "config"))
    for key in ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "DISCOGS_USER_TOKEN", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    import cratemate
    try:
        mod = importlib.reload(cratemate)
        assert mod.GEMINI_API_KEY == "builtin-gemini-0123456789"
        assert mod.SPOTIFY_CLIENT_ID == "builtin-id"
        assert mod._mask_key(mod.GEMINI_API_KEY) == "built in"

        # Saving another key must not copy the built-in ones into .env
        mod._save_api_keys({"SPOTIFY_CLIENT_SECRET": "mine"})
        env = (tmp_path / "config" / ".env").read_text(encoding="utf-8")
        assert "builtin" not in env and "SPOTIFY_CLIENT_SECRET=mine" in env

        # The user's own key wins; removing it falls back to the built-in one
        mod._save_api_keys({"GEMINI_API_KEY": "my-own-key"})
        assert mod.GEMINI_API_KEY == "my-own-key"
        mod._save_api_keys({"GEMINI_API_KEY": ""})
        assert mod.GEMINI_API_KEY == "builtin-gemini-0123456789"
        assert "GEMINI" not in (tmp_path / "config" / ".env").read_text(encoding="utf-8")
    finally:
        for key in ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "DISCOGS_USER_TOKEN", "GEMINI_API_KEY"):
            os.environ.pop(key, None)
        monkeypatch.undo()
        importlib.reload(cratemate)


# ── Tag sources: Deezer → Spotify → YouTube Music ───────────────────────────

class _Resp:
    def __init__(self, body, status=200):
        self._body, self.status_code = body, status

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def _src(source, **kw):
    base = {"source": source, "art_url": None, "genre": "", "album_name": "",
            "album_artist": "", "year": "", "canonical_artist": "Fisher",
            "canonical_title": "Losing It", "confidence": 0.95, "is_compilation": False}
    base.update(kw)
    return base


def test_deezer_lookup_reads_track_and_album(cm, monkeypatch):
    monkeypatch.setattr(cm, "DEEZER_MIN_DELAY", 0)
    urls = []

    def get(url, params=None, **kw):
        urls.append(url)
        if url.endswith("/search"):
            return _Resp({"data": [
                {"title": "Losing It", "artist": {"name": "Someone Else"},
                 "album": {"id": 9, "title": "Hits", "cover_xl": "http://dz/9.jpg"}},
                {"title": "Losing It (Extended Mix)", "artist": {"name": "FISHER"},
                 "album": {"id": 7, "title": "Losing It", "cover_xl": "http://dz/7.jpg"}},
            ]})
        assert url.endswith("/album/7")
        return _Resp({"release_date": "2018-07-13", "record_type": "single",
                      "artist": {"name": "FISHER"},
                      "genres": {"data": [{"name": "Dance"}, {"name": "Electro"}]}})

    monkeypatch.setattr(cm.requests, "get", get)
    m = cm._catalog_lookup("Deezer", cm._deezer_query, "Fisher", "Losing It",
                           details=lambda r: cm._deezer_album(r.get("albumId")))
    assert m["canonical_artist"] == "FISHER"           # the right artist won
    assert (m["album_name"], m["year"], m["genre"]) == ("Losing It", "2018", "Dance")
    assert m["art_url"] == "http://dz/7.jpg" and m["album_artist"] == "FISHER"
    n = len(urls)
    cm._catalog_lookup("Deezer", cm._deezer_query, "Fisher", "Losing It",
                       details=lambda r: cm._deezer_album(r.get("albumId")))
    assert len(urls) == n                               # second time: from the cache


def test_deezer_quota_errors_are_retried(cm, monkeypatch):
    monkeypatch.setattr(cm, "DEEZER_MIN_DELAY", 0)
    monkeypatch.setattr(cm.time, "sleep", lambda s: None)
    replies = [_Resp({"error": {"type": "Exception", "message": "Quota limit exceeded",
                                "code": 4}}),
               _Resp({"data": []})]
    monkeypatch.setattr(cm.requests, "get", lambda *a, **k: replies.pop(0))
    assert cm._deezer_get("search", {"q": "x"}) == {"data": []}


def test_spotify_lookup_reads_genre_from_the_artist(cm, monkeypatch):
    monkeypatch.setattr(cm, "spotify_token", lambda: "tok")

    def api_get(url, params=None, **kw):
        if url.endswith("/search"):
            return _Resp({"tracks": {"items": [{
                "name": "Losing It", "artists": [{"name": "FISHER", "id": "a1"}],
                "album": {"name": "Losing It", "album_type": "single",
                          "artists": [{"name": "FISHER"}], "release_date": "2018-07-13",
                          "images": [{"url": "http://sp/art"}]}}]}})
        assert url.endswith("/artists/a1")
        return _Resp({"genres": ["tech house", "house"]})

    monkeypatch.setattr(cm, "api_get", api_get)
    m = cm._catalog_lookup(
        "Spotify", cm._spotify_query, "Fisher", "Losing It",
        details=lambda r: {"primaryGenreName": cm._spotify_artist_genre(r.get("artistId"))})
    assert (m["genre"], m["year"], m["art_url"]) == ("Tech House", "2018", "http://sp/art")


def test_spotify_is_skipped_without_keys(cm, monkeypatch):
    monkeypatch.setattr(cm, "spotify_token", lambda: None)
    monkeypatch.setattr(cm, "api_get", lambda *a, **k: pytest.fail("called Spotify"))
    assert cm._spotify_query("Fisher", "Losing It") == []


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
    assert (m["canonical_artist"], m["year"]) == ("FISHER", "2018")
    assert m["art_url"] == "https://lh3/abc=w1000-h1000-l90-rj"
    assert m["genre"] == ""                             # YouTube Music has no genres


def test_unreachable_source_is_skipped_for_the_rest_of_the_run(cm, monkeypatch):
    monkeypatch.setattr(cm, "DEEZER_MIN_DELAY", 0)
    calls = []

    def down(*a, **k):
        calls.append(a)
        raise cm.requests.ConnectionError("offline")

    monkeypatch.setattr(cm.requests, "get", down)
    assert cm._deezer_query("A", "B") == [] and cm._deezer_query("C", "D") == []
    assert len(calls) == 1


def test_a_different_artist_with_the_same_title_is_rejected(cm):
    recs = [{"trackName": "Vortex", "artistName": "John Lead", "collectionName": "Vortex"}]
    assert cm._catalog_lookup("Deezer", lambda a, t: recs, "Leod", "Vortex") is None
    recs[0].update(artistName="Leon Seidel", trackName="Veiled Vortex")
    assert cm._catalog_lookup("Deezer", lambda a, t: recs, "Leod", "Vortex") is None
    recs[0].update(artistName="Tiësto", trackName="Vortex")      # spelling variant: fine
    assert cm._catalog_lookup("Deezer", lambda a, t: recs, "Tiesto", "Vortex")
    recs[0]["artistName"] = "LEOD"
    assert cm._catalog_lookup("Deezer", lambda a, t: recs, "Leod", "Vortex")["confidence"] == 1


def test_youtube_falls_back_to_official_videos(cm, monkeypatch):
    class FakeYT:
        def search(self, q, filter=None, limit=None):
            if filter == "songs":
                return []
            return [
                {"title": "Losing It", "artists": [{"name": "blanc"}],
                 "videoType": "MUSIC_VIDEO_TYPE_UGC", "thumbnails": [{"url": "u1", "width": 1}]},
                {"title": "Losing It", "artists": [{"name": "FISHER"}],
                 "videoType": "MUSIC_VIDEO_TYPE_OMV", "thumbnails": [{"url": "u2", "width": 1}]},
            ]

    monkeypatch.setitem(cm._catalog_state, "ytmusic_client", FakeYT())
    recs = cm._ytmusic_query("Fisher", "Losing It")
    assert [r["artistName"] for r in recs] == ["FISHER"]   # user uploads are ignored
    assert "artworkUrl" not in recs[0]                     # a video frame is not a cover


def test_discogs_names_the_release_and_never_renames(cm, monkeypatch):
    monkeypatch.setattr(cm, "DISCOGS_USER_TOKEN", "tok")
    seen = {}

    def api_get(url, params=None, headers=None, **kw):
        seen.update(params=params, auth=headers["Authorization"])
        return _Resp({"results": [
            {"title": "Various - Techno Bangers", "year": "2021", "genre": ["Electronic"],
             "style": ["Techno"], "format": ["Vinyl", "Compilation"], "cover_image": "c1"},
            {"title": "Leod (2) - Vortex", "year": "2022", "genre": ["Electronic"],
             "style": ["Tribal", "Techno"], "format": ["File", "MP3"], "cover_image": "c2"},
        ]})

    monkeypatch.setattr(cm, "api_get", api_get)
    m = cm._catalog_lookup("Discogs", cm._discogs_query, "Leod", "Vortex")
    assert seen["auth"] == "Discogs token=tok"
    assert seen["params"]["track"] == "Vortex" and seen["params"]["artist"] == "Leod"
    assert (m["canonical_artist"], m["genre"], m["year"], m["art_url"]) == (
        "Leod", "Tribal", "2022", "c2")             # "(2)" stripped, style beats genre
    assert m["canonical_title"] == ""                 # a release title never renames a track


def test_discogs_is_skipped_without_a_token(cm, monkeypatch):
    monkeypatch.setattr(cm, "api_get", lambda *a, **k: pytest.fail("called Discogs"))
    assert cm._discogs_query("Leod", "Vortex") == []


def test_musicbrainz_lookup(cm, monkeypatch):
    monkeypatch.setattr(cm, "MUSICBRAINZ_MIN_DELAY", 0)
    seen = {}

    def get(url, params=None, headers=None, **kw):
        seen.update(url=url, params=params, ua=headers["User-Agent"])
        return _Resp({"recordings": [{
            "title": "Vortex",
            "artist-credit": [{"name": "Leod", "joinphrase": " & "}, {"name": "Someone"}],
            "tags": [{"count": 1, "name": "techno"}, {"count": 3, "name": "tribal house"}],
            "releases": [
                {"id": "comp", "title": "Best Of 2022", "date": "2022-12-01", "status": "Official",
                 "release-group": {"primary-type": "Album", "secondary-types": ["Compilation"]}},
                {"id": "single", "title": "Vortex", "date": "2022-03-04", "status": "Official",
                 "release-group": {"primary-type": "Single"}},
            ]}]})

    monkeypatch.setattr(cm.requests, "get", get)
    m = cm._catalog_lookup("MusicBrainz", cm._musicbrainz_query, "Leod", "Vortex")
    assert seen["url"].endswith("/ws/2/recording") and seen["params"]["fmt"] == "json"
    assert "CrateMate" in seen["ua"]                   # MusicBrainz requires a real User-Agent
    assert 'recording:"Vortex"' in seen["params"]["query"]
    assert (m["canonical_artist"], m["album_name"], m["year"], m["genre"]) == (
        "Leod & Someone", "Vortex", "2022", "Tribal House")   # the single, not the compilation
    assert m["art_url"] == "https://coverartarchive.org/release/single/front-500"


def test_musicbrainz_busy_skips_lookups_then_stops_asking(cm, monkeypatch):
    monkeypatch.setattr(cm, "MUSICBRAINZ_MIN_DELAY", 0)
    monkeypatch.setattr(cm.time, "sleep", lambda s: None)
    calls = []
    monkeypatch.setattr(cm.requests, "get", lambda *a, **k: calls.append(1) or _Resp({}, 503))
    assert cm._musicbrainz_get("recording", {"query": "x"}) is None
    assert not cm._catalog_state.get("musicbrainz_disabled")   # one busy lookup: keep going
    cm._musicbrainz_get("recording", {"query": "y"})
    cm._musicbrainz_get("recording", {"query": "z"})
    assert cm._catalog_state.get("musicbrainz_disabled")       # three in a row: stop
    n = len(calls)
    cm._musicbrainz_get("recording", {"query": "w"})
    assert len(calls) == n


def test_musicbrainz_prefers_the_original_over_various_artists_releases(cm):
    various = {"id": "v", "title": "NRJ Music Awards 2018", "date": "2018-01-01",
               "status": "Official", "artist-credit": [{"name": "Various Artists"}],
               "release-group": {"primary-type": "Album"}}
    single = {"id": "s", "title": "Losing It", "date": "2018-07-13", "status": "Official",
              "release-group": {"primary-type": "Single"}}
    assert cm._mb_not_original(various) and not cm._mb_not_original(single)




# ── The race: the first source to answer tags the file ──────────────────────

def _racers(cm, monkeypatch, answers, order):
    """Stub every source. `order` is the order they finish in."""
    import threading
    gates = {n: threading.Event() for n in answers}
    finished = []

    def make(name):
        def search(a, t):
            gates[name].wait(5)
            finished.append(name)
            return answers[name]
        return search

    for fn, name in (("deezer_search", "Deezer"), ("spotify_lookup", "Spotify"),
                     ("ytmusic_search", "YouTube Music"), ("discogs_lookup", "Discogs"),
                     ("musicbrainz_lookup", "MusicBrainz")):
        answers.setdefault(name, None)
        gates.setdefault(name, threading.Event())
        monkeypatch.setattr(cm, fn, make(name))

    monkeypatch.setattr(cm, "tag_source_ready", lambda name: True)

    def release():
        import time
        for n in order:
            gates[n].set()
            time.sleep(0.05)
        for g in gates.values():
            g.set()
    threading.Thread(target=release, daemon=True).start()
    return finished


def test_first_source_to_answer_tags_the_file(cm, monkeypatch):
    finished = _racers(cm, monkeypatch, {
        "Deezer": _src("Deezer", genre="Dance", year="2018"),
        "MusicBrainz": _src("MusicBrainz", genre="Tech House", year="2018", art_url="caa"),
    }, order=["MusicBrainz", "Deezer"])
    m = cm.lookup_tags("Fisher", "Losing It")
    assert (m["genre"], m["from"]["genre"], m["from"]["names"]) == (
        "Tech House", "MusicBrainz", "MusicBrainz")
    assert m["art_url"] == "caa"
    assert finished[0] == "MusicBrainz"


def test_winner_is_the_first_with_both_genre_and_year(cm, monkeypatch):
    finished = _racers(cm, monkeypatch, {
        "MusicBrainz": _src("MusicBrainz", year="2023"),                 # first, year only
        "Deezer": _src("Deezer", genre="Dance", year="2023", art_url="dz"),
        "Discogs": _src("Discogs", genre="Techno", year="2023"),
    }, order=["MusicBrainz", "Deezer", "Discogs"])
    m = cm.lookup_tags("Anyma", "Eternity")
    assert (m["from"]["names"], m["genre"], m["year"], m["art_url"]) == (
        "Deezer", "Dance", "2023", "dz")
    assert "Discogs" not in finished                     # not waited for


def test_when_nobody_has_both_the_first_partial_answer_wins(cm, monkeypatch):
    _racers(cm, monkeypatch, {
        "Spotify": _src("Spotify", year="2017"),
        "Discogs": _src("Discogs", genre="Tribal"),
    }, order=["Spotify", "Discogs"])
    m = cm.lookup_tags("Leod", "Vortex")
    assert m["from"] == {"names": "Spotify", "year": "Spotify", "genre": "Discogs"}
    assert (m["genre"], m["year"]) == ("Tribal", "2017")


def test_source_stats_count_wins_and_answer_times(cm, monkeypatch):
    cm.reset_source_stats()
    _racers(cm, monkeypatch, {"Deezer": _src("Deezer", genre="House", year="2020")},
            order=["Deezer", "Spotify", "YouTube Music", "Discogs", "MusicBrainz"])
    cm.lookup_tags("A", "B")
    import time
    time.sleep(0.6)                                     # let the others finish
    rows = {r["source"]: r for r in cm.source_stats()}
    assert rows["Deezer"]["won"] == 1 and rows["Deezer"]["matched"] == 1
    assert rows["Deezer"]["avg_seconds"] is not None
    assert all(rows[n]["won"] == 0 for n in rows if n != "Deezer")
    reports = []
    monkeypatch.setattr(cm.HOOKS, "report", lambda kind, data: reports.append((kind, data)))
    cm.report_source_stats()
    assert reports[0][0] == "source_stats" and len(reports[0][1]["sources"]) == len(rows)


def test_sources_that_find_nothing_do_not_win(cm, monkeypatch):
    _racers(cm, monkeypatch, {"Discogs": _src("Discogs", genre="Techno")},
            order=["Deezer", "Spotify", "YouTube Music", "Discogs"])
    m = cm.lookup_tags("A", "B")
    assert (m["genre"], m["from"]["names"]) == ("Techno", "Discogs")
    _racers(cm, monkeypatch, {}, order=[])
    assert cm.lookup_tags("A", "B") is None


def test_switched_off_sources_are_not_asked(cm, monkeypatch):
    finished = _racers(cm, monkeypatch, {"Deezer": _src("Deezer", genre="House")},
                       order=["Deezer"])
    st = cm.set_tag_source_settings(disabled=["MusicBrainz", "Spotify", "Bogus"])
    assert st == {"disabled": ["MusicBrainz", "Spotify"]}
    cm.lookup_tags("A", "B")
    import time
    time.sleep(0.5)
    assert "MusicBrainz" not in finished and "Spotify" not in finished


def test_import_writes_only_genre_and_year_from_the_winner(cm, tmp_path, monkeypatch):
    reports = []
    monkeypatch.setattr(cm.HOOKS, "report", lambda kind, data: reports.append((kind, data)))
    _racers(cm, monkeypatch, {"Spotify": _src(
        "Spotify", canonical_artist="FISHER", genre="Tech House", year="2018",
        album_name="Losing It", album_artist="FISHER")}, order=["Spotify"])
    lib, src = tmp_path / "lib", tmp_path / "in"
    make_mp3(src / "fisher - losing it (Extended Mix).mp3")
    cm.process_folder(src, lib)
    files = cm.find_audio_files(lib)
    assert [f.name for f in files] == ["Fisher - Losing It (Extended Mix).mp3"]  # not renamed
    mf = mediafile.MediaFile(str(files[0]))
    assert (mf.genre, mf.year, mf.album) == ("Tech House", 2018, None)
    imp = [d for k, d in reports if k == "import_file"][-1]
    assert imp["sources"]["genre"] == "Spotify" and imp["sources"]["year"] == "Spotify"


def test_sources_without_keys_are_left_out(cm, monkeypatch):
    names = [n for n, _ in cm._active_tag_sources()]
    assert names == ["Deezer", "YouTube Music", "MusicBrainz"]   # no Spotify/Discogs keys
    monkeypatch.setattr(cm, "DISCOGS_USER_TOKEN", "tok")
    assert "Discogs" in [n for n, _ in cm._active_tag_sources()]
