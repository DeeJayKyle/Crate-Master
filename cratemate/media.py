"""Tags of every kind of music file, video included, behind one door:
open_media(path) reads them, and works like mediafile.MediaFile.

- Most formats hold tags themselves (MP3, FLAC, M4A, MP4, MOV, WMV, WavPack...).
- MKV, WebM and AVI get theirs from FFmpeg, which copies sound and picture as they
  are into a new file. It replaces the old one only when both hold the same media.
- MPG, VOB, TS, FLV and raw AAC have no safe place for tags. Those files are never
  touched: their tags live in media_tags.db, found by what the file holds, so
  renaming or moving it keeps them. The same goes for what an AVI can't hold."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

import mediafile

from .safety import _swap_in, edited_copy
from .core import _SUBPROCESS_FLAGS, AUDIO_EXTENSIONS, CONFIG_DIR, _tool_path

VIDEO_EXTENSIONS = {".mp4", ".m4v", ".mov", ".3gp", ".3g2", ".wmv", ".asf", ".mkv", ".webm", ".avi",
                    ".mpg", ".mpeg", ".m2v", ".vob", ".ts", ".m2ts", ".mts", ".flv", ".ogv", ".divx"}
MUSIC_EXTENSIONS = AUDIO_EXTENSIONS | VIDEO_EXTENSIONS
REMUXED = {".mkv", ".mka", ".webm", ".weba", ".avi", ".divx"}
KEPT_ASIDE = {".mpg", ".mpeg", ".m2v", ".vob", ".ts", ".m2ts", ".mts", ".flv", ".ogv",
              ".aac", ".ac3", ".tta"}

# Field: its name in a Matroska file, then other names it may have there.
_NAMES = {"artist": ("ARTIST",), "title": ("TITLE",), "album": ("ALBUM",),
          "albumartist": ("ALBUM_ARTIST", "ALBUMARTIST"), "genre": ("GENRE",),
          "year": ("DATE", "DATE_RELEASED", "YEAR"), "comments": ("COMMENT", "DESCRIPTION"),
          "bpm": ("BPM", "TBPM"), "initial_key": ("INITIALKEY", "INITIAL_KEY", "KEY"),
          "mood": ("MOOD",), "lufs": ("LUFS",), "rg_track_gain": ("REPLAYGAIN_TRACK_GAIN",),
          "rg_track_peak": ("REPLAYGAIN_TRACK_PEAK",), "cratemate": ("CRATEMATE",),
          "serato_markers": ("SERATO_MARKERS_V2",)}  # hot cues, in an MKV or WebM
_NUMBERS = {"bpm", "rg_track_gain", "rg_track_peak"}
_AVI = {"artist", "title", "album", "genre", "year", "comments"}  # all that fits in one
_lock = threading.Lock()


# mediafile has no mood of its own.
if "mood" not in vars(mediafile.MediaFile):
    mediafile.MediaFile.add_field("mood", mediafile.MediaField(
        mediafile.MP3StorageStyle("TMOO"), mediafile.MP4StorageStyle("----:com.apple.iTunes:MOOD"),
        mediafile.StorageStyle("MOOD"), mediafile.ASFStorageStyle("WM/Mood")))


# The mark of a song CrateMate has tagged, so that it isn't looked up again. It is in the file: it
# goes with it when it is renamed, moved or copied to another PC, and an undo takes it out.
if "cratemate" not in vars(mediafile.MediaFile):
    mediafile.MediaFile.add_field("cratemate", mediafile.MediaField(
        mediafile.MP3DescStorageStyle("CRATEMATE"), mediafile.MP4StorageStyle("----:com.apple.iTunes:CRATEMATE"),
        mediafile.StorageStyle("CRATEMATE"), mediafile.ASFStorageStyle("CrateMate/Tagged")))


def _bad(path: Path, why: str) -> Exception:
    return mediafile.UnreadableFileError(str(path), why)


def _run(tool: str, *args, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run([_tool_path(tool), "-v", "error", *map(str, args)], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=timeout, **_SUBPROCESS_FLAGS)


def _probe(path: Path) -> dict | None:
    """What ffprobe says about a file; None when FFmpeg isn't there."""
    try:
        r = _run("ffprobe", "-show_format", "-show_streams", "-of", "json", path, timeout=60)
    except FileNotFoundError:
        return None
    except (OSError, subprocess.TimeoutExpired) as e:
        raise _bad(path, f"couldn't be read: {e}") from None
    try:
        info = json.loads(r.stdout or b"{}")
    except ValueError:
        info = {}
    if r.returncode or not info.get("streams"):
        raise _bad(path, "no sound or picture found in it")
    return info


# ── tags kept aside ──

def content_id(path: str | Path) -> str:
    """Names a file by its size and samples of its content, so a renamed, moved
    or copied file is still known. Never reads a big video whole."""
    size = os.path.getsize(path)
    h = hashlib.sha1(str(size).encode())
    with open(path, "rb") as f:
        for i in range(9):
            f.seek(max(0, size - 65536) * i // 8)
            h.update(f.read(65536))
    return h.hexdigest()


def _store(write: tuple | None = None, key: str = "") -> dict:
    db = CONFIG_DIR / "media_tags.db"
    if not write and not db.exists():
        return {}
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        con = sqlite3.connect(str(db), timeout=30)
        try:
            with con:
                con.execute("CREATE TABLE IF NOT EXISTS tags("
                            "id TEXT PRIMARY KEY, name TEXT, t INTEGER, data TEXT, art BLOB)")
                if write:
                    con.execute("INSERT OR REPLACE INTO tags VALUES(?,?,?,?,?)", write)
                    return {}
                row = con.execute("SELECT data, art FROM tags WHERE id=?", (key,)).fetchone()
        finally:
            con.close()
    if not row:
        return {}
    return {**json.loads(row[0]), **({"art": row[1] or None} if row[1] is not None else {})}


# ── one file ──

class _SafeMediaFile(mediafile.MediaFile):
    """Tags are written into a copy, which then takes the file's place."""

    def save(self, **kwargs):
        path = self.mgfile.filename
        if not path or not os.path.isfile(path):
            return super().save(**kwargs)
        thing = self.filething
        with edited_copy(path) as tmp:
            try:
                self.mgfile.filename = str(tmp)
                self.filething = thing._replace(filename=str(tmp))
                super().save(**kwargs)
            finally:
                self.mgfile.filename, self.filething = path, thing


class MediaTags:
    """The part of mediafile.MediaFile that CrateMate uses, for the other formats."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.ext = self.path.suffix.lower()
        self.type = self.ext[1:]
        self.length, self.bitrate, self._cover = 0.0, 0, None
        info = _probe(self.path)
        self._can_remux = self.ext in REMUXED and info is not None
        inside = self._take(info) if info else {}
        self._kept = _store(key=content_id(self.path))
        self._now = {**inside, **self._kept}
        self._inside = inside

    def _take(self, info: dict) -> dict:
        fmt = info.get("format", {})
        self.length = float(fmt.get("duration") or 0)
        sound = [s for s in info["streams"] if s.get("codec_type") == "audio"]
        self.bitrate = int((sound[0].get("bit_rate") if sound else 0) or
                           (0 if self.ext in VIDEO_EXTENSIONS else fmt.get("bit_rate")) or 0)
        for s in info["streams"]:
            if s.get("disposition", {}).get("attached_pic"):
                self._cover = s["index"]
                break
        tags = {k.upper(): v for k, v in fmt.get("tags", {}).items()}
        out = {}
        for field, names in _NAMES.items():
            text = next((tags[n] for n in names if tags.get(n)), "").strip()
            value = _value(field, text)
            if value is not None:
                out[field] = value
        return out

    @property
    def art(self) -> bytes | None:
        if "art" not in self._now and self._cover is not None:
            r = _run("ffmpeg", "-i", self.path, "-map", f"0:{self._cover}", "-c", "copy",
                     "-f", "image2pipe", "pipe:1", timeout=60)
            self._now["art"] = self._inside["art"] = r.stdout or None
        return self._now.get("art")

    @art.setter
    def art(self, data: bytes | None) -> None:
        self.art  # noqa: B018 — knows what's there, to see whether it changes
        self._now["art"] = bytes(data) if data else None

    def __getattr__(self, name):
        if name in _NAMES:
            return self._now.get(name)
        raise AttributeError(name)

    def __setattr__(self, name, value):
        if name in _NAMES:
            self._now[name] = _value(name, value)
        else:
            super().__setattr__(name, value)

    def __delattr__(self, name):
        setattr(self, name, None)

    def save(self) -> None:
        """Into the file as far as it can hold them; the rest is kept aside."""
        want = {f: self._now.get(f) for f in _NAMES}
        inside = dict(self._inside)
        if self._can_remux:
            fits = _AVI if self.ext in (".avi", ".divx") else set(_NAMES)
            new = {f: v for f, v in want.items() if f in fits and v != inside.get(f)}
            holds_art = self.ext in (".mkv", ".mka")
            art = holds_art and "art" in self._now and self._now["art"] != inside.get("art")
            if (new or art) and self._remux(new, art):
                was = self._now.get("art")
                again = MediaTags(self.path)
                again.art if holds_art else None  # noqa: B018 — loads it
                self._inside = inside = {k: v for k, v in again._inside.items()}
                self._cover = again._cover
                if holds_art and was is None:
                    inside.pop("art", None)
        aside = {f: v for f, v in want.items() if v != inside.get(f)}
        art = self._now.get("art")
        # An empty picture (b"") says: none, whatever the file has.
        blob = None if "art" not in self._now or art == inside.get("art") else art or b""
        if aside or blob is not None or self._kept:
            _store((content_id(self.path), self.path.name, int(time.time()),
                    json.dumps(aside), blob))
            self._kept = {**aside, **({"art": art} if blob is not None else {})}

    def _remux(self, new: dict, art: bool) -> bool:
        """A copy with the new tags takes the file's place, if FFmpeg can make one
        with exactly the same sound and picture. The file is untouched otherwise."""
        src = self.path
        tmp = src.with_name(f".__cmtmp__{os.getpid()}-{threading.get_ident()}{self.ext}")
        cover = src.with_name(tmp.name + ".img")
        if shutil.disk_usage(src.parent).free < src.stat().st_size * 1.05 + 20_000_000:
            raise OSError(f"not enough free space to write tags to {src.name}")
        args = ["-y", "-i", src, "-map", "0"]
        after = []
        if art:
            if self._cover is not None:
                args += ["-map", f"-0:{self._cover}"]
            if data := self._now["art"]:
                kind = "png" if data[:4] == b"\x89PNG" else "jpeg"
                cover.write_bytes(data)
                after = ["-attach", cover, "-metadata:s:t:0", f"mimetype=image/{kind}",
                         "-metadata:s:t:0", f"filename=cover.{kind.replace('jpeg', 'jpg')}"]
        args += ["-c", "copy", "-map_metadata", "0", *after]
        for field, value in new.items():
            text = "" if value is None else f"{value:.2f} dB" if field == "rg_track_gain" else (
                f"{value:g}" if field == "bpm" else str(value))
            name, *others = _NAMES[field]
            args += ["-metadata", f"{name}={text}"]
            for other in others:  # or an old value would show through
                args += ["-metadata", f"{other}="]
        try:
            try:
                r = _run("ffmpeg", *args, tmp)
                if r.returncode or not tmp.exists() or self._media(src) != self._media(tmp):
                    return False
                a, b = _probe(src), _probe(tmp)
                if abs(float(a["format"].get("duration") or 0) - float(b["format"].get("duration") or 0)) > 0.5:
                    return False
            except (mediafile.UnreadableFileError, subprocess.TimeoutExpired):
                return False
            shutil.copymode(src, tmp)
            with open(tmp, "r+b") as f:
                os.fsync(f.fileno())
            _swap_in(tmp, src)
            return True
        finally:
            tmp.unlink(missing_ok=True)
            cover.unlink(missing_ok=True)

    @staticmethod
    def _media(path: Path) -> list[str]:
        """A checksum of each sound, picture and subtitle stream."""
        r = _run("ffmpeg", "-i", path, "-map", "0:V?", "-map", "0:a?", "-map", "0:s?", "-c", "copy",
                 "-f", "streamhash", "-hash", "md5", "pipe:1")
        lines = r.stdout.decode("utf-8", "replace").split()
        if r.returncode or not lines:
            raise _bad(path, "couldn't be checked")
        return lines


def _value(field: str, v):
    """As mediafile gives it: a number for year, BPM and gain, else text or None."""
    if v is None or v == "":
        return None
    if field == "year":
        m = re.match(r"\s*(\d{4})", str(v))
        return int(m[1]) if m and int(m[1]) else None
    if field in _NUMBERS:
        m = re.match(r"\s*([-+]?\d+(?:\.\d+)?)", str(v))
        return float(m[1]) if m else None
    return str(v)


def open_media(path: str | Path):
    """The tags of a music file: read or set artist, title, genre, year, art...
    and save(). Raises mediafile.UnreadableFileError (or FileTypeError)."""
    ext = Path(path).suffix.lower()
    # By name, not by content: an MPG's sound looks like an MP3, and an MP3's
    # tags would damage it.
    if ext in REMUXED or ext in KEPT_ASIDE:
        return MediaTags(path)
    try:
        return _SafeMediaFile(str(path))
    except mediafile.FileTypeError:
        if ext in (".oga", ".ogg"):  # FLAC or video in an Ogg file
            return MediaTags(path)
        raise


def tags_in_file(path: str | Path) -> bool:
    """Whether this kind of file can hold its own tags."""
    return Path(path).suffix.lower() not in KEPT_ASIDE


def sound_hash(path: str | Path) -> str | None:
    """A hash of the sound alone, for video: tags don't change it, and the
    picture isn't read into memory. None when FFmpeg can't tell."""
    try:
        r = _run("ffmpeg", "-i", path, "-map", "0:a:0", "-c", "copy", "-f", "hash", "-hash", "md5", "pipe:1")
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = r.stdout.decode("ascii", "replace").strip()
    return out.lower().replace("md5=", "av-") if not r.returncode and out else None
