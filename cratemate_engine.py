#!/usr/bin/env python3
"""CrateMate engine: the desktop app's bridge to the CrateMate core.

The Windows app (Tauri + React) starts this as a background process and talks
to it with one JSON object per line:

  UI → engine   {"id": 1, "method": "get_state", "params": {}}
  engine → UI   {"id": 1, "result": {...}}            or {"id": 1, "error": "..."}
                {"event": "log", "text": "..."}        printed output
                {"event": "progress", "current": 3, "total": 9, "message": "...", "eta": "..."}
                {"event": "report", "kind": "...", "data": {...}}   structured results
                {"event": "confirm", "cid": 1, "text": "..."}       answer with confirm_reply
                {"event": "task_started"|"task_finished", ...}

Only one task (import, fix tags, ...) runs at a time, on a worker thread;
everything in cratemate.py stays exactly as tested for the terminal version.

Run `cratemate_engine.py --serve` (the app does this). `--version` prints the
version and exits.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import sys
import threading
import time
import traceback
from pathlib import Path

import cratemate as cm

PROTOCOL = 1


class Channel:
    """Thread-safe writer of JSON lines to the real stdout."""

    def __init__(self, stream):
        self._stream = stream
        self._lock = threading.Lock()

    def send(self, obj: dict) -> None:
        line = json.dumps(obj, ensure_ascii=False, default=str)
        with self._lock:
            try:
                self._stream.write(line + "\n")
                self._stream.flush()
            except (OSError, ValueError):
                pass  # the app went away; the stdin loop will notice and exit


# Terminal-only advice that makes no sense in the app (menu letters, flags).
_CLI_HINT = re.compile(r"Undo with 'u'|--undo|--empty-trash|'t' \(Empty trash\)")
_CLI_REWRITES = [(re.compile(r"configure in Settings \(s\)"), "add it in Settings"),
                 (re.compile(r"Settings \(s\)"), "Settings"),
                 (re.compile(r"Install with: pip install numpy"), "")]


class LogStream(io.TextIOBase):
    """Replacement sys.stdout: turns print() output into log events."""

    def __init__(self, channel: Channel):
        self._channel = channel
        self._buf = ""
        self._lock = threading.Lock()

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return False

    def write(self, text: str) -> int:
        with self._lock:
            self._buf += text.replace("\r\n", "\n")
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                self._emit(line)
        return len(text)

    def flush(self) -> None:
        with self._lock:
            if self._buf:
                line, self._buf = self._buf, ""
                self._emit(line)

    def _emit(self, line: str) -> None:
        line = line.split("\r")[-1].rstrip()  # keep only the final \r-overwrite
        if _CLI_HINT.search(line):
            return
        for pattern, repl in _CLI_REWRITES:
            line = pattern.sub(repl, line)
        self._channel.send({"event": "log", "text": line})


# ── tasks ────────────────────────────────────────────────────────────────────

def _dir(value, what: str, new: bool = False) -> Path:
    if not value:
        raise ValueError(f"Choose a {what} first.")
    p = Path(os.path.expanduser(cm._clean_path_input(str(value))))
    if not p.is_dir() and not (new and p.is_absolute() and p.parent.is_dir()):  # a new folder on a drive that is there
        raise ValueError(f"{what.capitalize()} not found: {p}")
    return p


def _library(opts: dict) -> Path:
    return Path(opts["library"]) if opts.get("library") else cm.get_library_dir()


def _task_import(o):
    cm.process_folder(_dir(o.get("folder"), "folder to import"), _library(o),
                      bool(o.get("dry_run")), bool(o.get("gemini")),
                      convert_flac=bool(o.get("mp3")))


def _task_detect_fakes(o):
    paths = [Path(p) for p in (o.get("paths") or []) if p]
    cm.analyze_bitrate_quality(_library(o), include_lossless=bool(o.get("lossless")),
                               target_paths=paths or None)


def _task_tracksense(o, dry_run: bool):
    cm.auto_cue(
        _library(o), dry_run, [t for t in (o.get("targets") or []) if t] or None,
        o.get("preset"), bool(o.get("pin", True)),
        write_cues=bool(o.get("cues", True)), overwrite_cues=bool(o.get("overwrite")),
        write_comments=bool(o.get("comments", True)), serato_crates=bool(o.get("crates")),
        edits=o.get("edits"), exclude=o.get("exclude"))


def _task_autopilot(o):
    targets = [str(t) for t in (o.get("targets") or []) if t]
    if not targets:
        raise ValueError("Drop a folder, playlist, crate or song first.")
    cm.run_autopilot(targets, bool(o.get("dry_run")))


def _crate(o, **fixed):
    cm.manage_crate(**{k: o[k] for k in ("action", "crate", "name", "into", "order", "paths", "dry_run",
                                         "cascade") if k in o}, **fixed)


def _smart_rule(o):
    c = o.get("crate") or {}
    tracks = cm.create_smart_rule_crate(
        str(c.get("name") or ""), c.get("rules") or [], c.get("match") or "all", c.get("order") or "flow",
        int(c.get("limit") or 0), bool(o.get("dry_run")))
    old = str(o.get("replaces") or "")
    if old and old.lower() != str(c.get("name")).strip().lower() and not o.get("dry_run"):
        cm.save_smart_crate({"name": old}, delete=True)
    return tracks


def _catch_up():
    """Serato has closed: everything that waited for it, in the order it was asked for."""
    cm.flush_serato_queue(quiet=True)
    cm.run_serato_jobs()
    cm.catch_up_crates()


TASKS = {
    "autopilot": (_task_autopilot, "Autopilot"),
    "retry_failed": (lambda o: cm.retry_failed(bool(o.get("dry_run"))), "Retry missing tags"),
    "loudness": (lambda o: cm.tag_loudness(o.get("paths") or [_library(o)],
                                           bool(o.get("dry_run")), quality=True), "Loudness"),
    "dj_exports": (lambda o: cm.export_dj_software(
        [k for k in cm.EXPORT_KINDS if k in (o.get("kinds") or []) or o.get(k) is True], o.get("folder") or None,
        bool(o.get("dry_run"))), "Export for DJ software"),
    "tracksense_analyze": (lambda o: _task_tracksense(o, True), "Auto-cue"),
    "tracksense_apply": (lambda o: _task_tracksense(o, bool(o.get("dry_run"))), "Auto-cue"),
    "djay_link": (lambda o: cm.link_djay(bool(o.get("dry_run")), bool(o.get("replace")), bool(o.get("auto")),
                                         o.get("crates") is not False), "djay Pro link"),
    "tracksense_learn_preset": (lambda o: cm.learn_magic_cue_preset(
        o.get("source") or "", str(o.get("name") or ""), _library(o)), "Learn cue preset"),
    "import": (_task_import, "Import"),
    "fix_tags": (lambda o: cm.fix_all_tags(_library(o), bool(o.get("dry_run")), bool(o.get("everything")),
                                              bool(o.get("no_genre")), bool(o.get("unsure"))), "Fix tags"),
    "look_after": (lambda o: cm.look_after(bool(o.get("dry_run"))), "Fixing problems"),
    "dedup": (lambda o: cm.remove_duplicates(_library(o), bool(o.get("dry_run")), sound=o.get("sound") is not False,
                                                 keep=o.get("keep") or (), stay=o.get("stay") or ()),
              "Remove duplicates"),
    "clean_source": (lambda o: cm.clean_source_folder(
        _dir(o.get("folder"), "source folder"), _library(o), bool(o.get("dry_run")), o.get("skip") or ()),
        "Clean up downloads"),
    "convert_flac": (lambda o: cm.batch_convert_flac(
        _library(o), bool(o.get("dry_run")), keep_original=bool(o.get("keep")),
        convert_cued=bool(o.get("cued"))),
        "Convert FLAC to MP3"),
    "convert_videos": (lambda o: cm.batch_convert_videos(
        _library(o), bool(o.get("dry_run")), keep_original=bool(o.get("keep"))), "Convert videos to MP4"),
    "ai_genres": (lambda o: cm.ai_genre_tag(
        _library(o), bool(o.get("dry_run")), organize=bool(o.get("organize"))),
        "Genre tagging"),
    "clean_names": (lambda o: cm.clean_names(_library(o), bool(o.get("dry_run")), o.get("skip") or ()), "Clean names"),
    "batch_rename": (lambda o: cm.batch_rename_library(_library(o), bool(o.get("dry_run"))),
                     "Batch rename"),
    "detect_fakes": (_task_detect_fakes, "Detect fake bitrates"),
    "scan": (lambda o: cm.scan_library(), "Scan library"),
    "edit_tags": (lambda o: cm.edit_tags(
        o.get("changes") or {}, bool(o.get("dry_run")), bool(o.get("rename")),
        str(o.get("operation") or "Edit tags"), learn=True), "Edit tags"),
    "settle_tags": (lambda o: cm.settle_doubts(o.get("choices") or [], bool(o.get("dry_run"))), "Check tags"),
    "serato_backup": (lambda o: cm.backup_serato_now(_library(o)), "Back up Serato"),
    "serato_restore": (lambda o: cm.restore_serato_backup(o.get("file")), "Restore Serato backup"),
    "crate_create": (lambda o: _crate(o, action="create"), "New crate"),
    "crate_rename": (lambda o: _crate(o, action="rename"), "Rename crate"),
    "crate_delete": (lambda o: _crate(o, action="delete"), "Delete crate"),
    "crate_update_tracks": (lambda o: _crate(o), "Change crate"),
    "crate_place": (lambda o: cm.place_crate(o.get("crate") or "", o.get("before") or "",
                                             bool(o.get("dry_run"))), "Move crate"),
    "crate_repair_missing": (lambda o: cm.repair_missing_crate_tracks(
        o.get("crates") or None, o.get("search_dirs") or None, bool(o.get("relink")),
        bool(o.get("dry_run"))), "Find missing songs"),
    "folders_to_crates": (lambda o: cm.folders_to_crates(
        _dir(o.get("folder"), "folder"), str(o.get("parent") or ""), bool(o.get("copy")),
        dry_run=bool(o.get("dry_run"))), "Folder to crates"),
    "crates_to_folders": (lambda o: cm.crates_to_folders(
        o.get("crate") or "", _dir(o.get("out"), "folder to copy to", new=True), o.get("subcrates") is not False,
        bool(o.get("numbered")), dry_run=bool(o.get("dry_run"))), "Crate to folder"),
    "crate_reorganize_command": (lambda o: cm.reorganize_crates_by_command(
        str(o.get("command") or ""), o.get("plan"), bool(o.get("dry_run"))), "Crate command"),
    "crates_sync": (lambda o: cm.sync_all_databases(bool(o.get("dry_run"))), "Update Serato's library"),
    "organize_crates": (lambda o: cm.organize_library_crates(o.get("filters"), bool(o.get("dry_run"))),
                        "Organize crates"),
    "smart_rule_crate": (lambda o: _smart_rule(o), "Smart crate"),
    "gig_backup": (lambda o: cm.gig_backup(_dir(o["folder"], "folder") if o.get("folder") else ""),
                   "Gig Snapshot"),
    "link_countries": (lambda o: cm.link_countries(o.get("paths"), str(o.get("country") or ""),
                                                   bool(o.get("dry_run"))), "Genres by country"),
    "smart_crates": (lambda o: cm.refresh_smart_crates(o.get("names"), bool(o.get("dry_run"))),
                     "Refresh smart crates"),
    "crate_template": (lambda o: cm.build_template(
        o.get("levels") or [], str(o.get("root") or ""), o.get("filters"), bool(o.get("dry_run"))),
        "Crates from a template"),
    "compare_songs": (lambda o: cm.compare_song_list(
        str(o.get("text") or ""), str(o.get("file") or ""), bool(o.get("gemini"))),
        "Compare song list"),
    "playlist": (lambda o: cm.import_playlist(
        str(o.get("link") or ""), bool(o.get("dry_run")), bool(o.get("gemini"))), "Playlist link"),
    "playlists_refresh": (lambda o: cm.refresh_playlists(use_gemini=bool(o.get("gemini"))),
                          "Refresh playlists"),
    "spotify_login": (lambda o: cm.spotify_sign_in(str(o.get("client_id") or "")),
                      "Spotify sign-in"),
    "watch_import": (lambda o: cm.import_watched(bool(o.get("dry_run"))), "Autopilot on new songs"),
    "crates_catch_up": (lambda o: _catch_up(), "Refresh crates"),
    "moods": (lambda o: cm.detect_moods(o.get("paths"), bool(o.get("again")),
                                        int(o.get("limit") or 0)), "Mood"),
    "sound": (lambda o: cm.analyze_sound(), "Listen to library"),
    "library_backup": (lambda o: cm.backup_library(), "Back up tags and cues"),
    "library_restore": (lambda o: cm.restore_library(o.get("file") or "", bool(o.get("dry_run")), bool(o.get("overwrite"))),
                        "Restore library backup"),
    "undo": (lambda o: cm.undo_last_operation(int(o.get("keep_stages") or 0),
                                                 o.get("yes") is True, str(o.get("step") or ""),
                                                 str(o.get("stage") or "")), "Undo"),
    "empty_trash": (lambda o: cm.empty_trash(_library(o), bool(o.get("dry_run")), int(o.get("older_than") or 0)),
                    "Empty trash"),
}

# Reversing half an undo / half a trash wipe helps nobody: these run to the end.
UNCANCELLABLE = {"undo", "empty_trash", "serato_restore", "crate_create", "crate_rename", "crate_delete",
                 "crate_update_tracks", "crate_place"}

# Long work that goes on by itself after a crash, a power cut or a closed window.
RESUMABLE = {"look_after", "autopilot", "watch_import", "retry_failed", "loudness", "dj_exports", "tracksense_apply", "import",
             "fix_tags", "dedup", "convert_flac", "convert_videos", "ai_genres", "clean_names", "batch_rename", "scan", "clean_source",
             "crate_repair_missing", "folders_to_crates", "crates_to_folders", "moods", "sound", "link_countries"}

# After these the library says something else, and the crates CrateMate made follow at once.
CHANGES_LIBRARY = {"look_after", "scan", "edit_tags", "settle_tags", "fix_tags", "retry_failed", "ai_genres", "batch_rename", "moods",
                   "autopilot", "watch_import", "import", "dedup", "convert_flac", "convert_videos", "tracksense_apply", "djay_link", "clean_names", "undo", "link_countries",
                   "library_restore"}


class Engine:
    def __init__(self, channel: Channel):
        self.ch = channel
        self._task_lock = threading.Lock()
        self.task: dict | None = None
        self._cancel = threading.Event()
        self._paused = threading.Event()
        self._closing = False
        self._later = False          # the running task makes room and goes on afterwards
        self._look_at = time.time() + 60  # when to look for problems to fix
        self._link_at = 0.0          # when djay's library may be read again by itself
        self._confirms: dict[int, dict] = {}
        self._confirm_seq = 0
        self._confirm_lock = threading.Lock()
        self._last_progress = 0.0
        self._counted: tuple | None = None  # (library, when, numbers), see _counts()
        self._task_seq = 0
        self.inflight = 0
        self.watch_new = 0
        self._inflight_lock = threading.Lock()

        cm.HOOKS.confirm = self._ask_confirm
        cm.HOOKS.progress = self._progress
        cm.HOOKS.report = lambda kind, data: self.ch.send(
            {"event": "report", "kind": kind, "data": data,
             "task": self.task["tid"] if self.task else None})
        cm.HOOKS.cancelled = self._cancel_requested
        cm.HOOKS.hold = self._wait_while_paused

    # hooks (called on the worker thread) ------------------------------------

    def _cancel_requested(self) -> bool:
        return self._cancel.is_set() and bool(self.task) and \
            self.task["name"] not in UNCANCELLABLE

    def _wait_while_paused(self) -> float:
        if not self._paused.is_set():
            return 0.0
        t0 = time.time()
        while self._paused.is_set() and not self._cancel.is_set():
            time.sleep(0.1)
        return time.time() - t0

    def _progress(self, data: dict) -> None:
        cm.task_moved(int(data.get("current") or 0))
        now = time.monotonic()
        final = data.get("done") or data.get("current") in (0, data.get("total"))
        if not final and now - self._last_progress < 1 / 60:
            return  # no more than the screen can show
        self._last_progress = now
        self.ch.send({"event": "progress", **data})

    def _ask_confirm(self, text: str) -> bool:
        with self._confirm_lock:
            self._confirm_seq += 1
            cid = self._confirm_seq
            slot = {"event": threading.Event(), "ok": False}
            self._confirms[cid] = slot
        sys.stdout.flush()  # the plan printed so far shows before the dialog
        self.ch.send({"event": "confirm", "cid": cid, "text": text})
        while not slot["event"].wait(0.2):
            if self._cancel.is_set():
                break
        with self._confirm_lock:
            self._confirms.pop(cid, None)
        ok = bool(slot["ok"]) and not self._cancel.is_set()
        if not ok and self.task:
            self.task["declined"] = True
        return ok

    # methods ------------------------------------------------------------------

    def m_ping(self, p):
        return {"pong": True, "version": cm.VERSION, "protocol": PROTOCOL}

    def _counts(self, lib: Path) -> tuple[int, int, int]:
        """Songs, and files and bytes in the trash. Counting walks through every folder, so the
        numbers are kept until something was changed, or for two minutes."""
        kept = self._counted
        if kept and kept[0] == str(lib) and time.monotonic() - kept[1] < 120:
            return kept[2]
        start = time.monotonic()
        files = size = 0
        for r in cm._trash_roots(lib):
            if r.is_dir():
                n, b = cm._dir_size(r)
                files, size = files + n, size + b
        found = (cm._count_library(lib) if lib.is_dir() else 0, files, size)
        self._counted = (str(lib), start, found)
        return found

    def m_get_state(self, p):
        lib = cm.get_library_dir()
        count, trash_files, trash_bytes = self._counts(lib)
        keys = {}
        for name in cm._API_KEY_NAMES:
            v = getattr(cm, name, "") or ""
            builtin = bool(v) and v == cm.BUILTIN_KEYS.get(name)
            keys[name] = {"set": bool(v), "builtin": builtin,
                          "masked": "" if builtin else
                                    (v[:4] + "…" + v[-4:]) if len(v) > 12 else
                                    ("•" * min(len(v), 8))}
        return {
            "version": cm.VERSION,
            "library_dir": str(lib),
            "library_exists": lib.is_dir(),
            "track_count": count,
            "config_dir": str(cm.CONFIG_DIR),
            "keys": keys,
            "search": cm.get_search_settings(),
            "ffmpeg": cm.check_ffmpeg(),
            "ffmpeg_hint": cm.ffmpeg_install_hint(),
            "numpy": cm._check_numpy() is not None,
            "tracksense": cm.tracksense_status(),
            "cue_presets": {"builtin": cm.CUE_PRESETS, "custom": cm.custom_cue_presets()},
            "section_colors": cm.section_colors(),
            "section_defaults": cm.SECTION_COLORS,
            "history": [{"id": e["id"], "operation": e.get("operation", "?"),
                         "timestamp": e.get("timestamp", ""),
                         "count": len(e.get("actions", [])),
                         "failed": int(e.get("failed") or 0),
                         "stages": [{"stage": p["stage"], "count": p["count"]}
                                    for p in e.get("checkpoints") or []]}
                        for e in reversed(cm._load_history())],
            "trash": {"files": trash_files, "bytes": trash_bytes},
            "serato": {"found": bool(cm.find_serato_dirs(lib)),
                       "follow": bool(cm.load_config().get("serato_follow", True)),
                       "waiting": cm.serato_queue_size()},
            "music_folders": [{"path": str(f), "online": f.is_dir()} for f in cm.music_folders()],
            "autopilot": cm.get_autopilot_settings(),
            "doubts": cm.catalog().run("SELECT count(*) FROM doubts WHERE done=0")[0][0],
            "failed_tags": cm.catalog().run("SELECT count(*) FROM failed_tags")[0][0],
            "watch": {**cm.get_watch_settings(), "new": self.watch_new},
            "spotify": bool(cm._spotify_state().get("refresh")),
            "task": self._task_info(),
            "waiting_tasks": self._waiting(),
            "look_after": cm.get_look_after(),
        }

    def m_is_folder(self, p):
        return {"there": bool(p.get("path")) and cm.library_path(p["path"]).is_dir()}

    def m_set_library_dir(self, p):
        path = p.get("path")
        if not path:
            raise ValueError("No folder given.")
        new = cm.library_path(path)
        if not new.is_dir():
            if not p.get("create"):  # a typing mistake must not look like an empty library
                raise ValueError(f"There is no folder {new}. Check the spelling, or that its drive is connected.")
            new.mkdir(parents=True, exist_ok=True)
        cm.set_library_dir(new)
        self._counted = None
        return {"library_dir": str(new)}

    def m_set_api_key(self, p):
        name, value = p.get("name"), (p.get("value") or "").strip()
        if name not in cm._API_KEY_NAMES:
            raise ValueError(f"Unknown key: {name}")
        checked = cm.check_gemini_key(value) if value else True  # a refused one isn't kept
        cm._save_api_keys({name: value})
        return {"ok": True, "checked": checked}

    def m_history_left(self, p):
        """{step: changes that can't be taken back now}, for the history page."""
        return cm.undo_left()

    def m_forget_step(self, p):
        """Take a step that couldn't be undone off the list."""
        return {"ok": cm.forget_step(str(p.get("step") or ""))}

    def m_serato_crates(self, p):
        """Serato's crates, for choosing which tracks to work on."""
        lib = cm.get_library_dir()
        return {"found": bool(cm.find_serato_dirs(lib)), "crates": cm.list_serato_crates(lib)}

    def m_tracksense_update(self, p):
        """One analysed track with edits applied: {"path", "preset", "pin", "edit"}."""
        path = Path(str(p.get("path") or ""))
        if not path.is_file():
            raise ValueError(f"Not found: {path.name}")
        ts = cm._tracksense_cached(path)[1]
        if ts is None:
            raise ValueError("Preview this track first.")
        return cm.tracksense_payload(path, ts, p.get("preset"), bool(p.get("pin", True)),
                                     p.get("edit"))

    def m_set_section_colors(self, p):
        """Save section colours: {"colors": {label: "#RRGGBB"}} or {"reset": true}."""
        return cm.set_section_colors(None if p.get("reset") else p.get("colors") or {})

    def m_delete_cue_preset(self, p):
        return cm.save_cue_preset(p.get("name"), None)

    def m_library(self, p):
        """A page of tracks: {"filters", "sort", "desc", "offset", "limit"}."""
        return cm.library_query(p.get("filters"), p.get("sort") or "artist", bool(p.get("desc")),
                                int(p.get("offset") or 0), int(p.get("limit") or 100))

    def m_library_paths(self, p):
        """The file of every track the filters let through, in the same order."""
        got = cm.library_query(p.get("filters"), p.get("sort") or "artist", bool(p.get("desc")),
                               0, 100000)
        return [t["path"] for t in got["tracks"]]

    def m_waveform(self, p):
        return cm.waveform(str(p.get("path") or ""))

    def m_covers(self, p):
        return cm.covers(list(p.get("paths") or []))

    def m_play_url(self, p):
        return {"url": cm.play_url(str(p.get("path") or ""))}

    def m_audio_data(self, p):
        return cm.audio_data(str(p.get("path") or ""))

    def m_inspect_track(self, p):
        """What Auto-Cue knows about a track, or null when it wasn't analysed yet."""
        path = Path(str(p.get("path") or ""))
        if not path.is_file():
            raise ValueError(f"Not found: {path.name}")
        ts = cm._tracksense_cached(path)[1]
        track = cm.tracksense_payload(path, ts, p.get("preset"), bool(p.get("pin", True))) if ts else None
        return {"track": track, "cues": cm.read_serato_cues(path)}

    def m_library_facets(self, p):
        return cm.library_facets()

    def m_library_health(self, p):
        return cm.library_health()

    def m_track_info(self, p):
        """Rating, labels or mood: {"paths", "rating", "add_labels", "remove_labels", "mood"}."""
        cm.set_track_info([str(x) for x in p.get("paths") or []], p.get("rating"),
                          p.get("add_labels") or (), p.get("remove_labels") or (), p.get("mood"))
        self._crates_later()
        return {"ok": True}

    @staticmethod
    def _crates_later() -> None:
        """The next background step brings the crates up to date."""
        config = cm.load_config()
        if (config.get("auto_crates") or config.get("smart_crates")) and config.get("crates_live", True) \
                and not config.get("crates_waiting"):
            config["crates_waiting"] = True
            cm.save_config(config)

    def m_set_music_folders(self, p):
        return [str(f) for f in cm.set_music_folders(p.get("folders") or [])]

    def m_serato_follow(self, p):
        config = cm.load_config()
        config["serato_follow"] = bool(p.get("on"))
        cm.save_config(config)
        return {"follow": config["serato_follow"]}

    def m_serato_backups(self, p):
        return {"backups": cm.list_serato_backups(), "running": cm.serato_running()}

    def m_crates_discover_roots(self, p):
        """Drives with a Serato library, and folders searched for missing songs. With
        {"add": [...], "remove": [...]} the list of folders changes first."""
        if p.get("add") or p.get("remove"):
            cm.set_scan_roots(p.get("add") or (), p.get("remove") or ())
        return {"drives": [str(d) for d in cm.discover_serato_roots()], "scan_roots": cm.scan_root_list()}

    def m_crates_list_tree(self, p):
        """Every crate of every drive with its health."""
        tree, config = cm.crate_tree(), cm.load_config()
        kinds = {cm._path_key(str(f)): kind for key, kind in (("auto_crates", "axis"), ("smart_crate_files", "smart"))
                 for f in config.get(key) or []}
        for c in tree["crates"]:
            c["auto"] = kinds.get(cm._path_key(c["file"]), "")  # filled by CrateMate: changes by hand don't last
        return {**tree, "axes": self._axes(), "examples": cm.EXAMPLES,
                "waiting": [j["text"] for j in cm.serato_jobs()]}

    @staticmethod
    def _axes():
        config = cm.load_config()
        return {"names": cm.CRATE_AXES, "on": cm.get_crate_axes(), "live": config.get("crates_live", True),
                "whole": bool(config.get("crates_whole")), "own": len(config.get("auto_crates") or [])}

    def m_set_crate_axes(self, p):
        """Which crate trees CrateMate makes, and whether they follow changes: {"mood": false, "live": true}."""
        if p.get("live") is not None:
            config = cm.load_config()
            config["crates_live"] = bool(p["live"])
            cm.save_config(config)
        cm.set_crate_axes(**{k: v for k, v in p.items() if k in cm.CRATE_AXES})
        self._crates_later()
        return self._axes()

    def m_crate_get_tracks(self, p):
        return cm.crate_tracks(p.get("file") or "")

    def m_check_cues(self, p):
        """What Serato will find in this file."""
        return cm.check_cues(p.get("path") or "")

    def m_build_set(self, p):
        """{"crate"} or {"paths"}, "minutes", "shape", "per_song" → songs in order, nothing written."""
        return cm.build_set(p.get("crate") or "", p.get("paths"), p.get("minutes") or 60, p.get("shape") or "rise",
                            p.get("per_song") or 0)

    def m_set_links(self, p):
        return cm.set_links(p.get("paths") or [], p.get("per_song") or 0)

    def m_serato_test(self, p):
        return cm.serato_test(p.get("path") or "")

    def m_serato_test_report(self, p):
        return cm.serato_test_report(p.get("file") or "", p.get("seen") or "", str(p.get("version") or ""))

    def m_problem_report(self, p):
        return {"text": cm.problem_report(str(p.get("said") or ""))}

    def m_save_report(self, p):
        return {"path": str(cm.save_report(p.get("text") or ""))}

    def m_check_crate(self, p):
        return cm.check_crate(p.get("file") or "")

    def m_save_csv(self, p):
        """{"name", "head", "rows"} → the file it was saved to."""
        return {"path": str(cm.save_csv(p.get("name") or "", p.get("head") or [], p.get("rows") or []))}

    def m_disk_free(self, p):
        """Bytes free on the library's drive."""
        lib = cm.get_library_dir()
        return {"free": shutil.disk_usage(lib).free if lib.is_dir() else 0}

    def m_read_rules(self, p):
        """{"text"} → smart crate rules."""
        return cm.read_smart_rules(str(p.get("text") or ""))

    def m_genre_world(self, p):
        """Countries, their genres and how crates are grouped. Changes come as
        {"set": {"tree", "aliases", "exceptions", "link_country", "any_country", "grouping", "reset"}}."""
        if p.get("set"):
            cm.set_genre_world(**p["set"])
            self._crates_later()
        return {**cm.get_genre_world(), "countries": [{"name": c, "word": cm.country_word(c), "region": cm.region_of(c)}
                                                      for c in cm.COUNTRIES],
                "bases": cm.BASE_GENRES, "unknown": cm.countries_to_choose()}

    def m_genre_rules(self, p):
        """What tells each genre: {genre: {"country", "keywords", "seed_artists"}}. Changes come as
        {"set": {genre: rule}}, {"remove": genre} or {"reset": true}."""
        if p.get("set") or p.get("remove") or p.get("reset"):
            cm.set_genre_rules(p.get("set"), str(p.get("remove") or ""), bool(p.get("reset")))
        rules = cm.get_genre_rules()
        return {"rules": [{"genre": g, **r, "changed": r != cm.DEFAULT_RULES.get(g), "builtin": g in cm.DEFAULT_RULES}
                          for g, r in rules.items()],
                "default": rules == cm.DEFAULT_RULES, "countries": list(cm.COUNTRIES)}

    def m_set_search(self, p):
        """How sure Gemini must be to do without a Google search: {"mode"} or {"threshold"}."""
        return cm.set_search_settings(str(p.get("mode") or ""), p.get("threshold"))

    def m_next_tracks(self, p):
        return cm.next_tracks(str(p.get("path") or ""), int(p.get("limit") or 12))

    def m_smart_crates(self, p):
        return {"crates": [{**c, "tracks": self._smart_count(c)} for c in cm.get_smart_crates()],
                "orders": cm.CRATE_ORDERS,
                "levels": {k: v[0] for k, v in cm.TEMPLATE_FIELDS.items()}}

    @staticmethod
    def _smart_count(c):
        try:
            return len(cm.smart_crate_tracks(c))
        except ValueError:
            return 0

    def m_smart_preview(self, p):
        tracks = cm.smart_crate_tracks(p.get("crate") or {})
        return {"total": len(tracks), "tracks": tracks[:50]}

    def m_save_smart_crate(self, p):
        cm.save_smart_crate(p.get("crate") or {}, bool(p.get("delete")))
        return self.m_smart_crates({})

    def m_playlists(self, p):
        return {"playlists": [{k: x.get(k) for k in ("id", "link", "name", "crate", "have", "total")}
                              for x in cm.get_playlists()],
                "spotify": bool(cm._spotify_state().get("refresh")),
                "redirect": cm.SPOTIFY_REDIRECT}

    def m_forget_playlist(self, p):
        cm.forget_playlist(str(p.get("id")))
        return self.m_playlists({})

    def m_spotify_logout(self, p):
        cm.spotify_sign_out()
        return self.m_playlists({})

    def m_set_watch(self, p):
        w = cm.set_watch_settings(**p)
        self.watch_new = len(cm.watch_new_files())
        return {**w, "new": self.watch_new}

    def m_dismiss_watched(self, p):
        """Don't offer the songs now in the watch folder."""
        cm.mark_watched(cm.watch_new_files())
        self.watch_new = 0
        return {"new": 0}

    def m_similar(self, p):
        return cm.similar_tracks(str(p.get("path") or ""), str(p.get("crate") or ""))

    def m_chat(self, p):
        """{"messages", "pages": {id: what it does}}: the window says which pages there are."""
        return cm.assistant_chat(p.get("messages") or [], p.get("pages") or {})

    def background(self, wait=time.sleep):
        """Every few seconds: new songs in the watch folder, and changes that
        wait for Serato to close. Never runs beside a task."""
        wait(2)  # the window is there first
        self.go_on()
        while True:
            wait(20)
            try:
                self.background_step()
            except Exception:  # noqa: BLE001 — try again next time
                traceback.print_exc(file=sys.stderr)

    def background_step(self) -> None:
        if self.task or self.go_on():
            return
        config = cm.load_config()
        if (config.get("crates_waiting") or config.get("autopilot_crates") or cm.serato_queue_size()) \
                and not cm.serato_running():
            self._start("crates_catch_up", {})
            return
        if cm.watch_new_files():
            self._start("watch_import", {})
            return
        if time.time() >= self._link_at and not cm.serato_running() and cm.djay_has_news():
            self._link_at = time.time() + 300
            self._start("djay_link", {"auto": True})
            return
        # Never while Serato plays: the disk and the processor are needed there.
        if time.time() >= self._look_at and cm.get_look_after() and not cm.serato_running():
            self._look_at = time.time() + 1800
            if any(cm.problems().values()):
                self._start("look_after", {"auto": True})

    def _start(self, name, opts):
        try:
            self.m_run_task({"task": name, "options": opts})
        except RuntimeError:
            pass  # the user was quicker

    def m_open_path(self, p):
        target = Path(p.get("path") or cm.get_library_dir())
        if p.get("create"):
            target.mkdir(parents=True, exist_ok=True)
        cm.open_folder(target)
        return {"ok": target.exists()}

    def m_doubts(self, p):
        return cm.doubts()

    def m_failed_tags(self, p):
        return cm.failed_tags()

    def m_set_quick_listening(self, p):
        cm.quick_listening(bool(p.get("on")))
        return cm.tracksense_status()

    def m_djay(self, p):
        """Where djay's library is, and whether its cues are copied by themselves. Changed by
        {"path"} and {"auto"}."""
        if p.get("path") is not None:
            cm.djay_database(str(p["path"]))
        return cm.set_djay_auto(bool(p["auto"])) if p.get("auto") is not None else cm.get_djay_link()

    def m_set_look_after(self, p):
        on = cm.set_look_after(bool(p.get("on")))
        if on:
            self._look_at = time.time()
        else:
            if self.task and self.task["options"].get("auto"):
                self._cancel.set()
            for j in cm.waiting_tasks():
                if j["options"].get("auto"):
                    cm.drop_waiting_task(j["id"])
        return {"on": on}

    def m_set_autopilot(self, p):
        return cm.set_autopilot_settings(**{k: p.get(k) for k in ("preview",)})

    def m_inspect_paths(self, p):
        """Dropped files/folders: which are folders, which exist."""
        out = []
        for raw in (p.get("paths") or [])[:50]:
            path = Path(str(raw))
            out.append({"path": str(path), "exists": path.exists(),
                        "is_dir": path.is_dir(), "parent": str(path.parent)})
        return out

    def m_pause(self, p):
        """Hold the running task at the next safe point, or let it go on."""
        on = bool(p.get("on", True))
        if not self.task or self.task["name"] in UNCANCELLABLE:
            return {"ok": False}
        (self._paused.set if on else self._paused.clear)()
        cm.pause_task(on)
        self.ch.send({"event": "task_paused", "tid": self.task["tid"], "paused": on})
        return {"ok": True}

    def m_suspend(self, p):
        """The app is closing: stop at the next safe point and go on next time."""
        self.stop_for_now()
        return {"ok": bool(self.task)}

    def stop_for_now(self) -> None:
        self._closing = True
        self._cancel.set()

    def _waiting(self) -> list[dict]:
        return [{"id": j["id"], "name": j["name"], "title": j["title"], "options": j["options"],
                 "paused": bool(j.get("paused")), "stuck": j["stuck"], "queued": bool(j.get("queued")),
                 "stage": (j.get("progress") or {}).get("stage")} for j in cm.waiting_tasks()]

    def m_continue_task(self, p):
        """Go on with a task that was interrupted."""
        job = next((j for j in cm.waiting_tasks() if j["id"] == p.get("id")), None)
        if not job:
            raise ValueError("This task isn't waiting any more.")
        if p.get("start_over_count", True):
            job["tries"] = 0
        return self._begin(job["name"], job["options"], {k: v for k, v in job.items() if k != "stuck"})

    def m_drop_task(self, p):
        cm.drop_waiting_task(str(p.get("id") or ""))
        self.ch.send({"event": "changed"})
        return {"ok": True}

    def go_on(self) -> bool:
        """Continue what was running when the app stopped; a paused task waits for a click."""
        jobs = [j for j in cm.waiting_tasks() if not j.get("paused") and not j["stuck"] and j["name"] in TASKS
                and not (j["options"].get("auto") and cm.serato_running())]
        job = min(jobs, key=lambda j: bool(j["options"].get("auto")), default=None)
        if not job or self.task or self._closing:
            return False
        try:
            self.m_continue_task({"id": job["id"], "start_over_count": False})
        except (RuntimeError, ValueError):
            return False  # the user was quicker
        return True

    def m_cancel(self, p):
        if not self.task:
            return {"ok": False}
        self._cancel.set()
        return {"ok": self.task["name"] not in UNCANCELLABLE}

    def m_confirm_reply(self, p):
        with self._confirm_lock:
            slot = self._confirms.get(int(p.get("cid", -1)))
        if slot:
            slot["ok"] = bool(p.get("ok"))
            slot["event"].set()
        return {"ok": bool(slot)}

    def m_run_task(self, p):
        name = p.get("task")
        if name not in TASKS:
            raise ValueError(f"Unknown task: {name}")
        opts = p.get("options") or {}
        if not opts.get("auto"):
            self._make_room()
        if p.get("queue") and self.task:
            cm.queue_task(name, opts, TASKS[name][1])
            self.ch.send({"event": "changed"})
            return {"queued": True}
        return self._begin(name, opts)

    def _make_room(self) -> None:
        """What runs by itself steps aside for the user, and goes on afterwards."""
        task = self.task
        if task and task["options"].get("auto"):
            self._later = True
            self._cancel.set()
            until = time.time() + 60
            while self.task is task and time.time() < until:
                time.sleep(0.05)

    def _begin(self, name: str, opts: dict, job: dict | None = None):
        with self._task_lock:
            if self._closing:
                raise RuntimeError("CrateMate is closing.")
            if self.task:
                raise RuntimeError(f"{self.task['title']} is still running.")
            self._task_seq += 1
            self.task = {"tid": self._task_seq, "name": name,
                         "title": TASKS[name][1], "options": opts,
                         "started": time.time(), "resumed": bool(job)}
            self._cancel.clear()
            self._paused.clear()
            if name in RESUMABLE and not opts.get("dry_run"):
                cm.begin_task(name, opts, TASKS[name][1], job)
            elif job:
                cm.drop_waiting_task(job["id"])
        threading.Thread(target=self._run, args=(name, opts), daemon=True).start()
        return self._task_info()

    def _task_info(self):
        t = self.task
        if not t:
            return None
        return {"tid": t["tid"], "name": t["name"], "title": t["title"],
                "options": t["options"], "cancellable": t["name"] not in UNCANCELLABLE,
                "resumed": t["resumed"], "paused": self._paused.is_set(),
                "resumable": t["name"] in RESUMABLE and not t["options"].get("dry_run")}

    @staticmethod
    def _crates_follow(name: str) -> None:
        try:
            if name != "scan":
                cm.scan_library(quiet=True)
            cm.refresh_own_crates()
        except (ValueError, OSError) as e:  # the task itself worked
            print(f"Crates weren't brought up to date: {e}")

    def _run(self, name: str, opts: dict) -> None:
        info = self._task_info()
        self.ch.send({"event": "task_started", **info})
        status, error = "done", None
        try:
            TASKS[name][0](opts)
            if name in CHANGES_LIBRARY and not opts.get("dry_run"):
                self._crates_follow(name)
        except KeyboardInterrupt:  # includes cm.OperationCancelled
            status = "cancelled"
            print("Stopped for now: this goes on when CrateMate opens again." if self._closing else
                  "Making room: this goes on afterwards." if self._later else
                  "Cancelled — anything already done can be reverted from History.")
        except Exception as e:  # noqa: BLE001 — report every failure to the UI
            status, error = "error", str(e) or e.__class__.__name__
            if not isinstance(e, ValueError):
                traceback.print_exc(file=sys.stderr)
                cm.note_error(info["title"], traceback.format_exc())
            print(f"Error: {error}")
        finally:
            if cm.core._active_progress is not None:
                cm._end_progress(cm.core._active_progress)
            sys.stdout.flush()
            elapsed = round(time.time() - self.task["started"], 1)
            self.ch.send({"event": "progress", "done": True})
            declined = bool(self.task and self.task.get("declined"))
            cm.end_task(keep=(self._closing or self._later) and status == "cancelled")
            self._counted = None  # count again
            if opts.get("auto"):
                self._look_at = time.time() + (120 if status == "done" else 6 * 3600 if not self._later else 60)
            elif name in CHANGES_LIBRARY:
                self._look_at = min(self._look_at, time.time() + 60)
            self._later = False
            if name == "watch_import" and not self._closing:
                if status != "done":
                    cm.set_watch_settings(on=False)  # or it would start again at once
                    print("Watching is off now. Turn it on again under Watch folders.")
                    self.ch.send({"event": "notice", "tone": "warning", "title": "Watching is switched off",
                                  "text": "New songs couldn't be imported"
                                          + (f": {error}" if error else ".") + " Turn it on again under Watch folders.",
                                  "page": "watch"})
                self.watch_new = len(cm.watch_new_files())
            with self._task_lock:
                self.task = None
            self.ch.send({"event": "task_finished", **info, "status": status,
                          "declined": declined, "error": error, "seconds": elapsed})
            if any(j.get("queued") for j in cm.waiting_tasks()):
                self.go_on()

    # dispatch -----------------------------------------------------------------

    def handle(self, raw: str) -> None:
        try:
            req = json.loads(raw)
        except ValueError:
            self.ch.send({"event": "log", "text": f"engine: bad request {raw[:80]!r}"})
            return
        rid = req.get("id")
        fn = getattr(self, "m_" + str(req.get("method")), None)
        if fn is None:
            self.ch.send({"id": rid, "error": f"Unknown method: {req.get('method')}"})
            return

        def call():
            try:
                self.ch.send({"id": rid, "result": fn(req.get("params") or {})})
            except Exception as e:  # noqa: BLE001
                self.ch.send({"id": rid, "error": str(e) or e.__class__.__name__})
                if not isinstance(e, ValueError):
                    cm.note_error(str(req.get("method")), traceback.format_exc())
            finally:
                with self._inflight_lock:
                    self.inflight -= 1

        with self._inflight_lock:
            self.inflight += 1

        # Quick replies (confirm, cancel) must never wait behind a slow
        # get_state scan of a big library, so each request gets a thread.
        threading.Thread(target=call, daemon=True).start()


def _private_stdin():
    """The request pipe, moved away from the standard input handle.

    On Windows, while one thread waits on stdin, anything else that touches
    that handle waits too. numpy and scipy do so as they load, which
    froze the engine until the next request came in. They now find an empty
    input instead, and so do programs the engine starts.
    """
    pipe = os.dup(0)
    empty = os.open(os.devnull, os.O_RDONLY)
    os.dup2(empty, 0)
    os.close(empty)
    if sys.platform == "win32":
        import ctypes
        import msvcrt
        kernel32 = ctypes.windll.kernel32
        kernel32.SetStdHandle.argtypes = [ctypes.c_ulong, ctypes.c_void_p]
        kernel32.SetStdHandle(-10 & 0xFFFFFFFF, msvcrt.get_osfhandle(0))  # STD_INPUT_HANDLE
    return os.fdopen(pipe, "r", encoding="utf-8", errors="replace")


def _best_choices() -> None:
    """Choices the app no longer offers: an earlier "off" would otherwise stay for good."""
    config = cm.load_config()
    if [config.pop(k) for k in ("link_country", "any_country") if k in config]:
        cm.save_config(config)


def serve() -> None:
    requests = _private_stdin()
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    channel = Channel(sys.stdout)
    sys.stdout = LogStream(channel)
    cm._disable_colors()
    engine = Engine(channel)
    _best_choices()
    try:
        cm.protect_saved_keys()
    except OSError:
        pass  # a folder that can't be written: the keys still work as they are
    if cm.recover_undo():
        print("CrateMate was interrupted last time. What it had done is in History and can be undone.")
    threading.Thread(target=engine.background, daemon=True).start()
    channel.send({"event": "ready", "version": cm.VERSION, "protocol": PROTOCOL})
    for line in requests:
        line = line.strip()
        if line:
            engine.handle(line)
    # The app closed: stop at the next safe point and let the task save its
    # undo log before the process exits. It goes on when the app opens again.
    engine.stop_for_now()
    deadline = time.time() + 30
    while (engine.task or engine.inflight) and time.time() < deadline:
        time.sleep(0.05)


def _check_models() -> None:
    """Half a minute of made-up music through the whole analysis."""
    import numpy as np
    from cratemate import neural, structure
    sr, bpm = neural.SR, 120
    t = np.arange(sr * 40) / sr
    beat = (t * bpm / 60) % 1
    kick = np.sin(2 * np.pi * 55 * t) * np.exp(-beat * 9)
    hat = np.random.default_rng(1).normal(size=len(t)) * np.exp(-((beat + 0.5) % 1) * 30) * 0.2
    pad = 0.15 * sum(np.sin(2 * np.pi * f * t) for f in (220, 277.2, 329.6))
    y = np.stack([0.6 * kick + hat + pad] * 2).astype(np.float32)
    start = time.time()
    heard = neural.listen(y)
    ts = structure.analyse(heard, y.mean(axis=0))
    bars = np.diff(ts["downbeats"])
    if not len(bars) or abs(float(np.median(bars)) - 240 / bpm) > 0.01:
        raise SystemExit(f"wrong bars: {ts['downbeats'][:8]}")
    print(f"models OK on {neural.hardware_mode()}: {len(ts['downbeats'])} bars, {time.time() - start:.0f}s")


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if "--version" in argv:
        print(f"CrateMate engine {cm.VERSION}")
        return
    if "--check-audio" in argv:  # packaging test: the audio libraries really run
        import numpy as np
        from cratemate import dsp
        y = np.zeros(22050 * 20, dtype=np.float32)
        y[::11025] = 1.0  # two clicks a second
        mag = dsp.stft_mag(y)
        hits = dsp.onset(dsp.db(dsp.mel(mag ** 2)))
        cm._vocal_activity(mag, dsp.freqs())
        print(f"audio OK, {int((hits > hits.max() / 2).sum())} hits")
        return
    if "--check-models" in argv:  # packaging test: the listening models really run
        _check_models()
        return
    if "--serve" in argv:
        serve()
        return
    print(__doc__)


if __name__ == "__main__":
    main()
