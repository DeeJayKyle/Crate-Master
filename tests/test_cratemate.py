"""Offline tests for CrateMate. Network lookups are stubbed out, and test MP3s
are generated in pure Python, so these run anywhere (incl. Windows CI)."""

import importlib
import json
import os
import re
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
    for name in ("google_search", "google_search_deep", "ytmusic_search", "youtube_search"):
        monkeypatch.setattr(mod, name, lambda *a, **k: None)
    monkeypatch.setattr(mod, "GOOGLE_RETRY_WAITS", (0, 0, 0))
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


def test_fix_tags_writes_genre_year_artist_title_renames_and_undoes(cm, tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    f = make_mp3(lib / "mall grab - you thought (Extended Mix).mp3")
    mf = mediafile.MediaFile(str(f))
    mf.artist, mf.title, mf.genre, mf.album = "mall grab", "you thought (Extended Mix)", "Old", "Mine"
    mf.bpm = 124
    mf.save()
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    monkeypatch.setattr(cm, "prefetch_google", lambda pairs: None)
    monkeypatch.setattr(cm, "google_search", lambda a, t: _src(
        "Google Search", genre="House", year="2019",
        canonical_artist="Mall Grab", canonical_title="You Thought"))
    cm.fix_tags(lib)
    new = lib / "Mall Grab - You Thought (Extended Mix).mp3"
    assert [p.name for p in cm.find_audio_files(lib)] == [new.name]   # mix kept
    mf = mediafile.MediaFile(str(new))
    assert (mf.artist, mf.title, mf.genre, mf.year) == (
        "Mall Grab", "You Thought (Extended Mix)", "Australian House", 2019)
    assert (mf.album, mf.bpm) == ("Mine", 124)              # album and BPM untouched
    _undo(cm)
    mf = mediafile.MediaFile(str(f))
    assert (mf.artist, mf.genre) == ("mall grab", "Old")
    assert mf.year in (0, None)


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
        assert "Google Search" in [n for n, _ in mod._active_tag_sources()]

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


# ── Tag sources: Google Search (AI) → YouTube Music → YouTube ───────────────

class _Resp:
    def __init__(self, body, status=200):
        self._body, self.status_code = body, status

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            err = cm_requests().exceptions.HTTPError(str(self.status_code))
            err.response = self
            raise err


def cm_requests():
    import requests
    return requests


def _src(source, **kw):
    base = {"source": source, "art_url": None, "genre": "", "album_name": "",
            "album_artist": "", "year": "", "canonical_artist": "", "canonical_title": "",
            "confidence": 1.0, "is_compilation": False}
    base.update(kw)
    return base


def _gemini_answer(text, grounded=True):
    cand = {"content": {"parts": [{"text": text}]}}
    if grounded:
        cand["groundingMetadata"] = {"webSearchQueries": ["joshua baraka yoyo"],
                                     "groundingChunks": [{"web": {"uri": "https://x"}}]}
    return {"candidates": [cand]}


def test_google_search_reads_genre_year_artist_and_title(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    sent = {}

    def post(url, headers=None, json=None, timeout=None):
        sent.update(url=url, body=json, headers=headers)
        return _Resp(_gemini_answer(
            'Here you go:\n```json\n{"found": true, "artist": "Joshua Baraka", "title": "YoYo",'
            ' "genre": "Afrobeats", "year": "2026"}\n```'))

    monkeypatch.setattr(cm.requests, "post", post)
    m = cm._catalog_lookup("Google Search", cm._google_query, "joshua baraka", "yoyo")
    assert (m["canonical_artist"], m["canonical_title"], m["genre"], m["year"]) == (
        "Joshua Baraka", "YoYo", "Afrobeats", "2026")
    assert sent["body"]["tools"] == [{"google_search": {}}]       # a real Google search
    assert sent["headers"]["x-goog-api-key"] == "key" and "key=" not in sent["url"]


def test_google_genres_map_onto_the_library_genres(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    monkeypatch.setattr(cm.requests, "post", lambda *a, **k: _Resp(_gemini_answer(
        '{"found": true, "artist": "Fisher", "title": "Losing It", "genre": "tech house",'
        ' "year": "2018"}')))
    assert cm._google_query("Fisher", "Losing It")[0]["primaryGenreName"] == "Tech House"
    monkeypatch.setattr(cm.requests, "post", lambda *a, **k: _Resp(_gemini_answer(
        '{"found": true, "artist": "Joshua Baraka", "title": "YoYo",'
        ' "genre": "Afrobeats / Afro-Pop", "year": "2026"}')))
    assert cm._google_query("Joshua Baraka", "YoYo")[0]["primaryGenreName"] == "Afrobeats"


def test_google_answers_without_a_search_or_not_found_are_ignored(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    answer = '{"found": true, "artist": "A", "title": "B", "genre": "House", "year": "2020"}'
    monkeypatch.setattr(cm.requests, "post",
                        lambda *a, **k: _Resp(_gemini_answer(answer, grounded=False)))
    assert cm._google_query("A", "B") == []                     # not from Google: unused
    monkeypatch.setattr(cm.requests, "post",
                        lambda *a, **k: _Resp(_gemini_answer('{"found": false}')))
    assert cm._google_query("C", "D") == []


def test_google_quota_stops_google_for_the_run(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    calls = []
    monkeypatch.setattr(cm.requests, "post",
                        lambda *a, **k: calls.append(1) or _Resp({}, status=429))
    assert cm._google_query("A", "B") == [] and cm._google_query("C", "D") == []
    assert len(calls) == 4                          # waited three times, then stopped


def test_a_brief_google_rate_limit_is_retried(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    replies = [_Resp({}, status=429), _Resp({}, status=503), _Resp(_gemini_answer(
        '{"found": true, "artist": "A", "title": "B", "genre": "House", "year": "2020"}'))]
    monkeypatch.setattr(cm.requests, "post", lambda *a, **k: replies.pop(0))
    assert cm._google_query("A", "B")[0]["primaryGenreName"] == "House"
    assert not cm._catalog_state["google_disabled"]


def test_google_server_errors_skip_the_track_but_keep_google_on(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    monkeypatch.setattr(cm.requests, "post", lambda *a, **k: _Resp({}, status=503))
    assert cm._google_query("A", "B") == []
    assert not cm._catalog_state["google_disabled"]
    assert cm._catalog_cache_get(cm._google_key("A", "B")) is None   # asked again next time


def test_google_needs_the_gemini_key(cm, monkeypatch):
    monkeypatch.setattr(cm.requests, "post", lambda *a, **k: pytest.fail("called Google"))
    assert cm._google_query("A", "B") == []
    assert "Google Search" not in [n for n, _ in cm._active_tag_sources()]
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    assert [n for n, _ in cm._active_tag_sources()] == [
        "Google Search", "YouTube Music", "YouTube"]


def _google_list(rows, **k):
    """An answer to a request about several songs."""
    return _Resp(_gemini_answer(json.dumps(rows), **k))


def test_google_is_searched_ahead_five_songs_in_a_request(cm, monkeypatch):
    import threading
    import time
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    running, peak, lock, sent = [0], [0], threading.Lock(), []

    def post(url, headers=None, json=None, timeout=None):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.2)
        prompt = json["contents"][0]["parts"][0]["text"]
        songs = re.findall(r"^(\d+)\. Artist: (.*) \| Title: (.*)$", prompt, re.M)
        with lock:
            running[0] -= 1
            sent.append([t for _, _, t in songs])
        assert json["generationConfig"]["responseSchema"]["type"] == "ARRAY"
        return _google_list([{"n": int(n), "found": True, "artist": a, "title": t, "genre": "House",
                              "year": "2020"} for n, a, t in songs])

    monkeypatch.setattr(cm.requests, "post", post)
    pairs = [("A", f"Song {i:02}") for i in range(40)]
    t0 = time.monotonic()
    cm.prefetch_google(pairs)
    for a, t in pairs:                      # the lookups wait for the answers ahead
        assert cm._google_query(a, t)[0]["trackName"] == t
    assert len(sent) == 8 and sorted(sum(sent, [])) == [t for _, t in pairs]   # each once
    assert peak[0] == cm.GOOGLE_PARALLEL and time.monotonic() - t0 < 1.5
    cm.stop_google_prefetch()


def test_a_song_left_out_of_a_group_answer_is_asked_on_its_own(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    single = []

    def post(url, json=None, **k):
        prompt = json["contents"][0]["parts"][0]["text"]
        if "| Title:" in prompt:            # 1 is right, 2 answers another song, 3 is left out
            return _google_list([
                {"n": 1, "found": True, "artist": "A", "title": "First", "genre": "House", "year": "2020"},
                {"n": 2, "found": True, "artist": "A", "title": "Quite Another", "genre": "Pop", "year": "1999"},
                {"n": 4, "found": False}, {"n": 77, "found": True, "title": "x"}, "nonsense"])
        t = re.search(r"^Title: (.*)$", prompt, re.M).group(1)
        single.append(t)
        return _Resp(_gemini_answer(json_text({"found": True, "artist": "A", "title": t, "genre": "Techno",
                                               "year": "2021"})))
    json_text = json.dumps
    monkeypatch.setattr(cm.requests, "post", post)
    cm.prefetch_google([("A", "First"), ("A", "Second"), ("A", "Third"), ("A", "Fourth")])
    got = {t: cm._google_query("A", t) for t in ("First", "Second", "Third", "Fourth")}
    assert [got[t][0]["primaryGenreName"] if got[t] else "" for t in got] == ["House", "Techno", "Techno", ""]
    assert sorted(single) == ["Second", "Third"]
    cm.stop_google_prefetch()


def test_at_googles_limit_everyone_slows_down_and_no_song_is_lost(cm, monkeypatch):
    import time
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    monkeypatch.setattr(cm, "GOOGLE_RETRY_WAITS", (0.05, 0.1, 0.2, 0.4))
    room = [time.monotonic() + 0.4]

    def post(url, json=None, **k):
        if time.monotonic() < room[0]:
            return _Resp({"error": {"details": [{"retryDelay": "0.1s"}]}}, status=429)
        songs = re.findall(r"^(\d+)\. .* \| Title: (.*)$", json["contents"][0]["parts"][0]["text"], re.M)
        return _google_list([{"n": int(n), "found": True, "artist": "A", "title": t, "genre": "House",
                              "year": "2020"} for n, t in songs])
    monkeypatch.setattr(cm.requests, "post", post)
    monkeypatch.setattr(cm.taggers._google_gate, "refused",
                        lambda w, real=cm.taggers._google_gate.refused: (real(w), setattr(cm.taggers._google_gate, "gap", 0.02)))
    pairs = [("A", f"Song {i:02}") for i in range(20)]
    cm.prefetch_google(pairs)
    assert all(cm._google_query(a, t) for a, t in pairs)
    assert not cm._catalog_state["google_disabled"] and cm.taggers._google_gate.gap < 0.1
    cm.stop_google_prefetch()


def test_todays_limit_is_known_at_once(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    calls = []
    monkeypatch.setattr(cm.requests, "post", lambda *a, **k: calls.append(1) or _Resp({"error": {"details": [
        {"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}, status=429))
    assert cm._google_query("A", "B") == [] and cm._google_query("C", "D") == []
    assert len(calls) == 1 and cm._catalog_state["google_quota"] == "day"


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
    assert m["art_url"] == "https://lh3/abc=w1000-h1000-l90-rj"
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


@pytest.mark.parametrize("parsed, canonical, expected", [
    (("mall grab", "you thought"), ("Mall Grab", "You Thought"), ("Mall Grab", "You Thought")),
    (("Duty Paid & Groove Decapitation", "X"), ("Duty Paid", "X"),
     ("Duty Paid & Groove Decapitation", "X")),                   # never drops an artist
    (("Fisher", "Losing It"), ("FISHER", "Losing It (Extended Mix)"), ("FISHER", "Losing It")),
    (("Avicii", "Calling (Lose My Mind)"), ("Avicii", "Calling"),
     ("Avicii", "Calling (Lose My Mind)")),                       # never drops a subtitle
])
def test_artist_and_title_corrections_are_safe(cm, parsed, canonical, expected):
    m = _src("X", canonical_artist=canonical[0], canonical_title=canonical[1])
    assert (cm.canonical_artist_name(parsed[0], m), cm.canonical_base_title(parsed[1], m)) == expected
    m["confidence"] = 0.7                                         # not sure: keep the filename
    assert (cm.canonical_artist_name(parsed[0], m),
            cm.canonical_base_title(parsed[1], m)) == parsed


# ── The race: all asked at once, first answer wins ────────────────────────────

def _racers(cm, monkeypatch, answers, order, late=()):
    """Stub every source. `order` is the order they finish in; `late` ones are far behind."""
    import threading
    gates = {n: threading.Event() for n in answers}
    finished = []

    def make(name):
        def search(a, t):
            gates[name].wait(5)
            finished.append(name)
            return answers[name]
        return search

    for fn, name in (("google_search", "Google Search"), ("ytmusic_search", "YouTube Music"),
                     ("youtube_search", "YouTube")):
        answers.setdefault(name, None)
        gates.setdefault(name, threading.Event())
        monkeypatch.setattr(cm, fn, make(name))

    monkeypatch.setattr(cm, "tag_source_ready", lambda name: True)

    def release():
        import time
        for n in order:
            gates[n].set()
            time.sleep(0.05)
        for n, g in gates.items():
            if n not in late:
                g.set()
        time.sleep(1.5 if late else 0)
        for n in late:
            gates[n].set()
    threading.Thread(target=release, daemon=True).start()
    return finished


def test_two_sources_must_agree(cm, monkeypatch):
    _racers(cm, monkeypatch, {
        "YouTube Music": _src("YouTube Music", year="2018", art_url="ytm"),   # first, no genre
        "YouTube": _src("YouTube", genre="Tech House", year="2018"),
        "Google Search": _src("Google Search", genre="House", year="2018"),
    }, order=["YouTube Music", "YouTube"], late=["Google Search"])
    m = cm.lookup_tags("Fisher", "Losing It")
    assert (m["genre"], m["year"], m["from"]["genre"]) == ("Australian Tech House", "2018", "YouTube")  # the exact one
    assert (m["art_url"], m["from"]["art_url"]) == ("ytm", "YouTube Music")
    assert not m.get("doubts")


def test_agreed_tags_do_not_wait_for_the_last_source(cm, monkeypatch):
    finished = _racers(cm, monkeypatch, {
        "Google Search": _src("Google Search", genre="Afrobeats", year="2026"),
        "YouTube": _src("YouTube", genre="Afrobeat", year="2025"),
    }, order=["Google Search", "YouTube"], late=["YouTube Music"])
    m = cm.lookup_tags("Joshua Baraka", "YoYo")
    assert (m["genre"], m["year"], m["from"]["names"]) == ("Ugandan Afrobeat", "2025", "Google Search")
    assert "YouTube Music" not in finished               # moved on


def test_the_first_answer_wins_even_when_all_are_in(cm, monkeypatch):
    import concurrent.futures as cf
    real = cf.wait

    def busy(futures, **kw):                             # a busy PC: looks only once everybody answered
        real(futures)
        return real(futures, **kw)
    monkeypatch.setattr(cf, "wait", busy)
    _racers(cm, monkeypatch, {
        "YouTube": _src("YouTube", genre="Tech House", year="2018"),
        "Google Search": _src("Google Search", genre="House", year="2018"),
    }, order=["YouTube", "Google Search"])
    assert cm.lookup_tags("Fisher", "Losing It")["from"]["names"] == "YouTube"


def test_a_source_that_hangs_holds_nothing_up(cm, monkeypatch):
    monkeypatch.setattr(cm, "AGREE_WAIT", 0.3)
    monkeypatch.setattr(cm, "COUNTRY_WAIT", 0.3)
    finished = _racers(cm, monkeypatch, {
        "Google Search": _src("Google Search", genre="Afrobeats", year="2026"),
        "YouTube": _src("YouTube", genre="House", year="2020"),
    }, order=["Google Search"], late=["YouTube", "YouTube Music"])
    m = cm.lookup_tags("Joshua Baraka", "YoYo")
    assert (m["genre"], m["year"], m["from"]["names"]) == ("Ugandan Afrobeat", "2026", "Google Search")
    assert finished == ["Google Search"]


def test_youtube_tags_the_file_when_google_has_nothing(cm, monkeypatch):
    _racers(cm, monkeypatch, {
        "Google Search": None,
        "YouTube Music": _src("YouTube Music", year="2017"),
        "YouTube": _src("YouTube", genre="Techno", year="2017"),
    }, order=["Google Search", "YouTube Music", "YouTube"])
    m = cm.lookup_tags("Ben Klock", "Subzero")
    assert (m["from"]["names"], m["genre"], m["year"]) == ("YouTube", "German Techno", "2017")


def test_when_nobody_has_both_the_answers_are_combined(cm, monkeypatch):
    _racers(cm, monkeypatch, {
        "Google Search": _src("Google Search", year="2017"),
        "YouTube": _src("YouTube", genre="Tribal"),
    }, order=["Google Search", "YouTube"])
    m = cm.lookup_tags("Leod", "Vortex")
    assert m["from"] == {"names": "Google Search", "year": "Google Search", "genre": "YouTube"}
    assert (m["genre"], m["year"]) == ("Tribal", "2017")


def test_source_stats_count_wins_and_answer_times(cm, monkeypatch):
    cm.reset_source_stats()
    _racers(cm, monkeypatch, {"Google Search": _src("Google Search", genre="House", year="2020")},
            order=["Google Search", "YouTube Music", "YouTube"])
    cm.lookup_tags("A", "B")
    import time
    time.sleep(0.6)                                     # let the others finish
    rows = {r["source"]: r for r in cm.source_stats()}
    assert rows["Google Search"]["won"] == 1 and rows["Google Search"]["matched"] == 1
    assert rows["Google Search"]["avg_seconds"] is not None
    assert all(rows[n]["won"] == 0 for n in rows if n != "Google Search")
    reports = []
    monkeypatch.setattr(cm.HOOKS, "report", lambda kind, data: reports.append((kind, data)))
    cm.report_source_stats()
    assert reports[0][0] == "source_stats" and len(reports[0][1]["sources"]) == len(rows)


def test_sources_that_find_nothing_do_not_win(cm, monkeypatch):
    _racers(cm, monkeypatch, {"YouTube": _src("YouTube", genre="Techno")},
            order=["Google Search", "YouTube Music", "YouTube"])
    m = cm.lookup_tags("A", "B")
    assert (m["genre"], m["from"]["names"]) == ("Techno", "YouTube")
    _racers(cm, monkeypatch, {}, order=[])
    assert cm.lookup_tags("A", "B") is None


def test_import_writes_genre_year_artist_and_title(cm, tmp_path, monkeypatch):
    reports = []
    monkeypatch.setattr(cm.HOOKS, "report", lambda kind, data: reports.append((kind, data)))
    _racers(cm, monkeypatch, {"Google Search": _src(
        "Google Search", canonical_artist="FISHER", canonical_title="Losing It",
        genre="Tech House", year="2018", album_name="Losing It", album_artist="FISHER")},
        order=["Google Search"])
    lib, src = tmp_path / "lib", tmp_path / "in"
    make_mp3(src / "fisher - losing it (Extended Mix).mp3")
    cm.process_folder(src, lib)
    files = cm.find_audio_files(lib)
    assert [f.name for f in files] == ["FISHER - Losing It (Extended Mix).mp3"]   # mix kept
    mf = mediafile.MediaFile(str(files[0]))
    assert (mf.artist, mf.title, mf.genre, mf.year, mf.album) == (
        "FISHER", "Losing It (Extended Mix)", "Australian Tech House", 2018, None)
    imp = [d for k, d in reports if k == "import_file"][-1]
    assert imp["sources"]["genre"] == "Google Search" and imp["sources"]["artist"] == "Google Search"


def test_import_searches_google_ahead_but_not_for_files_already_in_the_library(
        cm, tmp_path, monkeypatch):
    lib, src = tmp_path / "lib", tmp_path / "in"
    make_mp3(lib / "A - Old.mp3")
    for name in ("A - Old.mp3", "A - New 1.mp3", "A - New 2.mp3"):
        make_mp3(src / name)
    asked = []
    monkeypatch.setattr(cm, "prefetch_google", lambda pairs: asked.extend(pairs))
    cm.process_folder(src, lib)
    assert ("A", "Old") not in asked and ("A", "New 1") in asked and ("A", "New 2") in asked


def test_missing_tags_are_fetched_again_from_google(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    _racers(cm, monkeypatch, {"YouTube": _src("YouTube", genre="Techno")},   # no year anywhere
            order=["Google Search", "YouTube Music", "YouTube"])
    asked = []
    monkeypatch.setattr(cm, "google_search_deep", lambda a, t: asked.append((a, t)) or _src(
        "Google Search", genre="Minimal Techno", year="2017"))
    cm.reset_source_stats()
    m = cm.lookup_tags("Ben Klock", "Subzero")
    assert asked == [("Ben Klock", "Subzero")]
    assert (m["genre"], m["from"]["genre"]) == ("German Techno", "YouTube")     # kept
    assert (m["year"], m["from"]["year"]) == ("2017", "Google Search")    # gap filled
    assert {r["source"]: r for r in cm.source_stats()}["Google Search"]["rescued"] == 1


def test_google_follow_up_tags_a_track_nobody_found(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    _racers(cm, monkeypatch, {}, order=[])
    monkeypatch.setattr(cm, "google_search_deep", lambda a, t: _src(
        "Google Search", genre="Afrobeats", year="2026", canonical_artist="Joshua Baraka",
        canonical_title="YoYo"))
    m = cm.lookup_tags("joshua baraka", "yoyo")
    assert (m["genre"], m["year"], m["title"], m["from"]["names"]) == (
        "Ugandan Afrobeat", "2026", "YoYo", "Google Search")


def test_no_follow_up_when_tags_are_complete_or_google_is_off(cm, monkeypatch):
    monkeypatch.setattr(cm, "google_search_deep", lambda a, t: pytest.fail("asked again"))
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    _racers(cm, monkeypatch, {"YouTube": _src("YouTube", genre="Techno", year="2017")},
            order=["YouTube"])
    assert cm.lookup_tags("A", "B")["year"] == "2017"
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "")
    _racers(cm, monkeypatch, {}, order=[])
    assert cm.lookup_tags("A", "B") is None


# ── Strict answer format, genre list ────────────────

def test_google_asks_for_the_strict_answer_format(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    sent = []
    monkeypatch.setattr(cm.requests, "post", lambda url, json=None, **k: sent.append(json) or _Resp(
        _gemini_answer('{"found": true, "artist": "A", "title": "B", "genre": "House", "year": "2020"}')))
    cm._google_query("A", "B")
    cfg = sent[0]["generationConfig"]
    assert cfg["responseMimeType"] == "application/json"
    assert cfg["responseSchema"]["properties"]["genre"] == {"type": "STRING"}
    assert sent[0]["tools"] == [{"google_search": {}}]


def test_google_falls_back_when_the_strict_format_is_refused(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    sent = []

    def post(url, json=None, **k):
        sent.append(json)
        if "responseSchema" in json["generationConfig"]:
            return _Resp({"error": {"message": "tool use with a response mime type is unsupported"}}, 400)
        return _Resp(_gemini_answer('{"found": true, "artist": "A", "title": "B", "genre": "House", "year": "2020"}'))

    monkeypatch.setattr(cm.requests, "post", post)
    assert cm._google_query("A", "B")[0]["primaryGenreName"] == "House"
    assert cm._google_query("C", "D")                        # plain from now on
    assert len(sent) == 3 and not cm._catalog_state["google_disabled"]


def test_google_never_writes_a_future_year(cm, monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    monkeypatch.setattr(cm.requests, "post", lambda *a, **k: _Resp(_gemini_answer(
        '{"found": true, "artist": "A", "title": "B", "genre": "House", "year": "2999"}')))
    assert not cm._google_query("A", "B")[0].get("releaseDate")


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
    assert "Amapiano, Gqom, Techno, Other" in cm.gemini_genre_prompt()
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    sent = []
    monkeypatch.setattr(cm.requests, "post", lambda url, json=None, **k: sent.append(json) or _Resp(
        _gemini_answer('{"found": false}')))
    cm._google_query("A", "B")
    assert "exactly one of: Amapiano, Gqom, Techno." in sent[0]["contents"][0]["parts"][0]["text"]
    assert cm.set_genre_list([])["default"] is True             # reset


@pytest.mark.parametrize("name, expected", [
    ("124 - 8A - Artist - Title [https://pool.com].mp3", ("Artist", "Title", "")),
    ("8A - 124 - Artist - Title (Extended Mix) [Clean].mp3", ("Artist", "Title", "Extended Mix")),
    ("03 - 128 - 5B - Fisher - Losing It [Promo] www.djpool.net.mp3", ("Fisher", "Losing It", "")),
    ("Artist - Title [Extended].mp3", ("Artist", "Title", "Extended")),
    ("Drake - Hotline Bling (Dirty) [Intro].mp3", ("Drake", "Hotline Bling", "")),
    ("50 Cent - In Da Club (Clean).mp3", ("50 Cent", "In Da Club", "")),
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
    assert len(list((tmp_path / "lib").glob("*.mp3"))) == 9 and peak[0] == 5
