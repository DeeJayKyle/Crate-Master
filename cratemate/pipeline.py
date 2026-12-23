"""The watch folder and Autopilot."""

import json
import os
import time
from pathlib import Path

from .core import (
    CONFIG_DIR, GEMINI_API_KEY, _clean_path_input, _is_within, check_ffmpeg, get_library_dir,
    load_config, save_config,
)
from .db import _music_files, scan_library
from .importer import process_folder
from .dj_export import _write_atomic, find_serato_dirs, serato_running
from .crates import get_smart_crates, refresh_smart_crates
from .playlists import get_playlists, refresh_playlists

# ── WATCH FOLDER & AUTOPILOT ────────────────────────────────────────────────

WATCH_FILE = CONFIG_DIR / "watch_seen.json"


def get_watch_settings() -> dict:
    w = load_config().get("watch")
    w = w if isinstance(w, dict) else {}
    return {"folder": str(w.get("folder") or ""), "on": bool(w.get("on")),
            "autopilot": bool(w.get("autopilot")), "gemini": bool(w.get("gemini")),
            "mp3": bool(w.get("mp3"))}


def set_watch_settings(**changes) -> dict:
    now = get_watch_settings()
    new = {**now, **{k: v for k, v in changes.items() if k in now and v is not None}}
    if new["folder"]:
        folder = Path(os.path.expanduser(_clean_path_input(new["folder"])))
        lib = get_library_dir()
        if not folder.is_dir():
            raise ValueError(f"Folder not found: {folder}")
        if _is_within(folder, lib) or _is_within(lib, folder):
            raise ValueError("The watch folder and the library must be separate folders.")
        new["folder"] = str(folder)
        if new["folder"] != now["folder"]:  # what's there already isn't new
            _write_seen(_watch_stamps(folder))
    elif new["on"]:
        raise ValueError("Choose a folder to watch.")
    config = load_config()
    config["watch"] = new
    save_config(config)
    return new


def _watch_stamps(folder: Path) -> dict[str, list]:
    out = {}
    for f in _music_files(folder):
        try:
            st = f.stat()
        except OSError:
            continue
        out[str(f)] = [st.st_size, st.st_mtime_ns]
    return out


def _write_seen(stamps: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    _write_atomic(WATCH_FILE, json.dumps(stamps).encode("utf-8"))


def watch_new_files(settle: float = 10) -> list[Path]:
    """Music that arrived in the watch folder and has finished downloading."""
    w = get_watch_settings()
    folder = Path(w["folder"]) if w["folder"] else None
    if not w["on"] or folder is None or not folder.is_dir():
        return []
    try:
        seen = json.loads(WATCH_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    out = []
    for p, stamp in _watch_stamps(folder).items():
        if seen.get(p) != stamp and time.time() - stamp[1] / 1e9 >= settle:
            f = Path(p)
            if any(f.with_name(f.name + x).exists() for x in (".part", ".crdownload", ".tmp")):
                continue
            out.append(f)
    return out


def mark_watched(files: list[Path]) -> None:
    """These files needn't be offered again."""
    try:
        seen = json.loads(WATCH_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    for f in files:
        try:
            st = f.stat()
            seen[str(f)] = [st.st_size, st.st_mtime_ns]
        except OSError:
            pass
    _write_seen({p: s for p, s in seen.items() if Path(p).exists()})


def import_watched(dry_run: bool = False) -> int:
    """Import and tag new songs of the watch folder, then bring the library
    list, playlists and smart crates up to date."""
    w = get_watch_settings()
    files = watch_new_files()
    if not files:
        print("  No new songs in the watch folder")
        return 0
    process_folder(w["folder"], get_library_dir(), dry_run,
                   use_gemini=w["gemini"] and bool(GEMINI_API_KEY),
                   convert_flac=w["mp3"] and check_ffmpeg(), files=files)
    if dry_run:
        return len(files)
    mark_watched(files)
    scan_library(quiet=True)
    refresh_own_crates()
    return len(files)


def refresh_own_crates() -> None:
    """Bring playlist and smart crates up to date, now or, while Serato is
    open, once it closes."""
    if not (get_smart_crates() or get_playlists()) or not find_serato_dirs(get_library_dir()):
        return
    waiting = serato_running()
    config = load_config()
    if bool(config.get("crates_waiting")) != waiting:
        config["crates_waiting"] = waiting
        save_config(config)
    if waiting:
        print("  Serato DJ is open: crates will be refreshed after you close it")
        return
    refresh_playlists(online=False)
    if get_smart_crates():
        refresh_smart_crates()
