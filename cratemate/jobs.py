"""Tasks that outlive the app: what is running is written down, so that it goes on
after a crash, a power cut or a closed window."""

import functools
import json
import threading
import time

from .core import CONFIG_DIR
from .safety import _write_atomic

TASKS_FILE = CONFIG_DIR / "tasks.json"
MAX_CRASHES = 3     # a task that stops the app this often without getting further waits for a click
_running: dict = {"job": None, "wrote": 0.0}


_lock = threading.RLock()       # Pause is clicked while the task itself notes how far it is


def _one_at_a_time(fn):
    @functools.wraps(fn)
    def run(*args, **kwargs):
        with _lock:
            return fn(*args, **kwargs)
    return run


def _read() -> list[dict]:
    try:
        jobs = json.loads(TASKS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [j for j in jobs if isinstance(j, dict) and j.get("id") and j.get("name")] if isinstance(jobs, list) else []


def _write(jobs: list[dict]) -> None:
    try:
        if not jobs:
            TASKS_FILE.unlink(missing_ok=True)
            return
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        _write_atomic(TASKS_FILE, json.dumps(jobs).encode("utf-8"))
    except OSError:
        pass  # a full disk or a virus scanner: the work itself goes on


def _save(job: dict) -> None:
    _write([*(j for j in _read() if j["id"] != job["id"]), job])
    _running["wrote"] = time.monotonic()


def _new(name: str, options: dict, title: str) -> dict:
    return {"id": f"{time.time_ns():x}", "name": name, "options": options, "title": title,
            "tries": 0, "furthest": 0, "progress": None}


@_one_at_a_time
def queue_task(name: str, options: dict, title: str) -> None:
    """Runs after what is running now, also when the app stops in between."""
    _save({**_new(name, options, title), "queued": True})


@_one_at_a_time
def begin_task(name: str, options: dict, title: str, job: dict | None = None) -> dict:
    """A task starts, or an earlier one (``job``) goes on."""
    job = dict(job) if job else _new(name, options, title)
    job.update(tries=job["tries"] + 1, paused=False, queued=False)
    _running["job"] = job
    _save(job)
    return job


def task_moved(current: int) -> None:
    """The task got this far; noted now and then, to tell a crash that comes back every time."""
    job = _running["job"]
    if job and current > job["furthest"] and time.monotonic() - _running["wrote"] > 30:
        with _lock:
            job.update(furthest=current, tries=0)
            if _running["job"] is job:
                _save(job)


@_one_at_a_time
def save_task_progress(progress: dict) -> None:
    """A step is finished: a later start goes on after it."""
    job = _running["job"]
    if job:
        job.update(progress=progress, furthest=0, tries=0)
        _save(job)


def task_progress() -> dict | None:
    return (_running["job"] or {}).get("progress")


@_one_at_a_time
def pause_task(on: bool) -> None:
    job = _running["job"]
    if job:
        job["paused"] = on
        _save(job)


@_one_at_a_time
def end_task(keep: bool = False) -> None:
    """Finished, failed or cancelled; ``keep``: the app is closing, it goes on next time."""
    job, _running["job"] = _running["job"], None
    if not job:
        return
    if keep:
        _save({**job, "tries": 0})
    else:
        _write([j for j in _read() if j["id"] != job["id"]])


@_one_at_a_time
def waiting_tasks() -> list[dict]:
    """Tasks that were stopped halfway, oldest first."""
    now = (_running["job"] or {}).get("id")
    return [{**j, "stuck": j.get("tries", 0) >= MAX_CRASHES} for j in _read() if j["id"] != now]


@_one_at_a_time
def drop_waiting_task(job_id: str) -> None:
    if job_id != (_running["job"] or {}).get("id"):
        _write([j for j in _read() if j["id"] != job_id])
