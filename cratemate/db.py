"""The lookup cache and the track database."""

import json
import os
import re
import threading
import time
from pathlib import Path

from .core import (
    _many,
    CONFIG_DIR, C_RED, C_RESET, C_YELLOW, NO_GENRE_SQL, TRASH_DIRNAME, _clean_path_input,
    _end_progress, _is_junk_file, _is_within, _library_filename, _path_key, _report, _safe_rename,
    _start_progress, get_library_dir, load_config, no_genre, parse_library_filename, save_config,
)
from .media import MUSIC_EXTENSIONS, VIDEO_EXTENSIONS, open_media
from .names import track_versions
from .undo import _save_undo, tag_snapshot


_catalog_cache: dict[str, list] = {}

# Results are also kept on disk between runs, so "Fix tags" and
# re-imports don't repeat lookups for tracks seen before.
CATALOG_CACHE_TTL = 60 * 86400          # matches: 60 days
CATALOG_CACHE_EMPTY_TTL = 7 * 86400     # "no match": retry after a week
CATALOG_CACHE_MAX = 5000                # entries kept (newest win)
TRACKSENSE_CACHE_PREFIX = "tracksense:"
TRACKSENSE_CACHE_MAX = 200000            # song analyses: two entries per track
# Analyses, sound fingerprints, and what is known about artists and moods.
_KEPT_LONG = (TRACKSENSE_CACHE_PREFIX, "sound:", "origin:", "care:", "genre-of:", "cue-style:", "cues-by-us:")
_CATALOG_KEEP_FIELDS = ("trackName", "artistName", "collectionName", "albumId",
                        "artistId", "untrusted", "videoId", "official", "peerIds",
                        "albumType", "primaryGenreName", "country", "channel", "videoTitle", "releaseDate",
                        "tags", "released", "published", "length", "peerAlbums")


class CatalogStore:
    """catalog.db: online lookups and song analyses, read one entry at a time.

    New entries wait in memory and go to disk together in save(). Copies of
    the app can use the file at the same time (WAL)."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.path = folder / "catalog.db"
        self._lock = threading.RLock()
        self._new: dict[str, dict] = {}
        self._con = None

    def _open(self):
        if self._con is None:
            import sqlite3
            self.folder.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.path), timeout=30, check_same_thread=False,
                                  isolation_level=None)
            _patiently(lambda: con.executescript("""
                PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA mmap_size=268435456;
                CREATE TABLE IF NOT EXISTS cache(
                    key TEXT PRIMARY KEY, t INTEGER, data TEXT) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS failed_tags(
                    path TEXT PRIMARY KEY, missing TEXT, reason TEXT, tries INTEGER, t INTEGER);
                CREATE TABLE IF NOT EXISTS doubts(
                    path TEXT, field TEXT, now TEXT, options TEXT, why TEXT, done INTEGER, t INTEGER,
                    PRIMARY KEY(path, field));
                CREATE TABLE IF NOT EXISTS artist_profiles(
                    artist TEXT PRIMARY KEY, artist_country TEXT, primary_genre TEXT, t INTEGER);
            """))
            if "wrote" not in {r[1] for r in con.execute("PRAGMA table_info(failed_tags)")}:
                try:
                    con.execute("ALTER TABLE failed_tags ADD COLUMN wrote TEXT DEFAULT ''")
                except sqlite3.OperationalError:
                    pass  # another copy of the app was first
            self._con = con
            self._import_json()
        return self._con

    def _import_json(self) -> None:
        """Take over catalog_cache.json from versions before the database."""
        old = self.folder / "catalog_cache.json"
        try:
            data = json.loads(old.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            self._write({k: v for k, v in data.items() if isinstance(v, dict)}, "IGNORE")
        try:
            os.replace(old, old.with_suffix(".json.bak"))
        except OSError:
            pass  # read again next time; entries already there are kept

    def _write(self, rows: dict, clash: str = "REPLACE") -> None:
        con = self._con
        con.execute("BEGIN IMMEDIATE")
        try:
            con.executemany(f"INSERT OR {clash} INTO cache VALUES(?,?,?)",
                            [(k, int(v.get("t") or 0), json.dumps(v, separators=(",", ":")))
                             for k, v in rows.items()])
            # Song analyses are slow to redo, so they have a limit of their own.
            kept = [x for p in _KEPT_LONG for x in (p, p + "\uffff")]
            is_long = " OR ".join(["(key >= ? AND key < ?)"] * len(_KEPT_LONG))
            for test, limit in (("NOT ", CATALOG_CACHE_MAX), ("", TRACKSENSE_CACHE_MAX)):
                con.execute(f"""DELETE FROM cache WHERE key IN (
                    SELECT key FROM cache WHERE {test}({is_long})
                    ORDER BY t DESC LIMIT -1 OFFSET ?)""", (*kept, limit))
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise

    def get(self, key: str, default=None):
        with self._lock:
            if key in self._new:
                return self._new[key]
            try:
                row = self._open().execute("SELECT data FROM cache WHERE key=?", (key,)).fetchone()
                return json.loads(row[0]) if row else default
            except (OSError, ValueError, _sqlite_error()):
                return default  # a broken cache only means looking things up again

    def __contains__(self, key: str) -> bool:
        return self.get(key) is not None

    def __setitem__(self, key: str, value: dict) -> None:
        with self._lock:
            self._new[key] = value

    def save(self) -> None:
        with self._lock:
            if self._new:
                try:
                    self._open()
                    self._write(self._new)
                    self._new = {}
                except (OSError, _sqlite_error()):
                    pass

    def run(self, sql: str, args=()) -> list:
        with self._lock:
            return self._open().execute(sql, args).fetchall()

    def close(self) -> None:
        self.save()
        with self._lock:
            if self._con is not None:
                self._con.close()
                self._con = None


def _sqlite_error():
    import sqlite3
    return sqlite3.Error


_catalog_store: list[CatalogStore] = []
_catalog_lock = threading.Lock()


def catalog() -> CatalogStore:
    now = _catalog_store[0] if _catalog_store else None
    if now is None or now.folder != CONFIG_DIR:
        with _catalog_lock:  # several workers may be the first to ask
            now = _catalog_store[0] if _catalog_store else None
            if now is None or now.folder != CONFIG_DIR:
                if now:
                    now.close()
                now = CatalogStore(CONFIG_DIR)
                _catalog_store[:] = [now]
                import atexit
                atexit.register(now.close)
    return now


def _catalog_cache_get(key: str) -> list | None:
    if key in _catalog_cache:
        return _catalog_cache[key]
    entry = catalog().get(key)
    if not isinstance(entry, dict):
        return None
    results = entry.get("r")
    ttl = CATALOG_CACHE_TTL if results else CATALOG_CACHE_EMPTY_TTL
    if not isinstance(results, list) or time.time() - entry.get("t", 0) > ttl:
        return None
    _catalog_cache[key] = results
    return results


def _catalog_cache_put(key: str, results: list) -> None:
    trimmed = [{k: r.get(k) for k in _CATALOG_KEEP_FIELDS if r.get(k) not in (None, "")}
               for r in results if isinstance(r, dict)]
    _catalog_cache[key] = trimmed
    catalog()[key] = {"t": int(time.time()), "r": trimmed}


def save_catalog_cache() -> None:
    """Write new cache entries to catalog.db (also happens at exit)."""
    if _catalog_store:
        catalog().save()


# ── TRACK DATABASE ──────────────────────────────────────────────────────────
#
# library.db (SQLite) lists every track of the music folders so the app can
# search, filter and check them at once. It's only an index: the music files
# stay the source of truth. Ratings, labels and moods live only here.

LIBRARY_DB = CONFIG_DIR / "library.db"
_DB_SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks(
  path TEXT PRIMARY KEY, pkey TEXT, folder TEXT, name TEXT, kind TEXT, size INT, mtime INT,
  artist TEXT, title TEXT, mix TEXT, album TEXT, genre TEXT, year INT, bpm REAL, key TEXT,
  camelot TEXT, comment TEXT, duration REAL, bitrate INT, has_art INT, cues TEXT, color TEXT,
  energy INT, intro INT, vocal TEXT, added INT, missing INT DEFAULT 0, error TEXT, search TEXT,
  country TEXT, decade TEXT, heard_mood TEXT, shape TEXT, outro INT, drop_sec REAL, mood_tag TEXT, tagged INT, versions TEXT);
CREATE INDEX IF NOT EXISTS tracks_pkey ON tracks(pkey);
CREATE TABLE IF NOT EXISTS user(path TEXT PRIMARY KEY, rating INT DEFAULT 0,
  labels TEXT DEFAULT '[]', mood TEXT DEFAULT '');
"""


_db_ready: dict[str, int] = {}  # library.db files prepared in this run, by path: their file number
_db_lock = threading.Lock()


def _patiently(work, seconds: float = 30.0):
    """Do something to a database again while another opening of it is in the way:
    SQLite doesn't wait by itself when a file is switched to WAL."""
    import sqlite3
    until = time.monotonic() + seconds
    while True:
        try:
            return work()
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) and "busy" not in str(e) or time.monotonic() > until:
                raise
            time.sleep(0.05)


def _versions(name: str, title: str | None) -> str:
    """",Dirty,Intro," or "": with the commas one of them is easy to look for."""
    found = track_versions(Path(name).stem, title or "")
    return f",{','.join(found)}," if found else ""


def _prepare_db(con) -> None:
    """Make library.db, or bring one from an older version up to date."""
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(_DB_SCHEMA)
    if {"country", "shape", "mood_tag", "tagged", "versions"} <= {r[1] for r in con.execute("PRAGMA table_info(tracks)")}:
        return
    with con:
        con.execute("BEGIN IMMEDIATE")  # another copy of the app may be doing the same
        have = {r[1] for r in con.execute("PRAGMA table_info(tracks)")}
        if "versions" not in have:  # a list from before 3.7
            con.execute("ALTER TABLE tracks ADD COLUMN versions TEXT")
            con.executemany("UPDATE tracks SET versions=? WHERE path=?", [
                (_versions(name, title), p) for p, name, title in con.execute("SELECT path,name,title FROM tracks").fetchall()])
        if "tagged" not in have:  # a list from before 3.5
            con.execute("ALTER TABLE tracks ADD COLUMN tagged INT")
        if "mood_tag" not in have:  # a list from before 3.4
            con.execute("ALTER TABLE tracks ADD COLUMN mood_tag TEXT")
        if "shape" not in have:  # a list from before 3.3
            for col, kind in (("shape", "TEXT"), ("outro", "INT"), ("drop_sec", "REAL")):
                if col not in have:
                    con.execute(f"ALTER TABLE tracks ADD COLUMN {col} {kind}")
            for (p,) in con.execute("SELECT path FROM tracks").fetchall():  # what is known already
                ts = analysis_of((catalog().get(f"{TRACKSENSE_CACHE_PREFIX}file:{p}") or {}).get("key"))
                got = _structure_fields(ts)[0] if ts else {}
                if got:
                    con.execute("UPDATE tracks SET shape=?, outro=?, drop_sec=? WHERE path=?",
                                (got["shape"], got["outro"], got["drop_sec"], p))
        if "country" not in have:  # a list from before version 3
            for col in ("country", "decade", "heard_mood"):
                if col not in have:
                    con.execute(f"ALTER TABLE tracks ADD COLUMN {col} TEXT")
            for (old,) in con.execute("SELECT DISTINCT mood FROM user WHERE mood<>''").fetchall():
                con.execute("UPDATE user SET mood=? WHERE mood=?", (mood_named(old) or old, old))


def _db():
    import contextlib
    import sqlite3
    path = str(LIBRARY_DB)

    def number():
        try:
            return os.stat(path).st_ino
        except OSError:
            return None
    with _db_lock:
        new = number() is None or _db_ready.get(path) != number()
        if new:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(path, timeout=30)
        con.row_factory = sqlite3.Row
        try:
            if new:
                _patiently(lambda: _prepare_db(con))
                _db_ready[path] = number()
            con.execute("PRAGMA synchronous=NORMAL")
        except BaseException:
            con.close()
            raise

    @contextlib.contextmanager
    def use():
        try:
            with con:
                yield con
        finally:
            con.close()
    return use()


def music_folders() -> list[Path]:
    """The library folder, then any others the user added."""
    out = [get_library_dir()]
    for d in load_config().get("music_dirs") or []:
        p = Path(d)
        if not any(_is_within(p, o) for o in out):
            out.append(p)
    return out


def set_music_folders(paths: list[str]) -> list[Path]:
    """The music folders besides the library folder."""
    clean = []
    for p in paths:
        p = Path(os.path.expanduser(_clean_path_input(str(p))))
        if not p.is_absolute():
            raise ValueError(f"Not a full path: {p}")
        if str(p) not in clean:
            clean.append(str(p))
    config = load_config()
    old = set(config.get("music_dirs") or [])
    for p in clean:
        if p not in old and not Path(p).is_dir():
            raise ValueError(f"Folder not found: {p}")
    config["music_dirs"] = clean
    save_config(config)
    keep = [str(f) for f in music_folders()]
    with _db() as con:
        con.execute(f"DELETE FROM tracks WHERE folder NOT IN ({','.join('?' * len(keep))})", keep)
    return music_folders()


_CAMELOT = {n: f"{i}{m}" for m, names in (
    ("A", "g#m/abm d#m/ebm a#m/bbm fm cm gm dm am em bm f#m/gbm c#m/dbm"),
    ("B", "b/cb f#/gb c#/db g#/ab d#/eb a#/bb f c g d a e"))
    for i, group in enumerate(names.split(), 1) for n in group.split("/")}


def camelot_key(key: str | None) -> str:
    """"8A" from "Am", "A minor", "8a", "1m" (Open Key)... or ""."""
    k = str(key or "").strip().lower().replace("♯", "#").replace("♭", "b")
    m = re.fullmatch(r"0?(\d{1,2})\s*([abdm])", k)
    if m and 1 <= int(m[1]) <= 12:
        if m[2] in "ab":
            return f"{int(m[1])}{m[2].upper()}"
        return f"{(int(m[1]) + 6) % 12 + 1}{'A' if m[2] == 'm' else 'B'}"
    k = re.sub(r"\s*(minor|min)$", "m", k)
    k = re.sub(r"\s*(major|maj)$", "", k)
    return _CAMELOT.get(k, "")


def _read_track(path: Path, folder: Path, serato: dict | None = None) -> dict:
    """One track's row for the database, read from its file."""
    st = path.stat()
    f_artist, f_title, mix = parse_library_filename(path)
    row = {"path": str(path), "pkey": _path_key(str(path)), "folder": str(folder),
           "name": path.name, "size": st.st_size, "mtime": st.st_mtime_ns,
           "kind": "video" if path.suffix.lower() in VIDEO_EXTENSIONS else "audio",
           "artist": f_artist, "title": f_title + (f" ({mix})" if mix else ""), "mix": mix, "album": "", "genre": "",
           "year": None, "bpm": None, "key": "", "comment": "", "duration": None,
           "bitrate": None, "has_art": 0, "cues": "[]", "color": "", "error": "",
           "missing": 0, "mood_tag": "", "tagged": 0}
    try:
        mf = open_media(path)
        row.update(artist=(mf.artist or f_artist).strip(), title=(mf.title or row["title"]).strip(),
                   album=mf.album or "", genre=mf.genre or "", year=mf.year or None,
                   bpm=float(mf.bpm) if mf.bpm else None, key=mf.initial_key or "",
                   comment=mf.comments or "", duration=mf.length or None,
                   bitrate=mf.bitrate or None, has_art=int(bool(mf.art)), mood_tag=mf.mood or "",
                   tagged=int(bool(mf.cratemate)))
    except Exception as e:  # noqa: BLE001 — listed as unreadable instead
        row["error"] = str(e)[:200] or e.__class__.__name__
    if path.suffix.lower() in SERATO_CUE_EXTENSIONS and not row["error"]:
        try:
            raw = _RawTags(path, mf).get("Serato Markers2")
            entries = parse_serato_markers2(raw) if raw else []
            row["cues"] = json.dumps(serato_cues_from(entries))
            color = next((d[1:4].hex().upper() for n, d in entries if n == "COLOR"), "")
            row["color"] = f"#{color}" if color and color != "FFFFFF" else ""
        except Exception:  # noqa: BLE001 — odd Serato data is not an error of the track
            pass
    row["versions"] = _versions(path.name, row["title"])
    row.update(_live_fields(path, row, serato))
    row["search"] = " ".join(str(row[k] or "") for k in (
        "artist", "title", "album", "genre", "country", "name", "comment")).lower()
    return row


def _structure_fields(ts: dict) -> list[dict]:
    """The structure of an analysed song for the list, and then its energy, vocals and intro."""
    try:
        t = build_sections(ts)
        return [track_shape(ts, t), {"energy": t["peak_energy"], "vocal": t["vocal_tag"], "intro": t["intro_bars"]}]
    except (ValueError, KeyError, IndexError):
        return [{}]


def _live_fields(path: Path, row, serato: dict | None) -> dict:
    """What can change without the file changing: Serato's BPM and key (the only ones there
    are: CrateMate measures neither), and CrateMate's own energy analysis."""
    out: dict = {}
    own = (serato or {}).get(_path_key(str(path)), {})
    if own:
        try:
            out["bpm"] = float(own.get("bpm") or 0) or row["bpm"]
        except ValueError:
            pass
        if own.get("initial_key"):
            out["key"] = own["initial_key"]
    out["camelot"] = camelot_key(out.get("key", row["key"]))
    artist, genre = row["artist"] or "", row["genre"] or ""
    out["country"] = split_country_genre(genre)[0] or artist_country(artist)
    out["decade"] = decade_of(row["year"])
    cache = catalog()
    known = cache.get(f"{TRACKSENSE_CACHE_PREFIX}file:{path}") or {}
    ts = analysis_of(known.get("key"))
    m = re.search(r"\[E(\d+)\] \[(Vocal|Inst)\w*\] \[(\d+)B Intro\]", row["comment"] or "")
    out.update(shape=None, outro=None, drop_sec=None)
    if ts:
        for found in _structure_fields(ts):
            out.update(found)
    else:
        out.update(energy=None, vocal="", intro=None)
    if m:  # as written, with the user's corrections
        out.update(energy=int(m[1]), vocal=m[2], intro=int(m[3]))
    out["heard_mood"] = mood_named(row["mood_tag"] or "") or track_mood(ts, out.get("energy"), out.get("bpm", row["bpm"]), out["camelot"],
                                   out.get("vocal"), genre)
    return out


def decade_of(year) -> str:
    """1994 → "90s", 2023 → "2020s", 1965 → "1960s"."""
    y = int(year or 0) // 10 * 10
    return "" if not 1900 <= y <= 2100 else f"{y % 100}s" if 1970 <= y <= 1990 else f"{y}s"


def _put_tracks(con, rows: list[dict]) -> None:
    for r in rows:
        r = {"added": int(time.time()), **r}
        cols = list(r)
        con.execute(
            f"INSERT INTO tracks({','.join(cols)}) VALUES({','.join('?' * len(cols))}) "
            f"ON CONFLICT(path) DO UPDATE SET "
            + ",".join(f"{c}=excluded.{c}" for c in cols if c not in ("path", "added")),
            list(r.values()))


def _serato_values() -> dict:
    """Serato's own fields by full-path key, from every _Serato_ folder."""
    out = {}
    for d in find_serato_dirs(get_library_dir()):
        root = _path_key(_drive_root(d).as_posix().rstrip("/"))
        out.update({f"{root}/{k}": v for k, v in read_serato_database(d).items()})
    return out


def _music_files(folder: Path) -> list[Path]:
    """Every music file in a folder, music videos included."""
    return sorted(f for f in folder.rglob("*")
                  if f.suffix.lower() in MUSIC_EXTENSIONS and not _is_junk_file(f)
                  and TRASH_DIRNAME not in f.parts and f.is_file())


def scan_library(quiet: bool = False) -> dict:
    """Bring the track database up to date. Only new and changed files are
    read; a folder on a drive that isn't connected keeps its tracks."""
    serato = _serato_values()
    found: list[tuple[Path, Path]] = []
    offline = []
    for folder in music_folders():
        if folder.is_dir():
            found += [(f, folder) for f in _music_files(folder)]
        else:
            offline.append(str(folder))
    with _db() as con:
        have = {r["path"]: r for r in con.execute(
            "SELECT path,size,mtime,folder,bpm,key,comment,missing,camelot,energy,vocal,intro,"
            "artist,title,genre,year,country,decade,heard_mood,mood_tag,shape,outro,drop_sec FROM tracks")}
    paths = {str(f) for f, _ in found}
    gone = {p: r for p, r in have.items() if p not in paths and r["folder"] not in offline}
    by_stamp = {(r["size"], r["mtime"]): p for p, r in gone.items()}
    new = changed = moved = 0
    batch: list[dict] = []
    progress = _start_progress(max(1, len(found)), "Scanning library")

    def store():
        with _db() as con:
            _put_tracks(con, batch)
        batch.clear()

    try:
        for i, (f, folder) in enumerate(found, 1):
            old = have.get(str(f))
            try:
                st = f.stat()
                if old and (old["size"], old["mtime"]) == (st.st_size, st.st_mtime_ns):
                    live = _live_fields(f, old, serato)
                    if old["missing"] or any(old[k] != v for k, v in live.items()):
                        batch.append({"path": str(f), "missing": 0, **live})
                else:
                    was = None if old else by_stamp.pop((st.st_size, st.st_mtime_ns), None)
                    if was:  # moved outside CrateMate: keep its rating and labels
                        with _db() as con:
                            _move_row(con, was, str(f))
                        gone.pop(was, None)
                        moved += 1
                    else:
                        new += old is None
                        changed += old is not None
                    batch.append(_read_track(f, folder, serato))
            except OSError as e:
                print(f"    {C_YELLOW}{f.name}: {e}{C_RESET}")
            if len(batch) >= 200:
                store()
            progress.update(i, f"Reading {f.name[:40]}")
    finally:
        store()
        _end_progress(progress)
    with _db() as con:
        con.executemany("UPDATE tracks SET missing=1 WHERE path=?", [(p,) for p in gone])
        total = con.execute("SELECT count(*) FROM tracks WHERE missing=0").fetchone()[0]
    result = {"total": total, "new": new, "changed": changed, "moved": moved,
              "missing": len(gone), "offline": offline}
    if not quiet:
        print(f"  {_many(total, 'song')}: {new} new, {changed} changed, {moved} moved, "
              f"{len(gone)} missing" + (f" · not connected: {', '.join(offline)}" if offline else ""))
    _report("library_scan", **result)
    return result


def _move_row(con, old: str, new: str) -> None:
    for table in ("tracks", "user"):
        con.execute(f"DELETE FROM {table} WHERE path=? AND path<>?", (new, old))
        con.execute(f"UPDATE {table} SET path=? WHERE path=?", (new, old))
    con.execute("UPDATE tracks SET pkey=?, name=? WHERE path=?",
                (_path_key(new), Path(new).name, new))


def _library_follow(actions: list[dict], undo: bool) -> None:
    """Update the database for the files an operation changed."""
    if not LIBRARY_DB.exists():
        return
    touched: dict[str, None] = {}
    with _db() as con:
        for kind, a, b in _change_links(actions, undo):
            if kind == "move":
                _move_row(con, a, b)
                touched[b] = None
            elif kind == "replace":  # the kept copy inherits the rating and labels
                con.execute("INSERT OR IGNORE INTO user SELECT ?,rating,labels,mood FROM user "
                            "WHERE path=?", (b, a))
                touched[a] = touched[b] = None
            else:
                touched[a] = None
        for x in actions:
            if x.get("type") in ("copy", "move"):
                touched[x["dest"]] = touched[x["src"]] = None
            elif x.get("path") and x.get("type") not in ("crate", "playlist", "serato_db"):
                touched[x["path"]] = None
        folders = music_folders()
        serato = _serato_values()
        rows = []
        for p in touched:
            f = Path(p)
            home = next((d for d in folders if _is_within(f, d)), None)
            if home is None or TRASH_DIRNAME in f.parts:
                continue
            if f.is_file():
                rows.append(_read_track(f, home, serato))
            else:
                con.execute("DELETE FROM tracks WHERE path=?", (p,))
        _put_tracks(con, rows)


ISSUES = {
    "missing": ("Files that are gone", "Listed before, but no longer in the folder.", "missing=1"),
    "unreadable": ("Files that can't be read", "Repaired by itself where possible. Those that stay here are too damaged: get them again.", "error<>''"),
    "no_artist": ("No artist", "The file name doesn't say it either. Right-click a song to edit its tags.", "coalesce(artist,'')=''"),
    "no_genre": ("No genre", "Empty, or only “Other”. Looked up by itself when nothing else runs.", NO_GENRE_SQL),
    "no_country": ("No country", "The genre doesn't say where the artist is from. Autopilot looks it up.",
                   f"coalesce(country,'')='' AND NOT {NO_GENRE_SQL}"),
    "no_year": ("No year", "Looked up by itself when nothing else runs.", "year IS NULL"),
    "low_bitrate": ("Low quality", "Lossy files under 256 kbps.",
                    "bitrate>0 AND bitrate<250000 AND kind='audio' AND "
                    "lower(substr(name,-4)) IN ('.mp3','.m4a','.ogg','opus')"),
    "no_bpm": ("No BPM", "Analyse them in Serato.", "bpm IS NULL"),
    "no_key": ("No key", "Analyse them in Serato.", "coalesce(camelot,'')=''"),
    "no_cues": ("No hot cues", "Auto-Cue sets them.",
                "cues='[]' AND lower(substr(name,-4)) IN ('.mp3','flac')"),
    "not_tagged": ("Not tagged by CrateMate yet", "Songs it has tagged carry a mark and are skipped the next time.",
                   "error='' AND coalesce(tagged,0)=0"),
}
_SORTS = {"artist", "title", "album", "genre", "year", "bpm", "camelot", "energy", "rating",
          "added", "duration", "bitrate", "name", "mood", "country", "decade", "intro", "outro", "drop_sec"}


def _track_where(f: dict) -> tuple[str, list]:
    """SQL for the browser's filters: q, issue, genre, folder, kind, label,
    mood, camelot, vocal, paths, and min/max of year, bpm, energy, rating, intro, outro."""
    where, args = [], []
    issue = f.get("issue")
    if issue:
        if issue not in ISSUES:
            raise ValueError(f"Unknown filter: {issue}")
        where.append(f"({ISSUES[issue][2]})")
    if issue != "missing":
        where.append("missing=0")
    for word in str(f.get("q") or "").lower().split():
        where.append("search LIKE ? ESCAPE '\\'")
        args.append("%" + re.sub(r"([%_\\])", r"\\\1", word) + "%")
    for col in ("genre", "folder", "kind", "mood", "camelot", "vocal", "country", "decade"):
        v = f.get(col)
        if v:
            v = v if isinstance(v, list) else [v]
            where.append(f"coalesce({col},'') COLLATE NOCASE IN ({','.join('?' * len(v))})")
            args += [str(x) for x in v]
    if f.get("version"):
        v = f["version"] if isinstance(f["version"], list) else [f["version"]]
        where.append("(" + " OR ".join("instr(coalesce(versions,''),?)>0" for _ in v) + ")")
        args += [f",{x}," for x in v]
    if isinstance(f.get("paths"), list):
        where.append("pkey IN (SELECT value FROM json_each(?))")
        args.append(json.dumps([_path_key(str(p)) for p in f["paths"]]))
    if f.get("label"):
        where.append("EXISTS(SELECT 1 FROM json_each(labels) WHERE value=? COLLATE NOCASE)")
        args.append(str(f["label"]))
    for col in ("year", "bpm", "energy", "rating", "intro", "outro", "added"):
        for end, op in (("min", ">="), ("max", "<=")):
            v = f.get(f"{col}_{end}")
            if v not in (None, ""):
                where.append(f"{col}{op}?")
                args.append(float(v))
    return " AND ".join(where), args


_TRACK_SELECT = ("SELECT t.*, coalesce(u.rating,0) rating, coalesce(u.labels,'[]') labels, "
                 "coalesce(nullif(u.mood,''),t.heard_mood,'') mood FROM tracks t LEFT JOIN user u USING(path)")


def _track_dict(r) -> dict:
    d = {k: r[k] for k in r.keys() if k not in ("search", "pkey", "mtime", "heard_mood", "mood_tag")}
    d["cues"], d["labels"] = json.loads(d["cues"] or "[]"), json.loads(d["labels"] or "[]")
    d["versions"] = [v for v in (d.get("versions") or "").split(",") if v]
    d["shape"] = json.loads(d["shape"]) if d["shape"] else None
    return d


def library_query(filters: dict | None = None, sort: str = "artist", desc: bool = False,
                  offset: int = 0, limit: int = 100) -> dict:
    """A page of tracks: {"total", "tracks"}."""
    where, args = _track_where(filters or {})
    if sort not in _SORTS:
        raise ValueError(f"Can't sort by {sort}")
    way = "DESC" if desc else "ASC"
    order = (f"CAST({sort} AS INT) {way}, {sort} {way}" if sort == "camelot"
             else f"({sort} IS NULL OR {sort}=''), {sort} COLLATE NOCASE {way}")
    base = f"FROM ({_TRACK_SELECT}) WHERE {where}"
    with _db() as con:
        total = con.execute(f"SELECT count(*) {base}", args).fetchone()[0]
        rows = con.execute(f"SELECT * {base} ORDER BY {order}, artist COLLATE NOCASE, "
                           f"title COLLATE NOCASE LIMIT ? OFFSET ?",
                           [*args, min(int(limit), 100000), int(offset)]).fetchall()
    return {"total": total, "tracks": [_track_dict(r) for r in rows]}


def library_facets() -> dict:
    """Everything the filters can offer, with counts."""
    out: dict = {}
    with _db() as con:
        for col in ("genre", "country", "decade", "mood", "camelot", "folder", "kind"):
            out[col] = [[r[0], r[1]] for r in con.execute(
                f"SELECT {col}, count(*) n FROM ({_TRACK_SELECT}) WHERE missing=0 AND "
                f"coalesce({col},'')<>'' GROUP BY {col} ORDER BY n DESC")]
        out["label"] = [[r[0], r[1]] for r in con.execute(
            f"SELECT value, count(*) n FROM ({_TRACK_SELECT}), json_each(labels) "
            f"WHERE missing=0 GROUP BY value ORDER BY n DESC")]
        out["genre"] = [g for g in out["genre"] if not no_genre(g[0])]  # "Other" says nothing
        have: dict[str, int] = {}
        for (v,) in con.execute("SELECT versions FROM tracks WHERE missing=0 AND coalesce(versions,'')<>''"):
            for x in v.strip(",").split(","):
                have[x] = have.get(x, 0) + 1
        out["version"] = sorted(([k, n] for k, n in have.items()), key=lambda x: -x[1])
        out["total"] = con.execute("SELECT count(*) FROM tracks WHERE missing=0").fetchone()[0]
    out["scanned"] = LIBRARY_DB.exists() and out["total"] > 0
    out["folders"] = [{"path": str(f), "online": f.is_dir()} for f in music_folders()]
    return out


def library_health(library_dir: str | Path | None = None) -> dict:
    with _db() as con:
        total = con.execute("SELECT count(*) FROM tracks WHERE missing=0").fetchone()[0]
        issues = [{"id": k, "title": t, "help": h, "count": con.execute(
            f"SELECT count(*) FROM tracks WHERE {c}"
            + ("" if k == "missing" else " AND missing=0")).fetchone()[0]}
            for k, (t, h, c) in ISSUES.items()]
    broken = []
    for c in list_serato_crates(library_dir or get_library_dir()):
        n = sum(not t["exists"] for t in _crate_paths(Path(c["file"])))
        if n:
            broken.append({"name": c["name"], "file": c["file"], "missing": n})
    good = sum(i["count"] for i in issues if i["id"] in (
        "missing", "unreadable", "no_artist", "no_genre", "no_year", "low_bitrate"))
    score = max(0, round(100 * (1 - good / (total * 4)))) if total else 0
    return {"total": total, "score": min(100, score), "issues": issues, "crates": broken,
            "folders": [{"path": str(f), "online": f.is_dir()} for f in music_folders()]}


def set_track_info(paths: list[str], rating: int | None = None, add_labels=(),
                   remove_labels=(), mood: str | None = None) -> None:
    """Ratings (0–5 stars), labels and mood, kept in CrateMate's database."""
    if rating is not None and not 0 <= int(rating) <= 5:
        raise ValueError("A rating is 0 to 5 stars.")

    def clean(names):
        return [x for x in (re.sub(r"\s+", " ", str(n)).strip()[:40] for n in names) if x]
    add, drop = clean(add_labels), {x.lower() for x in clean(remove_labels)}
    with _db() as con:
        for p in paths:
            con.execute("INSERT OR IGNORE INTO user(path) VALUES(?)", (p,))
            if rating is not None:
                con.execute("UPDATE user SET rating=? WHERE path=?", (int(rating), p))
            if mood is not None:
                con.execute("UPDATE user SET mood=? WHERE path=?", (mood, p))
            if add or drop:
                have = json.loads(con.execute("SELECT labels FROM user WHERE path=?",
                                              (p,)).fetchone()[0])
                have = [x for x in have if x.lower() not in drop]
                for x in add:
                    if x.lower() not in {h.lower() for h in have}:
                        have.append(x)
                con.execute("UPDATE user SET labels=? WHERE path=?", (json.dumps(have), p))


def user_mood(path: str | Path) -> str:
    """The mood set by hand or by Gemini, which counts more than the measured one."""
    with _db() as con:
        r = con.execute("SELECT mood FROM user WHERE path=?", (str(path),)).fetchone()
    return r[0] if r and r[0] else ""


_EDIT_FIELDS = {"artist": "artist", "title": "title", "album": "album", "genre": "genre",
                "year": "year", "bpm": "bpm", "key": "initial_key", "comment": "comments"}


def edit_tags(changes: dict[str, dict], dry_run: bool = False, rename: bool = False,
              operation: str = "Edit tags", learn: bool = False) -> int:
    """Write chosen tag values: {path: {field: value}}. With ``rename`` the
    file name follows artist and title (its mix is kept). ``learn``: the user chose these values, so no source changes them
    again, and a corrected genre is used for the artist's other songs."""
    from .evidence import same_artist_doubts, teach_genre, user_set
    undo: list[dict] = []
    taught: dict[tuple, None] = {}
    done = 0
    progress = _start_progress(len(changes), operation)
    try:
        for i, (p, values) in enumerate(changes.items(), 1):
            path = Path(p)
            progress.update(i - 1, f"Writing {path.name[:40]}")
            try:
                bad = set(values) - set(_EDIT_FIELDS)
                if bad:
                    raise ValueError(f"can't edit {', '.join(sorted(bad))}")
                if path.suffix.lower() not in MUSIC_EXTENSIONS:
                    raise ValueError("not a music file")
                mf = open_media(path)
                artist, base, mix = parse_library_filename(path)
                new = {}
                for f, v in values.items():
                    v = str(v if v is not None else "").strip()
                    if f in ("year", "bpm"):
                        try:
                            v = (int(v) if f == "year" else float(v)) if v else None
                        except ValueError:
                            raise ValueError(f"{f} must be a number") from None
                    if f == "title" and rename and mix:
                        v = f"{v} ({mix})"
                    new[_EDIT_FIELDS[f]] = v if v != "" else None
                new = {f: v for f, v in new.items() if (getattr(mf, f, None) or None) != v}
                name = ""
                if rename and ({"artist", "title"} & set(values)):
                    a = str(values.get("artist") or artist)
                    t = str(values.get("title") or base)
                    if a:
                        name = _library_filename(a, t, mix, path.suffix, path.parent)
                if not new and (not name or name == path.name):
                    if learn and not dry_run:
                        user_set(p, mf, values)
                    continue
                _report("tag_change", file=path.name, path=p, dry_run=dry_run, changes=[
                    {"field": f, "old": _field_text(getattr(mf, f, None)),
                     "new": _field_text(v), "source": ""} for f, v in new.items()])
                done += 1
                if dry_run:
                    continue
                old_genre = mf.genre or ""
                if new:
                    snap = tag_snapshot(mf, fields=tuple(new))
                    for f, v in new.items():
                        setattr(mf, f, v)
                    mf.save()
                    undo.append({"type": "tags", "path": p, **snap})
                if learn:
                    user_set(p, mf, values)
                    if "genre" in new:
                        lesson = teach_genre(mf.artist or artist, old_genre, new["genre"] or "")
                        if lesson:
                            undo.append(lesson)
                            taught[mf.artist or artist, old_genre, new["genre"]] = None
                if name and name != path.name:
                    dest = _safe_rename(path, name)
                    if dest is None:
                        print(f"    {C_YELLOW}{name} already exists; not renamed{C_RESET}")
                    else:
                        undo.append({"type": "rename", "src": p, "dest": str(dest)})
            except Exception as e:  # noqa: BLE001 — one bad file must not stop the rest
                print(f"    {C_RED}{path.name}: {e}{C_RESET}")
                _report("edit_error", file=path.name, error=str(e))
            progress.update(i)
    finally:
        _end_progress(progress)
        _save_undo(operation, undo)
    more = sum(same_artist_doubts(*t, but=changes) for t in taught)
    if more:
        print(f"  {_many(more, 'other song')} by the same artist had that genre too: see “Check these tags”")
    print(f"  {'Would change' if dry_run else 'Changed'} {_many(done, 'file')}")
    return done


def _link() -> None:
    """Names from modules that use this one too. The package calls this once
    every module is loaded."""
    global artist_country, mood_named, split_country_genre, track_mood, track_shape
    from .genres import artist_country, split_country_genre
    from .moods import mood_named
    from .tracksense import track_mood, track_shape
    global SERATO_CUE_EXTENSIONS, _RawTags, _change_links, _crate_paths, _drive_root, \
        _field_text, analysis_of, build_sections, find_serato_dirs, list_serato_crates, parse_serato_markers2, \
        read_serato_database, serato_cues_from
    from .dj_export import (
        SERATO_CUE_EXTENSIONS, _RawTags, _change_links, _drive_root, _field_text,
        find_serato_dirs, list_serato_crates, parse_serato_markers2, read_serato_database,
        serato_cues_from,
    )
    from .crates import _crate_paths
    from .tracksense import analysis_of, build_sections
