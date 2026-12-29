"""Looking before the gig: what a file really holds for Serato, whether a crate is ready to
play, and one file with the tags and cues of the whole library, to put back or take along."""

import csv
import gzip
import json
import re
import time
from pathlib import Path

from .core import (
    _many,
    C_DIM, C_GREEN, C_RESET, C_YELLOW, _end_progress, _is_within, _report, _start_progress,
    _hold, get_library_dir,
)
from .crates import crate_tracks
from .db import _db, _music_files, music_folders, set_track_info
from .dj_export import (
    NOT_IN_SERATO, SERATO_CUE_EXTENSIONS, _RawTags, _SERATO_OLD_MARKERS, _markers1_has_cues, parse_serato_markers2,
    serato_cues_from, serato_loops_from,
)
from .media import open_media
from .safety import serato_running
from .undo import UndoLog, _save_undo, restore_tags, tag_snapshot


# ── ONE FILE ────────────────────────────────────────────────────────────────

def check_cues(filepath: str | Path) -> dict:
    """What Serato will find in this file, read from the file itself, not from CrateMate's list."""
    path = Path(str(filepath).strip().strip('"'))
    if not path.is_file():
        raise ValueError(f"There is no file {path}.")
    ext, said = path.suffix.lower(), []
    out = {"path": str(path), "file": path.name, "cues": [], "loops": [], "notes": said}
    if ext in NOT_IN_SERATO:
        said.append("Serato can't open MKV and WebM files. Tools → Videos to MP4 makes one it can.")
    elif ext not in SERATO_CUE_EXTENSIONS:
        said.append(f"CrateMate can't read or write cues in {ext[1:].upper()} files.")
        return out
    try:
        tags = _RawTags(path)
        raw = tags.get("Serato Markers2")
        entries = parse_serato_markers2(raw) if raw else []
        old = tags.get(_SERATO_OLD_MARKERS) if ext not in NOT_IN_SERATO and (tags.mp3 or tags.mp4) else None
    except Exception as e:  # noqa: BLE001 — the answer is what is wrong with it
        said.append(f"The file's tags can't be read: {e}")
        return out
    out["cues"], out["loops"] = serato_cues_from(entries), serato_loops_from(entries)
    if not raw:
        said.append("There is no Serato cue tag in this file. Copy or set cues first.")
    elif not out["cues"] and not out["loops"]:
        said.append("The Serato cue tag is there, but holds no cues or loops.")
    elif tags.mp3 and not (old and _markers1_has_cues(old)):
        said.append("The older of the two cue tags is missing. Copy or write the cues again to add it.")
    else:
        said.append("The cues are in the file. If Serato shows none, use Rescan ID3 Tags in its Files panel, "
                    "then load the song again.")
    return out


# ── A CRATE ─────────────────────────────────────────────────────────────────

def check_crate(crate: str | Path) -> dict:
    """What could go wrong when this crate is played: {"total", "ready", "problems": [{"id",
    "title", "paths"}]}. ``ready``: songs without any of them."""
    tracks = crate_tracks(crate)
    found: dict[str, list[str]] = {}

    def add(kind: str, t: dict) -> None:
        found.setdefault(kind, []).append(t["path"])
    for t in tracks:
        ext = Path(t["path"]).suffix.lower()
        if not t.get("exists", True) or not Path(t["path"]).is_file():
            add("missing", t)
            continue
        if ext in NOT_IN_SERATO:
            add("format", t)
        if t.get("error"):
            add("unreadable", t)
        if not t.get("bpm"):
            add("no_bpm", t)
        if not (t.get("camelot") or t.get("key")):
            add("no_key", t)
        if ext in SERATO_CUE_EXTENSIONS and not t.get("cues"):
            add("no_cues", t)
        if (t.get("bitrate") or 10 ** 9) < 250_000 and ext in (".mp3", ".m4a", ".ogg", ".opus"):
            add("low_quality", t)
    bad = {p for paths in found.values() for p in paths}
    return {"total": len(tracks), "ready": sum(t["path"] not in bad for t in tracks),
            "problems": [{"id": k, "title": title, "paths": found[k]} for k, title in _PROBLEMS.items() if k in found]}


_PROBLEMS = {"missing": "The file is gone", "unreadable": "The file can't be read",
             "format": "Serato can't open it (MKV or WebM)", "no_bpm": "No BPM: analyse it in Serato",
             "no_key": "No key: analyse it in Serato", "no_cues": "No hot cues",
             "low_quality": "Low quality, under 256 kbps"}


# ── TAGS AND CUES IN ONE FILE ───────────────────────────────────────────────

_KEEP = ("artist", "title", "album", "albumartist", "genre", "year", "bpm", "initial_key", "comments", "mood")
_SERATO = ("Serato Markers2", _SERATO_OLD_MARKERS, "Serato BeatGrid")
_FORMAT = "cratemate-library-1"


def _own_folder() -> Path:
    d = get_library_dir() / "_CrateMate"
    d.mkdir(parents=True, exist_ok=True)
    return d


def backup_library(file: str | Path = "") -> Path:
    """Tags, cues, loops, beatgrids, ratings and labels of every song in one file. The sound
    itself isn't in it."""
    out = Path(file) if file else _own_folder() / f"Library backup {time.strftime('%Y-%m-%d %H%M%S')}.cratemate"
    folders = music_folders()
    files = [(f, d) for d in folders if d.is_dir() for f in _music_files(d)]
    with _db() as con:
        mine = {r["path"]: r for r in con.execute("SELECT * FROM user")}
    tmp, kept, skipped = out.with_name(out.name + ".part"), 0, 0
    progress = _start_progress(max(1, len(files)), "Backing up tags and cues")
    try:
        with gzip.open(tmp, "wt", encoding="utf-8") as h:
            h.write(json.dumps({"format": _FORMAT, "made": int(time.time()), "songs": len(files)}) + "\n")
            for i, (f, d) in enumerate(files, 1):
                _hold()
                try:
                    h.write(json.dumps(_row(f, d, mine.get(str(f))), default=str, ensure_ascii=False) + "\n")
                    kept += 1
                except Exception as e:  # noqa: BLE001 — a damaged song has nothing to back up
                    skipped += 1
                    print(f"    {C_YELLOW}{f.name}: {e}{C_RESET}")
                progress.update(i, f"Reading {f.name[:40]}")
        tmp.replace(out)
    finally:
        _end_progress(progress)
        tmp.unlink(missing_ok=True)
    print(f"  {C_GREEN}{_many(kept, 'song')} in {out}{C_RESET}" + (f", {skipped} couldn't be read" if skipped else ""))
    _report("library_backup", file=str(out), songs=kept, skipped=skipped, bytes=out.stat().st_size)
    return out


def _row(f: Path, folder: Path, own) -> dict:
    mf = open_media(f)
    row = {"path": str(f), "rel": f.relative_to(folder).as_posix(), "name": f.name, "length": round(mf.length or 0, 1),
           "tags": {k: v for k in _KEEP if (v := getattr(mf, k, None)) not in (None, "")}}
    if f.suffix.lower() in SERATO_CUE_EXTENSIONS:
        there = {k: v for k, v in _RawTags(f).snapshot(*_SERATO).get("serato", {}).items() if v}
        if there:
            row["serato"] = there
    if own and (own["rating"] or json.loads(own["labels"] or "[]") or own["mood"]):
        row["own"] = {"rating": own["rating"], "labels": json.loads(own["labels"] or "[]"), "mood": own["mood"]}
    return row


def restore_library(file: str | Path, dry_run: bool = False, overwrite: bool = False) -> dict:
    """Put the tags and cues of a backup back, also on another PC: a song is found by its place
    in the library, then by its name and length. Without ``overwrite`` only what a file lacks is filled in.
    One step in History."""
    path = Path(str(file or "").strip().strip('"'))
    if not path.is_file():
        raise ValueError("Choose a library backup made by CrateMate.")
    try:
        with gzip.open(path, "rt", encoding="utf-8") as h:
            if json.loads(h.readline()).get("format") != _FORMAT:
                raise ValueError
            rows = [json.loads(line) for line in h]
    except (OSError, EOFError, ValueError, AttributeError):
        raise ValueError("This isn't a library backup made by CrateMate, or it is damaged.") from None
    if serato_running() and not dry_run:
        raise ValueError("Close Serato DJ first: this writes cues.")
    folders = [d for d in music_folders() if d.is_dir()]
    names: dict[str, list[Path]] = {}
    for d in folders:
        for f in _music_files(d):
            names.setdefault(f.name.lower(), []).append(f)
    count = {"restored": 0, "same": 0, "missing": 0, "failed": 0}
    undo: list[dict] = UndoLog("Restore library backup")
    progress = _start_progress(max(1, len(rows)), "Restoring tags and cues")
    try:
        for i, row in enumerate(rows, 1):
            _hold()
            f = _find(row, folders, names)
            status, error = "missing", ""
            if f:
                try:
                    action, fields = _restore(f, row, dry_run, overwrite)
                    if action:
                        undo.append(action)
                    if "own" in row and not dry_run:
                        _restore_own(f, row["own"])
                    status = "restored" if fields else "same"
                    if fields:
                        _report("backup_song", path=str(f), file=f.name, status=status, fields=fields)
                except Exception as e:  # noqa: BLE001 — one bad file must not stop the rest
                    status, error = "failed", str(e) or e.__class__.__name__
            count[status] += 1
            if status in ("missing", "failed"):
                _report("backup_song", path=str(f or ""), file=row.get("name", "?"), status=status, fields=[], error=error)
            progress.update(i, f"Checking {str(row.get('name', ''))[:40]}")
    finally:
        _end_progress(progress)
        if undo:
            _save_undo("Restore library backup", undo)
    print(f"  {C_GREEN}{'Would restore' if dry_run else 'Restored'} {_many(count['restored'], 'song')}{C_RESET}"
          f"  {C_DIM}{count['same']} need nothing, {count['missing']} not found, {count['failed']} failed{C_RESET}")
    _report("library_restore", dry_run=dry_run, **count)
    return count


def _find(row: dict, folders: list[Path], names: dict[str, list[Path]]) -> Path | None:
    for d in folders:
        f = d / str(row.get("rel") or "?")
        if _is_within(f, d) and f.is_file():  # never outside the music folders
            return f
    same = names.get(str(row.get("name") or "").lower(), [])
    if len(same) > 1:
        same = [f for f in same if abs(_length(f) - float(row.get("length") or 0)) < 1]
    elif same and abs(_length(same[0]) - float(row.get("length") or 0)) > 3:
        same = []
    return same[0] if len(same) == 1 else None


def _length(f: Path) -> float:
    try:
        return float(open_media(f).length or 0)
    except Exception:  # noqa: BLE001
        return -99.0


def _restore(f: Path, row: dict, dry_run: bool, overwrite: bool) -> tuple[dict | None, list[str]]:
    """One song: (undo action, what was written)."""
    mf = open_media(f)
    new = {}
    for k, v in (row.get("tags") or {}).items():
        if k not in _KEEP:
            continue
        now = getattr(mf, k, None)
        if v != now and str(v) != str(now) and (overwrite or now in (None, "")):
            new[k] = v
    cues = {}
    if row.get("serato") and f.suffix.lower() == Path(row["name"]).suffix.lower() and f.suffix.lower() in SERATO_CUE_EXTENSIONS:
        now = _RawTags(f).snapshot(*_SERATO).get("serato", {})
        cues = {k: v for k, v in row["serato"].items() if k in _SERATO and v != now.get(k)
                and (overwrite or not now.get(k))}
        if "Serato Markers2" not in cues and not overwrite:
            cues.pop(_SERATO_OLD_MARKERS, None)  # the two belong together
        if cues and not overwrite and now.get(_SERATO_OLD_MARKERS) and not now.get("Serato Markers2"):
            cues.setdefault(_SERATO_OLD_MARKERS, row["serato"].get(_SERATO_OLD_MARKERS))
            cues = {k: v for k, v in cues.items() if v}
    fields = [*new, *(["cues"] if "Serato Markers2" in cues else []), *(["beatgrid"] if "Serato BeatGrid" in cues else [])]
    if dry_run or not (new or cues):
        return None, fields
    action: dict = {"type": "tags", "path": str(f)}
    tags = _RawTags(f, mf) if cues else None
    if tags:
        action = tags.snapshot(*cues)
    if new:
        action.update(tag_snapshot(mf, fields=tuple(new)))
        restore_tags(mf, new)
    if tags:
        tags.restore({"serato": cues})
        tags.save()
    else:
        mf.save()
    return action, fields


def _restore_own(f: Path, own: dict) -> None:
    """Rating, labels and mood, where the song has none of its own."""
    with _db() as con:
        now = con.execute("SELECT * FROM user WHERE path=?", (str(f),)).fetchone()
    labels = json.loads(now["labels"] or "[]") if now else []
    set_track_info([str(f)], rating=own.get("rating") or None if not (now and now["rating"]) else None,
                   add_labels=[x for x in own.get("labels") or [] if x not in labels],
                   mood=own.get("mood") or None if not (now and now["mood"]) else None)


# ── LISTS FOR EXCEL ─────────────────────────────────────────────────────────

def save_csv(name: str, head: list, rows: list) -> Path:
    """A table as a CSV file in the library's _CrateMate folder. Excel must not take a song
    title for a formula."""
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(name)).strip(" .")[:80] or "List"
    out = _own_folder() / f"{clean} {time.strftime('%Y-%m-%d %H%M%S')}.csv"

    def cell(v) -> str:
        s = str(v if v is not None else "")
        return "'" + s if s.startswith(("=", "+", "-", "@", "\t", "\r")) and not re.fullmatch(r"-?\d+(\.\d+)?", s) else s
    with open(out, "w", encoding="utf-8-sig", newline="") as h:
        w = csv.writer(h)
        w.writerow([cell(x) for x in head])
        w.writerows([[cell(x) for x in r] for r in rows])
    return out


