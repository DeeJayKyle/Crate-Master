"""Shared base: paths, API keys, settings, console output, progress and small helpers."""

import base64
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from .safety import _write_atomic, changing, later
from dotenv import dotenv_values
from dotenv import load_dotenv

if TYPE_CHECKING:  # imported when first used; this line is for the .exe builder
    import requests
else:
    requests = later("requests")


IS_WINDOWS = sys.platform == "win32"
IS_FROZEN = bool(getattr(sys, "frozen", False))  # running as a PyInstaller .exe

# Directory holding the program itself. For a frozen .exe this is the folder
# the .exe lives in (not PyInstaller's temporary unpack dir), so a portable
# .env or ffmpeg.exe can sit right next to CrateMate.exe.
_SCRIPT_DIR = (Path(sys.executable).resolve().parent if IS_FROZEN
               else Path(__file__).resolve().parent.parent)


def _default_config_dir() -> Path:
    """Per-user config directory.

    macOS/Linux: ~/.config/cratemate. Windows: %APPDATA%\\CrateMate, unless a
    ~/.config/cratemate folder already exists (keeps pre-1.5 installs working).
    CRATEMATE_CONFIG_DIR overrides both.
    """
    override = os.environ.get("CRATEMATE_CONFIG_DIR")
    if override:
        return Path(os.path.expanduser(override))
    legacy = Path.home() / ".config" / "cratemate"
    if IS_WINDOWS and not legacy.exists() and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "CrateMate"
    return legacy


CONFIG_DIR = _default_config_dir()
# Load API keys: prefer the config-dir .env (works after pip install / for the
# .exe), fall back to the program directory (local dev or portable installs).
load_dotenv(CONFIG_DIR / ".env", encoding="utf-8")
load_dotenv(_SCRIPT_DIR / ".env", override=False, encoding="utf-8")

# API keys built into a release (the build writes GitHub secrets into this file
# and seals it inside the .exe). They are only defaults: keys the user saves
# always win, and built-in values are never copied into the user's .env.
BUNDLED_ENV_NAME = "cratemate_defaults.env"


_PROTECTED = "dpapi:"


def _dpapi(data: bytes, lock: bool) -> bytes:
    """Windows' own protection for secrets: only this Windows user on this PC can read them."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    crypt, kernel = ctypes.WinDLL("crypt32", use_last_error=True), ctypes.WinDLL("kernel32")
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    keep = ctypes.create_string_buffer(data, len(data))
    given, made = Blob(len(data), ctypes.cast(keep, ctypes.POINTER(ctypes.c_char))), Blob()
    call = crypt.CryptProtectData if lock else crypt.CryptUnprotectData
    if not call(ctypes.byref(given), None, None, None, None, 1, ctypes.byref(made)):  # 1: never ask anything
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(made.data, made.size)
    finally:
        kernel.LocalFree(made.data)


def _protect(value: str) -> str:
    """How a key is kept in the .env file: unreadable for others on Windows, as it is elsewhere
    (there the file itself is private)."""
    if not IS_WINDOWS or not value or value.startswith(_PROTECTED):
        return value
    try:
        return _PROTECTED + base64.b64encode(_dpapi(value.encode(), True)).decode()
    except OSError:
        return value


def _unprotect(value: str) -> str:
    """The key itself; "" when it was protected by another user or PC."""
    if not value.startswith(_PROTECTED):
        return value
    try:
        return _dpapi(base64.b64decode(value[len(_PROTECTED):]), False).decode()
    except (OSError, ValueError, AttributeError, ImportError):
        return ""


def _load_builtin_keys() -> dict[str, str]:
    path = Path(getattr(sys, "_MEIPASS", _SCRIPT_DIR)) / BUNDLED_ENV_NAME
    if not path.is_file():
        return {}
    try:
        return {k: v.strip() for k, v in dotenv_values(path, encoding="utf-8").items()
                if v and v.strip()}
    except (OSError, UnicodeDecodeError):
        return {}


for _k, _v in list(os.environ.items()):
    if _v.startswith(_PROTECTED):
        os.environ[_k] = _unprotect(_v)
BUILTIN_KEYS = _load_builtin_keys()
for _k, _v in BUILTIN_KEYS.items():
    os.environ.setdefault(_k, _v)


def _setup_console() -> None:
    """Make console output safe on every platform.

    - Never crash on characters the console encoding can't represent
      (Windows cp1252 consoles/pipes choke on ♪ █ → ✓ etc.).
    - On Windows 10+, enable ANSI escape processing so colors and the
      progress bar render instead of printing raw escape codes.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
            if IS_WINDOWS and (stream.encoding or "").lower() not in ("utf-8", "utf8"):
                stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if IS_WINDOWS:
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
            for handle_id in (-11, -12):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
                handle = kernel32.GetStdHandle(handle_id)
                mode = ctypes.c_uint32()
                if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                    kernel32.SetConsoleMode(
                        handle, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING)
        except Exception:
            pass


def _colors_supported() -> bool:
    """ANSI colors only when writing to a real terminal (honours NO_COLOR)."""
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    try:
        return sys.stdout.isatty()
    except Exception:
        return False


def ffmpeg_install_hint() -> str:
    """Platform-appropriate instructions for installing FFmpeg."""
    if IS_WINDOWS:
        return ("Install with: winget install Gyan.FFmpeg  "
                "(or put ffmpeg.exe and ffprobe.exe next to CrateMate.exe)")
    if sys.platform == "darwin":
        return "Install with: brew install ffmpeg"
    return "Install with your package manager, e.g.: sudo apt install ffmpeg"


def _tool_path(name: str) -> str:
    """Resolve ffmpeg/ffprobe: prefer a copy that came with the program,
    else PATH."""
    exe = name + (".exe" if IS_WINDOWS else "")
    for folder in (_SCRIPT_DIR, Path(getattr(sys, "_MEIPASS", _SCRIPT_DIR))):
        if (folder / exe).is_file():
            return str(folder / exe)
    return shutil.which(name) or name


# ── UI HOOKS ────────────────────────────────────────────────────────────────
#
# The terminal UI is the default. The desktop app (cratemate_engine.py) sets
# these to receive progress, structured results and confirmation requests,
# and to cancel a running operation. All are no-ops when unset.

class OperationCancelled(KeyboardInterrupt):
    """Raised at the next progress update after the user pressed Cancel.
    Subclasses KeyboardInterrupt so every existing cleanup path (progress
    bar, partial undo log) runs exactly as it does for Ctrl+C."""


class _Hooks:
    confirm = None    # callable(text) -> bool
    progress = None   # callable(dict)
    report = None     # callable(kind: str, data: dict)
    cancelled = None  # callable() -> bool
    hold = None       # callable() -> seconds waited; returns once the task isn't paused


HOOKS = _Hooks()


def _report(kind: str, **data) -> None:
    """Send a structured result to the desktop UI (ignored in the terminal)."""
    if HOOKS.report:
        HOOKS.report(kind, data)


def _many(n: int, one: str) -> str:
    """"1 song", "12 songs"."""
    return f"{n} {one}" if n == 1 else f"{n} {one}{'es' if one.endswith(('s', 'x', 'ch', 'sh')) else 's'}"


def _hold() -> float:
    """Wait here while the task is paused."""
    return HOOKS.hold() if HOOKS.hold else 0.0


def _hook_progress(p) -> None:
    p._started_at += _hold()  # a pause isn't slowness
    if HOOKS.cancelled and HOOKS.cancelled():
        raise OperationCancelled()
    if HOOKS.progress:
        HOOKS.progress({"current": p.current, "total": p.total,
                        "message": p.message, "eta": p._format_eta(),
                        **({"file": p.file} if p.file else {})})


# Hide console windows of ffmpeg/ffprobe when running inside the desktop app.
_SUBPROCESS_FLAGS = {"creationflags": 0x08000000} if IS_WINDOWS else {}  # CREATE_NO_WINDOW


def _clean_path_input(raw: str) -> str:
    """Normalise a typed/pasted path: trims whitespace and surrounding quotes
    (Windows Explorer's "Copy as path" wraps paths in double quotes, and
    drag-and-drop into a terminal often adds quotes or escaped spaces)."""
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        s = s[1:-1].strip()
    if not IS_WINDOWS:
        s = s.replace("\\ ", " ")
    return s

# ── CONFIG ──────────────────────────────────────────────────────────────────

DEFAULT_LIBRARY_DIR = Path.home() / "Music" / "DJ_Library"
CONFIG_FILE = CONFIG_DIR / "config.json"
_OLD_CONFIG_FILE = Path.home() / ".cratemate_config.json"  # pre-v1.2 location, migrated on first load
UNSORTED_GENRE = "Unsorted"
# What programs write when they know no genre. None of these is one: such a file still needs its genre.
_NO_GENRES = ("", "unsorted", "other", "others", "unknown", "unknown genre")
NO_GENRE_SQL = "lower(trim(coalesce(genre,''))) IN (" + ",".join(f"'{g}'" for g in _NO_GENRES) + ")"


def no_genre(name) -> bool:
    """Whether a genre tag says nothing: empty, "Other", "Unknown"..."""
    return str(name or "").strip().lower() in _NO_GENRES


def load_config() -> dict:
    """Load persistent config from ~/.config/cratemate/config.json.
    Auto-migrates from the old ~/.cratemate_config.json location on first load."""
    if not CONFIG_FILE.exists() and _OLD_CONFIG_FILE.exists():
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copy2(_OLD_CONFIG_FILE, CONFIG_FILE)
        except Exception:
            pass
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):  # missing, unreadable, or corrupt config
        return {}


def save_config(config: dict) -> None:
    """Save persistent config to ~/.config/cratemate/config.json."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    _write_atomic(CONFIG_FILE, (json.dumps(config, indent=2) + "\n").encode("utf-8"))


def get_library_dir() -> Path:
    """Get the library directory from config, falling back to default."""
    config = load_config()
    return Path(config.get("library_dir", str(DEFAULT_LIBRARY_DIR)))


def library_path(path: str | Path) -> Path:
    """What was typed or pasted as a full path."""
    return Path(os.path.expanduser(_clean_path_input(str(path)))).resolve()


def set_library_dir(path: str | Path) -> Path:
    """Save a new library directory to persistent config. Returns the resolved Path."""
    path = library_path(path)
    config = load_config()
    config["library_dir"] = str(path)
    save_config(config)
    return path


# Resolve library dir at import time (used by CLI --library default)
LIBRARY_DIR = get_library_dir()

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL_CHOSEN = bool(os.environ.get("GEMINI_MODEL"))
GEMINI_MODEL = os.environ.get("GEMINI_MODEL") or "gemini-3.8-flash"
GEMINI_FALLBACK = "gemini-3.5-flash-lite"  # when the key can't use the one above, and none was chosen
GEMINI_BATCH_SIZE = 30  # songs or filenames in one request

AUDIO_EXTENSIONS = {".mp3", ".flac", ".aiff", ".aif", ".wav", ".m4a", ".ogg", ".opus", ".aac", ".wma",
                    ".wv", ".ape", ".mp2", ".mpc", ".dsf", ".oga", ".mka", ".weba", ".ac3", ".tta"}

# Format quality ranking — lower = better (used by remove_duplicates)
FORMAT_RANK = {
    ".flac": 0,
    ".aiff": 1, ".aif": 1, ".wav": 1,
    ".m4a": 2,
    ".mp3": 3,
    ".ogg": 4, ".opus": 4,
    ".wv": 1, ".ape": 1, ".tta": 1, ".dsf": 1,
}

# Duplicate-detection patterns — strip these before comparing
_DEDUP_MIX = re.compile(
    r"\b(original\s+mix|extended(\s+mix)?|club\s+mix|radio\s+(mix|edit)|"
    r"vip|dub|acapella|instrumental|edit|remaster(ed)?)\b",
    re.IGNORECASE,
)
_DEDUP_FEAT = re.compile(r"\b(feat\.?|ft\.?|featuring)\s+.*$", re.IGNORECASE)
_DEDUP_SEP = re.compile(r"\s*(?:&|\band\b|\bvs\.?\b|\bx\b|,|\+)\s*", re.IGNORECASE)
_DEDUP_NORM = re.compile(r"[^\w\s]")

# ── SHARED HELPERS ─────────────────────────────────────────────────────────

def find_audio_files(directory: str | Path) -> list[Path]:
    """Find all audio files recursively, sorted by path."""
    return sorted(
        f for f in Path(directory).rglob("*")
        if f.suffix.lower() in AUDIO_EXTENSIONS
        and not _is_junk_file(f)
        and TRASH_DIRNAME not in f.parts
        and f.is_file()
    )


# Windows' classic limit is 260 characters for a full path. The .exe is
# long-path aware, but that only helps when the LongPathsEnabled setting is on,
# so names are shortened to keep full paths under this length.
WINDOWS_PATH_BUDGET = 240


def _library_filename(artist: str, title: str, mix: str, ext: str,
                      dest_dir: Path | None = None) -> str:
    """Build 'Artist - Title (Mix).ext', shortening the title (then the mix)
    when the full path would exceed Windows' path-length limit."""
    safe_artist = safe_filename(artist) if artist else "Unknown Artist"
    safe_title = safe_filename(title) or "Untitled"
    safe_mix = safe_filename(mix) if mix else ""

    def build(t: str, m: str) -> str:
        return f"{safe_artist} - {t}" + (f" ({m})" if m else "") + ext

    name = build(safe_title, safe_mix)
    if IS_WINDOWS and dest_dir is not None:
        over = len(str(Path(dest_dir).resolve() / name)) - WINDOWS_PATH_BUDGET
        if over > 0:
            cut = min(over, max(0, len(safe_title) - 20))
            safe_title = safe_title[:len(safe_title) - cut].rstrip(" .")
            over -= cut
            if over > 0 and safe_mix:
                safe_mix = safe_mix[:max(0, len(safe_mix) - over)].rstrip(" .")
            name = build(safe_title, safe_mix)
    return name


def _is_within(path: Path, parent: Path) -> bool:
    """True if ``path`` is ``parent`` or lies inside it (resolved paths)."""
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


def _is_junk_file(f: Path) -> bool:
    """macOS AppleDouble files ("._Track.mp3", common on USB sticks and
    network shares) and our own temp files are not music. Neither are the numbered
    parts of a DVD, which only play under their own names, and program code
    in .ts files."""
    if f.name.startswith(("._", ".__cmtmp__")):
        return True
    ext = f.suffix.lower()
    if ext == ".vob":
        return bool(re.fullmatch(r"video_ts|vts_\d\d_\d", f.stem, re.I))
    if ext == ".ts":  # a video has 0x47 every 188 bytes
        try:
            with open(f, "rb") as h:
                head = h.read(377)
        except OSError:
            return True
        return len(head) < 377 or not head[0] == head[188] == head[376] == 0x47
    return False


def _same_name(a: Path, b: Path) -> bool:
    """Exact, case-sensitive path comparison. WindowsPath.__eq__ ignores case,
    which would make case-only renames ("dj x" → "DJ X") look like no-ops."""
    return str(a) == str(b)


def _safe_rename(old: Path, new_name: str) -> Path | None:
    """Rename ``old`` to ``new_name`` in the same directory.

    Handles macOS's case-insensitive filesystem (a case-only change collides
    with itself, so it routes through a temp name) and refuses to clobber a
    different existing file. Returns the new path, or None if a real collision
    blocked the rename.
    """
    new = old.parent / new_name
    if _same_name(new, old):
        return old
    if new.exists() and not old.samefile(new):
        return None  # a different file already has that name — refuse
    with changing(old):
        if new.exists():  # same inode, case-only rename → two-step via temp
            tmp = old.with_name(".__cmtmp__" + new_name)
            old.rename(tmp)
            tmp.rename(new)
        else:
            old.rename(new)
    return new


def parse_library_filename(filepath: str | Path) -> tuple[str, str, str]:
    """Parse artist, title, mix from a clean library filename like 'Artist - Title (Mix).ext'.

    Returns (artist, title, mix). Mix may be empty string.
    """
    stem = Path(filepath).stem
    if " - " in stem:
        artist, rest = stem.split(" - ", 1)
        m = re.search(r"\(([^)]+)\)\s*$", rest.strip())
        if m:
            title = rest[:m.start()].strip()
            mix = m.group(1)
        else:
            title = rest.strip()
            mix = ""
    else:
        artist = ""
        title = stem
        mix = ""
    return artist, title, mix


# ── FLAC TO MP3 CONVERSION ──────────────────────────────────────────────────

def check_ffmpeg() -> bool:
    """Return True if FFmpeg is installed and accessible."""
    try:
        result = subprocess.run([_tool_path("ffmpeg"), "-version"],
                                capture_output=True, **_SUBPROCESS_FLAGS, timeout=10)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ── TRASH ───────────────────────────────────────────────────────────────────
#
# Nothing CrateMate removes is deleted outright. Files are moved into a hidden
# ".cratemate-trash" folder on the same drive (so it's an instant rename, not a
# copy), where undo can bring them back. "Empty trash" (t / --empty-trash)
# frees the space for good.

TRASH_DIRNAME = ".cratemate-trash"


def _path_key(p: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFC", p).replace("\\", "/").lower()


# ── CLI ─────────────────────────────────────────────────────────────────────

# ANSI color codes
C_RESET = "\033[0m"
C_BOLD = "\033[1m"
C_DIM = "\033[2m"
C_CYAN = "\033[36m"
C_MAGENTA = "\033[35m"
C_YELLOW = "\033[33m"
C_GREEN = "\033[32m"
C_RED = "\033[31m"
C_WHITE = "\033[97m"
C_PEACH = "\033[38;5;216m"
C_PEACH_DK = "\033[38;5;173m"
C_BROWN = "\033[38;5;137m"
C_BROWN_LT = "\033[38;5;180m"
C_GRAY = "\033[38;5;244m"
C_BLUE = "\033[38;5;69m"
C_BLUE_LT = "\033[38;5;111m"

VERSION = "v3.9.0"

# ── SPLASH LOGO ────────────────────────────────────────────────────────────

_LOGO_CRATE = [
    " ██████ ██████   █████  ████████ ████████",
    "██      ██   ██ ██   ██    ██    ██      ",
    "██      ██████  ███████    ██    █████   ",
    "██      ██   ██ ██   ██    ██    ██      ",
    " ██████ ██   ██ ██   ██    ██    ████████",
]
_LOGO_MATE = [
    "██   ██  █████  ████████ ████████",
    "███ ███ ██   ██    ██    ██      ",
    "██ █ ██ ███████    ██    █████   ",
    "██   ██ ██   ██    ██    ██      ",
    "██   ██ ██   ██    ██    ████████",
]


# ── WAVEFORM LOADER ─────────────────────────────────────────────────────────
#
# Industry-standard approach (same pattern as tqdm / rich / alive-progress):
# All terminal I/O is serialized through a single lock.  When the loader is
# active it replaces sys.stdout with a thin wrapper (_WaveStdout) that:
#   1. Acquires the lock
#   2. Hides the waveform (cursor-jump + erase)
#   3. Writes the application output at the scroll position
#   4. Redraws the waveform on the last line
#   5. Releases the lock
# The background animation thread uses the same lock, so the two can never
# interleave.  Result: rock-solid output with a pinned, glitch-free waveform.

# Block characters for different waveform heights (index 0 = empty, 7 = full)
_WAVE_BLOCKS = [" ", "▁", "▂", "▃", "▄", "▅", "▆", "▇"]

# Color gradient for the waveform bars (peach/warm palette matching the app)
_WAVE_COLORS = [
    "\033[38;5;95m",   # dark brown
    "\033[38;5;131m",  # brown
    "\033[38;5;137m",  # warm brown
    "\033[38;5;173m",  # peach dark
    "\033[38;5;216m",  # peach
    "\033[38;5;217m",  # peach light
    "\033[38;5;216m",  # peach
    "\033[38;5;173m",  # peach dark
]


def _get_term_height():
    """Get terminal height, default 24."""
    try:
        return os.get_terminal_size().lines
    except Exception:
        return 24


# ── INLINE PROGRESS BAR ─────────────────────────────────────────────────────
#
# An earlier bottom-anchored waveform loader was visually nice but unreliable: setting
# a scroll region and using cursor save/restore broke per-file output on some
# terminals (Apple Terminal in particular), and the constant redraw thread
# corrupted input() prompts. For long-running operations we now use a simple
# tqdm-style inline progress line: a single line, overwritten with \r, that
# carries a small static waveform plus counter and ETA. Cleared before any
# permanent print so per-file output is guaranteed to be visible.
#
# A module-level _active_progress lets any function update the counter or
# clear the line before printing without threading a reference through every
# call site.


class _ProgressStdout:
    """sys.stdout wrapper installed by an active InlineProgress.

    Every write() clears the inline bar (if currently rendered), passes the
    text through to the real stdout, and — if the text ended with a newline,
    leaving the cursor on a fresh blank line — redraws the bar there.
    Result: any plain print() call from any helper function shows up cleanly
    above the bar, no scroll-region or cursor-save trickery."""

    def __init__(self, original, progress: "InlineProgress"):
        self._original = original
        self._progress = progress

    def write(self, text):
        if not text:
            return 0
        prog = self._progress
        if prog._line_active:
            self._original.write("\r\033[K")
            prog._line_active = False
        n = self._original.write(text)
        # Flush so per-file output appears immediately rather than buffered
        # behind a slow ffprobe / API call.
        self._original.flush()
        if text.endswith("\n"):
            prog._render(force=True)
        return n

    def flush(self):
        self._original.flush()

    def isatty(self):
        try:
            return self._original.isatty()
        except Exception:
            return False

    def __getattr__(self, name):
        return getattr(self._original, name)


class InlineProgress:
    """A single-line, \\r-overwriting progress indicator.

    Renders "  ♪ Message  47/200 · ~12s left  ▁▂▃▄▅▆▇  ♪" at the cursor
    position. While active it wraps sys.stdout so every print() in the
    operation transparently clears the bar before writing and redraws the
    bar afterward — no need to thread a clear() call through helper
    functions.
    """

    _MIN_REDRAW_INTERVAL = 0.08  # ~12fps cap

    def __init__(self, total: int, message: str = "Working"):
        self.total = max(1, total)
        self.current = 0
        self.message = message
        self.file = ""  # the file being worked on, for the desktop app
        self._started_at = time.time()
        self._last_render_at = 0.0
        self._line_active = False
        # Capture isatty() against the *original* stdout. Some terminals
        # (TTY pipes, IDE consoles) report False — in that case we render
        # nothing and let plain print() output flow through.
        self._isatty = bool(getattr(sys.stdout, "isatty", lambda: False)())
        self._original_stdout = None

    def _format_eta(self) -> str:
        if self.current <= 0:
            return ""
        elapsed = time.time() - self._started_at
        if elapsed < 0.4:
            return ""
        per = elapsed / self.current
        remaining = max(0, self.total - self.current) * per
        if remaining < 1:
            return "almost done"
        if remaining < 60:
            return f"~{int(remaining)}s left"
        if remaining < 3600:
            mins = int(remaining // 60)
            secs = int(remaining % 60)
            return f"~{mins}m{secs:02d}s left"
        hrs = int(remaining // 3600)
        mins = int((remaining % 3600) // 60)
        return f"~{hrs}h{mins:02d}m left"

    def _build_line(self) -> str:
        w = max(40, get_term_width())
        counter = f"{self.current}/{self.total}"
        eta = self._format_eta()
        eta_str = f" {C_DIM}· {eta}{C_RESET}" if eta else ""
        eta_vis = (len(eta) + 3) if eta else 0

        # Truncate long messages so the counter and ETA are always visible.
        max_msg = max(10, w - 16 - len(counter) - eta_vis - 30)
        msg = self.message if len(self.message) <= max_msg else self.message[: max_msg - 1] + "…"

        prefix_vis = 4 + len(msg) + 2 + len(counter) + eta_vis + 2
        suffix_vis = 3
        wave_width = max(0, min(24, w - prefix_vis - suffix_vis))

        wave = _static_waveform(wave_width) if wave_width > 0 else ""
        return (
            f"  {C_DIM}♪{C_RESET} {C_PEACH}{msg}{C_RESET}  "
            f"{C_WHITE}{counter}{C_RESET}{eta_str}  "
            f"{wave}  {C_DIM}♪{C_RESET}"
        )

    def _render(self, force: bool = False) -> None:
        if not self._isatty or self._original_stdout is None:
            return
        now = time.time()
        if not force and self.current < self.total and \
                now - self._last_render_at < self._MIN_REDRAW_INTERVAL:
            return
        self._last_render_at = now
        line = self._build_line()
        self._original_stdout.write(f"\r{line}\033[K")
        self._original_stdout.flush()
        self._line_active = True

    def update(self, current: int, message: str | None = None) -> None:
        """Advance the counter (and optionally update the message)."""
        self.current = current
        if message is not None:
            self.message = message
        _hook_progress(self)
        self._render()

    def set_message(self, message: str) -> None:
        """Update the displayed message without changing the counter."""
        self.message = message
        _hook_progress(self)
        self._render()

    def clear(self) -> None:
        """Erase the progress line. Idempotent. Used by _prompt() before
        input() so the user's keystrokes appear cleanly."""
        if self._line_active and self._original_stdout is not None:
            self._original_stdout.write("\r\033[K")
            self._original_stdout.flush()
            self._line_active = False

    def start(self) -> None:
        """Install the stdout wrapper and draw an initial empty bar."""
        if self._original_stdout is not None or not self._isatty:
            return
        self._original_stdout = sys.stdout
        sys.stdout = _ProgressStdout(self._original_stdout, self)
        self._started_at = time.time()
        self._render(force=True)

    def finish(self) -> None:
        """Clear the bar and restore the original sys.stdout."""
        self.clear()
        if self._original_stdout is not None:
            sys.stdout = self._original_stdout
            self._original_stdout = None
        self._isatty = False

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *args):
        self.finish()


# Module-level pointer to the currently active progress bar. Long-running
# functions register themselves here so module-level helpers (_progress,
# _print, _prompt) can find and coordinate with the bar.
_active_progress: "InlineProgress | None" = None


def _start_progress(total: int, message: str) -> InlineProgress:
    """Create, install, and register an InlineProgress as the active bar.
    The caller must pair this with _end_progress() (or use it as a context
    manager) so the stdout wrapper is removed when the operation finishes."""
    global _active_progress
    p = InlineProgress(total, message)
    p.start()
    _active_progress = p
    _hook_progress(p)
    return p


def _end_progress(p: InlineProgress) -> None:
    """Clear the bar, restore stdout, and unregister."""
    global _active_progress
    p.finish()
    if _active_progress is p:
        _active_progress = None
    if HOOKS.progress:
        HOOKS.progress({"done": True, "message": p.message})


def _progress(current: int, total: int, message: str | None = None) -> None:
    """Update the active progress bar (no-op when none is active).
    If total changes, re-anchor the ETA clock."""
    if _active_progress is None:
        return
    if total != _active_progress.total:
        _active_progress.total = max(1, total)
        _active_progress._started_at = time.time()
    _active_progress.update(current, message)


def _print(*args, **kwargs) -> None:
    """Plain print() — kept as an alias so call sites that explicitly want
    'print but make sure the progress bar gets out of the way' read clearly.
    The stdout wrapper installed by InlineProgress already handles the
    interleaving for any print() call, so this is purely cosmetic."""
    print(*args, **kwargs)


_ASSUME_YES = False  # set by --yes for unattended/scripted runs


def _confirm(text: str) -> bool:
    """Ask the user to type YES before a destructive step."""
    if _ASSUME_YES:
        return True
    if HOOKS.confirm:  # desktop app: show a dialog instead of a text prompt
        plain = re.sub(r"\x1b\[[0-9;]*m", "", text).strip().rstrip(":")
        plain = re.sub(r"^Type YES to ", "", plain)
        return bool(HOOKS.confirm(plain[:1].upper() + plain[1:] + "?"))
    return _prompt(text).strip() == "YES"


def _prompt(text: str) -> str:
    """input() replacement that clears the inline progress bar so the
    prompt and the user's keystrokes appear cleanly."""
    if _active_progress is not None:
        _active_progress.clear()
    try:
        return input(text)
    except EOFError:
        return ""


def _preview_progress():
    """Show the inline progress bar with simulated work (Settings → 6)."""
    names = ["Mall Grab - You Thought (Original Mix).flac",
             "Peggy Gou - 1+1=11 (Spray Remix).mp3",
             "Sam Alfred - Suzuka (Extended).flac",
             "Folamour - The Journey (Extended Mix).mp3"]
    progress = _start_progress(len(names), "Preview")
    try:
        for i, name in enumerate(names, 1):
            progress.update(i - 1, f"Importing {name[:40]}")
            time.sleep(0.6)
            print(f"  {C_GREEN}✓{C_RESET} {name}")
            progress.update(i)
        time.sleep(0.4)
    finally:
        _end_progress(progress)
    print(f"\n  {C_DIM}Preview finished — this bar appears during real operations.{C_RESET}")


def get_term_width():
    """Get terminal width, default 80."""
    try:
        return os.get_terminal_size().columns
    except Exception:
        return 80


def _static_waveform(width: int = 24) -> str:
    """Generate a static waveform string for the header."""
    bars = []
    for i in range(width):
        x = i / width
        v = (
            math.sin(x * 10.0) * 0.35 +
            math.sin(x * 15.0) * 0.25 +
            math.sin(x * 5.0) * 0.25 +
            math.sin(x * 20.0) * 0.15
        )
        level = int((v + 1.0) * 3.5)
        level = max(0, min(7, level))
        color = _WAVE_COLORS[level]
        block = _WAVE_BLOCKS[level]
        bars.append(f"{color}{block}")
    return "".join(bars) + C_RESET


def _read_env_file() -> dict[str, str]:
    """Read the config-dir .env (and the program-dir .env) into a dict."""
    env = {}
    for env_path in (CONFIG_DIR / ".env", _SCRIPT_DIR / ".env"):
        try:
            for line in env_path.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    v = v.strip()
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                        v = v[1:-1]
                    env.setdefault(k.strip(), _unprotect(v))  # primary wins
        except (OSError, UnicodeDecodeError):
            pass
    return env


def _write_env_file(env: dict[str, str]) -> None:
    """Write a dict to the config-dir .env (the primary config location)."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    env_path = CONFIG_DIR / ".env"
    lines = [f"{k}={_protect(v) if k in _API_KEY_NAMES else v}" for k, v in env.items()]
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if not IS_WINDOWS:
        try:
            env_path.chmod(0o600)  # API keys: readable by the owner only
        except OSError:
            pass


_API_KEY_NAMES = ("GEMINI_API_KEY",)


def _share(name: str, value) -> None:
    """Change a value in every module that imported it."""
    setattr(sys.modules["cratemate"], name, value)


def _set_runtime_key(env_key: str, value: str) -> None:
    """Update the in-memory copy of an API key (and os.environ)."""
    if value:
        os.environ[env_key] = value
    else:
        os.environ.pop(env_key, None)
    if env_key in _API_KEY_NAMES:
        _share(env_key, value)


def _save_api_keys(updates: dict[str, str]) -> None:
    """Persist key changes (empty value = remove) without losing other keys."""
    env = {k: globals()[k] for k in _API_KEY_NAMES}
    env.update(_read_env_file())  # overlay with anything already in .env
    env.update(updates)
    _write_env_file({k: v for k, v in env.items() if v and v != BUILTIN_KEYS.get(k)})
    for k, v in updates.items():
        # Removing your own key falls back to the built-in one, if any.
        _set_runtime_key(k, v or BUILTIN_KEYS.get(k, ""))


def protect_saved_keys() -> None:
    """Keys that versions before 3.7 left readable in the .env file."""
    try:
        text = (CONFIG_DIR / ".env").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return
    if IS_WINDOWS and re.search(rf"^\s*({'|'.join(_API_KEY_NAMES)})\s*=\s*(?!{_PROTECTED})\S", text, re.M):
        _save_api_keys({})


def _abort_active_progress() -> None:
    """Restore stdout if an operation was interrupted mid-progress-bar."""
    if _active_progress is not None:
        _end_progress(_active_progress)


def _disable_colors() -> None:
    """Blank every ANSI color constant (non-terminal output, NO_COLOR)."""
    g = globals()
    for name in list(g):
        if name.startswith("C_") and isinstance(g[name], str):
            _share(name, "")
    _WAVE_COLORS[:] = [""] * len(_WAVE_COLORS)


def _link() -> None:
    """Names from modules that use this one too. The package calls this once
    every module is loaded."""
    global lookup_tags, safe_filename
    from .names import safe_filename
    from .waterfall import lookup_tags
