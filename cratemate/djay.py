"""djay Pro link: the cues djay Pro set, written into the files as Serato hot cues.

djay keeps cues in a database of its own, never in the files. That database is only
ever read, from a copy. The way its records ("TSAF") are laid out and the 50 ms between
the two programs on some MP3s come from djay2serato
(https://github.com/2080216/djay2serato), Copyright (c) 2026 2080216, MIT License."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import tempfile
import time
import urllib.parse
from pathlib import Path

from .core import (
    AUDIO_EXTENSIONS, C_DIM, C_GREEN, C_RESET, C_YELLOW, CONFIG_DIR, _clean_path_input, _end_progress,
    _hold, _path_key, _report, _start_progress, get_library_dir, load_config, save_config,
)
from .safety import _write_atomic
from .media import open_media
from .undo import UndoLog, _save_undo
from .db import _TRACK_SELECT, _db, catalog, save_catalog_cache
from .dj_export import (
    SERATO_CUE_EXTENSIONS, _drive_root, find_serato_dirs, parse_serato_crate, read_serato_cues,
    save_track,
)
from .serato_db import serato_library_index
from .tracksense import (
    _WROTE_PREFIX, _clock, _places, _remember_audio, _sound_of, _tracksense_cached, note_our_cues, section_colors,
    section_label,
)

DJAY_DONE_FILE = CONFIG_DIR / "djay_link.json"  # what was copied, so that nothing is copied twice
_COLORS = {2: "#007EFF", 5: "#D12AB5", 10: "#00E586", 13: "#F25100", 14: "#FF3377"}  # as djay draws them
_PADS = ("#CC0000", "#CC8800", "#0000CC", "#CCCC00", "#00CC00", "#CC00CC", "#00CCCC", "#8800CC")
_EARLY = 0.05  # s: djay skips the silent first frame of these MP3s, Serato plays it


# ── reading djay's records ──

class _Record:
    """One TSAF record. Texts are kept in a list as they come, and later ones point back to it."""

    def __init__(self, data: bytes):
        self.d, self.i, self.texts = data, 20, []

    def number(self, fmt: str, align: bool = True):
        size = struct.calcsize(fmt)
        if align:
            self.i += -self.i % size
        v = struct.unpack_from("<" + fmt, self.d, self.i)[0]
        self.i += size
        return v

    def value(self):
        t = self.number("B")
        if t == 0x08:
            end = self.d.index(b"\0", self.i)
            self.texts.append(self.d[self.i:end].decode("utf-8", "replace"))
            self.i = end + 1
            return self.texts[-1]
        if t in (0x05, 0x06):
            return self.texts[self.number("B" if t == 0x05 else "H", False)]
        if t in (0x02, 0x03):  # points back to an object: never one that is needed here
            self.number("B" if t == 0x02 else "H", False)
            return None
        if t in (0x0F, 0x10, 0x11, 0x12, 0x13, 0x14):
            return self.number("BHIQfd"[t - 0x0F])
        if t == 0x15:
            n = self.number("I")
            self.i += n + -(self.i + n) % 4
            return self.d[self.i - n:self.i]
        if t in (0x0A, 0x0B, 0x0C, 0x1A, 0x1B):
            return [self.value() for _ in range(self.number("I"))]
        if t == 0x2B:
            return self.fields()
        if t == 0x21:
            v = self.value()
            self.i += 1
            return v
        if t == 0x30:
            return self.number("d")
        if 0x2C <= t <= 0x2F:
            return t - 0x2C
        raise ValueError(f"unknown value {t:#x}")

    def fields(self) -> dict:
        out = {"": self.value()}  # the kind of object
        while self.d[self.i]:
            v = self.value()
            out[self.value()] = v
        self.i += 1
        return out


def read_djay_record(data: bytes) -> dict:
    if data[:4] != b"TSAF" or data[20:21] != b"\x2b":
        raise ValueError("not a djay record")
    return _Record(data).value()


# ── the library ──

def djay_database(path: str | None = None) -> Path | None:
    """djay's MediaLibrary.db: the one the user pointed to, or where djay keeps it.
    ``path`` (a file or a folder around it, "" for the usual place) changes it."""
    config = load_config()
    if path is not None:
        path = _clean_path_input(path) if path.strip() else ""
        if path and not _database_in(Path(os.path.expanduser(path))):
            raise ValueError("There is no MediaLibrary.db in that folder.")
        config["djay_library"] = path
        save_config(config)
    if config.get("djay_library"):
        return _database_in(Path(os.path.expanduser(config["djay_library"])))
    home = Path.home()
    places = [home / "Music", home / "OneDrive" / "Music"]
    if os.name == "nt":
        import winreg
        try:  # the Music folder may have been moved
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                places.insert(0, Path(os.path.expandvars(winreg.QueryValueEx(k, "My Music")[0])))
        except OSError:
            pass
    return next((f for p in places if (f := _database_in(p / "djay"))), None)


def _database_in(place: Path) -> Path | None:
    if place.is_file():
        return place if place.suffix.lower() == ".db" else None
    for pattern in ("MediaLibrary.db", "djay Media Library*/MediaLibrary.db", "djay/djay Media Library*/MediaLibrary.db"):
        if found := next(iter(sorted(place.glob(pattern))), None):
            return found
    return None


def _changed_at(db: Path) -> int:
    """When djay last wrote: new data waits in the -wal file beside the database."""
    return max((f.stat().st_mtime_ns for s in ("", "-wal") if (f := db.with_name(db.name + s)).exists()), default=0)


def read_djay_library(db: Path) -> list[dict]:
    """The songs djay has cues or a tempo for: [{title, artist, duration, addresses, bpm,
    cues, left_out}]. Reads a copy, so djay may be open."""
    with tempfile.TemporaryDirectory(prefix="cratemate-djay-", ignore_cleanup_errors=True) as tmp:
        for suffix in ("", "-wal"):
            if (f := db.with_name(db.name + suffix)).exists():
                shutil.copyfile(f, Path(tmp) / f.name)
        con = sqlite3.connect(Path(tmp) / db.name)
        try:
            def rows(kind, more="", args=()):
                return con.execute(f"SELECT key, data FROM database2 WHERE collection=?{more}", (kind, *args))
            user = _decode(rows("mediaItemUserData", " AND instr(data, ?) > 0", (b"cuePoints",)))
            heard = _decode(rows("mediaItemAnalyzedData"))
            wanted = user.keys() | heard.keys()
            where = _decode((k, d) for k, d in rows("localMediaItemLocations") if k in wanted)
        except sqlite3.Error as e:
            raise ValueError(f"djay's library couldn't be read ({e}). Close djay and try again.") from None
        finally:
            con.close()
    out = []
    for k, place in where.items():
        name = next((t for t in place.get("titleIDs") or [] if isinstance(t, dict)), {})
        h, points = heard.get(k, {}), (user.get(k) or {}).get("cuePoints") or []
        bpm = h.get("manualBPM", h.get("bpm"))
        cues = [c for c in map(_cue, points) if c]
        out.append({
            "title": name.get("title") or "", "artist": name.get("artist") or "", "duration": name.get("duration"),
            "addresses": [a for a in place.get("sourceURIs") or [] if isinstance(a, str)],
            "bpm": float(bpm) if isinstance(bpm, (int, float)) and bpm > 0 else None,
            "cues": sorted(cues, key=lambda c: c["slot"]), "left_out": len(points) - len(cues)})
    return out


def _decode(rows) -> dict[str, dict]:
    out, bad = {}, 0
    for k, data in rows:
        try:
            out[k] = read_djay_record(data)
        except (ValueError, IndexError, TypeError, struct.error, RecursionError):
            bad += 1
    if bad > len(out) / 10:  # better nothing than wrong cues
        raise ValueError("This version of djay stores its library in a way CrateMate doesn't know yet. Nothing was changed.")
    return out


def _cue(c) -> dict | None:
    """A hot cue as Serato has them; None for a loop or a ninth cue, which have no place there."""
    if not isinstance(c, dict):
        return None
    slot, sec, end = c.get("number"), c.get("time"), c.get("endTime")
    if not isinstance(slot, int) or not 1 <= slot <= 8 or not isinstance(sec, float) or not 0 <= sec < 86400:
        return None
    if isinstance(end, float) and end > sec:
        return None
    name, color = c.get("comment") or "", c.get("color")
    if not (isinstance(color, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", color)):
        color = _COLORS.get(c.get("colorIndex")) or section_colors().get(section_label(name)) or _PADS[slot - 1]
    return {"slot": slot, "sec": sec, "name": name, "color": color.upper()}


# ── which file is it? ──

def djay_address(path: str) -> str:
    """A file's address as djay spells it."""
    return "file:///" + urllib.parse.quote(path.lstrip("/"), safe="!$&'()+,-./:=@_~")


class _Files:
    """Finds the files of djay's songs. A song played from one of Serato's crates has no address
    there, only a code: the MD5 of the address. So the code of each file in Serato is worked out."""

    def __init__(self):
        self.codes: dict[str, Path] = {}
        self.songs: dict[tuple, dict[str, tuple[Path, float]]] = {}
        for d in find_serato_dirs(get_library_dir()):
            root = _drive_root(d)
            index = serato_library_index(d)
            rels = {r["path"] for r in index.values()}
            for crate in (d / "Subcrates").glob("*.crate"):
                try:
                    rels.update(parse_serato_crate(crate.read_bytes()))
                except (OSError, ValueError):
                    continue
            for rel in filter(None, rels):
                f = root / rel
                for spelled in (f.as_posix(), str(f)):
                    self.codes[hashlib.md5(djay_address(spelled).encode()).hexdigest()] = f  # noqa: S324 — djay's choice
            for r in index.values():
                self._add(r.get("title"), r.get("artist"), r["duration"], root / r["path"])
        with _db() as db:
            for r in db.execute(_TRACK_SELECT):
                self._add(r["title"], r["artist"], r["duration"], Path(r["path"]))

    @staticmethod
    def _song(title, artist) -> tuple[str, str]:
        return _path_key(title or "").strip(), _path_key(artist or "").strip()

    def _add(self, title, artist, duration, f: Path) -> None:
        if title and duration:
            self.songs.setdefault(self._song(title, artist), {})[_path_key(str(f))] = (f, duration)

    def find(self, song: dict) -> list[Path]:
        """Every file djay knows as this song. By title, artist and length only when none of its
        addresses leads anywhere, and only if a single file fits."""
        out = {}
        for a in song["addresses"]:
            if a.startswith("file:"):
                p = urllib.parse.unquote(a[5:]).lstrip("/").replace("\\", "/")
                f = Path(p if re.match(r"[A-Za-z]:/", p) else "/" + p)
            elif ":serato:" in a:
                f = self.codes.get(a.rpartition(":")[2])
            else:
                continue
            if f and f.is_file():
                out[_path_key(str(f))] = f
        if not out and song["duration"]:
            near = [f for f, secs in self.songs.get(self._song(song["title"], song["artist"]), {}).values()
                    if abs(secs - song["duration"]) <= 1 and f.is_file()]
            return near if len(near) == 1 else []
        return list(out.values())


def starts_with_info_frame(f: Path) -> bool:
    """An MP3 whose first frame holds no sound but notes about the file (Xing, Info)."""
    if f.suffix.lower() != ".mp3":
        return False
    with open(f, "rb") as fh:
        head = fh.read(10)
        at = 0
        if head[:3] == b"ID3" and len(head) == 10:
            at = 10 + (head[6] << 21 | head[7] << 14 | head[8] << 7 | head[9]) + (10 if head[5] & 0x10 else 0)
        fh.seek(at)
        data = fh.read(65536)
    m = re.search(rb"\xff[\xe2-\xff][\x10-\xef]", data)
    return bool(m) and any(tag in data[m.start():m.start() + 200] for tag in (b"Xing", b"Info"))


# ── the link ──

def get_djay_link() -> dict:
    db = djay_database()
    return {"path": str(db) if db else "", "auto": bool(load_config().get("djay_auto"))}


def set_djay_auto(on: bool) -> dict:
    config = load_config()
    config["djay_auto"] = bool(on)
    save_config(config)
    return get_djay_link()


def _done() -> dict:
    try:
        d = json.loads(DJAY_DONE_FILE.read_text(encoding="utf-8"))
        return {"read": int(d["read"]), "files": dict(d["files"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"read": 0, "files": {}}


def djay_has_news() -> bool:
    """For the link that runs by itself: djay wrote something since the last time, and is at rest."""
    if not load_config().get("djay_auto") or not (db := djay_database()):
        return False
    changed = _changed_at(db)
    return changed != _done()["read"] and time.time() - changed / 1e9 > 15


def _same(a: list[dict], b: list[dict]) -> bool:
    return len(a) == len(b) and all(
        x["slot"] == y["slot"] and abs(x["sec"] - y["sec"]) < 0.002 and x["name"] == y["name"]
        and x["color"] == y["color"] for x, y in zip(a, b))


def _is_ours(f: Path, cues: list[dict]) -> bool:
    """Whether CrateMate wrote exactly these cues, so that they may make room for others."""
    note = catalog().get(_WROTE_PREFIX + _sound_of(f))
    return bool(note) and len(note["cues"]) == len(cues) and all(
        a[0] == b[0] and abs(a[1] - b[1]) <= 0.11 for a, b in zip(note["cues"], _places(cues)))


def link_djay(dry_run: bool = False, replace: bool = False, auto: bool = False) -> dict:
    """Write djay's cues into the files, and its tempo where a file has none.
    The key is left to Serato: how djay notes minor keys isn't certain.

    Cues the user set in Serato stay, unless ``replace``. ``auto``: only what changed in djay
    since the last time, so what was undone or changed in Serato afterwards stays that way."""
    db = djay_database()
    if not db:
        raise ValueError("djay Pro's library wasn't found. Choose the folder “djay” that is in your Music folder.")
    changed = _changed_at(db)
    songs, files, done = read_djay_library(db), _Files(), _done()
    print(f"\n  djay Pro: cues for {sum(bool(s['cues']) for s in songs)} song(s)  {C_DIM}{db}{C_RESET}")
    count = dict.fromkeys(("written", "same", "kept", "tags", "missing", "no_place", "failed"), 0)
    undo: list[dict] = UndoLog("djay Pro link")
    finished = False
    progress = _start_progress(len(songs), "Copying cues from djay")
    try:
        for i, song in enumerate(songs, 1):
            _hold()
            title = " - ".join(filter(None, (song["artist"], song["title"])))
            progress.update(i, title[:40])
            found = [f for f in files.find(song) if f.suffix.lower() in AUDIO_EXTENSIONS]
            if not found and song["cues"]:
                count["missing"] += 1
                _report("djay_song", file=title, status="missing", cues=song["cues"], error="", tags=[])
            for f in found:
                mark = hashlib.sha1(json.dumps([song["cues"], song["bpm"]]).encode()).hexdigest()  # noqa: S324
                if auto and done["files"].get(_path_key(str(f))) == mark:
                    continue
                status, tags, cues, error = "failed", {}, song["cues"], ""
                try:
                    if starts_with_info_frame(f):
                        cues = [{**c, "sec": c["sec"] + _EARLY} for c in cues]
                    cues = [{**c, "sec": round(c["sec"], 3)} for c in cues]
                    status, tags, action = _copy(f, song, cues, replace, dry_run)
                    if action:
                        undo.append(action)
                    if not dry_run:
                        done["files"][_path_key(str(f))] = mark
                except Exception as e:  # noqa: BLE001 — e.g. the file is open in Serato
                    error = str(e) or e.__class__.__name__
                    print(f"  {f.name}\n    {C_YELLOW}not changed: {error}{C_RESET}")
                count["tags"] += bool(tags)
                if status:
                    count[status] += 1
                if status == "written":
                    print(f"  {f.name}\n    {C_DIM}{', '.join(f'''{c['slot']} {c['name']} {_clock(c['sec'])}''' for c in cues)}{C_RESET}")
                if status or tags:
                    _report("djay_song", path=str(f), file=f.name, status=status or "tags", cues=cues, error=error,
                            tags=list(tags))
        finished = True
    finally:
        _end_progress(progress)
        save_catalog_cache()
        if not dry_run:
            if finished:
                done["read"] = changed
            _write_atomic(DJAY_DONE_FILE, json.dumps(done).encode())
        if undo:
            _save_undo("djay Pro link", undo)
    left_out = sum(s["left_out"] for s in songs)
    _report("djay_done", **count, left_out=left_out, dry_run=dry_run)
    print(f"\n  {C_GREEN}{'Would write' if dry_run else 'Wrote'} the cues of {count['written']} file(s){C_RESET}, "
          f"{count['same']} had them already, {count['kept']} kept their own")
    for n, text in ((count["tags"], "got a missing BPM"), (count["missing"], "song(s) whose file wasn't found"),
                    (count["no_place"], "file(s) of a type that can't hold Serato cues (only MP3 and FLAC do)"),
                    (count["failed"], "failed"), (left_out, "loop(s) or cues after the 8th left out")):
        if n:
            print(f"  {n} {text}")
    return {**count, "left_out": left_out}


def _copy(f: Path, song: dict, cues: list[dict], replace: bool, dry_run: bool) -> tuple[str, dict, dict | None]:
    """One file: (what became of its cues, tags it gets, undo action)."""
    mf = open_media(f)
    tags = {}
    if song["bpm"] and not mf.bpm:
        tags["bpm"] = round(song["bpm"])
    status = ""
    if cues and f.suffix.lower() not in SERATO_CUE_EXTENSIONS:
        status = "no_place"
    elif cues:
        there = read_serato_cues(f)
        status = "same" if _same(there, cues) else "kept" if there and not replace and not _is_ours(f, there) else "written"
    if dry_run or not (tags or status == "written"):
        return status, tags, None
    key = _tracksense_cached(f)[0]
    result, action = save_track(f, tags, cues if status == "written" else None, overwrite=True)
    if action:
        _remember_audio(f, key)  # new tags, same sound
    if result == "written":
        note_our_cues(f, cues)
    return status, tags, action
