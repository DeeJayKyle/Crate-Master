"""When something doesn't work: a report the user can read before sending it, and a test that
shows whether Serato reads the cues CrateMate writes."""

import os
import platform
import re
import shutil
import time
from pathlib import Path

from .core import CONFIG_DIR, VERSION, _tool_path, get_library_dir, load_config
from .db import LIBRARY_DB, _db, music_folders
from .dj_export import NOT_IN_SERATO, SERATO_CUE_EXTENSIONS, _RawTags, save_track
from .media import open_media
from .safety import _write_atomic

_LOG_MAX = 200_000


# ── WHAT WENT WRONG ─────────────────────────────────────────────────────────

def note_error(where: str, text: str) -> None:
    """Keep an error for the report, also after the app has closed."""
    path = CONFIG_DIR / "errors.log"
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        old = path.read_bytes() if path.is_file() else b""
        new = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {where}\n{str(text).strip()[-3000:]}\n\n"
        path.write_bytes((old + new.encode("utf-8", "replace"))[-_LOG_MAX:])  # bytes: Windows makes line ends longer
    except OSError:
        pass  # a full disk must not turn one error into two


def _private(text: str) -> str:
    """Without keys, and without the names of the user and their folders."""
    text = re.sub(r"AIza[\w\-]{10,}|AQ\.[\w\-]{10,}", "[key]", text)
    text = re.sub(r"(?i)((?:api[_ ]?key|token|secret|password)\W{1,4})[^\s\"'&]{8,}", r"\1[hidden]", text)
    names = [(str(get_library_dir()), "[library]")]
    names += [(str(f), "[music]") for f in music_folders()]
    names.append((str(Path.home()), "[home]"))
    for full, short in sorted(names, key=lambda x: -len(x[0])):
        if len(full) > 3:
            for form in {full, full.replace("\\", "/"), full.replace("\\", "\\\\")}:
                text = re.sub(re.escape(form), lambda _m, s=short: s, text, flags=re.I)
    return re.sub(r"(?i)([\\/]Users[\\/]+|/home/)[^\\/\s\"']+", r"\1[user]", text)


def problem_report(said: str = "") -> str:
    """Everything that helps to find a problem, as plain text. Nothing is sent."""
    config = load_config()
    count = None
    if LIBRARY_DB.exists():
        with _db() as con:
            count = con.execute("SELECT count(*) FROM tracks WHERE missing=0").fetchone()[0]
    on = [name for name, yes in (("Upkeep", config.get("look_after", True)), ("Watch folders", (config.get("watch") or {}).get("on")),
                                 ("Quick listening", config.get("quick_listening", True)), ("djay cues by itself", config.get("djay_auto"))) if yes]
    log = CONFIG_DIR / "errors.log"
    errors = log.read_text(encoding="utf-8", errors="replace")[-12000:].strip() if log.is_file() else ""
    lines = ["CrateMate problem report", "", "What happened:", said.strip() or "(write it here)", "",
             f"CrateMate: {VERSION}", f"System: {platform.system()} {platform.release()} ({platform.version()})",
             f"Processor cores: {os.cpu_count()}", f"FFmpeg: {'found' if shutil.which(_tool_path('ffmpeg')) else 'not found'}",
             f"Songs in the library: {count if count is not None else 'not scanned yet'}",
             f"Switched on: {', '.join(on) or 'nothing special'}", "", "Latest errors:", errors or "none"]
    return _private("\n".join(lines))


def save_report(text: str) -> Path:
    """The report as the user left it."""
    if not str(text or "").strip():
        raise ValueError("The report is empty.")
    out = CONFIG_DIR / "Reports" / f"CrateMate report {time.strftime('%Y-%m-%d %H%M%S')}.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(out, str(text).encode("utf-8"))
    return out


# ── DOES SERATO SEE THE CUES? ───────────────────────────────────────────────

_TEST_CUES = (("Red", "#CC0000", 0.1), ("Green", "#00CC00", 0.4), ("Blue", "#0000CC", 0.7))
SEEN = {"all": "all three cues, in the right place", "moved": "the cues, but in the wrong place",
        "some": "only some of the cues", "none": "no cues"}


def _test_folder() -> Path:
    return CONFIG_DIR / "Serato test"


def serato_test(path: str | Path) -> dict:
    """A copy of a song with three cues that are easy to recognise, outside the library. The
    song itself isn't touched. {"file", "folder", "cues"}."""
    src = Path(str(path or "").strip().strip('"'))
    ext = src.suffix.lower()
    if not src.is_file():
        raise ValueError(f"There is no file {src}.")
    if ext not in SERATO_CUE_EXTENSIONS or ext in NOT_IN_SERATO:
        raise ValueError("Choose an MP3, FLAC, M4A or MP4 file.")
    length = float(open_media(src).length or 0)
    if length < 10:
        raise ValueError("Choose a song of at least 10 seconds.")
    folder = _test_folder()
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("CrateMate test *"):
        try:
            old.unlink()
        except OSError:
            pass  # still open in Serato
    out = folder / f"CrateMate test {time.strftime('%H%M%S')}{ext}"
    shutil.copyfile(src, out)
    cues = [{"slot": i, "name": name, "color": color, "sec": round(length * part)}
            for i, (name, color, part) in enumerate(_TEST_CUES, 1)]
    save_track(out, changes={"title": out.stem, "artist": "CrateMate"}, cues=cues, overwrite=True)
    (folder / "before.txt").write_text(_tags_in(out), encoding="utf-8")
    return {"file": str(out), "folder": str(folder), "cues": cues}


def _tags_in(path: Path) -> str:
    """The names and sizes of what Serato keeps in a file."""
    tags = _RawTags(path).tags
    if hasattr(tags, "getall"):
        rows = [f"{f.desc}: {len(f.data)} bytes" for f in tags.getall("GEOB")]
    else:
        rows = [f"{k}: {sum(len(v) for v in tags[k])} bytes" for k in tags.keys() if "serato" in str(k).lower()]
    return "\n".join(sorted(rows)) or "no Serato tags"


def serato_test_report(file: str | Path, seen: str, version: str = "") -> dict:
    """What came of it, for whoever fixes it: {"text", "path", "advice"}. The song isn't named."""
    from .checks import check_cues
    path = Path(str(file or ""))
    if seen not in SEEN:
        raise ValueError("Say what you saw in Serato.")
    if path.parent != _test_folder() or not path.is_file():
        raise ValueError("Make the test song first.")
    now, before = check_cues(path), _test_folder() / "before.txt"
    was, tags = before.read_text(encoding="utf-8") if before.is_file() else "", _tags_in(path)
    touched = was != tags
    cues = "\n".join(f"{c['slot']}. {c['name']} at {c['sec']:.2f} s" for c in now["cues"]) or "none"
    length = float(open_media(path).length or 0)
    text = "\n".join(["CrateMate and Serato test", "", f"Serato showed: {SEEN[seen]}",
                      f"Serato version: {version.strip()[:60] or 'not given'}", f"CrateMate: {VERSION}",
                      f"System: {platform.system()} {platform.release()}", f"File type: {path.suffix[1:].upper()}, {length:.1f} s", "",
                      "Cues in the file now:", cues, "", "Serato tags before:", was, "", "Serato tags now:", tags, "",
                      f"Serato changed the file: {'yes' if touched else 'no'}"])
    if seen == "all":
        advice = "Serato reads CrateMate's cues. If another song shows none, its cues weren't copied yet, or Serato still has to rescan its tags."
    elif len(now["cues"]) < 3:
        advice = "The cues are no longer in the file, so something wrote over them. Send the report."
    elif not touched and seen == "none":
        advice = "The cues are in the file, but Serato hasn't written to it. Check that you loaded this copy, then send the report."
    else:
        advice = "The cues are in the file as they should be. Send the report, so this can be fixed."
    return {"text": text, "path": str(save_report(text)), "advice": advice}
