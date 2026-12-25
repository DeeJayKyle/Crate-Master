"""The watch folder, and Autopilot: everything at once for what is dropped."""

import json
import os
import re
import time
from pathlib import Path

from . import core
from .core import (
    AUDIO_EXTENSIONS, CONFIG_DIR, C_DIM, C_GREEN, C_RESET, C_YELLOW, GEMINI_API_KEY,
    _clean_path_input, _end_progress, _is_within, _library_filename, _report, _safe_rename,
    _same_name, _start_progress, check_ffmpeg, ffmpeg_install_hint, get_library_dir, load_config, save_config,
)
from .media import open_media
from .names import clean_search_query, parse_filename
from .undo import UndoLog, _save_undo, undo_batch
from .jobs import save_task_progress, task_progress
from .db import _music_files, catalog, save_catalog_cache, scan_library
from .taggers import gemini_fix_names
from .loudness import tag_loudness
from .importer import library_names, remove_duplicates
from .healing import heal_tags
from .drops import resolve_drop, update_playlist_file
from .tracksense import CueWriter, _audio_fingerprint, auto_cue
from .exports import export_dj_software
from .dj_export import _path_key, _write_atomic, find_serato_dirs, serato_running
from .crates import get_smart_crates, refresh_smart_crates
from .crate_manager import copy_file, refresh_axis_crates
from .playlists import get_playlists, refresh_playlists

# ── WATCH FOLDER & AUTOPILOT ────────────────────────────────────────────────

WATCH_FILE = CONFIG_DIR / "watch_seen.json"


def get_watch_settings() -> dict:
    w = load_config().get("watch")
    w = w if isinstance(w, dict) else {}
    folders = w.get("folders")
    folders = folders if isinstance(folders, list) else [w["folder"]] if w.get("folder") else []
    return {"folders": [str(f) for f in folders], "on": bool(w.get("on"))}


def set_watch_settings(**changes) -> dict:
    now = get_watch_settings()
    new = {**now, **{k: v for k, v in changes.items() if k in now and v is not None}}
    lib, folders = get_library_dir(), []
    for f in new["folders"]:
        folder = Path(os.path.expanduser(_clean_path_input(str(f))))
        if str(folder) not in now["folders"] and not folder.is_dir():  # a known one may be unplugged
            raise ValueError(f"Folder not found: {folder}")
        if _is_within(folder, lib) or _is_within(lib, folder):
            raise ValueError("A hot folder and the library must be separate folders.")
        if not any(_is_within(folder, x) for x in folders):  # inside another one: watched already
            folders = [x for x in folders if not _is_within(x, folder)] + [folder]
    new["folders"] = [str(f) for f in folders]
    if new["on"] and not folders:
        raise ValueError("Choose a folder to watch.")
    if new["folders"] != now["folders"]:  # what's in a new folder already isn't new
        seen = _read_seen()
        for f in folders:
            if str(f) not in now["folders"]:
                seen.update(_watch_stamps(f))
        _write_seen(seen)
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


def _read_seen() -> dict:
    try:
        return json.loads(WATCH_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_seen(stamps: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    _write_atomic(WATCH_FILE, json.dumps(stamps).encode("utf-8"))


_arriving: dict[str, tuple[list, float]] = {}  # file: (its size and time, since when)


def watch_new_files(settle: float = 10, wait: bool = False) -> list[Path]:
    """Music that arrived in the hot folders and is there in full: its size and time
    haven't changed for ``settle`` seconds, nor has it been written to. ``wait``: look
    again for files that are still arriving."""
    w = get_watch_settings()
    folders = [f for x in w["folders"] if (f := Path(x)).is_dir()] if w["on"] else []
    if not folders:
        return []
    seen, out, more, now = _read_seen(), [], False, time.time()
    for p, stamp in ((p, s) for f in folders for p, s in _watch_stamps(f).items()):
        if seen.get(p) == stamp:
            continue
        f, age = Path(p), now - stamp[1] / 1e9
        old = _arriving.get(p)
        if old is None or old[0] != stamp:
            old = _arriving[p] = (stamp, now)
        if not stamp[0] or age < settle or (age < 60 and now - old[1] < settle) or \
                any(f.with_name(f.name + x).exists() for x in (".part", ".crdownload", ".tmp")) or \
                any(f.with_suffix(x).exists() for x in (".part", ".crdownload")):
            more = True
            continue
        try:
            with open(f, "rb"):  # Windows refuses while another program is copying it
                out.append(f)
        except OSError:
            more = True
    if more and wait:
        time.sleep(settle + 0.5)
        return watch_new_files(settle)
    return out


def mark_watched(files: list[Path]) -> None:
    """These files needn't be offered again."""
    seen = _read_seen()
    for f in files:
        try:
            st = f.stat()
            seen[str(f)] = [st.st_size, st.st_mtime_ns]
        except OSError:
            pass
        _arriving.pop(str(f), None)
    _write_seen({p: s for p, s in seen.items() if Path(p).exists()})


def import_watched(dry_run: bool = False, wait: bool = False) -> int:
    """Autopilot, all of it, on the new songs of the hot folders. Then the library list,
    playlists and CrateMate's own crates are brought up to date."""
    begun = None if dry_run else task_progress()
    files = [Path(p) for p in begun["targets"]] if begun else watch_new_files(wait=wait)
    if not files:
        print("  No new songs in the hot folders")
        return 0
    run_autopilot(files, dry_run)
    if dry_run:
        return len(files)
    mark_watched(files)
    scan_library(quiet=True)
    refresh_own_crates()
    return len(files)


def refresh_own_crates() -> None:
    """Bring every crate CrateMate made itself (country, decade, energy, BPM and mood
    crates, smart crates, playlists) up to date, now or, while Serato is open, once it
    closes. Crates that don't exist aren't made, so what was undone stays undone."""
    if not (get_smart_crates() or get_playlists() or load_config().get("auto_crates")) or \
            not load_config().get("crates_live", True) or not find_serato_dirs(get_library_dir()):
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
        refresh_smart_crates(quiet=True)
    refresh_axis_crates()


# ── AUTOPILOT: DROP TO DONE ─────────────────────────────────────────────────

# Tags and cue points are one stage: tags are searched online while the songs are listened to
# on this PC, and each file is written once with all of it.
STAGES = ("Clean names", "Check sound quality", "Remove duplicates", "Tags and cue points", "Fill Serato crates")
_CLEAN_NAME = re.compile(r"^(?!\d{1,3}\s*[.\-–)]\s)[^_\[\]]+ - [^_\[\]]+$")


def known_names(files: list[Path]) -> dict[str, tuple[str, str, str]]:
    """Artist, title and mix of every file: from its name, else its tags, else
    Gemini. The artist stays empty when nothing tells it."""
    out: dict[str, tuple[str, str, str]] = {}
    unclear = []
    for f in files:
        stem = f.stem
        if _CLEAN_NAME.match(stem) and clean_search_query(stem) == stem and stem.count(" - ") == 1 \
                and not re.search(r"\s(?:1[0-2]|[1-9])[AB]\s+\d{2,3}$", stem):
            names = library_names(f)
        else:
            names = parse_filename(f)
        if not names[0]:
            try:
                mf = open_media(f)
                artist, title = (mf.artist or "").strip(), (mf.title or "").strip()
            except Exception:  # noqa: BLE001 — the sound may still tell
                artist = title = ""
            if artist and title:
                names = parse_filename(f"{artist} - {title}.mp3".replace("/", " "))
            elif artist:
                names = (artist, *names[1:])
        if not names[0] or not names[1] or " - " in names[1]:
            unclear.append(f)
        out[str(f)] = names
    if unclear and GEMINI_API_KEY:
        for path, names in gemini_fix_names([str(f) for f in unclear]).items():
            if names[1]:
                out[path] = (names[0] or out[path][0], *names[1:])
    return out


def _free_name(folder: Path, name: str, taken: Path | None = None) -> Path:
    """``name``, or "name (2)" when another file has it: the duplicate check
    decides later which of the two is kept."""
    to = folder / name
    n = 1
    while to.exists() and not (taken and to.samefile(taken)):
        n += 1
        to = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
    return to


def _home_key(f: Path) -> str:
    return "home:" + _audio_fingerprint(f)


def _stage_names(drop: dict, names: dict, library: Path, dry_run: bool, made: dict | None = None) -> list[Path]:
    """Stage 1: copy new files into the library and rename the others where
    they are. Returns the files to go on with; ``names`` gets their new paths.
    ``made``: {path key: copy} from before the run was interrupted."""
    files = [*drop["stay"], *drop["copy"]]
    names.update(known_names(files))
    copying = set(drop["copy"])
    undo: list[dict] = UndoLog("Clean names")
    out: list[Path] = []
    plan: list[dict] = []
    copied = renamed = already = 0
    progress = _start_progress(len(files), "Cleaning names")
    try:
        for i, f in enumerate(files, 1):
            artist, title, mix = names[str(f)]
            clean = _library_filename(artist, title, mix, f.suffix.lower(), library)
            to, how = f, ""
            try:
                if f in copying:
                    key = _home_key(f)
                    home = (catalog().get(key) or {}).get("path")
                    same = library / clean
                    if not (home and _is_within(home, library) and Path(home).is_file()):
                        home = same if same.is_file() and _home_key(same) == key else None
                    done = (made or {}).get(_path_key(str(f)))
                    if done and done.is_file():
                        to, how, copied = done, "copied", copied + 1
                    elif home:  # the same sound was imported before
                        to, how, already = Path(home), "exists", already + 1
                    else:
                        to, how = _free_name(library, clean), "copied"
                        if not dry_run:
                            undo.append(copy_file(f, to))
                            catalog()[key] = {"t": int(time.time()), "path": str(to)}
                        copied += 1
                elif artist and title:
                    want = _free_name(f.parent, _library_filename(artist, title, mix, f.suffix,
                                                                  f.parent), f)
                    if not _same_name(want, f):
                        to, how = want, "renamed"
                        if not dry_run:
                            done = _safe_rename(f, want.name)
                            if done is None:
                                to, how = f, ""
                            else:
                                undo.append({"type": "rename", "src": str(f), "dest": str(done)})
                        renamed += how == "renamed"
            except OSError as e:
                print(f"  {f.name}\n    {C_YELLOW}left as it is: {e}{C_RESET}")
                _report("autopilot_file", file=f.name, how="failed", error=str(e))
                progress.update(i)
                if f not in copying:
                    out.append(f)
                continue
            if how:
                print(f"  {f.name}\n    {C_GREEN}{how}{C_RESET} → {to.name}")
                plan.append({"old": f.name, "new": to.name, "how": how})
            here = f if dry_run and how != "exists" else to
            if here not in out:
                out.append(here)
            if how == "exists":
                names[str(here)] = library_names(here)
            else:
                names[str(here)] = names[str(f)]
            progress.update(i, f"Cleaning {f.name[:40]}")
    finally:
        _end_progress(progress)
        save_catalog_cache()
        if not dry_run:
            _save_undo("Clean names", undo)
    _report("rename_plan", dry_run=dry_run, conflicts=0, unchanged=len(files) - len(plan),
            renames=plan)
    print(f"\n  {copied} copied, {renamed} renamed, {already} already in the library")
    return out


def _tidy_copy_numbers(files: list[Path]) -> None:
    """"Song (2).mp3" → "Song.mp3" once the duplicate that had the name is gone."""
    undo = []
    for f in files:
        m = re.search(r" \(\d\)$", f.stem)
        if m and f.is_file() and not f.with_name(f.stem[:m.start()] + f.suffix).exists():
            done = _safe_rename(f, f.stem[:m.start()] + f.suffix)
            if done:
                undo.append({"type": "rename", "src": str(f), "dest": str(done)})
    _save_undo("Clean names", undo)


def _stage_quality(files: list[Path], dry_run: bool) -> str:
    """Stage 2: true bitrate, loudness and silence of each file."""
    made = tag_loudness(files, dry_run, quality=True)
    return f"{made['fake']} fake, {made['written']} loudness tags"


def _new_moves(since: int, batch: dict) -> dict[str, Path]:
    """{path key: where the file is now} for the batch's newest actions."""
    at: dict[str, str] = {}
    for a in batch["actions"][since:]:
        if a.get("type") in ("rename", "move"):
            to = a.get("keeper") or a["dest"]
            for k, v in at.items():
                if v == a["src"]:
                    at[k] = to
            at[a["src"]] = to
    return {_path_key(k): Path(v) for k, v in at.items()}


def _this_version(begun: dict | None) -> dict | None:
    """Progress saved by a version with other stages: only the first one counts, as the rest
    find their own work done where it is."""
    if begun and begun.get("stages") != list(STAGES):
        done = min(begun["stage"], 1)
        return {**begun, "stage": done, "results": begun["results"][:done]}
    return begun


def run_autopilot(targets, dry_run: bool = False, rekordbox: bool | None = None,
                  traktor: bool | None = None, library: str | Path | None = None) -> dict:
    """Everything, on whatever was dropped: clean names, sound quality, duplicates,
    tags with cue points and comments, and Serato crates, in this order and
    without questions. One undo step with a checkpoint per stage.

    A stage that can't run (FFmpeg missing, Serato open) is reported and the
    next one goes on."""
    library = Path(library) if library else get_library_dir()
    started = time.time()
    options = get_autopilot_settings()
    begun = _this_version(None if dry_run else task_progress())  # it was interrupted: go on after the last finished stage
    print("\n  Autopilot" + (f"  {C_DIM}(preview: nothing is changed){C_RESET}" if dry_run else ""))
    if begun:
        drop = {k: [Path(p) for p in v] if k != "missing" else v for k, v in begun["drop"].items()}
    else:
        drop = resolve_drop(targets)
    total = len(drop["stay"]) + len(drop["copy"])
    if not total:
        raise ValueError("No music found in what you dropped.")
    label = Path(str(targets[0])).name or str(targets[0])
    if len(targets) > 1:
        label += f" and {len(targets) - 1} more"
    _report("autopilot_start", label=label, dry_run=dry_run, tracks=total, stages=list(STAGES),
            copy=len(drop["copy"]), stay=len(drop["stay"]), missing=drop["missing"][:200], resumed=bool(begun))
    if begun:
        print(f"  Going on after {begun['stage']} of {len(STAGES)} stages")
    print(f"  {total} track(s): {len(drop['copy'])} to copy into the library, "
          f"{len(drop['stay'])} already in place")
    names: dict[str, tuple[str, str, str]] = {}
    state: dict = {"files": [], "removed": 0, "healed": 0, "failed": 0}
    results = []
    made: dict[str, Path] = {}
    if begun:
        names = {k: tuple(v) for k, v in begun["names"].items()}
        state = {**begun["state"], "files": [Path(f) for f in begun["state"]["files"]]}
        results = begun["results"]
        for r in results:
            _report("autopilot_stage", tracks=len(state["files"]), **r)

    def tags() -> str:
        files = state["files"]
        copied = {str(f) for f in files if _is_within(f, library)} if drop["copy"] else set()
        copied -= {str(f) for f in drop["stay"]}
        hear, why = None, ""
        if not any(f.suffix.lower() in AUDIO_EXTENSIONS for f in files):
            why = "no cue points in music videos"
        elif not check_ffmpeg():
            why = f"no cue points: FFmpeg not found. {ffmpeg_install_hint()}"
            print(f"  {C_YELLOW}{why}{C_RESET}")
        else:
            hear = CueWriter(dry_run, None)
        try:
            got = heal_tags(library, files, names, copied, dry_run, cues=hear)
        finally:
            if hear:
                hear.close()
        state.update(healed=got["healed"], failed=got["failed"])
        return f"{got['tagged']} tagged, {got['healed']} healed, {got['failed']} not finished" + (
            f"; {hear.cued} cued, {hear.kept} keep their own" if hear else f"; {why}")

    def duplicates() -> str:
        gone = remove_duplicates(library, dry_run, only=state["files"]) or {}
        state["removed"] = len(gone)
        return f"{len(gone)} moved to the trash"

    def audio() -> list[Path]:
        files = [f for f in state["files"] if f.suffix.lower() in AUDIO_EXTENSIONS]
        if not files:  # never an empty list: that would mean the whole library
            raise ValueError("Only music videos here: this step is for audio files")
        return files

    def crates() -> str:
        if not find_serato_dirs(library):
            raise ValueError("Serato's folder wasn't found, so no crates were made")
        if serato_running() and not dry_run:
            wait_for_serato(audio())
            raise ValueError("Serato DJ is open: the crates are filled as soon as you close it")
        got = auto_cue(library, dry_run, audio(), None, write_cues=False, write_comments=False,
                       serato_crates=True, quiet=True)
        if got["crate_error"]:
            raise ValueError(got["crate_error"])
        return f"{sum(c['added'] for c in got['crates'])} added to {len(got['crates'])} crates"

    def first() -> str:
        state["files"] = _stage_names(drop, names, library, dry_run, made)
        return f"{len(state['files'])} ready"

    work = (first, lambda: _stage_quality(audio(), dry_run), duplicates, tags, crates)
    keep_yes = core._ASSUME_YES
    core._share("_ASSUME_YES", True)  # dropping was the go-ahead; undo takes it all back
    try:
        with undo_batch(f"Autopilot: {label}", begun["batch"] if begun else "") as batch:
            def remember(stage: int) -> None:
                if not dry_run:
                    save_task_progress({
                        "targets": [str(t) for t in targets], "stages": list(STAGES), "stage": stage, "batch": batch["id"],
                        "changes": len(batch["actions"]), "names": names, "results": results,
                        "drop": {k: [str(p) for p in v] for k, v in drop.items()},
                        "state": {**state, "files": [str(f) for f in state["files"]]},
                        "seconds": round(time.time() - started, 1)})
            if begun:  # what the interrupted stage did already
                if len(batch["actions"]) < begun["changes"]:
                    raise ValueError("The first part of this run was undone, so it can't go on. Start it again.")
                started -= begun["seconds"]
                moved = _new_moves(begun["changes"], batch)
                _follow(state, names, moved)
                _update_playlists(drop["playlists"], moved)
                drop["stay"] = [moved.get(_path_key(str(f)), f) for f in drop["stay"]]
                made.update({_path_key(a["src"]): moved.get(_path_key(a["dest"]), Path(a["dest"]))
                             for a in batch["actions"] if a.get("type") == "copy"})
            else:
                remember(0)
            try:
                for n, (title, run) in enumerate(zip(STAGES, work), 1):
                    if begun and n <= begun["stage"]:
                        continue
                    print(f"\n── {n}/{len(STAGES)} {title} " + "─" * 30)
                    batch["stage"] = title
                    _report("autopilot_stage", n=n, title=title, status="running",
                            tracks=len(state["files"]) or total)
                    t0, before = time.time(), len(batch["actions"])
                    count = len(state["files"]) or total
                    try:
                        detail, status = run(), "done"
                    except (ValueError, OSError) as e:
                        detail, status = str(e), "skipped"
                        print(f"  {C_YELLOW}{detail}{C_RESET}")
                    if title == "Remove duplicates" and state["removed"] and not dry_run:
                        _follow(state, names, _new_moves(before, batch))
                        _tidy_copy_numbers(state["files"])
                    moved = _new_moves(before, batch)
                    _follow(state, names, moved)
                    _update_playlists(drop["playlists"], moved)
                    seconds = time.time() - t0
                    results.append({"n": n, "title": title, "status": status, "detail": detail,
                                    "seconds": round(seconds, 1),
                                    "rate": round(count / seconds, 2) if seconds > 0.05 else None})
                    _report("autopilot_stage", tracks=count, **results[-1])
                    remember(n)
                _finish(options, dry_run, rekordbox, traktor)
            finally:
                changes = len(batch["actions"])
    finally:
        core._share("_ASSUME_YES", keep_yes)
        save_catalog_cache()
    seconds = round(time.time() - started, 1)
    summary = {"label": label, "dry_run": dry_run, "tracks": total, "stages": results,
               "changes": changes, "healed": state["healed"], "failed": state["failed"],
               "removed": state["removed"], "seconds": seconds,
               "files": [str(f) for f in state["files"]]}
    _report("autopilot_summary", **summary)
    print(f"\n  {C_GREEN}Autopilot finished: {total} track(s) in {seconds:.0f}s{C_RESET}")
    for r in results:
        print(f"    {r['n']} {r['title']}: {r['detail']}")
    if changes:
        print(f"  {C_DIM}Undo with 'u' in the menu or --undo{C_RESET}")
    return summary


def _follow(state: dict, names: dict, moved: dict[str, Path]) -> None:
    files = []
    for f in state["files"]:
        to = moved.get(_path_key(str(f)), f)
        if to != f and str(f) in names:
            names.setdefault(str(to), names[str(f)])
        if to not in files:
            files.append(to)
    state["files"] = files


def _update_playlists(playlists: list[Path], moved: dict[str, Path]) -> None:
    undo = []
    for p in playlists if moved else ():
        try:
            action = update_playlist_file(p, moved)
        except OSError as e:
            print(f"  {C_YELLOW}{p.name} was not updated: {e}{C_RESET}")
            continue
        if action:
            undo.append(action)
            print(f"  {p.name} follows the new names")
    _save_undo("Playlist", undo)


def _finish(options: dict, dry_run: bool, rekordbox: bool | None, traktor: bool | None) -> None:
    kinds = [k for k, on in (("rekordbox", rekordbox), ("traktor", traktor))
             if (options[k] if on is None else on)]
    if dry_run:
        return
    try:
        scan_library(quiet=True)
        refresh_own_crates()
        if kinds:
            export_dj_software(kinds)
    except (ValueError, OSError) as e:
        print(f"  {C_YELLOW}{e}{C_RESET}")


def get_autopilot_settings() -> dict:
    a = load_config().get("autopilot")
    a = a if isinstance(a, dict) else {}
    return {k: bool(a.get(k)) for k in ("preview", "rekordbox", "traktor")}


def set_autopilot_settings(**changes) -> dict:
    now = get_autopilot_settings()
    config = load_config()
    config["autopilot"] = {**now, **{k: bool(v) for k, v in changes.items()
                                     if k in now and v is not None}}
    save_config(config)
    return get_autopilot_settings()


def wait_for_serato(files: list[Path]) -> None:
    """Remember tracks whose crates can only be written once Serato closes."""
    config = load_config()
    config["autopilot_crates"] = sorted({*config.get("autopilot_crates", []), *map(str, files)})
    save_config(config)


def catch_up_crates() -> None:
    """Serato has closed: fill the crates that waited for it."""
    config = load_config()
    files = [f for f in config.pop("autopilot_crates", []) if Path(f).is_file()]
    save_config(config)
    if files:
        auto_cue(get_library_dir(), False, files, None, write_cues=False, write_comments=False,
                 serato_crates=True, quiet=True)
    refresh_own_crates()
