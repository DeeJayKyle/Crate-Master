"""The crate manager, smart crates and crate templates."""

import base64
import hashlib
import re
import time
from pathlib import Path

from .core import (
    _many,
    C_DIM, C_RESET, C_YELLOW, _confirm, _path_key, _report, _same_name, get_library_dir,
    load_config, parse_library_filename, save_config,
)
from .safety import after_serato
from .undo import _new_trash_session, _save_undo
from .genres import country_named, normalize_country_genre
from .moods import MOODS, mood_named
from .db import _TRACK_SELECT, _db, _track_dict, camelot_key, decade_of, library_query
from .dj_export import (
    _SERATO_LOCK, _crate_track, _drive_root, _serato_chunk, _serato_chunks, _serato_path,
    AUTO_REFRESH, _write_atomic, backup_serato, export_serato_crates, find_serato_dirs,
    mark_own_crates, new_serato_crate, parse_serato_crate, serato_running,
)
from .serato_db import (
    DB_NAME, Presence, serato_dir_for, serato_library_index, serato_patch, updated_database,
)

# ── SERATO CRATE MANAGER ────────────────────────────────────────────────────

def _crate_paths(crate: Path) -> list[dict]:
    root, there = _drive_root(crate), Presence()
    try:
        paths = parse_serato_crate(crate.read_bytes())
    except (OSError, ValueError):
        return []
    return [{"rel": p, "path": str(root / p), "exists": there(root / p)} for p in paths]


def crate_tracks(crate: str | Path) -> list[dict]:
    """A crate's tracks in order, with what the database (or Serato's own
    library) knows about them."""
    items = _crate_paths(_own_crate(crate))
    own = serato_library_index(Path(crate).parent.parent) if items else {}
    with _db() as con:
        for x in items:
            r = con.execute(f"SELECT * FROM ({_TRACK_SELECT}) WHERE pkey=?",
                            (_path_key(x["path"]),)).fetchone()
            if r:
                x.update({k: v for k, v in _track_dict(r).items() if k != "path"})
            else:
                a, t, m = parse_library_filename(x["path"])
                s = own.get(_path_key(x["rel"]), {})
                e = re.search(r"\[E(\d+)\]", s.get("comments", ""))
                try:
                    bpm = float(s.get("bpm") or 0) or None
                except ValueError:
                    bpm = None
                year = re.search(r"\d{4}", s.get("year", ""))
                x.update(name=Path(x["path"]).name, artist=s.get("artist") or a,
                         title=s.get("title") or t + (f" ({m})" if m else ""), bpm=bpm,
                         camelot=camelot_key(s.get("initial_key")), key=s.get("initial_key", ""),
                         genre=s.get("genre", ""), year=int(year[0]) if year else None,
                         duration=s.get("duration"), energy=int(e[1]) if e else None,
                         labels=[], cues=[], rating=0)
    return items


def _own_crate(crate: str | Path) -> Path:
    """The crate file, checked to be one of Serato's."""
    p = Path(crate)
    if p.suffix.lower() != ".crate" or p.parent.name != "Subcrates" or \
            p.parent.parent.name != "_Serato_":
        raise ValueError(f"Not a Serato crate: {p.name}")
    return p


def crate_filename(name: str) -> str:
    """"House › Deep" → "House%%Deep.crate"."""
    parts = [x.strip() for x in re.split(r"\s*(?:%%|›|/)\s*", str(name)) if x.strip()]
    if not parts:
        raise ValueError("Give the crate a name.")
    for x in parts:
        if re.search(r'[<>:"\\|?*\x00-\x1f%]', x) or x.endswith(".") or len(x) > 100:
            raise ValueError(f"A crate can't be called “{x}”.")
    return "%%".join(parts) + ".crate"


def _keys_in(data: bytes | None) -> dict[str, str]:
    return {_path_key(r): r for r in parse_serato_crate(data)} if data else {}


def change_crates(changes: dict[Path, bytes | None], operation: str,
                  undo: list[dict] | None = None, present: dict[Path, list[Path]] | None = None,
                  drop: dict[Path, set] | None = None, quiet: bool = False) -> None:
    """Write crates (None deletes one) after a backup, as one undo step. Tracks new
    to a crate also go into Serato's library file, and deleted crates into the trash.

    ``undo``: actions done before this that belong to the same step. ``present``:
    {_Serato_ folder: files} that are back; ``drop``: {folder: path keys} its library
    loses. ``changes`` can hold a library file too. ``quiet``: no step in the history."""
    undo = undo if undo is not None else []
    changes = {p: d for p, d in changes.items()
               if d != (p.read_bytes() if p.is_file() else None)}
    if not changes and not present and not drop:
        if not quiet:
            _save_undo(operation, undo)
            print("  Nothing to change")
        return
    if serato_running():
        raise ValueError("Close Serato DJ first: it rewrites its crates when it quits.")
    crates = {p: d for p, d in changes.items() if p.suffix.lower() == ".crate"}
    home = {p: p.parent.parent if p in crates else p.parent for p in changes}
    trash = None
    with _SERATO_LOCK:
        for d in {*home.values(), *(present or {}), *(drop or {})}:
            root = _drive_root(d)
            files = {_path_key(str(f)): f for f in (present or {}).get(d, [])}
            for p, data in crates.items():
                if home[p] == d:
                    had = _keys_in(p.read_bytes() if p.is_file() else None)
                    files.update({k: root / r for k, r in _keys_in(data).items() if k not in had})
            db = d / DB_NAME
            now = db.read_bytes() if db.is_file() else None
            try:
                data, n = updated_database(changes.get(db, now), d, files.values(),
                                           drop=(drop or {}).get(d, ()))
                if any(n.values()):
                    changes[db] = data
            except ValueError as e:
                print(f"  {C_YELLOW}Serato's library on {root} was left as it is ({e}){C_RESET}")
            if d.is_dir():
                backup_serato(d, AUTO_REFRESH if quiet else operation)
        kept = {d for d in crates.values() if d is not None}
        try:
            for p, data in changes.items():
                before = p.read_bytes() if p.is_file() else None
                gone = {}
                if data is None:
                    if before is not None and before not in kept:  # deleted, not renamed
                        library = get_library_dir()
                        trash = trash or _new_trash_session(library if library.is_dir() else
                                                            p.parent.parent)
                        copy = trash / "Serato crates" / _drive_label(p) / p.name
                        copy.parent.mkdir(parents=True, exist_ok=True)
                        copy.write_bytes(before)
                        gone = {"trash": str(copy)}
                    p.unlink(missing_ok=True)
                else:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    _write_atomic(p, data)
                if p.name == DB_NAME:
                    undo.append(serato_patch(p, before, data))
                    continue
                undo.append({"type": "crate", "path": str(p), "added": [], **gone,
                             "before": base64.b64encode(before).decode() if before is not None else None,
                             "after": hashlib.sha1(data).hexdigest() if data is not None else None})
        finally:
            if not quiet:
                _save_undo(operation, undo)


def without_doubles(rels: list[str]) -> list[str]:
    first: dict[str, str] = {}
    for r in rels:
        first.setdefault(_path_key(r), r)
    return list(first.values())


def _drive_label(path: Path) -> str:
    """A drive's name that can be a folder: "D", "MUSIC SSD"."""
    root = _drive_root(path)
    return re.sub(r'[<>:"/\\|?*]', "", root.name or str(root)).strip() or "Main drive"


def _with_tracks(data: bytes, rels: list[str]) -> bytes:
    """A crate's bytes with its tracks replaced; other data is kept."""
    old = {}
    rest = b""
    for tag, body in _serato_chunks(data):
        if tag == "otrk":
            p = next((d.decode("utf-16-be").rstrip("\0") for t, d in _serato_chunks(body)
                      if t == "ptrk"), None)
            if p is not None:
                old.setdefault(_path_key(p), body)
                continue
        rest += _serato_chunk(tag, body)
    return rest + b"".join(_serato_chunk("otrk", old[_path_key(r)]) if _path_key(r) in old
                           else _crate_track(r) for r in rels)


def _camelot_distance(a: str, b: str) -> float:
    """0 = same key, 1 = mixes well, more = clashes. Unknown keys are neutral."""
    if not a or not b:
        return 2.0
    n = abs(int(a[:-1]) - int(b[:-1])) % 12
    n = min(n, 12 - n)
    if a[-1] == b[-1]:
        return float(n)
    return 1.0 if n == 0 else n + 1.0


def harmonic_order(tracks: list[dict]) -> list[dict]:
    """Order tracks so neighbours mix in key and tempo rises gently."""
    def cost(a, b):
        up = (b["bpm"] or a["bpm"] or 0) - (a["bpm"] or b["bpm"] or 0)
        return _camelot_distance(a["camelot"], b["camelot"]) * 1.5 + \
            (up * 0.35 if up >= 0 else -up * 0.7)
    left = sorted(tracks, key=lambda t: (t["bpm"] is None, t["bpm"] or 0))
    if len(left) < 3:
        return left
    out = [left.pop(0)]
    while left:
        i = min(range(len(left)), key=lambda k: cost(out[-1], left[k]))
        out.append(left.pop(i))
    if len(out) <= 400:  # untangle the leftovers a greedy walk ends with
        slowest = out[0]["bpm"] or 0

        def link(a, b):
            if a is None:  # opening with a fast track is a cost too
                return ((b["bpm"] or slowest) - slowest) * 0.7
            return cost(a, b) if b is not None else 0.0
        for _ in range(3):
            moved = False
            for i in range(len(out)):
                x, rest = out[i], out[:i] + out[i + 1:]
                ends = [None, *rest, None]
                gain = link(ends[i], x) + link(x, ends[i + 1]) - link(ends[i], ends[i + 1])
                best, at = 0.01, None
                for j in range(len(rest) + 1):
                    a, b = ends[j], ends[j + 1]
                    add = link(a, x) + link(x, b) - link(a, b)
                    if gain - add > best:
                        best, at = gain - add, j
                if at is not None:
                    out = rest[:at] + [x] + rest[at:]
                    moved = True
            if not moved:
                break
    return out


def set_flow(tracks: list[dict]) -> list[dict]:
    """The order to play a crate in: from calm to full energy, each track in a
    key that mixes with the one before (8A → 8A, 9A, 7A, 8B), tempo rising."""
    if len(tracks) < 3:
        return sorted(tracks, key=lambda t: (t.get("energy") or 99, t.get("bpm") or 999))
    import numpy as np
    n = len(tracks)
    keys = [t.get("camelot") or "" for t in tracks]
    num = np.array([int(k[:-1]) if k else 0 for k in keys])
    minor = np.array([k[-1:] == "A" for k in keys])
    known = num > 0
    bpm = np.array([float(t.get("bpm") or 0) for t in tracks])
    bpm[bpm == 0] = np.median(bpm[bpm > 0]) if (bpm > 0).any() else 120
    energy = np.array([float(t.get("energy") or 0) for t in tracks])
    energy[energy == 0] = np.median(energy[energy > 0]) if (energy > 0).any() else 5
    def walk(at: int) -> tuple[float, list[int]]:
        left = np.ones(n, bool)
        out, total = [at], 0.0
        left[at] = False
        for _ in range(n - 1):
            rest = np.flatnonzero(left)
            step = np.abs(num[rest] - num[at]) % 12
            step = np.minimum(step, 12 - step).astype(float)
            far = np.where(minor[rest] == minor[at], step, np.where(step == 0, 1, step + 1))
            far = np.where(known[rest] & known[at], far, 2.0)
            up, faster = energy[rest] - energy[at], bpm[rest] - bpm[at]
            cost = (1.5 * far + np.where(up >= 0, 2.5 * up, -4 * up)
                    + np.where(faster >= 0, 0.2 * faster, -0.3 * faster))
            # Whoever is left behind at a low energy would spoil the climb later.
            pick = int(np.argmin(cost + 2.0 * (energy[rest] - energy[rest].min())))
            total += float(cost[pick])
            at = int(rest[pick])
            out.append(at)
            left[at] = False
        return total, out

    # Where to start matters most in a small crate: try a few openers.
    openers = np.lexsort((bpm, energy))[:12 if n <= 500 else 1]
    openers = [int(i) for i in openers if energy[i] == energy.min()]
    out = min((walk(i) for i in openers), key=lambda w: w[0])[1]
    return [tracks[i] for i in out]


def flow_order(rels: list[str], serato_dir: Path, fresh: dict | None = None) -> list[str]:
    """Paths of a crate in set_flow order; tracks nothing is known about go last.
    ``fresh``: what was just learnt, {path key: {energy, bpm, camelot}}."""
    root = _drive_root(serato_dir)
    fresh = fresh or {}
    known, unknown = [], []
    with _db() as con:
        for rel in rels:
            key = _path_key(str(root / rel))
            r = con.execute("SELECT bpm, camelot, energy FROM tracks WHERE pkey=?",
                            (key,)).fetchone()
            t = {**(dict(r) if r else {}), "rel": rel}
            t.update({k: v for k, v in fresh.get(key, {}).items() if v and not t.get(k)
                      or k == "energy" and v})
            (known if t.get("bpm") or t.get("energy") else unknown).append(t)
    return [t["rel"] for t in [*set_flow(known), *unknown]]


CRATE_ORDERS = {"artist": "Artist", "title": "Title", "bpm": "BPM", "camelot": "Key",
                "energy": "Energy", "year": "Year", "harmonic": "Harmonic mix",
                "flow": "Set flow: key, rising energy, BPM"}


def _ordered(tracks: list[dict], by: str) -> list[dict]:
    if by not in CRATE_ORDERS:
        raise ValueError(f"Can't sort by {by}")
    if by == "harmonic":
        return harmonic_order(tracks)
    if by == "flow":
        return set_flow(tracks)
    if by == "camelot":
        return sorted(tracks, key=lambda t: (not t["camelot"], int((t["camelot"] or "0A")[:-1]),
                                             t["camelot"], t["bpm"] or 0))
    if by in ("bpm", "energy", "year"):
        return sorted(tracks, key=lambda t: (t.get(by) is None, t.get(by) or 0))
    return sorted(tracks, key=lambda t: (t[by] or "").lower())


@after_serato("Change crates", ask=lambda o: o["action"] in ("delete", "merge", "clean"))
def manage_crate(action: str, crate: str = "", name: str = "", into: str = "", order: str = "",
                 paths: list[str] | None = None, dry_run: bool = False,
                 cascade: bool = True) -> None:
    """create · rename (or move: "Parent › Name") · delete · merge · sort ·
    clean (drop missing tracks) · dedup · add · remove · arrange (``paths`` in the
    wanted order) · copy and move (``paths`` to the crate ``into``). Undoable, with a
    backup. ``cascade``: deleting a crate deletes the crates inside it too."""
    library = get_library_dir()
    if action == "create":
        dirs = find_serato_dirs(library) or [serato_dir_for(library)]
        src = None
        home = max(dirs, key=lambda d: (sum(_serato_path(Path(p), d) is not None
                                            for p in paths or []), dirs.index(d)))
        dest = (_own_crate(into).parent if into else home / "Subcrates") / crate_filename(name)
        if dest.exists():
            raise ValueError("A crate with that name already exists.")
        rels = [r for p in paths or [] if (r := _serato_path(Path(p), dest.parent.parent))]
        changes, text = {dest: new_serato_crate(rels)}, f"Create crate {name}"
        changes.update(_on_other_drives(dest, paths))
    else:
        src = _own_crate(crate)
        label = src.stem.replace("%%", " › ")
        if not src.is_file() and action != "rename":
            raise ValueError(f"Crate not found: {label}")
    if action in ("rename", "delete"):
        family = [f for f in src.parent.glob("*.crate")
                  if f == src or f.stem.lower().startswith(src.stem.lower() + "%%")]
        if action == "delete" and not cascade:
            family = [f for f in family if f == src]
        if action == "delete":
            changes = {f: None for f in family}
            text = f"Delete crate {label}"
            extra = len(family) - (src in family)
            question = f"delete {label}" + (f" and its {_many(extra, 'subcrate')}" if extra else "")
            question += "? The music files stay"
        else:
            new = crate_filename(name)[:-6]
            if new.lower().startswith(src.stem.lower() + "%%"):
                raise ValueError("A crate can't go inside itself.")
            changes = {}
            for f in family:
                to = f.with_name(new + f.stem[len(src.stem):] + ".crate")
                if to.exists() and to not in family and not to.samefile(f):
                    raise ValueError(f"{to.stem.replace('%%', ' › ')} already exists.")
                if not _same_name(to, f):
                    if to.exists():  # only the case differs
                        raise ValueError("Changing only capitals isn't possible here. "
                                         "Rename it to something else first.")
                    changes[to] = f.read_bytes()
                    changes[f] = None
            order_file = src.parent.parent / ORDER_FILE
            renamed = _reorder(order_file, lambda names: [
                new + n[len(src.stem):] if n.lower() == src.stem.lower() or
                n.lower().startswith(src.stem.lower() + "%%") else n for n in names])
            if renamed:
                changes[order_file] = renamed
            text = f"Rename crate {label}"
    elif action == "merge":
        dest = _own_crate(into)
        if dest == src:
            raise ValueError("Choose two different crates.")
        if dest.parent != src.parent:
            raise ValueError("These crates are on different drives.")
        have = parse_serato_crate(dest.read_bytes())
        keys = {_path_key(p) for p in have}
        more = [p for p in parse_serato_crate(src.read_bytes()) if _path_key(p) not in keys]
        changes = {dest: dest.read_bytes() + b"".join(map(_crate_track, more)), src: None}
        text = f"Merge crate {label}"
        question = f"add {_many(len(more), 'song')} to {dest.stem.replace('%%', ' › ')} and delete {label}"
    elif action in ("copy", "move"):
        dest = _own_crate(into)
        if dest == src or not dest.is_file():
            raise ValueError("Choose another crate.")
        keys = {_path_key(str(Path(p))) for p in paths or []}
        chosen = [t for t in crate_tracks(src) if _path_key(str(Path(t["path"]))) in keys]
        have = {_path_key(r) for r in parse_serato_crate(dest.read_bytes())}
        new, fits = [], []
        for t in chosen:
            r = _serato_path(Path(t["path"]), dest.parent.parent)
            if r is None:
                continue
            fits.append(_path_key(t["rel"]))
            if _path_key(r) not in have:
                new.append(r)
        if len(fits) < len(chosen):
            print(f"  {C_YELLOW}{_many(len(chosen) - len(fits), 'song')} left out: on another "
                  f"drive than that crate{C_RESET}")
        changes = {dest: dest.read_bytes() + b"".join(map(_crate_track, new))}
        if action == "move":
            changes[src] = _with_tracks(src.read_bytes(), [
                r for r in parse_serato_crate(src.read_bytes()) if _path_key(r) not in fits])
        text = f"{action.capitalize()} {_many(len(fits), 'song')} to {dest.stem.replace('%%', ' › ')}"
    elif action in ("sort", "clean", "add", "remove", "dedup", "arrange"):
        data = src.read_bytes()
        tracks = crate_tracks(src)
        if action == "sort":
            rows, text = _ordered(tracks, order), f"Sort crate {label}"
            rels = [t["rel"] for t in rows]
            _report("crate_order", crate=label, order=order, tracks=[
                {k: t.get(k) for k in ("path", "artist", "title", "bpm", "camelot", "energy")}
                for t in rows])
        elif action == "clean":
            rels, text = [t["rel"] for t in tracks if t["exists"]], f"Clean crate {label}"
            question = f"take {_many(len(tracks) - len(rels), 'missing song')} out of {label}"
        elif action == "dedup":
            rels = without_doubles([t["rel"] for t in tracks])
            text = f"Remove {_many(len(tracks) - len(rels), 'double song')} from {label}"
        elif action == "arrange":
            place = {_path_key(str(Path(p))): i for i, p in enumerate(paths or [])}
            rels = [t["rel"] for t in sorted(tracks, key=lambda t: place.get(
                _path_key(str(Path(t["path"]))), len(place)))]
            text = f"Arrange crate {label}"
        else:
            keys = {_path_key(str(Path(p))) for p in paths or []}
            text = f"{'Add to' if action == 'add' else 'Remove from'} crate {label}"
            if action == "remove":
                rels = [t["rel"] for t in tracks if _path_key(str(Path(t["path"]))) not in keys]
            else:
                have = {_path_key(t["rel"]) for t in tracks}
                new = [r for p in paths or [] if (r := _serato_path(Path(p), src.parent.parent))]
                rels = [t["rel"] for t in tracks] + [r for r in new if _path_key(r) not in have]
        changes = {src: _with_tracks(data, rels)}
        if action == "add":
            changes.update(_on_other_drives(src, paths))
    elif action != "create":
        raise ValueError(f"Unknown crate action: {action}")
    _report("crate_plan", action=action, text=text, files=len(changes))
    print(f"  {text}")
    if dry_run:
        print("  DRY RUN — no crates changed")
        return
    if action in ("delete", "merge", "clean") and not _confirm(
            f"  {C_YELLOW}Type YES to {question}: {C_RESET}"):
        print(f"  {C_DIM}Cancelled.{C_RESET}")
        return
    change_crates(changes, text)


def _on_other_drives(crate: Path, paths: list[str] | None) -> dict[Path, bytes]:
    """A crate only holds songs of its own drive. Songs from another drive go into the
    crate of the same name there, as Serato does it; it shows both as one."""
    out: dict[Path, bytes] = {}
    for p in paths or []:
        if _serato_path(Path(p), crate.parent.parent) is None:
            d = serato_dir_for(p)
            f, rel = d / "Subcrates" / crate.name, _serato_path(Path(p), d)
            data = out.get(f) or (f.read_bytes() if f.is_file() else new_serato_crate([]))
            if rel and _path_key(rel) not in _keys_in(data):
                out[f] = data + _crate_track(rel)
    return out


# ── the order of the crates ──
#
# Serato keeps it in "neworder.pref": UTF-16 text with a [crate]Name line for each.
# It is only changed when it looks exactly as expected.

ORDER_FILE = "neworder.pref"


def _order_lines(path: Path) -> tuple[str, str, list[str]] | None:
    try:
        data = path.read_bytes()
        code = "utf-16-be" if data[:2] in (b"\0[", b"\xfe\xff") else "utf-16-le"
        text = data.decode(code)
        if text.encode(code) != data:
            return None
    except (OSError, UnicodeError):
        return None
    end = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(end)
    if lines[0].lstrip("\ufeff").strip() != "[begin record]" or "[end record]" not in lines:
        return None
    return code, end, lines


def crate_order(serato_dir: Path) -> list[str]:
    """Crate names as Serato lists them; [] when it keeps no order."""
    got = _order_lines(Path(serato_dir) / ORDER_FILE)
    return [x[7:] for x in got[2] if x.startswith("[crate]")] if got else []


def _reorder(path: Path, change) -> bytes | None:
    """The order file with ``change`` applied to its list of names, or None."""
    got = _order_lines(path)
    if not got:
        return None
    code, end, lines = got
    at = [i for i, x in enumerate(lines) if x.startswith("[crate]")]
    if not at or at != list(range(at[0], at[0] + len(at))):
        return None
    names = change([lines[i][7:] for i in at])
    lines[at[0]:at[0] + len(at)] = [f"[crate]{n}" for n in names]
    return end.join(lines).encode(code)


@after_serato("Move crate")
def place_crate(crate: str, before: str = "", dry_run: bool = False) -> None:
    """Show a crate (and those inside it) in front of another one in Serato, or last."""
    src, ref = _own_crate(crate), _own_crate(before) if before else None
    if ref and src.parent != ref.parent:
        raise ValueError("These crates are on different drives.")
    me = src.stem.lower()

    def change(names):
        mine = [n for n in names if n.lower() == me or n.lower().startswith(me + "%%")] or [src.stem]
        rest = [n for n in names if n not in mine]
        at = next((i for i, n in enumerate(rest) if ref and n.lower() == ref.stem.lower()), len(rest))
        return rest[:at] + mine + rest[at:]
    path = src.parent.parent / ORDER_FILE
    data = _reorder(path, change)
    if data is None:
        raise ValueError("Serato lists these crates by name. Once you have moved a crate in Serato "
                         "itself, CrateMate can change their order too.")
    if not dry_run:
        change_crates({path: data}, f"Move crate {src.stem.replace('%%', ' › ')}")


# ── smart crates and templates ──

_RULE_FIELDS = {"genre": "text", "artist": "text", "title": "text", "album": "text",
                "comment": "text", "mood": "text", "country": "text", "decade": "text", "folder": "text", "camelot": "text", "vocal": "text",
                "label": "label", "version": "version", "year": "number", "bpm": "number", "energy": "number",
                "rating": "number", "intro": "number", "duration": "number", "added_days": "days"}


def _rule_sql(rule: dict) -> tuple[str, list]:
    field, op, value = rule.get("field"), rule.get("op"), rule.get("value")
    kind = _RULE_FIELDS.get(field)
    if kind is None:
        raise ValueError(f"Unknown rule: {field}")
    if kind == "label":
        q = "EXISTS(SELECT 1 FROM json_each(labels) WHERE value=? COLLATE NOCASE)"
        return ("NOT " if op == "is_not" else "") + q, [str(value)]
    if kind == "version":
        many = [str(x).strip() for x in (value if isinstance(value, list) else str(value or "").split(",")) if str(x).strip()]
        if not many:
            raise ValueError("“version” needs a value.")
        return (("NOT " if str(op).endswith("not") else "") + "("
                + " OR ".join("instr(lower(coalesce(versions,'')),?)>0" for _ in many) + ")",
                [f",{x.lower()}," for x in many])
    if kind == "days":
        return "added>=?", [time.time() - float(value) * 86400]
    if kind == "number" and op == "between":
        low, high = value if isinstance(value, (list, tuple)) and len(value) == 2 else (None, None)
        parts = [_rule_sql({"field": field, "op": o, "value": v})
                 for o, v in (("at_least", low), ("at_most", high)) if v not in (None, "")]
        if not parts:
            raise ValueError(f"“{field}” needs a number.")
        return " AND ".join(q for q, _ in parts), [a for _, args in parts for a in args]
    if kind == "number":
        sign = {"is": "=", "is_not": "<>", "at_least": ">=", "at_most": "<="}.get(op)
        try:
            number = float(value)
        except (TypeError, ValueError):
            sign = None
        if sign is None:
            raise ValueError(f"“{field}” needs a number.")
        return f"{field}{sign}?", [number]
    text = str(value or "").strip()
    if not text and op != "is":
        raise ValueError(f"“{field}” needs a value.")
    if op in ("is", "is_not"):
        many = [str(x).strip() for x in value] if isinstance(value, list) else [x.strip() for x in text.split(",")]
        return (f"coalesce({field},'') COLLATE NOCASE {'NOT ' if op == 'is_not' else ''}IN "
                f"({','.join('?' * len(many))})", many)
    if op in ("contains", "contains_not"):
        esc = re.sub(r"([%_\\])", r"\\\1", text)
        return (f"coalesce({field},'') {'NOT ' if op == 'contains_not' else ''}LIKE ? ESCAPE '\\'",
                [f"%{esc}%"])
    raise ValueError(f"Unknown comparison: {op}")


def smart_crate_tracks(crate: dict) -> list[dict]:
    rules = crate.get("rules") or []
    if not rules:
        raise ValueError("Add at least one rule.")
    parts = [_rule_sql(r) for r in rules]
    joiner = " OR " if crate.get("match") == "any" else " AND "
    with _db() as con:
        rows = con.execute(
            f"SELECT * FROM ({_TRACK_SELECT}) WHERE missing=0 AND ("
            + joiner.join(f"({q})" for q, _ in parts) + ") ORDER BY artist COLLATE NOCASE",
            [a for _, args in parts for a in args]).fetchall()
    tracks = _ordered([_track_dict(r) for r in rows], crate.get("order") or "artist")
    limit = int(crate.get("limit") or 0)
    return tracks[:limit] if limit > 0 else tracks


def get_smart_crates() -> list[dict]:
    saved = load_config().get("smart_crates")
    return saved if isinstance(saved, list) else []


def save_smart_crate(crate: dict, delete: bool = False) -> list[dict]:
    """Save (or remove) a smart crate's rules. Its Serato crate isn't touched."""
    name = str(crate.get("name") or "").strip()
    crate_filename(name)
    crates = [c for c in get_smart_crates() if c["name"].lower() != name.lower()]
    if not delete:
        clean = {"name": name, "match": "any" if crate.get("match") == "any" else "all",
                 "rules": [{k: r.get(k) for k in ("field", "op", "value")}
                           for r in crate.get("rules") or []],
                 "order": crate.get("order") or "artist", "limit": int(crate.get("limit") or 0)}
        smart_crate_tracks(clean)  # raises when a rule makes no sense
        crates.append(clean)
    config = load_config()
    config["smart_crates"] = sorted(crates, key=lambda c: c["name"].lower())
    save_config(config)
    return get_smart_crates()


@after_serato("Refresh smart crates")
def refresh_smart_crates(names: list[str] | None = None, dry_run: bool = False,
                         quiet: bool = False) -> None:
    """Write smart crates into Serato under CrateMate › Smart. Only crates
    CrateMate made itself are ever replaced. ``quiet``: the refresh after a change;
    only crates that are there, and no step of its own in the history."""
    library = get_library_dir()
    dirs = find_serato_dirs(library)
    if not dirs:
        raise ValueError("No Serato library found.")
    config = load_config()
    mine = set(config.get("smart_crate_files") or [])
    changes: dict[Path, bytes] = {}
    for c in get_smart_crates():
        if names and c["name"] not in names:
            continue
        tracks = smart_crate_tracks(c)
        if not quiet:
            print(f"  {c['name']}: {_many(len(tracks), 'song')}")
            _report("smart_crate", name=c["name"], tracks=len(tracks), dry_run=dry_run)
        for d in dirs:
            rels = [r for t in tracks if (r := _serato_path(Path(t["path"]), d))]
            f = d / "Subcrates" / crate_filename(f"CrateMate › Smart › {c['name']}")
            if f.exists() and str(f) not in mine:
                print(f"    {C_YELLOW}{f.stem} exists and isn't CrateMate's — left alone{C_RESET}")
                continue
            if f.exists() or rels and not quiet:
                changes[f] = _with_tracks(f.read_bytes() if f.exists() else new_serato_crate([]),
                                          rels)
    if dry_run or not changes:
        return
    change_crates(changes, "Refresh smart crates", quiet=quiet)
    mark_own_crates(changes)
    config = load_config()
    config["smart_crate_files"] = sorted(mine | {str(f) for f in changes})
    save_config(config)


def read_smart_rules(text: str) -> list[dict]:
    """Rules from words: "90s & 2000s Ugandan Reggae + Jamaican Dancehall, 95-112 BPM,
    Energy 6-9, no vocals", or from name=value pairs: "country=Uganda; bpm=95-112"."""
    s = " " + re.sub(r"[–—]", "-", str(text or "")).strip() + " "
    rules: list[dict] = []

    def rule(field, op, value):
        rules.append({"field": field, "op": op, "value": value})

    def take(rx: str, use) -> None:
        nonlocal s
        for m in re.finditer(rx, s, re.I):
            use(m)
        s = re.sub(rx, " , ", s, flags=re.I)

    def span(field, low, high):
        if high is None or float(low) == float(high):
            rule(field, "is", float(low))
        else:
            rule(field, "between", sorted((float(low), float(high))))
    if "=" in s:
        for part in filter(str.strip, re.split(r"[;\n]", s)):
            field, _, value = (x.strip() for x in part.partition("="))
            field = {"key": "camelot", "vocals": "vocal", "years": "year"}.get(field.lower(), field.lower())
            m = re.fullmatch(r"E?(\d+(?:\.\d+)?)\s*(?:-\s*E?(\d+(?:\.\d+)?)|(\+))?", value, re.I)
            if _RULE_FIELDS.get(field) == "number" and m:
                rule(field, "at_least", float(m[1])) if m[3] else span(field, m[1], m[2])
            else:
                values = [x.strip() for x in value.split(",") if x.strip()]
                if field == "vocal":
                    values = ["Inst" if v.lower().startswith("inst") else "Vocal" for v in values]
                elif field == "mood":
                    values = [mood_named(v) or v for v in values]
                elif field == "country":
                    values = [country_named(v) or v for v in values]
                elif field == "genre":
                    values = [normalize_country_genre(v)["genre"] or v for v in values]
                rule(field, "is", values)
        return rules
    take(r"\b(\d{2,3}(?:\.\d+)?)\s*(?:-|to)\s*(\d{2,3}(?:\.\d+)?)\s*bpm\b", lambda m: span("bpm", m[1], m[2]))
    take(r"\bbpm\s*(?:from\s*)?(\d{2,3})\s*(?:-|to)\s*(\d{2,3})\b", lambda m: span("bpm", m[1], m[2]))
    take(r"\b(over|above|from|under|below|up to)\s+(\d{2,3})\s*bpm\b",
         lambda m: rule("bpm", "at_most" if m[1].lower()[:2] in ("un", "be", "up") else "at_least", float(m[2])))
    take(r"\b(\d{2,3})\s*bpm\b", lambda m: span("bpm", float(m[1]) - 1, float(m[1]) + 1))
    take(r"\benergy\s*(?:level\s*)?E?(\d{1,2})\s*(?:-|to)\s*E?(\d{1,2})\b", lambda m: span("energy", m[1], m[2]))
    take(r"\bE(\d{1,2})\s*(?:-|to)\s*E?(\d{1,2})\b", lambda m: span("energy", m[1], m[2]))
    take(r"\benergy\s*E?(\d{1,2})\s*\+", lambda m: rule("energy", "at_least", float(m[1])))
    take(r"\benergy\s*E?(\d{1,2})\b", lambda m: span("energy", m[1], None))
    for words, op, value in (("high", "at_least", 7.0), ("medium|mid", "between", [5.0, 6.0]), ("low", "at_most", 4.0)):
        take(rf"\b(?:{words})[- ]energy\b", lambda m, op=op, value=value: rule("energy", op, value))
    decades: list[str] = []
    take(r"\b((?:19|20)?\d0)['’]?s\b\+?", lambda m: decades.append(
        decade_of(int(m[1]) if len(m[1]) == 4 else 1900 + int(m[1]) if int(m[1]) >= 30 else 2000 + int(m[1]))))
    if decades:
        rule("decade", "is", decades)
    take(r"\b((?:19|20)\d\d)\s*(?:-|to)\s*((?:19|20)\d\d)\b", lambda m: span("year", m[1], m[2]))
    take(r"\b(?:since|after|from)\s+((?:19|20)\d\d)\b", lambda m: rule("year", "at_least", float(m[1])))
    take(r"\b(?:before|until)\s+((?:19|20)\d\d)\b", lambda m: rule("year", "at_most", float(m[1])))
    take(r"\b((?:19|20)\d\d)\b", lambda m: span("year", m[1], None))
    keys: list[str] = []
    take(r"\b(1[0-2]|0?[1-9])([AB])\b", lambda m: keys.append(f"{int(m[1])}{m[2].upper()}"))
    if keys:
        rule("camelot", "is", keys)
    take(r"\b(?:no|without) vocals?\b|\binstrumentals?\b", lambda m: rule("vocal", "is", "Inst"))
    take(r"\b(?:with )?vocals?\b", lambda m: rule("vocal", "is", "Vocal"))
    moods, genres, countries, left = [], [], [], []
    versions: list[str] = []
    take(r"\b(clean|dirty|intro|acapella|extended|radio edit|quick hit)s?(?: versions?| edits?| mix(?:es)?)?\b(?! bandit)",
         lambda m: versions.append(m[1].title()))
    if versions:
        rule("version", "is", list(dict.fromkeys(versions)))
    for m in MOODS:
        if m.lower() in s.lower():
            moods.append(m)
            s = re.sub(re.escape(m), ",", s, flags=re.I)
    for part in re.split(r"\s*(?:[,;+/|]|\bor\b)\s*", s.replace(" & ", " \x01 ")):
        part = re.sub(r"\b(?:tracks?|songs?|music|only|crate|mood|all|the|my|in|with|and|key|genres?)\b", " ", part, flags=re.I)
        part = re.sub(r"\s+", " ", part.replace("\x01", "&")).strip(" &-.")
        if not part:
            continue
        got = normalize_country_genre(part)
        if country_named(part):
            countries.append(country_named(part))
        elif got["genre"]:
            genres.append(got["genre"])
        elif mood_named(part):
            moods.append(mood_named(part))
        else:
            left.append(part)
    if left:
        raise ValueError(f"Not understood: {', '.join(left)}")
    for field, values in (("genre", genres), ("country", countries), ("mood", moods)):
        if values:
            rule(field, "is", list(dict.fromkeys(values)))
    return rules


def create_smart_rule_crate(name: str, rules: list[dict] | str, match: str = "all", order: str = "flow",
                            limit: int = 0, dry_run: bool = False) -> list[dict]:
    """A crate that fills itself by rules: country, genre, decade, year, BPM, energy, mood,
    key, vocals. Saved, written into Serato in set order and undoable; it is brought up to
    date whenever the library changes. ``rules``: a list, or a sentence."""
    if isinstance(rules, str):
        rules = read_smart_rules(rules)
    crate = {"name": name, "rules": rules, "match": match, "order": order, "limit": limit}
    tracks = smart_crate_tracks(crate)
    for r in rules:
        value = r["value"]
        print(f"    {r['field']} {r['op'].replace('_', ' ')} "
              f"{', '.join(map(str, value)) if isinstance(value, list) else value}")
    if dry_run:
        print(f"  {name}: {_many(len(tracks), 'song')} would be in it")
        for t in tracks[:15]:
            print(f"    {t['camelot'] or '-':>3}  E{t['energy'] or '-'}  {t['bpm'] or 0:>5.1f}  {t['artist']} - {t['title']}")
        return tracks
    save_smart_crate(crate)
    refresh_smart_crates([name])
    return tracks


def _energy_tier(e: int) -> str:
    return ("01-03 Warmup" if e <= 3 else "04-06 Groove" if e <= 6
            else "07-08 Peak" if e <= 8 else "09-10 Banger")


TEMPLATE_FIELDS = {
    "genre": ("Genre", lambda t: t["genre"]),
    "country": ("Country", lambda t: t["country"]),
    "decade": ("Decade", lambda t: decade_of(t["year"])),
    "year": ("Year", lambda t: str(t["year"] or "")),
    "energy": ("Energy", lambda t: _energy_tier(t["energy"]) if t["energy"] else ""),
    "bpm": ("BPM", lambda t: bpm_zone(t["bpm"])),
    "key": ("Key", lambda t: t["camelot"]),
    "mood": ("Mood", lambda t: t["mood"]),
    "rating": ("Rating", lambda t: f"{t['rating']} stars" if t["rating"] else ""),
}


@after_serato("Crates from a template")
def build_template(levels: list[str], root: str = "", filters: dict | None = None,
                   dry_run: bool = False) -> None:
    """Make crates such as Genre › Decade › Energy. Tracks lacking a value
    are left out; crates that exist already only gain tracks."""
    if not 1 <= len(levels) <= 3 or any(x not in TEMPLATE_FIELDS for x in levels):
        raise ValueError("Choose one to three levels.")
    root = root.strip() or "CrateMate › " + " & ".join(TEMPLATE_FIELDS[x][0] for x in levels)
    base = crate_filename(root)[:-6]
    members: dict[str, list[Path]] = {}
    left = 0
    for t in library_query(filters, limit=100000)["tracks"]:
        parts = [re.sub(r'[<>:"/\\|?*%\x00-\x1f]', "-", str(TEMPLATE_FIELDS[x][1](t) or "")).strip(" .")
                 for x in levels]
        if all(parts):
            members.setdefault("%%".join([base, *parts]), []).append(Path(t["path"]))
        else:
            left += 1
    if not members:
        raise ValueError("No tracks have these details yet. Scan the library first; energy "
                         "comes from Auto-Cue.")
    undo: list[dict] = []
    try:
        plan = export_serato_crates(members, get_library_dir(), dry_run, undo)
    finally:
        _save_undo("Crates from a template", undo)
    for c in plan:
        print(f"    {c['crate']}: {c['added']} to add" if dry_run else
              f"    {c['crate']}: {c['added']} added")
    _report("template_plan", dry_run=dry_run, crates=plan, left_out=left)
    print(f"  {_many(len(plan), 'crate')}, {_many(left, 'song')} left out")


def _link() -> None:
    """Names from modules that use this one too. The package calls this once
    every module is loaded."""
    global bpm_zone
    from .crate_manager import bpm_zone
