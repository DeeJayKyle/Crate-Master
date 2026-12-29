"""Undo one step of the history, or one stage of an Autopilot run, while everything done
afterwards stays.

A later step may have worked on the same file. Then the file already holds something newer,
and must keep it. So nothing is written there; instead the later step is told what to go
back to when it is undone itself:

    House  --step 1-->  Techno  --step 2-->  Trance
    undo step 1 alone:  the file still says Trance, and undoing step 2 now gives House."""

from pathlib import Path

from .core import (
    _many,
    C_BOLD, C_DIM, C_GREEN, C_RED, C_RESET, C_YELLOW, TRASH_DIRNAME, _confirm, _end_progress, _path_key,
    _report, _start_progress,
)
from .undo import _describe_action, _only_copies, _say_only_copies, _undo_one, _write_history

_PLACES = ("path", "src", "dest", "keeper")


def _same(a, b) -> bool:
    return bool(a) and bool(b) and _path_key(str(a)) == _path_key(str(b))


def _moved(x: dict) -> bool:
    return x.get("type") in ("move", "rename")


def _touching(path: str, later: list[dict]):
    """The later actions on the file that is was at ``path``, in order, each with
    where the file was then."""
    for x in later:
        if _moved(x) and _same(x["src"], path):
            yield x, path
            path = x["dest"]
        elif _same(x.get("path"), path) or x.get("type") == "copy" and _same(x.get("src"), path):
            yield x, path


def _where(path: str, later: list[dict]) -> str:
    """Where the file that was at ``path`` is after the later actions."""
    for x in later:
        if _moved(x) and _same(x["src"], path):
            path = x["dest"]
    return path


def _new_place(old: str, new: str, later: list[dict]) -> None:
    """The file is at ``new`` instead of ``old``: later actions on it say so, up to where it
    was moved on from there."""
    for x in later:
        gone = _moved(x) and _same(x["src"], old)
        for k in _PLACES:
            if _same(x.get(k), old):
                x[k] = new
        if gone:
            return


def _hand_on(a: dict, later: list[dict]) -> dict:
    """The parts of a tag or cue action that no later one replaced. The others are given to the
    later one, as what it has to go back to."""
    mine = {k: dict(v) if isinstance(v, dict) else v for k, v in a.items()}
    for x, _ in _touching(a["path"], later):
        if x.get("type") not in ("tags", "auto_cues"):
            continue
        for part in ("tags", "serato"):
            for k in [k for k in mine.get(part, {}) if k in x.get(part, {})]:
                x[part][k] = mine[part].pop(k)
        if "art" in mine and "art" in x:
            x["art"] = mine.pop("art")
        # A comment is kept whole ("comments") or as text (among the tags), as the file allows.
        if "comments" in mine and ("comments" in x or "comments" in x.get("tags", {})):
            x.get("tags", {}).pop("comments", None)
            x["comments"], x["type"] = mine.pop("comments"), "auto_cues"
        elif "comments" in mine.get("tags", {}) and "comments" in x:
            x.pop("comments")
            x.setdefault("tags", {})["comments"] = mine["tags"].pop("comments")
    return mine


def _undo_beneath(a: dict, later: list[dict], stage: str) -> tuple[str | None, dict | None]:
    """Undo one action below later ones. Returns (error, what really changed on disk)."""
    t = a.get("type")
    if t in ("tags", "auto_cues"):
        left = _hand_on(a, later)
        if not any(left.get(k) for k in ("tags", "serato")) and "comments" not in left and "art" not in left:
            return None, None  # all of it was changed again since
        left["path"] = _where(a["path"], later)
        return _undo_one(left), left

    if t in ("move", "rename"):
        on = next((x for x in later if _moved(x) and _same(x["src"], a["dest"])), None)
        if on:  # it was renamed again: it keeps that name, and comes from the old one
            _new_place(a["dest"], a["src"], later)
            return None, None
        error = _undo_one(a)
        if not error:
            _new_place(a["dest"], a["src"], later)
        return error, a

    if t == "copy":
        now = _where(a["dest"], later)
        if any(_same(x.get("keeper"), now) or _same(x.get("keeper"), a["dest"]) for x in later):
            return f"Kept {Path(now).name}: it took the place of a duplicate since. Undo that first", None
        touched = [x for x, _ in _touching(a["dest"], later)]
        if stage and touched:
            # Only the names are taken back: the song stays, with the tags and cues it got since.
            to = Path(now).with_name(Path(a["src"]).name)
            if _same(now, a["dest"]) and not _same(now, to):
                move = {"type": "rename", "src": str(to), "dest": now}
                error = _undo_one(move)
                if not error:
                    _new_place(now, str(to), later)
                    a["dest"] = str(to)
                return error, move
            return None, None
        gone = {**a, "dest": now}
        error = _undo_one(gone)
        if not error:
            for x in touched:  # there is no such file any more
                x["gone"] = True
        return error, gone

    if t in ("sections", "taught"):
        x = next((x for x in later if x.get("type") == t and x.get("key") == a["key"]), None)
        if x:
            x["before"] = a["before"]
            return None, None
    if t == "own_crates":
        x = next((x for x in later if x.get("type") == t), None)
        if x:
            x.update(crates=a["crates"], whole=a["whole"])
            return None, None
    if t == "replace" and next(_touching(a["path"], later), None):
        return f"{Path(a['path']).name} was changed since it was repaired, so it stays", None
    # Crates and playlists look for themselves whether they were changed since.
    return _undo_one(a), a


def undo_alone(history: list[dict], entry: dict, stage: str = "", yes: bool = False) -> None:
    """Undo ``entry`` of the history (or of an Autopilot run only ``stage``) and nothing else."""
    from .dj_export import _after_changes, serato_running
    actions = entry.setdefault("actions", [])
    names = _names_of(entry)
    mine = [i for i, name in enumerate(names) if not stage or name == stage]
    newer = [a for e in history[history.index(entry) + 1:] for a in e.get("actions", [])]
    op = f"{entry.get('operation', '?')}{f': only {stage}' if stage else ''}"

    print(f"\n  Undo: {C_BOLD}{op}{C_RESET}  {C_DIM}({entry.get('timestamp', '')}){C_RESET}")
    print(f"  {_many(len(mine), 'action')} to reverse. What was done since stays.\n")
    said = [_describe_action(actions[i]) for i in reversed(mine)]
    for line in said[:10]:
        print(f"    {C_DIM}{line}{C_RESET}")
    if len(said) > 10:
        print(f"    {C_DIM}... and {len(said) - 10} more{C_RESET}")
    lost = 0 if stage else sum(
        1 for i in mine if actions[i].get("type") == "copy" and next(_touching(actions[i]["dest"], newer), None))
    if lost:
        print(f"  {C_YELLOW}{_many(lost, 'song')} it added changed since then: removed with those changes.{C_RESET}")
    only = 0 if stage else _only_copies([{**actions[i], "dest": _where(actions[i]["dest"], newer)}
                                         for i in mine if actions[i].get("type") == "copy"])
    _say_only_copies(only)
    _report("undo_plan", only_copies=only, operation=op, timestamp=entry.get("timestamp", ""), count=len(mine), actions=said[:200],
            alone=True, lost=lost)
    if any(actions[i].get("type") in ("crate", "serato_db") for i in mine) and serato_running():
        raise ValueError("Close Serato DJ first: this undo changes Serato's crates.")
    if not yes and not _confirm(f"  {C_YELLOW}Type YES to undo: {C_RESET}"):
        print(f"  {C_DIM}Cancelled.{C_RESET}")
        return

    changed, failed, chosen = [], set(), set(mine)
    progress = _start_progress(len(mine), "Reverting actions")
    for n, i in enumerate(reversed(mine), 1):
        later = [a for j, a in enumerate(actions) if j > i and j not in chosen] + newer
        try:
            error, did = _undo_beneath(actions[i], later, stage)
        except Exception as e:  # noqa: BLE001 — one file must not stop the rest
            error, did = f"Error: {e}", None
        if error:
            print(f"    {C_RED}{error}{C_RESET}")
            failed.add(i)
        elif did:
            changed.append(did)
        progress.update(n)
    _end_progress(progress)

    # What stays of the entry: other stages, what couldn't be undone, and songs that are still there.
    here = [i for i, a in enumerate(actions) if i not in chosen or i in failed or
            stage and a.get("type") == "copy" and TRASH_DIRNAME not in Path(a["dest"]).parts and Path(a["dest"]).is_file()]
    _keep(entry, actions, names, here)
    entry.pop("failed", None)
    if failed:
        entry["failed"] = len(failed)
    for e in history:
        if e is not entry and any(a.get("gone") for a in e.get("actions", [])):
            each, rest = _names_of(e), e["actions"]
            _keep(e, rest, each, [i for i, a in enumerate(rest) if not a.get("gone")])
    _write_history([e for e in history if e.get("actions")])
    _after_changes(changed, undo=True)
    if entry.get("operation") == "Fixed by itself":
        from .caretaker import leave_alone
        leave_alone(changed)
    print(f"\n  {C_GREEN}Undone {_many(len(mine) - len(failed), 'action')}{C_RESET}"
          + (f", {C_RED}{_many(len(failed), 'error')}{C_RESET}" if failed else ""))
    _report("undo_done", undone=len(mine) - len(failed), failed=len(failed))


def _names_of(entry: dict) -> list[str]:
    """The stage of each of an entry's actions."""
    names = [""] * len(entry["actions"])
    for p in entry.get("checkpoints") or ():
        names[p["from"]:p["from"] + p["count"]] = [p["stage"]] * p["count"]
    return names


def _keep(entry: dict, actions: list[dict], names: list[str], here: list[int]) -> None:
    """Leave only the actions ``here`` in an entry, with its stages counted again."""
    points: list[dict] = []
    for n, i in enumerate(here):
        if points and points[-1]["stage"] == names[i]:
            points[-1]["count"] += 1
        else:
            points.append({"stage": names[i], "from": n, "count": 1})
    entry["actions"], entry["serato"] = [actions[i] for i in here], []
    if entry.get("checkpoints"):
        entry["checkpoints"] = points
