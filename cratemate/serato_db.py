"""Serato folders on every drive, and Serato's library file ("database V2").

The library file is a list of chunks: a four-letter tag, a length, then the data.
"vrsn" comes first, then one "otrk" per track. The first letter of a field's tag
says what it holds: t and p text (UTF-16BE), u and s numbers, b yes or no. Whatever
isn't understood is kept byte for byte."""

import base64
import hashlib
import os
import re
import sys
import time
import zlib
from pathlib import Path

from .core import (
    _many,
    IS_WINDOWS, _clean_path_input, _end_progress, _path_key, _report, _start_progress, get_library_dir, load_config, save_config,
)
from .safety import after_serato
from .media import open_media
from .db import music_folders
from .dj_export import (
    _SERATO_DB_FIELDS, _SERATO_LOCK, _drive_root, _field_text, _serato_chunk, _serato_chunks,
    _serato_path, _write_atomic, backup_serato, find_serato_dirs, parse_serato_crate,
    serato_running,
)

DB_VERSION_TEXT = "2.0/Serato Scratch LIVE Database"
DB_NAME = "database V2"

# ── drives ──────────────────────────────────────────────────────────────────

_drives: list = [0.0, []]


def mounted_drives() -> list[Path]:
    """Internal and external drives (network and CD drives left out)."""
    if time.monotonic() - _drives[0] > 10 or not _drives[0]:
        _drives[:] = [time.monotonic(), _list_drives()]
    return list(_drives[1])


def _list_drives() -> list[Path]:
    if IS_WINDOWS:
        import ctypes
        kernel = ctypes.windll.kernel32
        mask = kernel.GetLogicalDrives()
        names = [f"{chr(65 + i)}:\\" for i in range(26) if mask >> i & 1]
        return [Path(n) for n in names if kernel.GetDriveTypeW(n) in (2, 3)]  # removable, fixed
    out = []
    patterns = ((Path("/Volumes"), "*"),) if sys.platform == "darwin" else (
        (Path("/media"), "*"), (Path("/media"), "*/*"), (Path("/run/media"), "*/*"), (Path("/mnt"), "*"))
    for base, pattern in patterns:
        try:
            for d in sorted(base.glob(pattern)):
                if os.path.ismount(d) and not os.path.samefile(d, "/"):
                    out.append(d)
        except OSError:
            pass
    return out


def is_fat32(path: str | Path) -> bool:
    """Whether a drive is FAT32, as most USB sticks for players are."""
    path = os.path.abspath(path)
    try:
        if sys.platform == "win32":
            import ctypes
            name = ctypes.create_unicode_buffer(64)
            root = os.path.splitdrive(path)[0] + "\\"
            ok = ctypes.windll.kernel32.GetVolumeInformationW(root, None, 0, None, None, None, name, 64)
            return bool(ok) and name.value.upper() == "FAT32"
        if sys.platform == "darwin":
            import subprocess
            table = subprocess.run(["mount"], capture_output=True, text=True, timeout=5).stdout
            mounts = [(m[1], m[2]) for m in re.finditer(r" on (.+) \((\w+)", table)]
        else:
            with open("/proc/mounts", encoding="utf-8") as f:
                mounts = [(m[1].replace("\\040", " "), m[2]) for m in map(str.split, f)]
        best = max((m for m in mounts if path == m[0] or path.startswith(m[0].rstrip("/") + "/")),
                   key=lambda m: len(m[0]), default=("", ""))
        return best[1] in ("vfat", "msdos")
    except Exception:  # noqa: BLE001 — only a hint
        return False


def discover_serato_roots() -> list[Path]:
    """Every _Serato_ folder: in the Music folder and at the top of each drive."""
    return find_serato_dirs(get_library_dir())


def serato_dir_for(path: str | Path) -> Path:
    """The _Serato_ folder responsible for a file: the one on its drive. When there
    is none yet, where Serato itself would make it (it isn't created here)."""
    drive = _drive_root(Path(path))
    for d in discover_serato_roots():
        if _drive_root(d) == drive:
            return d
    music = Path.home() / "Music" / "_Serato_"
    return music if _drive_root(music) == drive else drive / "_Serato_"


def get_scan_roots() -> list[Path]:
    """Where missing songs are searched: the music folders and every drive, plus
    folders the user added, without those switched off."""
    config = load_config()
    off = {_path_key(p) for p in config.get("scan_roots_off") or []}
    out: list[Path] = []
    for p in [*music_folders(), Path.home() / "Music", *mounted_drives(),
              *map(Path, config.get("scan_roots") or [])]:
        if _path_key(str(p)) not in off and not any(_path_key(str(p)) == _path_key(str(o)) for o in out):
            out.append(p)
    return out


def set_scan_roots(add: list[str] = (), remove: list[str] = ()) -> list[Path]:
    config = load_config()
    mine = list(config.get("scan_roots") or [])
    off = list(config.get("scan_roots_off") or [])
    for p in add:
        p = str(Path(os.path.expanduser(_clean_path_input(str(p)))))
        if not Path(p).is_dir():
            raise ValueError(f"Folder not found: {p}")
        off = [x for x in off if _path_key(x) != _path_key(p)]
        if not any(_path_key(x) == _path_key(p) for x in mine):
            mine.append(p)
    for p in remove:
        mine = [x for x in mine if _path_key(x) != _path_key(str(p))]
        off.append(str(p))
    config.update(scan_roots=mine, scan_roots_off=sorted(set(off)))
    save_config(config)
    return get_scan_roots()


# ── reading and writing the library file ────────────────────────────────────

def _decode_field(tag: str, data: bytes):
    kind = tag[:1]
    try:
        value = (data.decode("utf-16-be") if kind in "tpv"
                 else bool(data[0]) if kind == "b" and len(data) == 1 and data[0] < 2
                 else int.from_bytes(data, "big") if kind == "u" and len(data) == 4
                 or kind == "s" and len(data) == 2 else data)
    except UnicodeDecodeError:
        return data
    return value if _encode_field(tag, value) == data else data


def _encode_field(tag: str, value) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, bool):
        return bytes([value])
    if isinstance(value, int):
        return value.to_bytes(2 if tag[:1] == "s" else 4, "big")
    return str(value).encode("utf-16-be", "surrogatepass")


def parse_serato_database(data: bytes) -> list[tuple]:
    """[("vrsn", text), ("otrk", [(tag, value), ...]), ...]"""
    return [(tag, [(t, _decode_field(t, d)) for t, d in _serato_chunks(body)] if tag == "otrk"
             else _decode_field(tag, body)) for tag, body in _serato_chunks(data)]


def build_serato_database(entries: list[tuple]) -> bytes:
    return b"".join(_serato_chunk(tag, b"".join(_serato_chunk(t, _encode_field(t, v)) for t, v in body)
                                  if tag == "otrk" else _encode_field(tag, body))
                    for tag, body in entries)


def serato_track_record(path: Path, rel: str) -> bytes:
    """A new track for Serato's library, with what the file says about itself."""
    path = Path(path)
    st = path.stat()
    now = int(time.time())
    text = {"ttyp": path.suffix.lower().lstrip("."), "pfil": rel, "tsng": path.stem}
    try:
        mf = open_media(path)
        text.update({tag: v for f, tag in _SERATO_DB_FIELDS.items()
                     if (v := _field_text(getattr(mf, f, None)))})
        if mf.bpm:
            text["tbpm"] = f"{float(mf.bpm):.2f}"
        if mf.length:
            text["tlen"] = f"{int(mf.length // 60):02d}:{mf.length % 60:05.2f}"
        if mf.bitrate:
            text["tbit"] = f"{mf.bitrate / 1000:.1f}kbps"
        if mf.samplerate:
            text["tsmp"] = f"{mf.samplerate / 1000:.1f}k"
    except Exception:  # noqa: BLE001 — unreadable tags: Serato reads the file itself
        pass
    text["tsiz"] = f"{st.st_size / 1048576:.1f}MB"
    text["tadd"] = str(now)
    fields = [(t, text[t]) for t in ("ttyp", "pfil", "tsng", "tart", "talb", "tgen", "tlen", "tsiz",
                                     "tbit", "tsmp", "tbpm", "tcom", "tgrp", "ttyr", "tadd", "tkey")
              if text.get(t)]
    fields += [("uadd", now), ("utme", int(st.st_mtime) & 0xFFFFFFFF),
               ("ufsb", min(st.st_size, 0xFFFFFFFF)), ("bhrt", True), ("bmis", False)]
    return b"".join(_serato_chunk(t, _encode_field(t, v)) for t, v in fields)


def _record_path(body: bytes) -> str:
    return next((d.decode("utf-16-be", "replace").rstrip("\0") for t, d in _serato_chunks(body)
                 if t == "pfil"), "")


def _present(body: bytes) -> bytes:
    """The same record with Serato's "missing" mark cleared."""
    return b"".join(_serato_chunk(t, b"\0" * len(d) if t == "bmis" else d)
                    for t, d in _serato_chunks(body))


def updated_database(data: bytes | None, serato_dir: Path, files, progress=None,
                     drop=(), add: bool = True) -> tuple[bytes, dict]:
    """Serato's library with these files in it and not marked as missing.
    ``drop``: path keys to take out. Returns the new bytes and the counts."""
    chunks = _serato_chunks(data) if data else [("vrsn", DB_VERSION_TEXT.encode("utf-16-be"))]
    want = {}
    for f in files:
        rel = _serato_path(Path(f), serato_dir)
        if rel is not None:
            want[_path_key(rel)] = (Path(f), rel)
    drop = set(drop) - set(want)
    out, n = [], {"added": 0, "cleared": 0, "dropped": 0}
    for tag, body in chunks:
        if tag == "otrk" and (want or drop):
            key = _path_key(_record_path(body))
            if key in drop:
                n["dropped"] += 1
                continue
            if want.pop(key, None):
                new = _present(body)
                n["cleared"] += new != body
                body = new
        out.append((tag, body))
    if add:
        for i, (f, rel) in enumerate(want.values(), 1):
            if progress:
                progress(i, len(want), f)
            if f.is_file():
                out.append(("otrk", serato_track_record(f, rel)))
                n["added"] += 1
    return b"".join(_serato_chunk(t, b) for t, b in out), n


def sync_serato_database_v2(serato_dir: Path, files, undo: list[dict] | None = None,
                            backup: bool = True) -> dict:
    """Bring "database V2" up to date for these files: new ones are added, found
    ones lose their "missing" mark. The way back goes into ``undo``."""
    if serato_running():
        raise ValueError("Close Serato DJ first: it rewrites its library when it quits.")
    db = Path(serato_dir) / DB_NAME
    with _SERATO_LOCK:
        before = db.read_bytes() if db.is_file() else None
        after, n = updated_database(before, serato_dir, files)
        if n["added"] or n["cleared"]:
            if backup:
                backup_serato(serato_dir, "Before its library was updated")
            if undo is not None:
                undo.append(serato_patch(db, before, after))
            db.parent.mkdir(parents=True, exist_ok=True)
            _write_atomic(db, after)
    return n


# ── the way back, byte for byte ─────────────────────────────────────────────

def _digest(data: bytes | None) -> str | None:
    return hashlib.sha1(data).hexdigest() if data is not None else None


def serato_patch(path: Path, before: bytes | None, after: bytes | None) -> dict:
    """An undo action that turns ``after`` back into ``before``. A library file can
    have 100 MB, so only the tracks that differ are kept."""
    a = {"type": "serato_db", "path": str(path), "after": _digest(after), "before": _digest(before)}
    if before is None:
        return a
    if after is not None:
        old, new = _serato_chunks(before), _serato_chunks(after)
        if len(new) >= len(old):
            changed = {str(i): [o[0], base64.b64encode(o[1]).decode(), _digest(n[1])]
                       for i, (o, n) in enumerate(zip(old, new)) if o != n}
            if len(changed) < len(old) / 2 + 5:
                return {**a, "keep": len(old), "changed": changed}
    return {**a, "whole": base64.b64encode(zlib.compress(before)).decode()}


def serato_unpatch(a: dict, now: bytes | None) -> bytes | None:
    """The file as it was. ValueError when it isn't what the action left."""
    if _digest(now) != a["after"]:
        raise ValueError(f"{Path(a['path']).name} was changed since")
    if a["before"] is None:
        return None
    if "whole" in a:
        out = zlib.decompress(base64.b64decode(a["whole"]))
    else:
        chunks = _serato_chunks(now)[:a["keep"]]
        for i, (tag, body, _) in a["changed"].items():
            chunks[int(i)] = (tag, base64.b64decode(body))
        out = b"".join(_serato_chunk(t, b) for t, b in chunks)
    if _digest(out) != a["before"]:
        raise ValueError(f"{Path(a['path']).name} couldn't be put back")
    return out


def _undo_serato_db(a: dict) -> str | None:
    """Put Serato's library back. If Serato changed it since, only the tracks this
    action changed go back, and nothing else."""
    path = Path(a["path"])
    now = path.read_bytes() if path.is_file() else None
    try:
        old = serato_unpatch(a, now)
    except ValueError as e:
        if a["before"] is None:  # began with this action and grew: listed songs harm nobody
            return None
        if now is None or "keep" not in a or not a["changed"]:
            return None if now is not None and "keep" in a else f"{e}, so it was left as it is"
        back = {}
        for tag, body, after in a["changed"].values():
            back[after] = (tag, base64.b64decode(body))
        chunks = [back.get(_digest(body), (tag, body)) for tag, body in _serato_chunks(now)]
        _write_atomic(path, b"".join(_serato_chunk(t, b) for t, b in chunks))
        return None
    if old is None:
        path.unlink(missing_ok=True)
    else:
        _write_atomic(path, old)
    return None


def undo_serato_patches(patches: list[dict]) -> bool:
    """Undo what following a change did to Serato, exactly, or not at all."""
    if not patches or serato_running():
        return False
    state: dict[str, bytes | None] = {}
    with _SERATO_LOCK:
        try:
            for a in reversed(patches):
                p = Path(a["path"])
                if a["path"] not in state:
                    state[a["path"]] = p.read_bytes() if p.is_file() else None
                state[a["path"]] = serato_unpatch(a, state[a["path"]])
        except (OSError, ValueError):
            return False
        for d in {Path(p).parent if Path(p).name == DB_NAME else Path(p).parent.parent for p in state}:
            backup_serato(d, "Before an undo")
        for p, data in state.items():
            if data is None:
                Path(p).unlink(missing_ok=True)
            else:
                _write_atomic(Path(p), data)
    return True


# ── is Serato's library complete? ───────────────────────────────────────────

_db_cache: dict[str, tuple] = {}


def serato_library_index(serato_dir: Path) -> dict[str, dict]:
    """{path key: {"path", "missing", "size", "duration", text fields}} of Serato's
    library. Read again only when the file changed."""
    db = Path(serato_dir) / DB_NAME
    try:
        st = db.stat()
        stamp = (st.st_size, st.st_mtime_ns)
        if _db_cache.get(str(db), (None,))[0] == stamp:
            return _db_cache[str(db)][1]
        names = {v: k for k, v in _SERATO_DB_FIELDS.items()}
        out = {}
        for tag, body in _serato_chunks(db.read_bytes()):
            if tag != "otrk":
                continue
            row = {"path": "", "missing": False, "size": 0, "duration": None}
            for t, d in _serato_chunks(body):
                if t in names:
                    row[names[t]] = d.decode("utf-16-be", "replace").rstrip("\0")
                elif t == "pfil":
                    row["path"] = d.decode("utf-16-be", "replace").rstrip("\0")
                elif t == "bmis":
                    row["missing"] = any(d)
                elif t == "ufsb":
                    row["size"] = int.from_bytes(d, "big")
                elif t == "tlen":
                    row["duration"] = _seconds(d.decode("utf-16-be", "replace"))
            out[_path_key(row["path"])] = row
    except (OSError, ValueError):
        return {}
    _db_cache[str(db)] = (stamp, out)
    return out


def _seconds(text: str) -> float | None:
    """"03:45.21" → 225.21"""
    m = re.fullmatch(r"(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)", text.strip("\0 "))
    return int(m[1] or 0) * 3600 + int(m[2]) * 60 + float(m[3]) if m else None


class Presence:
    """Which files exist, asking each folder once instead of each file."""

    def __init__(self):
        self.folders: dict[str, tuple[set, set]] = {}

    def __call__(self, path: Path) -> bool:
        folder, name = os.path.split(str(path))
        if folder not in self.folders:
            try:
                names = set(os.listdir(folder))
            except OSError:
                names = set()
            self.folders[folder] = (names, {_path_key(n) for n in names})
        exact, loose = self.folders[folder]
        return name in exact or (_path_key(name) in loose and Path(path).is_file())


def serato_overview(serato_dir: Path, there: Presence | None = None) -> dict:
    """A drive's crates, and how Serato's library file compares with the disk."""
    d, there = Path(serato_dir), there or Presence()
    root = _drive_root(d)
    index = serato_library_index(d)
    crates, listed, damaged = [], {}, 0
    for f in sorted((d / "Subcrates").glob("*.crate"), key=lambda x: x.name.lower()):
        try:
            rels = parse_serato_crate(f.read_bytes())
        except (OSError, ValueError):
            damaged += 1
            continue
        gone = 0
        for r in rels:
            k = _path_key(r)
            if k not in listed:
                listed[k] = there(root / r)
            gone += not listed[k]
        crates.append({"name": f.stem.replace("%%", " › "), "file": str(f), "tracks": len(rels),
                       "missing": gone, "serato": str(d)})
    known = {k: there(root / v["path"]) for k, v in index.items()}
    return {"serato": str(d), "drive": str(root), "crates": crates, "damaged": damaged,
            "tracks": len(listed), "missing": sum(not x for x in {**known, **listed}.values()),
            "db": {"exists": (d / DB_NAME).is_file(), "tracks": len(index),
                   "unlisted": sum(ok and k not in index for k, ok in listed.items()),
                   "stale": sum(ok and index[k]["missing"] for k, ok in known.items())}}


@after_serato("Update Serato's library")
def sync_all_databases(dry_run: bool = False) -> dict:
    """Every crate track that exists is in Serato's library and not marked missing."""
    from .undo import _save_undo
    total = {"added": 0, "cleared": 0}
    undo: list[dict] = []
    there = Presence()
    try:
        for d in discover_serato_roots():
            root, files = _drive_root(d), {}
            for f in (d / "Subcrates").glob("*.crate"):
                try:
                    files.update({_path_key(r): root / r for r in parse_serato_crate(f.read_bytes())})
                except (OSError, ValueError):
                    continue
            files.update({k: root / v["path"] for k, v in serato_library_index(d).items()
                          if v["missing"]})
            here = [f for f in files.values() if there(f)]
            bar = _start_progress(max(1, len(here)), "Updating Serato's library")
            try:
                before = (d / DB_NAME).read_bytes() if (d / DB_NAME).is_file() else None
                after, n = updated_database(before, d, here, lambda i, _n, f: bar.update(i, f.name[:40]))
            except ValueError as e:
                print(f"  {DB_NAME} on {root} left as it is ({e})")
                continue
            finally:
                _end_progress(bar)
            for k in total:
                total[k] += n[k]
            if not dry_run and (n["added"] or n["cleared"]):
                backup_serato(d, "Before its library was updated")
                undo.append(serato_patch(d / DB_NAME, before, after))
                _write_atomic(d / DB_NAME, after)
    finally:
        _save_undo("Update Serato's library", undo)
    print(f"  {'Would add' if dry_run else 'Added'} {_many(total['added'], 'song')}, "
          f"{'would clear' if dry_run else 'cleared'} {_many(total['cleared'], 'missing mark')}")
    _report("serato_db_sync", dry_run=dry_run, **total)
    return total
