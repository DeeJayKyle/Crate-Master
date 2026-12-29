"""The undo history and the trash."""

import base64
import contextlib
import json
import os
import re
import shutil
import time
from pathlib import Path

from .core import (
    _many,
    CONFIG_DIR, C_BOLD, C_DIM, C_GREEN, C_RED, C_RESET, C_YELLOW, TRASH_DIRNAME, _confirm,
    _end_progress, _is_within, _report, _safe_rename, _same_name, _start_progress, get_library_dir,
    load_config, save_config,
)
from .media import open_media
from .safety import changing, _write_atomic


def _new_trash_session(base: Path) -> Path:
    """A fresh timestamped trash folder under ``base`` (not created yet)."""
    root = Path(base) / TRASH_DIRNAME
    session = root / time.strftime("%Y%m%d-%H%M%S")
    n = 1
    while session.exists():
        n += 1
        session = root / (time.strftime("%Y%m%d-%H%M%S") + f"-{n}")
    _remember_trash_root(root)
    return session


def _remember_trash_root(root: Path) -> None:
    """Record trash locations so 'Empty trash' can find source-folder trash too."""
    config = load_config()
    roots = config.get("trash_dirs", [])
    if str(root) not in roots:
        roots.append(str(root))
        config["trash_dirs"] = roots
        save_config(config)


def move_to_trash(f: Path, base: Path, session: Path) -> Path:
    """Move ``f`` into the trash ``session``, keeping its path relative to
    ``base``. Returns where it went."""
    f = Path(f)
    try:
        rel = f.resolve().relative_to(Path(base).resolve())
    except ValueError:
        rel = Path(f.name)
    dest = session / rel
    i = 1
    while dest.exists():
        i += 1
        dest = dest.with_name(f"{dest.stem} ({i}){dest.suffix}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with changing(f):
        shutil.move(str(f), str(dest))
    return dest


def _trash_roots(library_dir: Path) -> list[Path]:
    roots = [Path(library_dir) / TRASH_DIRNAME]
    roots += [Path(r) for r in load_config().get("trash_dirs", [])]
    seen, out = set(), []
    for r in roots:
        key = str(r.resolve()) if r.exists() else str(r)
        if key not in seen and r.name == TRASH_DIRNAME:
            seen.add(key)
            out.append(r)
    return out


def _dir_size(path: Path) -> tuple[int, int]:
    files = [f for f in path.rglob("*") if f.is_file()]
    return len(files), sum(f.stat().st_size for f in files)


def trash_age(session: Path) -> float:
    """Days since a folder of the trash was made. Its name says when; its date may have been copied."""
    m = re.search(r"(\d{8})(?:-(\d{6}))?", session.name)
    try:
        made = time.mktime(time.strptime(m[1] + (m[2] or "235959"), "%Y%m%d%H%M%S"))
    except (TypeError, ValueError, OverflowError):
        made = session.stat().st_mtime
    return (time.time() - made) / 86400


def empty_trash(library_dir: Path, dry_run: bool = False, older_than: int = 0) -> None:
    """Permanently delete what CrateMate has moved to its trash. ``older_than``: only what
    has been there for more than this many days."""
    whole = [r for r in _trash_roots(library_dir) if r.is_dir()]
    roots = whole if not older_than else [
        d for r in whole for d in sorted(r.iterdir()) if d.is_dir() and trash_age(d) > older_than]
    if older_than and not roots:
        print(f"  {C_DIM}Nothing in the trash is older than {older_than} days.{C_RESET}")
        return
    if not roots:
        print(f"  {C_DIM}Trash is empty.{C_RESET}")
        return
    total_files = total_bytes = 0
    for r in roots:
        n, size = _dir_size(r)
        total_files += n
        total_bytes += size
        print(f"    {r}  {C_DIM}({n} files, {_fmt_size(size)}){C_RESET}")
    if not total_files:
        for r in roots:
            shutil.rmtree(r, ignore_errors=True)
        print(f"  {C_DIM}Trash is empty.{C_RESET}")
        return
    print(f"\n  {_many(total_files, 'file')}, {_fmt_size(total_bytes)} in the trash.")
    _report("trash_plan", files=total_files, bytes=total_bytes,
            roots=[str(r) for r in roots], older_than=older_than)
    if dry_run:
        print(f"  {C_DIM}DRY RUN — nothing deleted{C_RESET}")
        return
    print(f"  {C_DIM}Files emptied from the trash can no longer be restored with undo.{C_RESET}")
    if not _confirm(f"  {C_YELLOW}Type YES to permanently delete them: {C_RESET}"):
        print(f"  {C_DIM}Cancelled.{C_RESET}")
        return
    failed = 0
    for r in roots:
        shutil.rmtree(r, onerror=lambda *a: None)
        if r.exists():
            failed += 1
    for r in whole if older_than else ():
        if not any(r.iterdir()):
            r.rmdir()
    config = load_config()
    config["trash_dirs"] = [str(r) for r in whole if r.exists()]
    save_config(config)
    _forget_undo_into(roots)
    if failed:
        print(f"  {C_YELLOW}Some files couldn't be deleted (in use?). Try again later.{C_RESET}")
    else:
        print(f"  {C_GREEN}Freed {_fmt_size(total_bytes)}.{C_RESET}")


def _forget_undo_into(roots: list[Path]) -> None:
    """Drop undo entries that relied on files in an emptied trash. Partially
    undoing them would be harmful (e.g. deleting converted MP3s whose FLACs
    are gone), so the whole entry goes."""
    def in_roots(p: str) -> bool:
        return any(TRASH_DIRNAME in Path(p).parts and _is_within(p, r) for r in roots)
    history = _load_history()
    kept = [e for e in history
            if not any(a.get("type") == "move" and in_roots(a.get("dest", ""))
                       for a in e.get("actions", []))]
    # Repaired files stand on their own: only the ones whose damaged original is gone go.
    from .undo_alone import _keep, _names_of
    trimmed = False
    for e in kept:
        acts = e.get("actions", [])
        here = [i for i, a in enumerate(acts) if not (a.get("type") == "replace" and in_roots(a.get("kept", "")))]
        if len(here) != len(acts):
            _keep(e, acts, _names_of(e), here)
            trimmed = True
    kept = [e for e in kept if e.get("actions")]
    if trimmed and len(kept) == len(history):
        _write_history(kept)
    if len(kept) != len(history):
        _write_history(kept)
        print(f"  {C_DIM}{_many(len(history) - len(kept), 'undo step')} that needed those "
              f"files were removed from the undo history.{C_RESET}")


def _fmt_size(n: int) -> str:
    mb = n / (1024 * 1024)
    return f"{mb / 1024:.2f} GB" if mb >= 1024 else f"{mb:.1f} MB"


# ── UNDO LOG ────────────────────────────────────────────────────────────────
#
# A history of the last UNDO_HISTORY_MAX operations, newest last. Each entry
# holds reversible actions, undone newest-first:
#   move   / rename : {"src", "dest"}  → move dest back to src
#   copy            : {"src", "dest"}  → delete the copy at dest
#   tags            : {"path", "tags", ["art"]} → restore earlier tag values
#   auto_cues       : {"path", ["tags"], ["serato"], ["comments"]} → all that one save changed

UNDO_FILE = CONFIG_DIR / "undo_log.json"
UNDO_HISTORY_MAX = 200
UNDO_ALWAYS = 20          # this many are kept however big they are
UNDO_ACTIONS_MAX = 50_000  # older ones only while all steps together stay below this
_TAG_FIELDS = ("artist", "title", "album", "albumartist", "year", "genre")


def tag_snapshot(mf, fields=_TAG_FIELDS, with_art: bool = False) -> dict:
    """Capture current tag values of a MediaFile as an undo 'tags' payload."""
    snap: dict = {"tags": {f: getattr(mf, f, None) for f in fields}}
    if with_art:
        art = mf.art
        snap["art"] = base64.b64encode(art).decode() if art else None
    return snap


def restore_tags(mf, tags: dict) -> None:
    """Put earlier tag values back into an open file (not saved yet)."""
    for field, value in tags.items():
        if value is None:  # it wasn't there: remove it, don't leave it empty
            delattr(mf, field)
        else:
            setattr(mf, field, value)


def _load_history() -> list[dict]:
    try:
        data = json.loads(UNDO_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict) and isinstance(data.get("history"), list):
        history = [e for e in data["history"] if isinstance(e, dict)]
    else:  # pre-1.5: a single entry
        history = [data] if isinstance(data, dict) and "actions" in data else []
    for n, e in enumerate(history):
        # Steps from before 3.5 have no name of their own.
        e.setdefault("id", f"{n}-{e.get('operation')}-{e.get('timestamp')}")
    return history


def _write_history(history: list[dict]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not history:
        UNDO_FILE.unlink(missing_ok=True)
        return
    keep = size = 0
    for e in reversed(history[-UNDO_HISTORY_MAX:]):
        size += len(e.get("actions", []))
        if keep >= UNDO_ALWAYS and size > UNDO_ACTIONS_MAX:
            break
        keep += 1
    _write_atomic(UNDO_FILE, (json.dumps({"history": history[-keep:]},
                                         indent=1) + "\n").encode("utf-8"))


PENDING_DIR = CONFIG_DIR / "undo_pending"


class UndoLog(list):
    """The actions of an operation that is running. Each is on disk as soon as it is
    done, so that a crash or power cut in the middle leaves it undoable too (see
    recover_undo). _save_undo() moves them into the history."""

    def __init__(self, operation: str, stage: str = ""):
        """``stage``: which stage of a batch these belong to, when it isn't the one that runs."""
        super().__init__()
        self.operation, self.stage, self._file, self._path = operation, stage, None, None

    def append(self, action: dict) -> None:
        self.extend([action])

    def extend(self, actions) -> None:
        actions = list(actions)
        super().extend(actions)
        if not actions:
            return
        if self._file is None:
            PENDING_DIR.mkdir(parents=True, exist_ok=True)
            self._path = PENDING_DIR / f"{time.time_ns():x}.jsonl"
            self._file = open(self._path, "a", encoding="utf-8")
            _lock_file(self._file)
            self._line({"operation": self.operation, "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        **({"batch": {**{k: _batch[k] for k in ("id", "operation", "at")},
                                      "stage": self.stage or _batch["stage"]}} if _batch else {})})
        for a in actions:
            self._line(a)
        self._file.flush()
        os.fsync(self._file.fileno())

    def __iadd__(self, actions):
        self.extend(actions)
        return self

    def _line(self, data: dict) -> None:
        self._file.write(json.dumps(data) + "\n")

    def saved(self) -> None:
        """The history has them now."""
        if self._file is not None:
            self._file.close()
            self._path.unlink(missing_ok=True)
            self._file = None


def _lock_file(f) -> bool:
    """Windows doesn't let others delete an open file; elsewhere a lock says it's in use."""
    try:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except ImportError:
        pass
    except OSError:
        return False
    return True


def recover_undo() -> int:
    """Put what an operation did before a crash into the history. Returns how many actions."""
    total = 0
    for p in sorted(PENDING_DIR.glob("*.jsonl")) if PENDING_DIR.is_dir() else ():
        mine = p.with_suffix(".recovered")
        try:
            with open(p, encoding="utf-8") as f:
                if not _lock_file(f):
                    continue  # another CrateMate is at work
                lines = f.read().splitlines()
            p.replace(mine)  # refused on Windows while it is in use
        except OSError:
            continue
        rows = []
        for line in lines:
            try:
                rows.append(json.loads(line))
            except ValueError:
                break  # the power failed while it was written
        if len(rows) > 1:
            head, actions = rows[0], rows[1:]
            history = _load_history()
            if head.get("batch"):
                _add_to_batch(history, head["operation"], actions, {**head["batch"], "actions": []})
            else:
                history.append({"operation": head["operation"], "timestamp": head["at"], "actions": actions})
                _write_history(history)
            total += len(actions)
        mine.unlink(missing_ok=True)
    return total


def _save_undo(operation: str, actions: list[dict]) -> None:
    """Add an operation to the undo history (ignored if it changed nothing)."""
    if not actions:
        return
    history = _load_history()
    if _batch:
        _add_to_batch(history, operation, actions, _batch)
        _in_history(actions)
        _remember_serato(_after_changes(actions))
        return
    history.append({
        "id": f"{time.time_ns():x}", "operation": operation,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "actions": actions,
    })
    _write_history(history)
    _in_history(actions)
    _remember_serato(_after_changes(actions))


def _in_history(actions) -> None:
    if isinstance(actions, UndoLog):
        actions.saved()


def _remember_serato(patches: list[dict] | None) -> None:
    """Keep what following the last operation did to Serato's files with it."""
    if patches:
        history = _load_history()
        if history:
            history[-1].setdefault("serato", []).extend(patches)
            _write_history(history)


_batch: dict = {}   # {"id", "operation", "stage", "seen"} while a batch is open


@contextlib.contextmanager
def undo_batch(operation: str, resume: str = ""):
    """Everything saved inside becomes one step of the undo history, with a
    checkpoint for each stage (set ``batch["stage"]``). It is on disk after every
    stage, so a crash or Cancel leaves what was done so far undoable. Yields
    the batch; ``batch["actions"]`` lists what was saved. ``resume``: the id of a batch
    that was interrupted; it goes on in the same history step."""
    if _batch:  # already part of a larger one
        yield _batch
        return
    _batch.update(id=f"{time.time_ns():x}", operation=operation, stage="", actions=[],
                  at=time.strftime("%Y-%m-%d %H:%M:%S"))
    if resume:
        before = next((e for e in _load_history() if e.get("id") == resume), None)
        _batch.update(id=resume, actions=list(before["actions"]) if before else [])
    try:
        yield _batch
    finally:
        _batch.clear()


def _add_to_batch(history: list[dict], operation: str, actions: list[dict], batch: dict) -> None:
    entry = next((e for e in reversed(history) if e.get("id") == batch["id"]), None)
    if entry is None:
        entry = {"operation": batch["operation"], "timestamp": batch["at"], "id": batch["id"],
                 "checkpoints": [], "actions": []}
        history.append(entry)
    stage = getattr(actions, "stage", "") or batch["stage"] or operation
    points = entry["checkpoints"]
    if points and points[-1]["stage"] == stage:
        points[-1]["count"] += len(actions)
    else:
        points.append({"stage": stage, "from": len(entry["actions"]), "count": len(actions)})
    entry["actions"] += actions
    batch["actions"] += actions
    _write_history(history)


def _load_undo() -> dict | None:
    """The most recent undoable operation, or None."""
    history = _load_history()
    return history[-1] if history else None


def _clear_undo() -> None:
    """Drop the most recent entry from the undo history."""
    try:
        _write_history(_load_history()[:-1])
    except Exception:
        pass


def _describe_action(a: dict) -> str:
    t = a.get("type")
    if t == "move":
        if TRASH_DIRNAME in Path(a["dest"]).parts:
            return f"restore {Path(a['src']).name} from trash"
        return f"{Path(a['dest']).name} → {Path(a['src']).parent}"
    if t == "rename":
        return f"{Path(a['dest']).name} → {Path(a['src']).name}"
    if t == "copy":
        return f"remove {Path(a['dest']).name}"
    if t == "replace":
        return f"bring back the damaged {Path(a['path']).name}"
    if t == "tags":
        return f"restore tags on {Path(a['path']).name}"
    if t == "auto_cues":
        what = " and ".join(w for w, on in (("tags", "tags" in a), ("cues", "serato" in a), ("comment", "comments" in a)) if on)
        return f"restore {what} on {Path(a['path']).name}"
    if t == "sections":
        return f"restore the sections of {Path(a['path']).name}"
    if t == "taught":
        return "forget the genre you gave this artist"
    if t == "playlist":
        return f"restore playlist {Path(a['path']).name}"
    if t == "serato_db":
        return "restore Serato's library"
    if t == "own_crates":
        return "take out crates that were added since"
    if t == "crate":
        return f"restore crate {Path(a['path']).stem.replace('%%', ' › ')}"
    return str(t)


def _undo_one(a: dict) -> str | None:
    """Reverse one action. Returns an error message, or None on success."""
    t = a.get("type")
    if t == "tags":
        path = Path(a["path"])
        if not path.exists():
            return f"Not found: {path.name}"
        mf = open_media(path)
        restore_tags(mf, a.get("tags", {}))
        if "art" in a:
            mf.art = base64.b64decode(a["art"]) if a["art"] else None
        mf.save()
        return None

    if t == "replace":  # a repaired file: the damaged one comes back
        if not Path(a["kept"]).is_file():
            return f"Not in the trash any more: {Path(a['kept']).name}"
        shutil.copy2(a["kept"], a["path"])
        return None
    if t == "auto_cues":
        return _undo_auto_cues(a)
    if t == "sections":
        return _undo_sections(a)
    if t == "taught":
        return _undo_taught(a)
    if t in ("crate", "playlist"):
        return _undo_crate(a)
    if t == "serato_db":
        return _undo_serato_db(a)
    if t == "own_crates":
        return undo_own_crates(a)

    src = Path(a["src"])
    dest = Path(a["dest"])
    if not dest.exists():
        # A copy that was taken out already is what undoing it is about, unless its drive is away.
        if t == "copy" and Path(a.get("library") or dest.parent).is_dir():
            return None
        return f"Not found: {dest.name}"
    if t in ("move", "rename"):
        if src.exists() and not _same_name(src, dest) and not src.samefile(dest):
            # Something new now lives at the original path — never overwrite it.
            return f"Skipped: {src.name} already exists again"
        src.parent.mkdir(parents=True, exist_ok=True)
        if t == "rename" and src.parent == dest.parent:
            _safe_rename(dest, src.name)  # handles case-only renames
        else:
            shutil.move(str(dest), str(src))
        _remove_if_empty(dest.parent)
        return None
    if t == "copy":
        if src.is_file():
            dest.unlink()  # the original source file is untouched
        else:  # this is the only copy left (or its drive isn't connected): never delete it
            base = next((b for b in (a.get("library"), get_library_dir()) if b and _is_within(dest, b)), dest.parent)
            base = Path(base)
            session = base / TRASH_DIRNAME / time.strftime("undone-%Y%m%d")
            _remember_trash_root(session.parent)
            move_to_trash(dest, base, session)
        _remove_if_empty(dest.parent)
        for d in a.get("made") or []:  # folders made for it, deepest first
            _remove_if_empty(Path(d))
        return None
    return f"Unknown action type: {t}"


def _only_copies(actions) -> int:
    """How many songs an undo takes out of the library whose original isn't there any more."""
    return sum(1 for a in actions if a.get("type") == "copy"
               and not Path(a["src"]).is_file() and Path(a["dest"]).is_file())


def _say_only_copies(n: int) -> None:
    if n:
        print(f"  {C_YELLOW}{_many(n, 'original')} gone. The library copies go to the "
              f"CrateMate trash instead of being deleted.{C_RESET}")


def forget_step(step: str) -> bool:
    """Take a step that can't be undone out of the history. Nothing on disk changes."""
    history, left = _load_history(), undo_left()
    kept = [e for e in history if e["id"] != step
            or not (e.get("failed") or left.get(step, 0) >= len(e.get("actions", ())))]
    if len(kept) == len(history):
        return False
    _write_history(kept)
    return True


def undo_left() -> dict[str, int]:
    """How many changes of each step can't be taken back now, because the file isn't there: {id: number}.
    Steps that can be undone completely aren't in it."""
    there: dict[str, bool] = {}
    moved: set[str] = set()  # undoing the later step first brings these back
    out = {}
    for e in reversed(_load_history()):
        n = 0
        for a in e.get("actions", ()):
            if a.get("type") in ("move", "rename", "replace"):
                p = a.get("dest") or a.get("kept")
            elif a.get("type") in ("crate", "serato_db", "playlist", "copy"):
                continue  # a copy that is gone needs no undoing
            else:
                p = a.get("path")
            if not p or p in moved:
                continue
            if p not in there:
                there[p] = os.path.exists(p)
            n += not there[p]
        if n:
            out[e["id"]] = n
        moved |= {a["src"] for a in e.get("actions", ()) if a.get("type") in ("move", "rename") and a.get("src")}
    return out


def _remove_if_empty(d: Path) -> None:
    """Tidy up a folder left empty by an undo (never the library root)."""
    try:
        if (d.resolve() != get_library_dir().resolve()
                and d.is_dir() and not any(d.iterdir())):
            d.rmdir()
    except OSError:
        pass


def undo_last_operation(keep_stages: int = 0, yes: bool = False, step: str = "", stage: str = "") -> None:
    """Reverse the most recent undoable operation, or any other: ``step`` is its id. ``stage``:
    only that stage of an Autopilot run. What was done afterwards stays, see undo_alone.py. Of the
    most recent one the first ``keep_stages`` stages can stay as they are. ``yes``: don't ask first."""
    recover_undo()
    history = _load_history()
    if not history:
        print(f"  {C_DIM}Nothing to undo.{C_RESET}")
        return
    if step and not any(e["id"] == step for e in history):
        raise ValueError("That step isn't in the history any more.")
    chosen = next((e for e in reversed(history) if e["id"] == step), history[-1])
    if stage and stage not in {p["stage"] for p in chosen.get("checkpoints") or ()}:
        raise ValueError(f"“{stage}” isn't part of {chosen.get('operation')}, or was undone already.")
    if chosen is not history[-1] or stage and {p["stage"] for p in chosen["checkpoints"]} != {stage}:
        undo_alone(history, chosen, stage, yes)
        return
    entry = history[-1]

    op = entry.get("operation", "unknown")
    ts = entry.get("timestamp", "")
    points = entry.get("checkpoints") or []
    keep = (points[keep_stages]["from"] if 0 < keep_stages < len(points) else 0)
    actions = entry.get("actions", [])[keep:]
    if keep:
        op += f" (back to after {points[keep_stages - 1]['stage']})"

    print(f"\n  Last operation: {C_BOLD}{op}{C_RESET}  {C_DIM}({ts}){C_RESET}")
    if len(history) > 1:
        older = ", ".join(f"{e.get('operation')} ({e.get('timestamp', '')})"
                          for e in reversed(history[-4:-1]))
        print(f"  {C_DIM}Older undoable operations: {older}"
              f"{' ...' if len(history) > 4 else ''}{C_RESET}")
    print(f"  {_many(len(actions), 'action')} to reverse:\n")

    for a in list(reversed(actions))[:10]:
        print(f"    {C_DIM}{_describe_action(a)}{C_RESET}")
    if len(actions) > 10:
        print(f"    {C_DIM}... and {len(actions) - 10} more{C_RESET}")
    print()
    only = _only_copies(actions)
    _say_only_copies(only)
    _report("undo_plan", operation=op, timestamp=ts, count=len(actions), only_copies=only,
            actions=[_describe_action(a) for a in list(reversed(actions))[:200]])

    if any(a.get("type") in ("crate", "serato_db") for a in actions) and serato_running():
        raise ValueError("Close Serato DJ first: this undo changes Serato's crates.")

    if not yes and not _confirm(f"  {C_YELLOW}Type YES to undo: {C_RESET}"):
        print(f"  {C_DIM}Cancelled.{C_RESET}")
        return

    undone = 0
    errors = 0
    done: list[dict] = []
    stuck: set[int] = set()
    # Newest first: e.g. a fix-tags rename is reverted before its tags are
    # restored at the original path.
    progress = _start_progress(len(actions), "Reverting actions")
    for i, a in enumerate(reversed(actions), 1):
        progress.update(i - 1)
        try:
            err = _undo_one(a)
        except Exception as e:
            err = f"Error: {e}"
        if err:
            print(f"    {C_RED}{err}{C_RESET}")
            errors += 1
            stuck.add(keep + len(actions) - i)
        else:
            undone += 1
            done.append(a)
        progress.update(i)

    _end_progress(progress)
    _clear_undo()
    if keep or stuck:
        # What stays, and what couldn't be undone now: a drive may be away or a file in use.
        from .undo_alone import _keep, _names_of
        left = {k: v for k, v in entry.items() if k != "failed"} | ({"failed": len(stuck)} if stuck else {})
        _keep(left, entry["actions"], _names_of(entry), [*range(keep), *sorted(stuck)])
        _write_history([*_load_history(), left])
    exact = not keep and not errors and undo_serato_patches(entry.get("serato") or [])
    _after_changes(done, undo=True, serato=not exact)
    if entry.get("operation") == "Fixed by itself":
        from .caretaker import leave_alone
        leave_alone(done)
    print(f"\n  {C_GREEN}Undone {_many(undone, 'action')}{C_RESET}" +
          (f", {C_RED}{_many(errors, 'error')}{C_RESET}. What couldn't be undone stays in the history, to try again"
           if errors else ""))
    _report("undo_done", undone=undone, failed=errors)
    remaining = len(history) - (not keep and not stuck)
    if remaining:
        print(f"  {C_DIM}{_many(remaining, 'earlier operation')} can still be undone.{C_RESET}")


def _link() -> None:
    """Names from modules that use this one too. The package calls this once
    every module is loaded."""
    global _undo_sections, _undo_taught
    from .tracksense import _undo_sections
    from .evidence import _undo_taught
    global undo_alone
    from .undo_alone import undo_alone
    global _after_changes, _undo_auto_cues, _undo_crate, _undo_serato_db, serato_running, \
        undo_own_crates, undo_serato_patches
    from .dj_export import _after_changes, _undo_auto_cues, _undo_crate, serato_running
    from .crate_manager import undo_own_crates
    from .serato_db import _undo_serato_db, undo_serato_patches
