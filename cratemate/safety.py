"""Nothing half written: files are written beside the old one, forced to the disk and
then swapped in. Changes to crates wait while Serato DJ is open. And the Gig Snapshot:
every crate, Serato's libraries and CrateMate's own databases in one ZIP."""

import contextlib
import functools
import importlib.util
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path


def later(name: str):
    """A module that is loaded when it is first used, to start fast."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.find_spec(name)
    spec.loader = importlib.util.LazyLoader(spec.loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# ── writing ─────────────────────────────────────────────────────────────────

_files = {"read": {}, "write": set()}
_files_free = threading.Condition()


@contextlib.contextmanager
def reading(path: Path):
    """While a file is read here, renaming or replacing it waits (Windows refuses it)."""
    k = os.path.normcase(str(path))
    with _files_free:
        _files_free.wait_for(lambda: k not in _files["write"], 60)
        _files["read"][k] = _files["read"].get(k, 0) + 1
    try:
        yield
    finally:
        with _files_free:
            _files["read"][k] -= 1
            if not _files["read"][k]:
                del _files["read"][k]
            _files_free.notify_all()


@contextlib.contextmanager
def changing(path: Path):
    """Wait until nobody reads this file, and keep readers away meanwhile."""
    k = os.path.normcase(str(path))
    with _files_free:
        _files_free.wait_for(lambda: k not in _files["read"] and k not in _files["write"], 60)
        _files["write"].add(k)
    try:
        yield
    finally:
        with _files_free:
            _files["write"].discard(k)
            _files_free.notify_all()


_doing: dict = {}


@contextlib.contextmanager
def alone(key: str):
    """The same work isn't done twice at once: the second waits, then finds the result."""
    with _files_free:
        mine = _doing.setdefault(key, [threading.Lock(), 0])
        mine[1] += 1
    try:
        with mine[0]:
            yield
    finally:
        with _files_free:
            mine[1] -= 1
            if not mine[1]:
                _doing.pop(key, None)


def _swap_in(tmp: Path, path: Path) -> None:
    with changing(path):
        _replace(tmp, path)


def _replace(tmp: Path, path: Path) -> None:
    for wait in (0.05, 0.15, 0.4, None):  # virus scanners hold new files for a moment
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if wait is None or os.name != "nt":
                raise
            time.sleep(wait)


def _write_atomic(path: Path, data: bytes) -> None:
    """The whole new file or the whole old one, even when the power fails."""
    path = Path(path)
    tmp = path.with_name(path.name + ".cratemate-tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _swap_in(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def edited_copy(path: Path):
    """A copy of a music file to write tags into; it replaces the file when the block
    ends well. A crash, a full disk or a cable pulled out leaves the old file whole."""
    path = Path(path)
    tmp = path.with_name(f".__cmtmp__{path.stem[:60]}.tmp{path.suffix}")
    try:
        shutil.copy2(path, tmp)
        yield tmp
        with open(tmp, "r+b") as f:
            os.fsync(f.fileno())
        _swap_in(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save_tags(tags, path: Path, **options) -> None:
    """mutagen's save(), on a copy that then takes the file's place."""
    with edited_copy(path) as tmp:
        old = getattr(tags, "filename", None)
        try:
            tags.filename = str(tmp)
            tags.save(str(tmp), **options)
        finally:
            tags.filename = old


# ── is Serato open? ─────────────────────────────────────────────────────────

def serato_running() -> bool:
    """Is Serato DJ open? It rewrites its crates when it quits, so they must
    not change under it. When that can't be checked the answer is yes."""
    if os.name == "nt":
        cmd = ["tasklist", "/FO", "CSV", "/NH"]
    elif sys.platform == "darwin":
        cmd = ["ps", "-axco", "comm"]
    else:
        return False
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=20,
                           **({"creationflags": 0x08000000} if os.name == "nt" else {}))
    except (OSError, subprocess.TimeoutExpired):
        return True
    return r.returncode != 0 or _serato_in_process_list(r.stdout)


def _serato_in_process_list(listing: str) -> bool:
    return bool(re.search(r'^"?(?:.*[\\/])?serato dj(?: pro| lite| intro)?(?:\.exe)?\s*(?:"|$)',
                          listing, re.IGNORECASE | re.MULTILINE))


# ── work that waits until Serato is closed ──────────────────────────────────

_JOBS: dict = {}
_replaying = [False]


def _jobs_file() -> Path:
    return CONFIG_DIR / "serato_jobs.json"


def serato_jobs() -> list[dict]:
    """[{"job", "args", "text", "at"}] in the order they were asked for."""
    try:
        got = json.loads(_jobs_file().read_text(encoding="utf-8"))
        return [j for j in got if isinstance(j, dict) and j.get("job") in _JOBS]
    except (OSError, ValueError):
        return []


def serato_job_count() -> int:
    return len(serato_jobs())


def _write_jobs(jobs: list[dict]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if jobs:
        _write_atomic(_jobs_file(), json.dumps(jobs, default=str).encode("utf-8"))
    else:
        _jobs_file().unlink(missing_ok=True)


def after_serato(text: str, ask=lambda o: False):
    """For functions that change Serato's files: while Serato DJ is open, a preview
    checks the request, and the work itself waits until it is closed. ``ask(options)``
    says whether it needs a yes first, since nobody is asked later."""
    def wrap(fn):
        _JOBS[fn.__name__] = fn
        shape = inspect.signature(fn)

        @functools.wraps(fn)
        def run(*args, **kwargs):
            o = dict(shape.bind(*args, **kwargs).arguments)
            if o.get("dry_run") or _replaying[0] or not serato_running():
                return fn(*args, **kwargs)
            got = fn(**{**o, "dry_run": True})
            if ask(o) and not _confirm("  Type YES to do this as soon as Serato DJ is closed: "):
                print("  Cancelled.")
                return got
            if isinstance(got, dict) and "plan" in got and "plan" in shape.parameters:
                o["plan"] = got["plan"]  # exactly what was shown
            jobs = serato_jobs()
            jobs.append({"job": fn.__name__, "args": o, "text": text, "at": int(time.time())})
            _write_jobs(jobs)
            print(f"  Serato DJ is open: “{text}” is done as soon as you close it.")
            _report("serato_waiting", text=text, waiting=len(jobs))
            return got
        return run
    return wrap


def run_serato_jobs() -> int:
    """Do what waited for Serato to close. A job that fails is reported and dropped."""
    done = 0
    while (jobs := serato_jobs()) and not serato_running():
        job = jobs[0]
        yes = core._ASSUME_YES
        _replaying[0] = True
        core._share("_ASSUME_YES", True)  # it was confirmed when it was asked for
        try:
            print(f"  {job['text']}")
            _JOBS[job["job"]](**job["args"])
            done += 1
        except (ValueError, OSError, TypeError) as e:
            print(f"  {job['text']} didn't work: {e}")
            _report("serato_job_failed", text=job["text"], error=str(e))
        finally:
            _replaying[0] = False
            core._share("_ASSUME_YES", yes)
            _write_jobs(serato_jobs()[1:])
    return done


# ── Gig Snapshot ────────────────────────────────────────────────────────────

def _database_copy(path: Path) -> bytes | None:
    """A consistent copy of an SQLite file that may be in use."""
    import sqlite3
    if not path.is_file():
        return None
    with tempfile.TemporaryDirectory() as d:
        dest = Path(d) / path.name
        a, b = sqlite3.connect(str(path), timeout=30), sqlite3.connect(str(dest))
        try:
            a.backup(b)
        finally:
            a.close()
            b.close()
        return dest.read_bytes()


def gig_backup(folder: str | Path = "") -> Path:
    """One ZIP with every crate and "database V2" of every drive, and CrateMate's
    databases. Kept until you delete it. ``folder``: where to (e.g. a USB stick)."""
    import zipfile
    dirs = find_serato_dirs(get_library_dir())
    catalog().save()
    home = Path(folder) if folder else CONFIG_DIR / "gig-backups"
    home.mkdir(parents=True, exist_ok=True)
    stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
    dest = home / f"gig-{stamp}.zip"
    while dest.exists():
        n += 1
        dest = home / f"gig-{stamp}-{n}.zip"
    tmp = dest.with_name(dest.name + ".cratemate-tmp")
    crates = 0
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for i, d in enumerate(dirs):
                for f in sorted((d / "Subcrates").glob("*.crate")):
                    z.write(f, f"{i}/Subcrates/{f.name}")
                    crates += 1
                for name in ("database V2", "neworder.pref"):
                    if (d / name).is_file():
                        z.write(d / name, f"{i}/{name}")
            for name in ("catalog.db", "library.db", "media_tags.db"):
                data = _database_copy(CONFIG_DIR / name)
                if data:
                    z.writestr(name, data)
            z.writestr("cratemate-backup.json", json.dumps(
                {"gig": True, "sources": [str(d) for d in dirs], "at": stamp, "reason": "Gig Snapshot"}))
        with open(tmp, "r+b") as f:
            os.fsync(f.fileno())
        with zipfile.ZipFile(tmp) as z:
            bad = z.testzip()
        if bad:
            raise OSError(f"The snapshot couldn't be written properly ({bad}).")
        _swap_in(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    from .core import _many
    print(f"  Gig Snapshot: {_many(crates, 'crate')} of {_many(len(dirs), 'drive')} → {dest}")
    _report("gig_backup", file=str(dest), crates=crates, drives=len(dirs), size=dest.stat().st_size)
    return dest


def gig_files(name: str) -> tuple[list[Path], dict[Path, bytes], list[str]]:
    """What a snapshot would put back: (_Serato_ folders, {file: bytes}, drives not
    connected). Only Serato's files; the databases are for emergencies."""
    import zipfile
    f = CONFIG_DIR / "gig-backups" / name
    if not re.fullmatch(r"gig-[\d-]+\.zip", str(name)) or not f.is_file():
        raise ValueError("That snapshot no longer exists.")
    dirs, files, away = [], {}, []
    with zipfile.ZipFile(f) as z:
        for i, source in enumerate(json.loads(z.read("cratemate-backup.json"))["sources"]):
            d = Path(source)
            if d.name != "_Serato_" or not d.is_dir():
                away.append(source)
                continue
            dirs.append(d)
            for n in z.namelist():
                m = re.fullmatch(rf"{i}/(?:Subcrates/([^/\\]+\.crate)|(database V2|neworder\.pref))", n)
                if m:
                    files[d / "Subcrates" / m[1] if m[1] else d / m[2]] = z.read(n)
    return dirs, files, away


def _link() -> None:
    """Names from modules that use this one too. The package calls this once
    every module is loaded."""
    global CONFIG_DIR, _confirm, _report, catalog, core, find_serato_dirs, get_library_dir
    from . import core
    from .core import CONFIG_DIR, _confirm, _report, get_library_dir
    from .db import catalog
    from .dj_export import find_serato_dirs
