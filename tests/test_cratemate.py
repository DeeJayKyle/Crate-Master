"""Offline tests for CrateMate. Network lookups are stubbed out, and test MP3s
are generated in pure Python, so these run anywhere (incl. Windows CI)."""

import importlib
import json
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
    for key in ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET",
                "DISCOGS_USER_TOKEN", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    import cratemate
    mod = importlib.reload(cratemate)
    for name in ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET",
                 "DISCOGS_USER_TOKEN", "GEMINI_API_KEY"):
        monkeypatch.setattr(mod, name, "")
    monkeypatch.setattr(mod, "itunes_search", lambda *a, **k: None)
    monkeypatch.setattr(mod, "spotify_search", lambda *a, **k: None)
    monkeypatch.setattr(mod, "discogs_search_art", lambda *a, **k: None)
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
    return sorted(p.name for p in lib.rglob("*.mp3"))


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

    undo = json.loads(cm.UNDO_FILE.read_text(encoding="utf-8"))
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
    monkeypatch.setattr(cm, "discogs_search_genre", lambda *a: "")
    monkeypatch.setattr(cm, "gemini_classify_genres", lambda t, hints=None: [None] * len(t))
    cm.ai_genre_tag(lib, organize=True)
    assert f.exists()
    assert mediafile.MediaFile(str(f)).genre == "Techno"


# ── Config / CLI ────────────────────────────────────────────────────────────

def test_config_roundtrip_unicode(cm, tmp_path):
    p = cm.set_library_dir(str(tmp_path / "Músic ♪"))
    assert cm.get_library_dir() == p


def test_api_keys_saved_and_cleared(cm):
    cm._save_api_keys({"DISCOGS_USER_TOKEN": "abc123"})
    assert cm._read_env_file()["DISCOGS_USER_TOKEN"] == "abc123"
    assert cm.DISCOGS_USER_TOKEN == "abc123"
    cm._save_api_keys({"DISCOGS_USER_TOKEN": ""})
    assert "DISCOGS_USER_TOKEN" not in cm._read_env_file()
    assert cm.DISCOGS_USER_TOKEN == ""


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
