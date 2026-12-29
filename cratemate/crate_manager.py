"""Serato Crate Studio: the crate tree of every drive, finding missing songs, and
turning folders into crates and back."""

import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import threading
from pathlib import Path

from . import core
from .core import (
    _many,
    C_DIM, C_GREEN, C_RESET, C_YELLOW, TRASH_DIRNAME, _clean_path_input,
    _end_progress, _is_junk_file, _is_within, _path_key, _report, _start_progress,
    get_library_dir, load_config, no_genre, save_config,
)
from .safety import _swap_in, after_serato
from .media import MUSIC_EXTENSIONS, open_media
from .names import parse_filename, safe_component
from .undo import UndoLog, _save_undo
from .db import _db, _music_files, catalog, decade_of, library_query
from .genres import FAMILIES, UNKNOWN_COUNTRY, get_genre_world
from .taggers import _gemini_json
from .loudness import PRINT_KEY, SAME_SOUND, sound_similarity, version_words
from .dj_export import (
    AUTO_REFRESH, _crate_track, _drive_root, _relink_chunks, _serato_chunk, _serato_chunks,
    _serato_path, export_serato_crates, new_serato_crate, parse_serato_crate, serato_running,
)
from .serato_db import (
    DB_NAME, Presence, discover_serato_roots, get_scan_roots, is_fat32, mounted_drives, serato_dir_for,
    serato_library_index, serato_overview,
)
from .crates import _drive_label, _energy_tier, _with_tracks, change_crates, crate_filename, crate_order, crate_tracks


# ── crates by genre, decade, energy, BPM and mood ───────────────────────────

CRATE_AXES = {"genres": "Genres by country", "decades": "Decades & years", "energy": "Energy 1-10",
              "bpm": "BPM zones", "mood": "Mood", "mix_ready": "Mix Ready: intro length, vocals"}
BPM_ZONES = ((96, "070-095 Slow & Midtempo"), (115, "096-114 Afro & Dancehall"), (125, "115-124 House & Amapiano"),
             (136, "125-135 Club & Peak"), (1000, "136+ Fast & DnB"))


def get_crate_axes() -> dict[str, bool]:
    saved = load_config().get("crate_axes")
    return {k: not (isinstance(saved, dict) and saved.get(k) is False) for k in CRATE_AXES}


def set_crate_axes(**changes) -> dict[str, bool]:
    now = {**get_crate_axes(), **{k: bool(v) for k, v in changes.items() if k in CRATE_AXES and v is not None}}
    config = load_config()
    config["crate_axes"] = now
    save_config(config)
    return now


def bpm_zone(bpm) -> str:
    return next(name for top, name in BPM_ZONES if round(float(bpm)) < top) if bpm else ""


def axis_crates_for(t: dict) -> list[str]:
    """The crates a track belongs in, for the trees that are switched on. ``t``: genre,
    country, year, energy, bpm, mood, intro, vocal. No value, no crate."""
    on, out = get_crate_axes(), []

    def part(name: str) -> str:
        return re.sub(r'[<>:"\\/|?*\x00-\x1f%]+', " ", re.sub(r"\s*/\s*", " ", str(name))).strip(" .")[:80]
    genre = part(t.get("genre") or "")
    if on["genres"] and not no_genre(genre):
        mode = get_genre_world()["grouping"]
        if mode != "flat_genre":
            out.append(f"Genres%%{part(t.get('country') or UNKNOWN_COUNTRY)}%%{genre}")
        else:
            out.append(f"Genres%%{genre}")
        if mode == "both":
            family = next((n for n, rx in FAMILIES if re.search(rx, t["genre"], re.I)), "")
            if family:
                out.append(f"Genres%%All {part(family)}")
    if on["decades"]:
        decade = decade_of(t.get("year"))
        out += [f"Decades%%{decade}", f"Decades%%{decade}%%{int(t['year'])}"] if decade else ["Decades%%Unknown Year"]
    if on["energy"] and t.get("energy"):
        out.append(f"Energy%%{_energy_tier(t['energy'])}")
    if on["bpm"] and t.get("bpm"):
        out.append(f"BPM%%{bpm_zone(t['bpm'])}")
    if on["mood"] and t.get("mood"):
        out.append(f"Mood%%{part(t['mood'])}")
    if on["mix_ready"] and t.get("intro") is not None and t.get("vocal"):
        if t["intro"] >= 16:
            out.append("CrateMate%%Mix Ready%%16+ Bar Intro")
        elif 0 < t["intro"] <= 8:
            out.append("CrateMate%%Mix Ready%%Quick Drop (8B Intro)")
        out.append("CrateMate%%Mix Ready%%" + ("Vocal Tracks" if t["vocal"] == "Vocal" else "Instrumental"))
    return out


@after_serato("Organize crates")
def organize_library_crates(filters: dict | None = None, dry_run: bool = False) -> dict:
    """Every track of the library (or those that fit ``filters``) in its crates: by country
    and genre, decade and year, energy, BPM and mood. Your own crates aren't touched, no
    crate is left empty, and one undo takes it all back."""
    members: dict[str, list[Path]] = {}
    flow, tracks = {}, library_query(filters, limit=100000)["tracks"]
    if not tracks:
        raise ValueError("No tracks yet. Scan the library first.")
    for t in tracks:
        for name in axis_crates_for(t):
            members.setdefault(name, []).append(Path(t["path"]))
        flow[_path_key(t["path"])] = {k: t[k] for k in ("energy", "bpm", "camelot")}
    if not members:
        raise ValueError("Every crate tree is switched off. Switch one on first.")
    config = load_config()
    undo: list[dict] = [{"type": "own_crates", "crates": config.get("auto_crates") or [],
                         "whole": bool(config.get("crates_whole"))}]
    try:
        plan = export_serato_crates(members, get_library_dir(), dry_run, undo, flow)
    finally:
        if not dry_run:
            _save_undo("Organize crates", undo if len(undo) > 1 else [])
            config = load_config()
            config["crates_whole"] = not filters  # new songs of the library go in too
            save_config(config)
    rows = [{"name": c["crate"], "file": c["file"], "drive": _drive_label(Path(c["file"])),
             "state": "new" if c["new"] else "changed" if c["added"] or c.get("left") else "same",
             "before": c["total"] - c["added"] + c.get("left", 0), "after": c["total"]} for c in plan]
    unknown = sum(not t["country"] for t in tracks if t["genre"])
    result = {"rows": rows, "tracks": len(tracks), "no_country": unknown, "dry_run": dry_run,
              "title": "Organize crates"}
    _report("crate_tree_plan", **result)
    for r in rows:
        if r["state"] != "same":
            print(f"    {r['name']}: {r['before']} → {r['after']}")
    print(f"  {_many(len(tracks), 'song')} in {_many(len(rows), 'crate')}"
          + (f", {unknown} without a country" if unknown else ""))
    return result


def undo_own_crates(a: dict) -> str | None:
    """After an undo of organizing: crates that following a change made since go too, unless
    you changed them."""
    config = load_config()
    marks, before = config.get("crate_marks") or {}, {_path_key(x) for x in a["crates"]}
    for x in config.get("auto_crates") or []:
        f = Path(x)
        if _path_key(x) not in before and f.is_file() and \
                hashlib.sha1(f.read_bytes()).hexdigest() == marks.get(x):
            f.unlink()
    config["auto_crates"], config["crates_whole"] = a["crates"], a["whole"]
    save_config(config)
    return None


def refresh_axis_crates() -> int:
    """After a change: CrateMate's own country, decade, energy, BPM and mood crates again
    say what the library says. With the whole library organized new songs are added too;
    else only songs that are in such a crate already. Not a step in the history."""
    config, inside = load_config(), set()
    own = [f for x in config.get("auto_crates") or [] if (f := Path(x)).is_file()]
    if not own:
        if config.get("crates_whole"):  # undone or deleted
            config["crates_whole"] = False
            save_config(config)
        return 0
    if not config.get("crates_whole"):
        for f in own:
            try:
                inside |= {_path_key(str(_drive_root(f) / r)) for r in parse_serato_crate(f.read_bytes())}
            except (OSError, ValueError):
                continue
    members: dict[str, list[Path]] = {}
    flow = {}
    for t in library_query({}, limit=100000)["tracks"]:
        key = _path_key(t["path"])
        if config.get("crates_whole") or key in inside:
            for name in axis_crates_for(t):
                members.setdefault(name, []).append(Path(t["path"]))
            flow[key] = {k: t[k] for k in ("energy", "bpm", "camelot")}
    if not members:
        return 0
    plan = export_serato_crates(members, get_library_dir(), flow=flow, reason=AUTO_REFRESH)
    n = sum(bool(c["added"] or c.get("left")) for c in plan)
    if n:
        print(f"  {_many(n, 'crate')} brought up to date")
    return n


def crate_tree() -> dict:
    """Every drive with a _Serato_ folder, its crates and its health."""
    there, drives, crates = Presence(), [], []
    for d in discover_serato_roots():
        o = serato_overview(d, there)
        order = {n.lower(): i for i, n in enumerate(crate_order(d))}
        for c in o["crates"]:
            c["order"] = order.get(Path(c["file"]).stem.lower())
        crates += o.pop("crates")
        o["orderable"] = bool(order)
        drives.append(o)
    return {"drives": drives, "crates": crates, "scan_roots": scan_root_list(),
            "running": serato_running()}


def scan_root_list() -> list[dict]:
    drives = {_path_key(str(d)) for d in mounted_drives()}
    return [{"path": str(p), "online": p.is_dir(), "drive": _path_key(str(p)) in drives}
            for p in get_scan_roots()]


def find_crates(name: str, family: bool = False) -> list[Path]:
    """The .crate files with this name (Serato shows crates of the same name on two
    drives as one). ``family``: with everything inside, parents first."""
    if str(name).lower().endswith(".crate") and Path(name).is_file():
        want, dirs = Path(name).stem.lower(), [Path(name).parent.parent]
    else:
        want, dirs = crate_filename(name)[:-6].lower(), discover_serato_roots()
    out = [f for d in dirs for f in sorted((d / "Subcrates").glob("*.crate"),
                                           key=lambda f: f.stem.lower().split("%%"))
           if f.stem.lower() == want or family and f.stem.lower().startswith(want + "%%")]
    if not out:
        raise ValueError(f"No Serato crate called {name}")
    return out


# ── MISSING SONGS ───────────────────────────────────────────────────────────

_SYSTEM_FOLDERS = {"windows", "program files", "program files (x86)", "programdata", "appdata",
                   "system volume information", "recovery", "perflogs", "node_modules", "library",
                   "system", "applications", "proc", "sys", "dev", "_serato_", "_serato_backup"}
_NAMELESS = re.compile(r"(?:(?:audio)?\s*track|audio|untitled|song|title|unknown|intro|outro|new)?"
                       r"[\s_\-.()]*\d*", re.I)


def _norm(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^\w\s]", " ", s.replace("&", " and ")).replace("_", " ").split())


def _song_key(name: str) -> tuple[str, str, str]:
    a, t, m = parse_filename(name)
    m = _norm(m)
    return _norm(a), _norm(t), "" if m in ("original mix", "original") else m


def missing_tracks(names: list[str] | None = None) -> list[dict]:
    """Every track Serato lists that isn't on the disk: [{"path", "rel", "serato",
    "crates", "db", "artist", "title", "duration", "size"}]."""
    there, out = Presence(), []
    only = {f for n in names or [] for f in find_crates(n, family=True)}
    for d in discover_serato_roots():
        root, index = _drive_root(d), serato_library_index(d)
        gone: dict[str, dict] = {}

        def add(rel: str) -> dict | None:
            k = _path_key(rel)
            if k not in gone:
                if not rel or ".." in Path(rel).parts or there(root / rel):
                    return None
                own = index.get(k, {})
                gone[k] = {"rel": rel, "path": str(root / rel), "serato": d, "crates": [],
                           "db": k in index, **{x: own.get(x) for x in (
                               "artist", "title", "duration", "size")}}
            return gone[k]

        for f in sorted((d / "Subcrates").glob("*.crate")):
            if only and f not in only:
                continue
            try:
                rels = parse_serato_crate(f.read_bytes())
            except (OSError, ValueError):
                continue
            for r in rels:
                x = add(r)
                if x and f not in x["crates"]:
                    x["crates"].append(f)
        if not only:
            for v in index.values():
                add(v["path"])
        out += gone.values()
    if out:
        with _db() as con:
            for x in out:
                r = con.execute("SELECT artist,title,duration,size FROM tracks WHERE pkey=?",
                                (_path_key(x["path"]),)).fetchone()
                if r:
                    x.update({k: x[k] or r[k] for k in r.keys()})
    return out


def _find_music(roots: list[Path]) -> list[Path]:
    """Every music file under these folders; the drives are read side by side."""
    tops: list[Path] = []
    for r in sorted((Path(os.path.abspath(r)) for r in roots if Path(r).is_dir()),
                    key=lambda p: len(p.parts)):
        if not any(r == t or t in r.parents for t in tops):
            tops.append(r)
        elif any(p.name.lower() in _SYSTEM_FOLDERS or p.name.startswith(".")
                 for p in (r, *r.parents)):
            tops.append(r)  # inside a folder the walk skips, but asked for by name
    stop, counts = threading.Event(), {}

    def walk(top: Path) -> list[Path]:
        got = []
        for folder, dirs, names in os.walk(top):
            if stop.is_set():
                break
            dirs[:] = [x for x in dirs if x.lower() not in _SYSTEM_FOLDERS
                       and not x.startswith((".", "$")) and x != TRASH_DIRNAME]
            for n in names:
                if os.path.splitext(n)[1].lower() in MUSIC_EXTENSIONS:
                    f = Path(folder, n)
                    if not _is_junk_file(f):
                        got.append(f)
            counts[top] = len(got)
        return got

    bar = _start_progress(max(1, len(tops)), "Searching drives")
    pool = concurrent.futures.ThreadPoolExecutor(8)
    try:
        jobs = {pool.submit(walk, t): t for t in tops}
        left = set(jobs)
        while left:
            _, left = concurrent.futures.wait(left, timeout=0.3)
            bar.update(len(tops) - len(left), f"Searching {_many(len(tops), 'place')}: "
                                              f"{sum(counts.values())} files")
    finally:
        stop.set()
        pool.shutdown(wait=False, cancel_futures=True)
        _end_progress(bar)
    seen, out = set(), []
    for job in jobs:
        for f in job.result():
            if (k := _path_key(str(f))) not in seen:
                seen.add(k)
                out.append(f)
    return out


class _Finder:
    """Looks a missing track up among the files found, surest way first."""

    def __init__(self, files: list[Path]):
        self.files = files
        self.by_name: dict[str, list[Path]] = {}
        for f in files:
            self.by_name.setdefault(_path_key(f.name), []).append(f)
        self.library = get_library_dir()
        self._songs = None
        self._prints = None
        self._length: dict[Path, float | None] = {}

    def length(self, f: Path) -> float | None:
        if f not in self._length:
            try:
                self._length[f] = open_media(f).length or None
            except Exception:  # noqa: BLE001 — unreadable: length unknown
                self._length[f] = None
        return self._length[f]

    def _size(self, f: Path) -> int:
        try:
            return f.stat().st_size
        except OSError:
            return 0

    def _fits(self, x: dict, f: Path, must_know: bool = False) -> bool:
        if x.get("size") and self._size(f) == x["size"]:
            return True
        have = self.length(f) if x.get("duration") else None
        if have is None:
            return not must_know
        return abs(have - x["duration"]) <= 2

    def _best(self, x: dict, files: list[Path]) -> Path | None:
        """The same size first, then the same type, the library, the largest."""
        ext = Path(x["path"]).suffix.lower()
        return max(files, default=None, key=lambda f: (
            self._size(f) == (x.get("size") or -1), f.suffix.lower() == ext,
            _is_within(f, self.library), self._size(f)))

    @property
    def songs(self):
        if self._songs is None:
            self._songs, self.words = {}, {}
            self.plain: list[tuple[str, Path, tuple]] = []
            for f in self.files:
                key = _song_key(f.name)
                self._songs.setdefault(key, []).append(f)
                text = " ".join(key).strip()
                for w in {w for w in text.split() if len(w) > 2}:
                    self.words.setdefault(w, []).append(len(self.plain))
                self.plain.append((text, f, key))
        return self._songs

    def find(self, x: dict) -> tuple[Path | None, str, Path | None]:
        """(file, how it was found, a file that may be it but isn't sure)."""
        name, maybe = Path(x["path"]).name, None
        same = self.by_name.get(_path_key(name), [])
        ok = [f for f in same if self._fits(x, f)]
        if ok:
            f = self._best(x, ok)
            if not _NAMELESS.fullmatch(Path(name).stem) or self._fits(x, f, must_know=True) and \
                    (x.get("duration") or x.get("size")):
                return f, "name", None
            maybe = f  # "Track 01.mp3" says nothing about the song
        elif same:
            maybe = same[0]
        key = _song_key(name)
        keys = [key]
        if x.get("artist") and x.get("title"):
            tagged = _song_key(f"{x['artist']} - {x['title']}.mp3")
            if tagged[2] == key[2] or not key[2]:
                keys.append(tagged)
        versions = version_words(name)
        songs = self.songs
        for k in keys:
            if k[0] and k[1]:
                hits = [f for f in songs.get(k, []) if version_words(f.name) == versions]
                ok = [f for f in hits if self._fits(x, f)]
                if ok:
                    return self._best(x, ok), "song", None
                maybe = maybe or next(iter(hits), None)
        close = self._close(keys, versions)
        for score, f in close:
            if x.get("duration") and self._fits(x, f, must_know=True):
                return f, "similar", None
        maybe = maybe or (close[0][1] if close else None)
        f = self._by_sound(x, versions)
        return (f, "sound", None) if f else (None, "", maybe)

    def _close(self, keys, versions) -> list[tuple[float, Path]]:
        import difflib
        out: dict[Path, float] = {}
        for k in keys:
            text = " ".join(k).strip()
            words = [w for w in text.split() if len(w) > 2 and w in self.words]
            near: dict[int, int] = {}
            for w in sorted(words, key=lambda w: len(self.words[w]))[:6]:
                for i in self.words[w][:3000]:
                    near[i] = near.get(i, 0) + 1
            for i in sorted(near, key=near.get, reverse=True)[:200]:
                other, f, okey = self.plain[i]
                # The mix may be spelled differently but must be the same one.
                if difflib.SequenceMatcher(None, okey[2], k[2]).ratio() < 0.85:
                    continue
                m = difflib.SequenceMatcher(None, text, other)
                if m.quick_ratio() >= 0.88 and (r := m.ratio()) >= 0.88 and \
                        version_words(f.name) == versions:
                    out[f] = max(out.get(f, 0), r)
        return sorted(((s, f) for f, s in out.items()), key=lambda y: -y[0])

    def candidates(self, x: dict, most: int = 5) -> list[Path]:
        """Files of the same length and version whose name shares words with a missing song:
        for Gemini to choose from. None when the length isn't known, since it is the proof."""
        import difflib
        if not x.get("duration"):
            return []
        self.songs
        name = Path(x["path"]).name
        text = " ".join(_song_key(name)).strip()
        if x.get("artist") and x.get("title"):
            text = " ".join(dict.fromkeys(f"{text} {' '.join(_song_key(x['artist'] + ' - ' + x['title'] + '.mp3'))}".split()))
        words, near = {w for w in text.split() if len(w) > 2 and w in self.words}, {}
        for w in sorted(words, key=lambda w: len(self.words[w]))[:8]:
            for i in self.words[w][:3000]:
                near[i] = near.get(i, 0) + 1
        out, versions = [], version_words(name)
        for i in sorted(near, key=near.get, reverse=True)[:60]:
            other, f, _ = self.plain[i]
            if version_words(f.name) == versions and self._fits({**x, "size": None}, f, must_know=True):
                out.append((difflib.SequenceMatcher(None, " ".join(sorted(text.split())), " ".join(sorted(other.split()))).ratio(), f))
        return [f for r, f in sorted(out, key=lambda y: -y[0])[:most] if r >= 0.35]

    def find_all(self, missing: list[dict], step) -> list[tuple[Path | None, str, Path | None]]:
        """find() for each; Gemini decides where names alone leave a doubt."""
        out, unsure = [], []
        for i, x in enumerate(missing):
            step(i, Path(x["path"]).name[:40])
            out.append(self.find(x))
            if out[-1][0] is None and core.GEMINI_API_KEY and (files := self.candidates(x)):
                unsure.append((i, x, files))
        for at in range(0, len(unsure), 40):
            step(len(missing) - 1, "Comparing the names online")
            some = unsure[at:at + 40]
            for n, k in _same_songs([(x, files) for _, x, files in some]).items():
                i, _, files = some[n]
                out[i] = (files[k], "gemini", None)
        return out

    def _by_sound(self, x: dict, versions) -> Path | None:
        """By the fingerprint of the sound, when both were compared before."""
        mine = (catalog().get(f"{PRINT_KEY}{x['path']}") or {}).get("fp")
        if not mine:
            return None
        if self._prints is None:
            import json
            here = {str(f): f for f in self.files}
            n = len(PRINT_KEY)
            catalog().save()
            self._prints = [(here[k[n:]], json.loads(d)["fp"]) for k, d in catalog().run(
                "SELECT key,data FROM cache WHERE key>=? AND key<?", (PRINT_KEY, PRINT_KEY + "\uffff"))
                if k[n:] in here]
        best = max(((sound_similarity(mine["raw"], p["raw"]), f) for f, p in self._prints
                    if abs(p["duration"] - mine["duration"]) <= 3 and version_words(f.name) == versions),
                   default=(0, None), key=lambda y: y[0])
        return best[1] if best[0] >= SAME_SOUND else None


def _same_songs(asked: list[tuple[dict, list[Path]]]) -> dict[int, int]:
    """Which file is which song, by Gemini: {number of the song: number of its file}.
    The files have the right length already, so a name is all there is to judge."""
    songs = [{"n": n, "song": Path(x["path"]).stem, "artist": x.get("artist") or "", "title": x.get("title") or "",
              "files": [f.stem for f in files]} for n, (x, files) in enumerate(asked)]
    try:
        got = _gemini_json(
            "A DJ's software lost these songs. For each, which of the files is the same recording: the same artist, "
            "song and version (remix, edit, clean or dirty, live)? Names may be misspelled, shortened, in another "
            "order, or hold track numbers and website names. A different song by the same artist is NOT it. When "
            'unsure, say -1. Answer with a JSON list: [{"n": number of the song, "file": index in files from 0, or -1}]\n'
            + json.dumps(songs, ensure_ascii=False))
    except ValueError as e:
        print(f"  {C_YELLOW}Unclear names weren't compared: {e}{C_RESET}")
        return {}
    out = {}
    for r in got if isinstance(got, list) else ():
        n, k = (r.get("n"), r.get("file")) if isinstance(r, dict) else (None, None)
        if type(n) is int and type(k) is int and 0 <= n < len(asked) and 0 <= k < len(asked[n][1]):
            out[n] = k
    return out


def copy_file(src: Path, dest: Path) -> dict:
    """Copy a file whole or not at all, never over another one. Returns the undo action."""
    if dest.exists():
        raise FileExistsError(f"{dest.name} is already there")
    made = []
    for p in dest.parents:
        if p.exists():
            break
        made.append(str(p))
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".__cmtmp__{dest.name}")
    try:
        shutil.copy2(src, tmp)
        with open(tmp, "r+b") as f:
            os.fsync(f.fileno())
        _swap_in(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return {"type": "copy", "src": str(src), "dest": str(dest), "made": made}


_HOW = {"name": "same file name", "song": "same artist and title", "similar": "similar name, same length",
        "sound": "same sound", "gemini": "name matched online, same length"}


@after_serato("Fix missing songs")
def repair_missing_crate_tracks(crates: list[str] | None = None, search_dirs: list[str] | None = None,
                                relink: bool = False, dry_run: bool = False) -> dict:
    """Find the songs Serato can't: search every drive, then copy each to where Serato
    expects it (or, with ``relink``, point Serato to where it is)."""
    if not discover_serato_roots():
        raise ValueError("No Serato library found.")
    missing = missing_tracks(crates)
    present: dict[Path, list[Path]] = {}  # there, but Serato still calls them missing
    if not crates:
        there = Presence()
        for d in discover_serato_roots():
            root = _drive_root(d)
            back = [root / v["path"] for v in serato_library_index(d).values()
                    if v["missing"] and there(root / v["path"])]
            if back:
                present[d] = back
    stale = sum(map(len, present.values()))
    rows, undo, drop = [], UndoLog("Fix missing songs"), {}
    moves: dict[Path, list[tuple]] = {}      # {_Serato_: [("move", old, new)]}
    leave: dict[Path, set] = {}              # {crate: path keys that go to another drive}
    join: dict[Path, list[str]] = {}         # {crate on the other drive: paths}
    full: set[Path] = set()
    if missing:
        roots = [Path(os.path.expanduser(_clean_path_input(str(p)))) for p in search_dirs or []]
        for r in roots:
            if not r.is_dir():
                raise ValueError(f"Folder not found: {r}")
        finder = _Finder(_find_music(roots or get_scan_roots()))
        bar = _start_progress(len(missing), "Matching songs")
        try:
            hits = finder.find_all(missing, bar.update)
            for i, x in enumerate(missing, 1):
                want = Path(x["path"])
                bar.update(i - 1, want.name[:40])
                f, how, maybe = hits[i - 1]
                row = {"path": x["path"], "name": want.name, "how": _HOW.get(how, ""),
                       "found": str(f or ""), "maybe": str(maybe or ""), "state": "missing",
                       "crates": [c.stem.replace("%%", " › ") for c in x["crates"]]}
                rows.append(row)
                if not f:
                    continue
                d = x["serato"]
                if relink:
                    row["state"] = "relinked"
                    rel = _serato_path(f, d)
                    if rel is not None:
                        moves.setdefault(d, []).append(("move", x["rel"], rel))
                        present.setdefault(d, []).append(f)
                        continue
                    # Serato's crates only hold songs of their own drive. The song goes
                    # into the crate of the same name on its drive; Serato shows both as one.
                    other = serato_dir_for(f)
                    rel = _serato_path(f, other)
                    if rel is None:
                        row.update(state="missing", maybe=str(f), found="")
                        continue
                    drop.setdefault(d, set()).add(_path_key(x["rel"]))
                    present.setdefault(other, []).append(f)
                    for c in x["crates"]:
                        leave.setdefault(c, set()).add(_path_key(x["rel"]))
                        join.setdefault(other / "Subcrates" / c.name, []).append(rel)
                    continue
                dest = want.with_suffix(f.suffix) if f.suffix.lower() != want.suffix.lower() else want
                if dest != want:  # an M4A named .mp3 wouldn't play
                    moves.setdefault(d, []).append(("move", x["rel"], _serato_path(dest, d)))
                row.update(state="copied", dest=str(dest))
                present.setdefault(d, []).append(dest)
                if dry_run or dest.exists():
                    continue
                root = _drive_root(d)
                try:
                    if root in full or shutil.disk_usage(root).free < f.stat().st_size + 200e6:
                        full.add(root)
                        raise OSError(f"no space left on {root}")
                    undo.append(copy_file(f, dest))
                except OSError as e:
                    row.update(state="failed", error=str(e))
                    present[d].remove(dest)
                    if dest != want:
                        moves[d].pop()
        finally:
            _end_progress(bar)
            if not dry_run:
                _finish_repair(undo, moves, leave, join, present, drop)
    elif stale and not dry_run:
        change_crates({}, "Fix missing songs", undo, present)
    count = {s: sum(r["state"] == s for r in rows) for s in ("copied", "relinked", "missing", "failed")}
    verb = "would be " if dry_run else ""
    print(f"\n  {C_GREEN}Copied & restored: {count['copied']}{C_RESET}   Relinked: {count['relinked']}   "
          f"{C_YELLOW}Still missing: {count['missing'] + count['failed']}{C_RESET}")
    for r in rows:
        if r["found"]:
            print(f"    {r['name']}: {verb}{r['state']} from {r['found']} {C_DIM}({r['how']}){C_RESET}"
                  + (f" — {r['error']}" if r.get("error") else ""))
        else:
            print(f"    {C_YELLOW}{r['name']}: not found{C_RESET}"
                  + (f" {C_DIM}(maybe {r['maybe']}){C_RESET}" if r["maybe"] else ""))
    if stale:
        print(f"  {_many(stale, 'song')} there already but marked as missing"
              + ("" if dry_run else ": fixed"))
    _report("crate_repair", dry_run=dry_run, relink=relink, stale=stale, rows=rows, **count)
    return {**count, "stale": stale, "rows": rows}


def _finish_repair(undo, moves, leave, join, present, drop) -> None:
    """Write what was found into the crates and Serato's library, as one step with
    the copies. Runs after a Cancel too, so what was copied is also known to Serato."""
    changes: dict[Path, bytes | None] = {}
    for d in {*moves, *(c.parent.parent for c in leave)}:
        for f in (d / "Subcrates").glob("*.crate"):
            try:
                data = f.read_bytes()
                chunks, n = _relink_chunks(_serato_chunks(data), "ptrk", moves.get(d, []), {}, "", True)
            except (OSError, ValueError):
                continue
            new = b"".join(_serato_chunk(t, b) for t, b in chunks) if n else data
            if f in leave:
                new = _with_tracks(new, [r for r in parse_serato_crate(new)
                                         if _path_key(r) not in leave[f]])
            if new != data:
                changes[f] = new
        db = d / DB_NAME
        if db.is_file() and moves.get(d):
            try:
                chunks, n = _relink_chunks(_serato_chunks(db.read_bytes()), "pfil", moves[d], {}, "", True)
                if n:
                    changes[db] = b"".join(_serato_chunk(t, b) for t, b in chunks)
            except ValueError:
                pass
    for f, rels in join.items():
        data = f.read_bytes() if f.is_file() else new_serato_crate([])
        have = {_path_key(r) for r in parse_serato_crate(data)}
        changes[f] = data + b"".join(_crate_track(r) for r in rels if _path_key(r) not in have)
    if changes or undo or present or drop:
        change_crates(changes, "Fix missing songs", undo, present, drop)


# ── FOLDERS AND CRATES ──────────────────────────────────────────────────────

def _crate_part(name: str) -> str:
    """A folder's name as a crate's name."""
    return re.sub(r'[<>:"/\\|?*%\x00-\x1f]+', "-", name).strip(" .")[:100] or "Folder"


@after_serato("Folder to crates")
def folders_to_crates(folder: str | Path, parent: str = "", copy_to_library: bool = False,
                      dry_run: bool = False) -> dict:
    """Make crates and subcrates that mirror a folder and the folders inside it. Crates
    that exist already only gain tracks. ``copy_to_library``: copy the music into the
    library first, so that the crates point there."""
    top = Path(os.path.abspath(os.path.expanduser(_clean_path_input(str(folder)))))
    if not top.is_dir():
        raise ValueError(f"Folder not found: {top}")
    songs = _music_files(top)
    if not songs:
        raise ValueError(f"No music in {top}")
    base = [*([crate_filename(parent)[:-6]] if parent.strip() else []),
            _crate_part(top.name or str(top))]
    library, undo, copied = get_library_dir(), [], 0
    members: dict[str, list[Path]] = {}
    clash: dict[str, Path] = {}
    bar = _start_progress(len(songs), "Copying to library" if copy_to_library else "Reading folders")
    inside = _is_within(top, library)
    done = False
    try:
        for i, f in enumerate(songs, 1):
            bar.update(i, f.name[:40])
            sub = f.parent.relative_to(top)
            parts = [_crate_part(p) for p in sub.parts]
            for n in range(len(parts) + 1):  # the folders in between are crates too
                name = "%%".join([*base, *parts[:n]])
                here = Path(*sub.parts[:n])
                if clash.setdefault(name.lower(), here) != here:
                    print(f"  {C_YELLOW}Two folders make the same crate: {name.replace('%%', ' › ')}{C_RESET}")
                members.setdefault(name, [])
            if copy_to_library and not inside:
                dest = library / top.name / sub / f.name if top.name else library / sub / f.name
                if dest.exists() and dest.stat().st_size != f.stat().st_size:
                    n = 2
                    while (dest := dest.with_name(f"{f.stem} ({n}){f.suffix}")).exists():
                        n += 1
                if not dest.exists():
                    copied += 1
                    if not dry_run:
                        undo.append(copy_file(f, dest))
                f = dest
            members[name].append(f)
        done = True
    finally:
        _end_progress(bar)
        if not done:  # cancelled: the copies made so far can be undone
            _save_undo("Folder to crates", undo)
    try:
        plan, changes = [], {}
        home = serato_dir_for(library if copy_to_library and not inside else top)
        for name, files in members.items():
            target = home / "Subcrates" / f"{name}.crate"
            if len(target.name) > 200:
                raise ValueError(f"The folders are too deep for a crate name: {name[:80]}…")
            before = target.read_bytes() if target.is_file() else None
            have = {_path_key(r) for r in parse_serato_crate(before)} if before else set()
            new = [r for f in files if (r := _serato_path(f, home)) and _path_key(r) not in have]
            changes[target] = (before or new_serato_crate([])) + b"".join(map(_crate_track, new))
            plan.append({"name": name.replace("%%", " › "), "before": len(have),
                         "after": len(have) + len(new),
                         "state": "new" if before is None else "changed" if new else "same"})
    except ValueError:
        _save_undo("Folder to crates", undo)
        raise
    for c in plan:
        print(f"    {c['name']}: {_many(c['after'] - c['before'], 'song')}"
              + (f" {C_DIM}(new crate){C_RESET}" if c["state"] == "new" else ""))
    print(f"  {_many(len(plan), 'crate')}, {_many(len(songs), 'song')}"
          + (f", {copied} {'to copy' if dry_run else 'copied'}" if copy_to_library else ""))
    _report("crate_tree_plan", rows=plan, dry_run=dry_run, tracks=len(songs), copied=copied,
            serato=str(home))
    if not dry_run:
        change_crates(changes, "Folder to crates", undo)
    return {"crates": plan, "tracks": len(songs), "copied": copied}


def _file_part(name: str) -> str:
    """A name every player and drive takes, FAT32 included."""
    return safe_component(re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", name)) if name.strip(" .") else "Track"


FAT32_MOST = 4 * 1024 ** 3 - 1  # bytes in one file


def crates_to_folders(crate: str, out: str | Path, subcrates: bool = True, numbered: bool = False,
                      hardlink: bool = False, dry_run: bool = False) -> dict:
    """Copy a crate's music into a folder of its name, with a folder for every crate
    inside it. ``numbered``: "01 - Artist - Title.mp3", so players keep the order."""
    out = Path(os.path.abspath(os.path.expanduser(_clean_path_input(str(out)))))
    files = find_crates(crate, family=subcrates)
    depth = len((Path(crate).stem if str(crate).lower().endswith(".crate") else
                 crate_filename(crate)[:-6]).split("%%")) - 1
    folders: dict[Path, list[dict]] = {}
    for f in files:
        folders.setdefault(out.joinpath(*map(_file_part, f.stem.split("%%")[depth:])), []).extend(crate_tracks(f))
    jobs, gone, there = [], [], 0
    for d, tracks in folders.items():
        seen, used = set(), set()
        tracks = [t for t in tracks if not (_path_key(t["path"]) in seen or seen.add(_path_key(t["path"])))]
        width = max(2, len(str(len(tracks))))
        for n, t in enumerate(tracks, 1):
            src = Path(t["path"])
            if not t["exists"]:
                gone.append(t["path"])
                continue
            stem = src.stem
            if numbered:
                a, title = (t.get("artist") or "").strip(), (t.get("title") or "").strip()
                stem = f"{n:0{width}d} - " + (_file_part(f"{a} - {title}") if a and title and not a.isdigit() else
                                              re.sub(r"^\d{1,3}\s*[-.)]\s*", "", src.stem) or src.stem)
            dest, k = d / f"{stem}{src.suffix}", 1
            while _path_key(dest.name) in used:
                k += 1
                dest = d / f"{stem} ({k}){src.suffix}"
            used.add(_path_key(dest.name))
            if dest.exists():
                if dest.stat().st_size == src.stat().st_size:
                    there += 1
                    continue
                raise ValueError(f"Another file with this name is there already: {dest}")
            jobs.append((src, dest))
    place = next((p for p in (out, *out.parents) if p.exists()), None)
    if not place:
        raise ValueError(f"This drive isn't connected: {out.anchor or out}")
    big = [s for s, _ in jobs if s.stat().st_size > FAT32_MOST] if is_fat32(place) else []
    if big:
        jobs = [j for j in jobs if j[0] not in big]
        print(f"  {C_YELLOW}Left out, too big for this drive (FAT32 takes 4 GB a file): "
              f"{', '.join(f.name for f in big)}{C_RESET}")
    need = sum(s.stat().st_size for s, _ in jobs)
    if not hardlink and need > shutil.disk_usage(place).free:
        raise ValueError(f"Not enough space on {_drive_root(place)}: this needs {need / 1e9:.1f} GB.")
    for d, tracks in folders.items():
        print(f"    {d}: {_many(len(tracks), 'song')}")
    _report("crate_export", out=str(out), dry_run=dry_run, files=len(jobs), bytes=need, missing=gone, too_big=[str(f) for f in big],
            already=there, folders=[{"path": str(d), "tracks": len(t)} for d, t in folders.items()])
    if not dry_run:
        undo: list[dict] = []
        bar = _start_progress(max(1, len(jobs)), "Copying")
        try:
            for i, (src, dest) in enumerate(jobs, 1):
                bar.update(i - 1, src.name[:40])
                if hardlink:
                    try:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        os.link(src, dest)
                        undo.append({"type": "copy", "src": str(src), "dest": str(dest)})
                        continue
                    except OSError:
                        pass  # another drive, or one that can't: copy it
                undo.append(copy_file(src, dest))
        finally:
            _end_progress(bar)
            _save_undo("Crate to folder", undo)
    print(f"  {_many(len(jobs), 'file')} {'to copy' if dry_run else 'copied'} to {out}"
          + (f", {there} there already" if there else "")
          + (f", {C_YELLOW}{len(gone)} missing{C_RESET}" if gone else ""))
    return {"files": len(jobs), "missing": gone, "already": there}
