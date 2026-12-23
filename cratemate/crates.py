"""The crate manager, smart crates and crate templates."""

import base64
import hashlib
import re
import time
from pathlib import Path

from .core import (
    C_DIM, C_RESET, C_YELLOW, _confirm, _path_key, _report, _same_name, get_library_dir,
    load_config, parse_library_filename, save_config,
)
from .undo import _save_undo
from .db import _TRACK_SELECT, _db, _track_dict, library_query
from .dj_export import (
    _SERATO_LOCK, _crate_track, _drive_root, _serato_chunk, _serato_chunks, _serato_path,
    _write_atomic, backup_serato, export_serato_crates, find_serato_dirs, new_serato_crate,
    parse_serato_crate, serato_running,
)

# ── SERATO CRATE MANAGER ────────────────────────────────────────────────────

def _crate_paths(crate: Path) -> list[dict]:
    root = _drive_root(crate)
    try:
        paths = parse_serato_crate(crate.read_bytes())
    except (OSError, ValueError):
        return []
    return [{"rel": p, "path": str(root / p), "exists": (root / p).is_file()} for p in paths]


def crate_tracks(crate: str | Path) -> list[dict]:
    """A crate's tracks in order, with what the database knows about them."""
    items = _crate_paths(_own_crate(crate))
    with _db() as con:
        for x in items:
            r = con.execute(f"SELECT * FROM ({_TRACK_SELECT}) WHERE pkey=?",
                            (_path_key(x["path"]),)).fetchone()
            if r:
                x.update({k: v for k, v in _track_dict(r).items() if k != "path"})
            else:
                a, t, m = parse_library_filename(x["path"])
                x.update(name=Path(x["path"]).name, artist=a,
                         title=t + (f" ({m})" if m else ""), bpm=None, camelot="",
                         energy=None, labels=[], cues=[], rating=0)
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


def change_crates(changes: dict[Path, bytes | None], operation: str) -> None:
    """Write crates (None deletes one) after a backup, as one undo step."""
    changes = {p: d for p, d in changes.items()
               if d != (p.read_bytes() if p.is_file() else None)}
    if not changes:
        print("  Nothing to change")
        return
    if serato_running():
        raise ValueError("Close Serato DJ first: it rewrites its crates when it quits.")
    undo: list[dict] = []
    with _SERATO_LOCK:
        for d in {p.parent.parent for p in changes}:
            backup_serato(d, operation)
        try:
            for p, data in changes.items():
                before = p.read_bytes() if p.is_file() else None
                if data is None:
                    p.unlink(missing_ok=True)
                else:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    _write_atomic(p, data)
                undo.append({"type": "crate", "path": str(p), "added": [],
                             "before": base64.b64encode(before).decode() if before is not None else None,
                             "after": hashlib.sha1(data).hexdigest() if data is not None else None})
        finally:
            _save_undo(operation, undo)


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
                "energy": "Energy", "harmonic": "Harmonic mix"}


def _ordered(tracks: list[dict], by: str) -> list[dict]:
    if by not in CRATE_ORDERS:
        raise ValueError(f"Can't sort by {by}")
    if by == "harmonic":
        return harmonic_order(tracks)
    if by == "camelot":
        return sorted(tracks, key=lambda t: (not t["camelot"], int((t["camelot"] or "0A")[:-1]),
                                             t["camelot"], t["bpm"] or 0))
    if by in ("bpm", "energy"):
        return sorted(tracks, key=lambda t: (t[by] is None, t[by] or 0))
    return sorted(tracks, key=lambda t: (t[by] or "").lower())


def manage_crate(action: str, crate: str = "", name: str = "", into: str = "", order: str = "",
                 paths: list[str] | None = None, dry_run: bool = False) -> None:
    """create · rename (or move: "Parent › Name") · delete · merge · sort ·
    clean (drop missing tracks) · add · remove. Undoable, with a backup."""
    library = get_library_dir()
    if action == "create":
        dirs = find_serato_dirs(library)
        if not dirs:
            raise ValueError("No Serato library found.")
        src = None
        home = max(dirs, key=lambda d: (sum(_serato_path(Path(p), d) is not None
                                            for p in paths or []), dirs.index(d)))
        dest = (_own_crate(into).parent if into else home / "Subcrates") / crate_filename(name)
        if dest.exists():
            raise ValueError("A crate with that name already exists.")
        rels = [r for p in paths or [] if (r := _serato_path(Path(p), dest.parent.parent))]
        changes, text = {dest: new_serato_crate(rels)}, f"Create crate {name}"
    else:
        src = _own_crate(crate)
        label = src.stem.replace("%%", " › ")
        if not src.is_file() and action != "rename":
            raise ValueError(f"Crate not found: {label}")
    if action in ("rename", "delete"):
        family = [f for f in src.parent.glob("*.crate")
                  if f == src or f.stem.lower().startswith(src.stem.lower() + "%%")]
        if action == "delete":
            changes = {f: None for f in family}
            text = f"Delete crate {label}"
            extra = len(family) - (src in family)
            question = f"delete {label}" + (f" and its {extra} subcrate(s)" if extra else "")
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
        question = f"add {len(more)} track(s) to {dest.stem.replace('%%', ' › ')} and delete {label}"
    elif action in ("sort", "clean", "add", "remove"):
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
            question = f"take {len(tracks) - len(rels)} missing track(s) out of {label}"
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


# ── smart crates and templates ──

_RULE_FIELDS = {"genre": "text", "artist": "text", "title": "text", "album": "text",
                "comment": "text", "mood": "text", "camelot": "text", "vocal": "text",
                "label": "label", "year": "number", "bpm": "number", "energy": "number",
                "rating": "number", "intro": "number", "duration": "number", "added_days": "days"}


def _rule_sql(rule: dict) -> tuple[str, list]:
    field, op, value = rule.get("field"), rule.get("op"), rule.get("value")
    kind = _RULE_FIELDS.get(field)
    if kind is None:
        raise ValueError(f"Unknown rule: {field}")
    if kind == "label":
        q = "EXISTS(SELECT 1 FROM json_each(labels) WHERE value=? COLLATE NOCASE)"
        return ("NOT " if op == "is_not" else "") + q, [str(value)]
    if kind == "days":
        return "added>=?", [time.time() - float(value) * 86400]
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
        many = [x.strip() for x in text.split(",")]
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


def refresh_smart_crates(names: list[str] | None = None, dry_run: bool = False) -> None:
    """Write smart crates into Serato under CrateMate › Smart. Only crates
    CrateMate made itself are ever replaced."""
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
        print(f"  {c['name']}: {len(tracks)} track(s)")
        _report("smart_crate", name=c["name"], tracks=len(tracks), dry_run=dry_run)
        for d in dirs:
            rels = [r for t in tracks if (r := _serato_path(Path(t["path"]), d))]
            f = d / "Subcrates" / crate_filename(f"CrateMate › Smart › {c['name']}")
            if f.exists() and str(f) not in mine:
                print(f"    {C_YELLOW}{f.stem} exists and isn't CrateMate's — left alone{C_RESET}")
                continue
            if rels or f.exists():
                changes[f] = _with_tracks(f.read_bytes() if f.exists() else new_serato_crate([]),
                                          rels)
    if dry_run or not changes:
        return
    change_crates(changes, "Refresh smart crates")
    config = load_config()
    config["smart_crate_files"] = sorted(mine | {str(f) for f in changes})
    save_config(config)


def _energy_tier(e: int) -> str:
    return ("01-03 Warmup" if e <= 3 else "04-06 Groove" if e <= 6
            else "07-08 Peak" if e <= 8 else "09-10 Banger")


TEMPLATE_FIELDS = {
    "genre": ("Genre", lambda t: t["genre"]),
    "decade": ("Decade", lambda t: f"{t['year'] // 10 * 10}s" if t["year"] else ""),
    "year": ("Year", lambda t: str(t["year"] or "")),
    "energy": ("Energy", lambda t: _energy_tier(t["energy"]) if t["energy"] else ""),
    "bpm": ("BPM", lambda t: f"{int(t['bpm'] // 10 * 10)}-{int(t['bpm'] // 10 * 10) + 9} BPM"
            if t["bpm"] else ""),
    "key": ("Key", lambda t: t["camelot"]),
    "mood": ("Mood", lambda t: t["mood"]),
    "rating": ("Rating", lambda t: f"{t['rating']} stars" if t["rating"] else ""),
}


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
    print(f"  {len(plan)} crate(s), {left} track(s) left out")
