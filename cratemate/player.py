"""Listening to tracks inside the app: a waveform, and the audio itself over a
private address on this computer that only the app knows."""

import base64
import secrets
import sqlite3
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .core import CONFIG_DIR, _SUBPROCESS_FLAGS, _tool_path
from .media import MUSIC_EXTENSIONS, open_media

BARS = 1600
# What the app's web view can play itself; the rest is turned into WAV first.
_PLAYS = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".wav": "audio/wav", ".m4a": "audio/mp4",
          ".mp4": "video/mp4", ".webm": "video/webm", ".aac": "audio/aac", ".ogg": "audio/ogg", ".opus": "audio/ogg"}
_CHUNK = 256 * 1024


def _music(path: str | Path) -> Path:
    path = Path(path)
    if path.suffix.lower() not in MUSIC_EXTENSIONS:
        raise ValueError(f"Not a music file: {path.name}")
    if not path.is_file():
        raise ValueError(f"Not found: {path.name}")
    return path


@lru_cache(maxsize=64)
def _waveform(path: str, _size: int, _mtime: int) -> dict:
    import numpy as np
    out = subprocess.run(
        [_tool_path("ffmpeg"), "-v", "error", "-i", path, "-map", "0:a:0", "-ac", "1",
         "-ar", "11025", "-f", "s16le", "pipe:1"], stdin=subprocess.DEVNULL, capture_output=True,
        timeout=120, **_SUBPROCESS_FLAGS)
    y = np.abs(np.frombuffer(out.stdout[:len(out.stdout) // 2 * 2], dtype="<i2").astype("f4"))
    if len(y) < BARS:
        raise ValueError("This file has no sound that can be read.")
    edges = np.linspace(0, len(y), BARS + 1).astype(int)[:-1]
    loud = np.sqrt(np.add.reduceat(y ** 2, edges) / np.diff(np.append(edges, len(y))))
    peak = np.maximum.reduceat(y, edges)
    shape = 0.65 * loud / (np.percentile(loud, 99) or 1) + 0.35 * peak / (np.percentile(peak, 99) or 1)
    return {"duration": round(len(y) / 11025, 3),
            "peaks": [int(v) for v in np.clip(shape * 100, 0, 100)]}


def waveform(path: str | Path) -> dict:
    """{"duration", "peaks"}: how loud the track is over time, 0 to 100."""
    path = _music(path)
    s = path.stat()
    return _waveform(str(path), s.st_size, s.st_mtime_ns)


@lru_cache(maxsize=3000)
def _cover(path: str, _size: int, _mtime: int) -> str:
    try:
        art = open_media(path).art
    except Exception:  # noqa: BLE001 — a file whose tags can't be read has no cover to show
        return ""
    if not art:
        return ""
    small = subprocess.run(
        [_tool_path("ffmpeg"), "-v", "error", "-i", "pipe:0", "-frames:v", "1",
         "-vf", "scale=112:112:force_original_aspect_ratio=increase,crop=112:112", "-q:v", "4",
         "-f", "mjpeg", "pipe:1"], input=bytes(art), capture_output=True, timeout=20, **_SUBPROCESS_FLAGS).stdout
    return "data:image/jpeg;base64," + base64.b64encode(small).decode() if small else ""


def covers(paths: list) -> dict[str, str]:
    """{path: its cover, small, as an address the app can show}. "" without one."""
    def one(p: str) -> str:
        try:
            s = _music(p).stat()
            return _cover(p, s.st_size, s.st_mtime_ns), f"{s.st_size}:{s.st_mtime_ns}"
        except (OSError, ValueError, subprocess.SubprocessError):
            return "", ""
    paths = [str(p) for p in paths[:60]]
    have = _kept_covers(paths)
    todo = [p for p in paths if p not in have]
    if todo:
        with ThreadPoolExecutor(3) as pool:
            fresh = dict(zip(todo, pool.map(one, todo)))
        _keep_covers({p: c for p, c in fresh.items() if c[1]})
        have.update({p: c[0] for p, c in fresh.items()})
    return have


# covers.db: the small covers, so a big library shows them at once the next time. It can be
# deleted at any time.
_COVERS_MAX = 30000


def _covers_db():
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(CONFIG_DIR / "covers.db", timeout=5)
    con.execute("CREATE TABLE IF NOT EXISTS covers(path TEXT PRIMARY KEY, stamp TEXT, data TEXT)")
    return con


def _kept_covers(paths: list[str]) -> dict[str, str]:
    """Those read before, unless the file has changed since."""
    try:
        with closing(_covers_db()) as con:
            rows = con.execute(f"SELECT path, stamp, data FROM covers WHERE path IN ({','.join('?' * len(paths))})", paths).fetchall()
    except sqlite3.Error:
        return {}
    out = {}
    for p, stamp, data in rows:
        try:
            s = Path(p).stat()
        except OSError:
            continue
        if stamp == f"{s.st_size}:{s.st_mtime_ns}":
            out[p] = data
    return out


def _keep_covers(new: dict[str, tuple[str, str]]) -> None:
    try:
        with closing(_covers_db()) as con, con:
            con.executemany("INSERT OR REPLACE INTO covers VALUES(?,?,?)", [(p, stamp, data) for p, (data, stamp) in new.items()])
            con.execute("DELETE FROM covers WHERE rowid <= (SELECT max(rowid) FROM covers) - ?", (_COVERS_MAX,))
    except sqlite3.Error:
        pass  # they are read from the songs again


def _as_mp3(path: Path) -> bytes:
    return subprocess.run(
        [_tool_path("ffmpeg"), "-v", "error", "-i", str(path), "-map", "0:a:0",
         "-ac", "2", "-b:a", "192k", "-f", "mp3", "pipe:1"], stdin=subprocess.DEVNULL,
        capture_output=True, timeout=180, **_SUBPROCESS_FLAGS).stdout


def audio_data(path: str | Path) -> dict:
    """{"type", "base64"}: the track itself, for when the address can't be used."""
    path = _music(path)
    if path.suffix.lower() in _PLAYS and path.stat().st_size < 25_000_000:
        data, kind = path.read_bytes(), _PLAYS[path.suffix.lower()]
    else:
        data, kind = _as_mp3(path), "audio/mpeg"
    if not data:
        raise ValueError("This file has no sound that can be read.")
    return {"type": kind, "base64": base64.b64encode(data).decode()}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # standard output belongs to the app's messages
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.server.files.get(self.path.strip("/"))
        try:
            if path is None or not path.is_file():
                self.send_error(404)
            elif path.suffix.lower() in _PLAYS:
                self._file(path)
            else:
                self._converted(path)
        except (ConnectionError, TimeoutError):
            self.close_connection = True  # the player skipped ahead or closed

    def _head(self, code: int, kind: str, length: int | None, **extra) -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        for k, v in extra.items():
            self.send_header(k.replace("_", "-"), v)
        if length is None:
            self.send_header("Connection", "close")
            self.close_connection = True
        else:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def _file(self, path: Path) -> None:
        size = path.stat().st_size
        start, end = 0, size - 1
        asked = self.headers.get("Range", "")
        if asked.startswith("bytes=") and "," not in asked:
            a, _, b = asked[6:].partition("-")
            try:
                if a:
                    start, end = int(a), min(int(b), end) if b else end
                elif b:
                    start = max(0, size - int(b))
            except ValueError:
                asked = ""
                start, end = 0, size - 1
            if start > end:
                self._head(416, "text/plain", 0, Content_Range=f"bytes */{size}")
                return
        kind = _PLAYS[path.suffix.lower()]
        extra = {"Accept_Ranges": "bytes"}
        if asked:
            extra["Content_Range"] = f"bytes {start}-{end}/{size}"
        self._head(206 if asked else 200, kind, end - start + 1, **extra)
        if self.command == "HEAD":
            return
        left = end - start + 1
        while left > 0:
            # Opened per piece: Windows can't rename or tag a file that is held open.
            with open(path, "rb") as f:
                f.seek(end + 1 - left)
                data = f.read(min(_CHUNK, left))
            if not data:
                self.close_connection = True
                return
            self.wfile.write(data)
            left -= len(data)

    def _converted(self, path: Path) -> None:
        with self.server.converting:
            data = self.server.converted.get(path)
            if data is None:
                data = _as_mp3(path)
                self.server.converted = {path: data}  # one is enough: one plays at a time
        if not data:
            self.send_error(415)
            return
        start = 0
        asked = self.headers.get("Range", "")
        if asked.startswith("bytes=") and asked[6:].partition("-")[0].isdigit():
            start = min(int(asked[6:].partition("-")[0]), len(data) - 1)
        extra = {"Accept_Ranges": "bytes"}
        if asked:
            extra["Content_Range"] = f"bytes {start}-{len(data) - 1}/{len(data)}"
        self._head(206 if asked else 200, "audio/mpeg", len(data) - start, **extra)
        if self.command != "HEAD":
            self.wfile.write(data[start:])


_server: ThreadingHTTPServer | None = None
_server_lock = threading.Lock()


def play_url(path: str | Path) -> str:
    """An address the app can play this track from. It works only on this
    computer, for this track, until the app closes."""
    global _server
    path = _music(path)
    with _server_lock:
        if _server is None:
            _server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            _server.daemon_threads = True
            _server.files, _server.converted = {}, {}
            _server.converting = threading.Lock()
            threading.Thread(target=_server.serve_forever, daemon=True).start()
        key = next((k for k, p in _server.files.items() if p == path), None)
        if key is None:
            key = secrets.token_urlsafe(24)
            _server.files[key] = path
            for old in list(_server.files)[:-200]:
                del _server.files[old]
        return f"http://127.0.0.1:{_server.server_address[1]}/{key}"
