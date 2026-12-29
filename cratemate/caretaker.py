"""Problems that fix themselves: while the app has nothing else to do, missing tags
are filled in, damaged files repaired and songs Serato lost found again."""

import hashlib
import json
import shutil
import time
from pathlib import Path

from .core import (
    _many,
    C_DIM, C_GREEN, C_RESET, C_YELLOW, GEMINI_API_KEY, NO_GENRE_SQL, _end_progress, _is_within, _report,
    _safe_rename, _start_progress, get_library_dir, load_config, save_config,
)
from .safety import _swap_in
from .media import _probe, _run, open_media
from .undo import UndoLog, _load_history, _new_trash_session, _save_undo, undo_batch
from .db import _db, _library_follow, catalog
from .waterfall import google_rests
from .healing import _remember_failed, failed_tags, heal_tags, retry_due
from .crate_manager import missing_tracks, repair_missing_crate_tracks
from .dj_export import serato_running
from .serato_db import discover_serato_roots, get_scan_roots
from .pipeline import known_names

CARE = "Fixed by itself"      # the name of its step in History
AT_ONCE = 200                 # files in one go; the next go follows soon after
LOOK_AGAIN = 30 * 86400       # what couldn't be fixed is left alone this long, unless the file changes
CRATES_AGAIN = 7 * 86400


def get_look_after() -> bool:
    return bool(load_config().get("look_after", True))


def set_look_after(on: bool) -> bool:
    config = load_config()
    config["look_after"] = bool(on)
    save_config(config)
    return bool(on)


# ── WHAT NEEDS FIXING ───────────────────────────────────────────────────────

def _stamp(f: Path) -> list[int]:
    st = f.stat()
    return [st.st_size, st.st_mtime_ns]


def _tried(kind: str, f: Path) -> bool:
    seen = catalog().get(f"care:{kind}:{f}")
    return bool(seen) and seen.get("is") == _stamp(f) and time.time() - seen["t"] < LOOK_AGAIN


def _mark(kind: str, f: Path) -> None:
    if f.is_file():
        catalog()[f"care:{kind}:{f}"] = {"t": int(time.time()), "is": _stamp(f)}


def _files(where: str, kind: str, but=()) -> list[Path]:
    with _db() as con:
        rows = [Path(r[0]) for r in con.execute(
            f"SELECT path FROM tracks WHERE missing=0 AND {where} ORDER BY added DESC, path")]
    out = []
    for f in rows:
        try:
            if str(f) not in but and not _tried(kind, f):
                out.append(f)
        except OSError:
            continue  # gone, or its drive is
    return out


def _lost_songs() -> str:
    """A mark for the songs Serato can't find and the places to look; "" when there are none."""
    if not discover_serato_roots():
        return ""
    lost = sorted(x["path"] for x in missing_tracks())
    if not lost:
        return ""
    with _db() as con:
        n = con.execute("SELECT count(*) FROM tracks WHERE missing=0").fetchone()[0]
    places = sorted(str(r) for r in get_scan_roots() if Path(r).is_dir())
    return hashlib.sha1(json.dumps([lost, places, n]).encode()).hexdigest()


def problems(crates: bool = True) -> dict:
    """What can be tried now: {"damaged", "tags", "again", "crates"}. Nothing that was
    tried before and is still the same."""
    waiting = {t["path"] for t in failed_tags()}
    rest = bool(GEMINI_API_KEY) and google_rests()  # without Google most searches would be in vain
    lost = _lost_songs() if crates else ""
    seen = catalog().get("care:crates") or {}
    if lost and seen.get("is") == lost and time.time() - seen["t"] < CRATES_AGAIN:
        lost = ""
    return {
        "damaged": _files("error<>''", "damaged"),
        "tags": [] if rest else _files(
            f"error='' AND (coalesce(artist,'')='' OR {NO_GENRE_SQL} OR year IS NULL)", "tags", waiting),
        "again": [] if rest else [Path(t["path"]) for t in retry_due()],
        "crates": lost}


# ── DAMAGED FILES ───────────────────────────────────────────────────────────

_ENDINGS = (("mp3", {".mp3"}, ".mp3"), ("flac", {".flac"}, ".flac"), ("wav", {".wav"}, ".wav"),
            ("aiff", {".aiff", ".aif"}, ".aiff"), ("ogg", {".ogg", ".oga", ".opus"}, ".ogg"),
            ("mp4", {".m4a", ".mp4", ".m4v", ".mov", ".aac"}, ".m4a"))


def _plays(f: Path, least: float = 1.0) -> bool:
    try:
        return (open_media(f).length or 0) >= least
    except Exception:  # noqa: BLE001
        return False


def repair_file(f: Path, session: Path, undo: list) -> str:
    """Make a file that can't be read usable again. Returns what was done; raises
    ValueError when there is nothing left to save. The original goes to the trash."""
    if f.stat().st_size < 1000:
        raise ValueError("the file is empty")
    try:
        info = _probe(f)
    except Exception:  # noqa: BLE001
        raise ValueError("there is no sound in it") from None
    if info is None:
        raise ValueError("repairing needs FFmpeg")
    sound = [s for s in info["streams"] if s.get("codec_type") == "audio"]
    if not sound:
        raise ValueError("there is no sound in it")
    kinds = info["format"].get("format_name", "").split(",")
    for name, fits, ending in _ENDINGS:
        if name in kinds and f.suffix.lower() not in fits and \
                not any(s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")
                        for s in info["streams"]):
            to = _safe_rename(f, f.stem + ending)  # an M4A called .mp3
            if to is None:
                raise ValueError(f"it is really {ending[1:].upper()}, but {f.stem + ending} exists already")
            undo.append({"type": "rename", "src": str(f), "dest": str(to)})
            if _plays(to):
                return f"was {ending[1:].upper()} with the wrong ending"
            f = to
            break
    whole = float(info["format"].get("duration") or 0)
    tmp = f.with_name(f".__cmtmp__{f.name}")
    try:
        ways = [("rebuilt around the same sound", ["-c", "copy"])]
        fresh = {".mp3": ["libmp3lame", "-b:a", "320k"], ".flac": ["flac"],
                 ".m4a": ["aac", "-b:a", "256k"]}.get(f.suffix.lower())
        if fresh:
            ways.append(("saved what still plays", ["-c:a", *fresh]))
        for done, how in ways:
            r = _run("ffmpeg", "-y", "-err_detect", "ignore_err", "-i", f, "-map", "0:a:0", "-map_metadata", "0",
                     *how, tmp)
            if r.returncode == 0 and tmp.is_file() and _plays(tmp, max(5.0, whole * 0.97)):  # never half a song
                kept = session / f.name
                n = 1
                while kept.exists():
                    n += 1
                    kept = session / f"{f.stem} ({n}){f.suffix}"
                kept.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, kept)
                undo.append({"type": "replace", "path": str(f), "kept": str(kept)})
                _swap_in(tmp, f)
                return done
    finally:
        tmp.unlink(missing_ok=True)
    raise ValueError("too damaged to repair: get this song again")


def repair_files(files: list[Path], dry_run: bool = False) -> int:
    """Try to repair files that can't be read. Returns how many work again."""
    fixed, undo, library = 0, UndoLog("Repair files"), get_library_dir()
    session = None
    progress = _start_progress(len(files), "Repairing files")
    try:
        for i, f in enumerate(files, 1):
            progress.update(i - 1, f"Repairing {f.name[:40]}")
            if _plays(f):  # it was only busy when the library was read
                _library_follow([{"type": "tags", "path": str(f)}], False)
                continue
            if dry_run:
                print(f"  Would try to repair {f.name}")
                _report("repaired", file=f.name, path=str(f), how="damaged: would be repaired, the original kept in the trash")
                continue
            session = session or _new_trash_session(library if _is_within(f, library) else f.parent)
            try:
                how = repair_file(f, session, undo)
                fixed += 1
                print(f"  {f.name}: {C_GREEN}repaired{C_RESET} {C_DIM}({how}){C_RESET}")
                _report("repaired", file=f.name, path=str(f), how=how)
            except (OSError, ValueError) as e:
                print(f"  {f.name}: {C_YELLOW}{e}{C_RESET}")
                _mark("damaged", f)
                _remember_failed(f, ["everything"], str(e), quiet=True)
            progress.update(i)
    finally:
        _end_progress(progress)
        _save_undo("Repair files", undo)
    return fixed


def leave_alone(actions: list[dict]) -> None:
    """These fixes were undone: they aren't wanted, so they aren't made again."""
    far = int(time.time()) + 10 * 365 * 86400
    for f in {Path(a.get("path") or a.get("src") or "") for a in actions if a.get("type") not in ("crate", "serato_db")}:
        if f.is_file():
            for kind in ("tags", "damaged"):
                catalog()[f"care:{kind}:{f}"] = {"t": far, "is": _stamp(f)}
    if any(a.get("type") in ("crate", "serato_db") for a in actions):
        catalog()["care:crates"] = {"t": far, "is": _lost_songs()}
    catalog().save()


# ── ALL OF IT ───────────────────────────────────────────────────────────────

def look_after(dry_run: bool = False) -> dict:
    """Fix what can be fixed without asking: damaged files, empty tags, songs missing
    from Serato's crates. Tags that are filled in already are never changed. Everything it did
    lately is one step in History."""
    todo = problems()
    tags = list(dict.fromkeys([*todo["again"], *todo["tags"]]))
    more = len(tags) > AT_ONCE
    tags = tags[:AT_ONCE]
    made = {"repaired": 0, "tagged": 0, "found": 0, "more": more}
    print(f"\n  To fix: {_many(len(todo['damaged']), 'damaged file')}, {len(tags)} with empty tags"
          + (", songs missing in Serato" if todo["crates"] else ""))
    last = (_load_history() or [{}])[-1]
    with undo_batch(CARE, last.get("id", "") if last.get("operation") == CARE and not dry_run else "") as batch:
        if todo["damaged"]:
            batch["stage"] = "Repair files"
            made["repaired"] = repair_files(todo["damaged"], dry_run)
        if tags:
            batch["stage"] = "Fill in tags"
            before = len(batch["actions"])
            nameless = [f for f in tags if f in set(_files("coalesce(artist,'')=''", "tags"))]
            heal_tags(get_library_dir(), tags, known_names(nameless) if nameless else None, dry_run=dry_run, fill=True,
                      again=[f for f in todo["again"] if f in tags])
            made["tagged"] = len({a["path"] for a in batch["actions"][before:] if a.get("type") == "tags"})
            if not dry_run:
                for f in tags:
                    _mark("tags", f)
        if todo["crates"] and not serato_running():
            batch["stage"] = "Find missing songs"
            made["found"] = repair_missing_crate_tracks(relink=True, dry_run=dry_run)["relinked"]
            if not dry_run:
                catalog()["care:crates"] = {"t": int(time.time()), "is": _lost_songs()}
        catalog().save()
    print(f"\n  {C_GREEN}Repaired {_many(made['repaired'], 'file')}, completed {made['tagged']}, "
          f"found {_many(made['found'], 'missing song')}{C_RESET}")
    _report("look_after", dry_run=dry_run, **made)
    return made
