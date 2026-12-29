"""Reading and writing Serato's files: cues, beatgrids, crates and its library."""

import base64
import hashlib
import json
import os
import re
import struct
import sys
import threading
import time
import unicodedata
from pathlib import Path

from .core import (
    _many,
    AUDIO_EXTENSIONS, CONFIG_DIR, C_GREEN, C_RESET, C_YELLOW, IS_WINDOWS, TRASH_DIRNAME,
    _clean_path_input, _confirm, _path_key, _report,
    get_library_dir, load_config, save_config,
)
from .safety import _write_atomic, save_tags, serato_job_count, serato_running
from .media import open_media
from .undo import restore_tags, tag_snapshot
from .db import _library_follow, _music_files

# ── Serato tags in music files ──
#
# Serato keeps hot cues and loops in "Serato Markers2" and the beatgrid in
# "Serato BeatGrid": GEOB frames in MP3, base64 comments in FLAC, base64 atoms in MP4
# and M4A. The layout is community documented (Mixxx, serato-tags); entries we don't know are kept.
#
# Serato can't open MKV and WebM. Cues are kept in them the way FLAC does it, for
# CrateMate itself, and go along when the video is turned into an MP4.

_MP4 = {".mp4", ".m4a", ".m4v", ".mov"}
NOT_IN_SERATO = {".mkv", ".webm"}
SERATO_CUE_EXTENSIONS = {".mp3", ".flac"} | _MP4 | NOT_IN_SERATO
_SERATO_TAGS = {"Serato Markers2": "SERATO_MARKERS_V2", "Serato BeatGrid": "SERATO_BEATGRID"}
_SERATO_OLD_MARKERS = "Serato Markers_"  # MP3 and MP4: a second copy of cues 1–5 and the loops
_SERATO_ATOMS = {"Serato Markers2": "----:com.serato.dj:markersv2", "Serato BeatGrid": "----:com.serato.dj:beatgrid",
                 _SERATO_OLD_MARKERS: "----:com.serato.dj:markers"}


def _b64_loose(text: str) -> bytes:
    """Serato leaves base64 padding off, sometimes with one stray character."""
    t = re.sub(r"[^A-Za-z0-9+/]", "", text)
    if len(t) % 4 == 1:
        t = t[:-1]
    return base64.b64decode(t + "=" * (-len(t) % 4))


def _b64_lines(data: bytes) -> bytes:
    t = base64.b64encode(data).rstrip(b"=")
    return b"\n".join(t[i:i + 72] for i in range(0, len(t), 72))


def parse_serato_markers2(payload: bytes) -> list[tuple[str, bytes]]:
    """The (name, data) entries of a Serato Markers2 tag."""
    if payload[:2] != b"\x01\x01":
        raise ValueError("not a Serato Markers2 tag")
    body = _b64_loose(payload[2:].split(b"\0", 1)[0].decode("ascii", "ignore"))
    if not body:
        return []
    if body[:2] != b"\x01\x01":
        raise ValueError("damaged Serato Markers2 tag")
    out, i = [], 2
    while i < len(body) and body[i]:
        end = body.find(b"\0", i)
        if end < 0 or end + 5 > len(body):
            raise ValueError("damaged Serato Markers2 tag")
        size = int.from_bytes(body[end + 1:end + 5], "big")
        data = body[end + 5:end + 5 + size]
        if len(data) != size:
            raise ValueError("damaged Serato Markers2 tag")
        out.append((body[i:end].decode("ascii", "replace"), data))
        i = end + 5 + size
    return out


def encode_serato_markers2(entries: list[tuple[str, bytes]]) -> bytes:
    body = b"\x01\x01" + b"".join(
        n.encode("ascii") + b"\0" + len(d).to_bytes(4, "big") + d for n, d in entries) + b"\0"
    return (b"\x01\x01" + _b64_lines(body)).ljust(469, b"\0") + b"\0"


def _cue_entry(cue: dict) -> tuple[str, bytes]:
    return "CUE", (bytes([0, cue["slot"] - 1]) + round(cue["sec"] * 1000).to_bytes(4, "big")
                   + b"\0" + bytes.fromhex(cue["color"].lstrip("#")) + b"\0\0"
                   + cue["name"].encode("utf-8") + b"\0")


def serato_cues_from(entries: list[tuple[str, bytes]]) -> list[dict]:
    out = {}
    for name, d in entries:
        if name == "CUE" and len(d) >= 12:
            out.setdefault(d[1] + 1, {
                "slot": d[1] + 1, "sec": int.from_bytes(d[2:6], "big") / 1000,
                "color": "#" + d[7:10].hex().upper(),
                "name": d[12:].split(b"\0", 1)[0].decode("utf-8", "replace")})
    return [out[k] for k in sorted(out)]


def _loop_entry(loop: dict) -> tuple[str, bytes]:
    return "LOOP", (bytes([0, loop["slot"] - 1]) + round(loop["sec"] * 1000).to_bytes(4, "big")
                    + round(loop["end"] * 1000).to_bytes(4, "big") + b"\xff" * 4 + b"\0"
                    + bytes.fromhex(loop["color"].lstrip("#")) + b"\0\0" + loop["name"].encode("utf-8") + b"\0")


def serato_loops_from(entries: list[tuple[str, bytes]]) -> list[dict]:
    out = [{"slot": d[1] + 1, "sec": int.from_bytes(d[2:6], "big") / 1000, "end": int.from_bytes(d[6:10], "big") / 1000,
            "color": "#" + d[15:18].hex().upper(), "name": d[20:].split(b"\0", 1)[0].decode("utf-8", "replace")}
           for name, d in entries if name == "LOOP" and len(d) >= 21]
    return sorted(out, key=lambda x: x["slot"])


def parse_serato_beatgrid(payload: bytes) -> list[tuple[float, float]]:
    """[(position, beats to next marker or, for the last one, BPM)]"""
    if payload[:2] != b"\x01\x00" or len(payload) < 6:
        raise ValueError("not a Serato BeatGrid tag")
    count = int.from_bytes(payload[2:6], "big")
    out = []
    for i in range(count):
        chunk = payload[6 + i * 8:14 + i * 8]
        if len(chunk) != 8:
            raise ValueError("damaged Serato BeatGrid tag")
        out.append(struct.unpack(">ff" if i == count - 1 else ">fI", chunk))
    return out


def _markers1_with_cues(payload: bytes, cues: list[dict], loops: list[dict] | None = None) -> bytes:
    """The older MP3 tag with its five cue entries replaced, and its loops when there are
    any given. Serato reads both tags, so leaving old cues here would bring them back."""
    if payload[:2] != b"\x02\x05" or len(payload) < 6 + 22 * 5:
        raise ValueError("unknown Serato Markers_ tag")

    def s32(v):  # 24 bits spread over four 7-bit bytes
        return bytes([(v >> 21) & 0x7F, (v >> 14) & 0x7F, (v >> 7) & 0x7F, v & 0x7F])

    none = b"\x7f" * 4
    by_slot = {c["slot"]: c for c in cues}
    rows = b""
    for slot in range(1, 6):
        c = by_slot.get(slot)
        fixed = b"\x7f" + none + b"\x00" + b"\x7f" * 5
        if c:
            rows += (b"\0" + s32(round(c["sec"] * 1000)) + fixed
                     + s32(int(c["color"].lstrip("#"), 16)) + b"\x01\0")
        else:
            rows += b"\x7f" + none + fixed + b"\0" * 4 + b"\0\0"
    out = payload[:6] + rows + payload[6 + 22 * 5:]
    for x in loops or []:
        at = 6 + 22 * (4 + x["slot"])
        if x["slot"] <= 9 and len(out) >= at + 22:
            out = out[:at] + (b"\0" + s32(round(x["sec"] * 1000)) + b"\0" + s32(round(x["end"] * 1000)) + b"\0"
                              + b"\x7f" * 5 + s32(int(x["color"].lstrip("#"), 16)) + b"\x03\0") + out[at + 22:]
    return out


def _markers1_mp4(old: bytes | None, entries: list[tuple[str, bytes]]) -> bytes:
    """The older tag of an MP4, made from the entries of the newer one. Without it Serato
    doesn't show the first five cues and the loops of an MP4."""
    none, size = b"\xff" * 4, 19
    if not old or old[:6] != b"\x02\x05\0\0\0\x0e" or len(old) < 6 + size * 14 + 4:
        old = b"\x02\x05\0\0\0\x0e" + b"".join(
            none * 2 + b"\0" + none + b"\0" * 4 + (b"\0" if i < 5 else b"\x03") + b"\0" for i in range(14)) + b"\0\xff\xff\xff"
    rows = [old[6 + size * i:6 + size * (i + 1)] for i in range(14)]
    cues, loops = [d for n, d in entries if n == "CUE"], [d for n, d in entries if n == "LOOP"]
    rows[:5] = [none * 2 + b"\0" + none + b"\0" * 6] * 5
    for d in cues:
        if d[1] < 5:
            rows[d[1]] = d[2:6] + none + b"\0" + none + b"\0" + d[7:10] + b"\x01\0"
    if loops:
        rows[5:] = [none * 2 + b"\0" + none + b"\0" * 4 + b"\x03\0"] * 9
    for d in loops:
        if d[1] < 9:
            rows[5 + d[1]] = d[2:10] + b"\0" + none + b"\0" + d[15:18] + b"\x03" + d[19:20]
    color = next((d[1:4] for n, d in entries if n == "COLOR"), old[-3:])
    return old[:6] + b"".join(rows) + b"\0" + color


# The older MP3 tag with nothing in it, as Serato leaves it in a song it has analysed.
_MARKERS1_EMPTY = (b"\x02\x05\0\0\0\x0e" + b"".join(
    (b"\x7f" * 10 + b"\0" + b"\x7f" * 5 + b"\0" * 4 + (b"\0" if i < 5 else b"\x03") + b"\0") for i in range(14))
    + b"\x07\x7f\x7f\x7f")


def older_cues_match(filepath: str | Path) -> bool:
    """Whether the older tag of an MP3 says the same as the newer one. Serato takes the first
    five cues from the older one, so without it they may not show."""
    if Path(filepath).suffix.lower() != ".mp3":
        return True
    tags = _RawTags(Path(filepath))
    raw, old = tags.get("Serato Markers2"), tags.get(_SERATO_OLD_MARKERS)
    return not raw or bool(old) and _markers1_with_cues(old, serato_cues_from(parse_serato_markers2(raw))) == old


def _markers1_has_cues(payload: bytes) -> bool:
    return payload[:2] == b"\x02\x05" and any(
        len(e := payload[6 + 22 * i:28 + 22 * i]) == 22 and e[0] == 0 and e[20] == 1
        for i in range(5))


_MP4_COMMENT = "\xa9cmt"


class _RawTags:
    """Tags at byte level: Serato data and comments are read and
    written without touching anything else (mediafile can't store GEOB). With ``mf``, an
    open media file, they go into that one, and are saved together with its other tags."""

    def __init__(self, filepath: Path, mf=None):
        self.path, self.mf = Path(filepath), mf
        ext = self.path.suffix.lower()
        self.mp3, self.mp4, self.kept = ext == ".mp3", ext in _MP4, ext in NOT_IN_SERATO
        if self.kept:
            self.mf = open_media(self.path) if mf is None else mf
        elif mf is not None:
            if mf.mgfile.tags is None:
                mf.mgfile.add_tags()
            self.tags = mf.mgfile.tags
            if hasattr(self.tags, "getall") != self.mp3 or (type(self.tags).__name__ == "MP4Tags") != self.mp4:
                raise ValueError("this file is not what its name says, so it can't hold cues")
        elif self.mp3:
            from mutagen.id3 import ID3, ID3NoHeaderError
            try:
                self.tags = ID3(str(self.path))
                self.v2 = 3 if self.tags.version[1] < 4 else 4
            except ID3NoHeaderError:
                self.tags, self.v2 = ID3(), 3
        else:
            from mutagen.flac import FLAC
            from mutagen.mp4 import MP4
            self.audio = (MP4 if self.mp4 else FLAC)(str(self.path))
            if self.audio.tags is None:
                self.audio.add_tags()
            self.tags = self.audio.tags

    def get(self, name: str) -> bytes | None:
        if self.mp3:
            for f in self.tags.getall("GEOB"):
                if f.desc == name:
                    return f.data
            return None
        values = self._texts(name)
        if not values:
            return None
        try:
            raw = _b64_loose(values[0])
            return raw.split(b"\0", 3)[3]  # mime, file name, description, data
        except (ValueError, IndexError):
            raise ValueError(f"damaged {name} tag") from None

    def _texts(self, name: str) -> list[str]:
        """What the file holds under this name, as it stands there."""
        if self.kept:
            text = self.mf.serato_markers if name == "Serato Markers2" else None
            return [text] if text else []
        if self.mp4:
            return [bytes(v).decode("ascii", "replace") for v in self.tags.get(_SERATO_ATOMS[name], [])]
        return self.tags.get(_SERATO_TAGS.get(name, ""), [])

    def _set_texts(self, name: str, texts: list[str]) -> None:
        if self.kept:
            self.mf.serato_markers = texts[0]
        elif self.mp4:
            from mutagen.mp4 import AtomDataType, MP4FreeForm
            self.tags[_SERATO_ATOMS[name]] = [MP4FreeForm(t.encode("ascii"), AtomDataType.UTF8) for t in texts]
        else:
            self.tags[_SERATO_TAGS[name]] = texts

    def put(self, name: str, data: bytes) -> None:
        if self.mp3:
            from mutagen.id3 import GEOB
            self.drop(name)
            self.tags.add(GEOB(encoding=0, mime="application/octet-stream", filename="",
                               desc=name, data=data))
        else:
            raw = b"application/octet-stream\0\0" + name.encode() + b"\0" + data
            if self.mp4 and name == "Serato Markers2":  # the length Serato itself makes it
                raw = raw.ljust(556, b"\0")
                raw += b"\0" * ((1 - len(raw)) % 3)
            text = _b64_lines(raw).decode()
            if self.mp4 and len(raw) % 3 == 0:
                text += "A"  # as Serato does
            self._set_texts(name, [text.replace("\n", "") if self.kept else text])

    def drop(self, name: str) -> None:
        if self.mp3:
            for k in [k for k, f in self.tags.items()
                      if k.startswith("GEOB") and f.desc == name]:
                del self.tags[k]
        elif self.kept:
            if name == "Serato Markers2":
                self.mf.serato_markers = None
        elif self.mp4:
            self.tags.pop(_SERATO_ATOMS[name], None)
        elif _SERATO_TAGS[name] in self.tags:
            del self.tags[_SERATO_TAGS[name]]

    # comments --------------------------------------------------------------
    def comments(self) -> list:
        """Every comment, as JSON-safe data for undo."""
        if self.mp3:
            return [[f.lang, f.desc, int(f.encoding), list(f.text)]
                    for f in self.tags.getall("COMM")]
        if self.mp4:
            return [[_MP4_COMMENT, list(self.tags[_MP4_COMMENT])]] if _MP4_COMMENT in self.tags else []
        return [[k, list(self.tags[k])] for k in ("comment", "description") if k in self.tags]

    def comment(self) -> str:
        if self.mp3:
            return next((str(f.text[0]) for f in self.tags.getall("COMM")
                         if not f.desc and f.text), "")
        if self.mp4:
            return next(iter(self.tags.get(_MP4_COMMENT) or []), "")
        return next((self.tags[k][0] for k in ("comment", "description")
                     if self.tags.get(k)), "")

    def set_comment(self, text: str) -> None:
        if self.mp3:
            from mutagen.id3 import COMM
            own = [f for f in self.tags.getall("COMM") if not f.desc]
            if own:
                for f in own[:1]:
                    f.encoding, f.text = 1, [text]
            else:
                self.tags.add(COMM(encoding=1, lang="eng", desc="", text=[text]))
        elif self.mp4:
            self.tags[_MP4_COMMENT] = [text]
        else:
            # Some programs store the same note as "description" too.
            both = self.tags.get("description") == [self.comment()]
            self.tags["comment"] = [text]
            if both:
                self.tags["description"] = [text]

    def snapshot(self, *what: str) -> dict:
        """An undo action that puts these tags back exactly."""
        action: dict = {"type": "auto_cues", "path": str(self.path)}
        serato = {}
        for name in what:
            if name == "comments":
                action["comments"] = self.comments()
            elif self.mp3:
                raw = self.get(name)
                serato[name] = base64.b64encode(raw).decode() if raw is not None else None
            elif name in (_SERATO_ATOMS if self.mp4 else _SERATO_TAGS):
                serato[name] = self._texts(name) or None
        if serato:
            action["serato"] = serato
        return action

    def restore(self, action: dict) -> None:
        for name, value in action.get("serato", {}).items():
            self.drop(name)
            if value is None:
                continue
            if self.mp3:
                self.put(name, base64.b64decode(value))
            else:
                self._set_texts(name, value)
        if "comments" in action:
            if self.mp3:
                from mutagen.id3 import COMM
                self.tags.delall("COMM")
                for lang, desc, enc, text in action["comments"]:
                    self.tags.add(COMM(encoding=enc, lang=lang, desc=desc, text=text))
            else:
                for k in (_MP4_COMMENT,) if self.mp4 else ("comment", "description"):
                    if k in self.tags:
                        del self.tags[k]
                for k, text in action["comments"]:
                    self.tags[k] = text

    def save(self) -> None:
        if self.mf is not None:
            self.mf.save()
        elif self.mp3:
            save_tags(self.tags, self.path, v2_version=self.v2)
        else:
            save_tags(self.audio, self.path)


def read_serato_cues(filepath: str | Path) -> list[dict]:
    """Hot cues Serato stored in a file ([] when it has none)."""
    return read_serato_marks(filepath)[0]


def read_serato_marks(filepath: str | Path) -> tuple[list[dict], list[dict]]:
    """The hot cues and the loops of a file."""
    if Path(filepath).suffix.lower() not in SERATO_CUE_EXTENSIONS:
        return [], []
    raw = _RawTags(Path(filepath)).get("Serato Markers2")
    entries = parse_serato_markers2(raw) if raw else []
    return serato_cues_from(entries), serato_loops_from(entries)


def write_serato_cues(filepath: str | Path, cues: list[dict], overwrite: bool = False) -> tuple[str, dict | None]:
    """Write hot cues, and nothing else. Returns (status, undo action), see save_track()."""
    return save_track(filepath, cues=cues, overwrite=overwrite)


def save_track(filepath: str | Path, changes: dict | None = None, cues: list[dict] | None = None,
               comment: str = "", overwrite: bool = False, loops: list[dict] | None = None) -> tuple[str, dict | None]:
    """Everything there is for one track in a single save: tags ({field: value}), hot cues
    and the energy comment. The file is written once, or not at all when nothing changes.

    Returns (what became of the cues, one undo action for all of it). The cues are "written",
    "kept" when the file has some of its own and ``overwrite`` is off, or "none". ``loops``
    replace the file's own; without them they stay, as the track colour and the beatgrid
    always do: the grid is Serato's to make."""
    path = Path(filepath)
    raw_ok = path.suffix.lower() in SERATO_CUE_EXTENSIONS
    raw_comment = raw_ok and path.suffix.lower() not in NOT_IN_SERATO
    changes, action, status, wanted = dict(changes or {}), {}, "none", None
    mf = open_media(path) if changes or not raw_comment else None
    tags = _RawTags(path, mf) if raw_ok and (cues is not None or loops or comment) else None
    if tags and (cues is not None or loops):
        status, wanted, action = _put_cues(tags, cues, overwrite, loops)
    if comment and raw_comment:
        new = merge_energy_comment(tags.comment(), comment)
        if new != tags.comment():
            action = {**action, **tags.snapshot("comments")}
            tags.set_comment(new)
    elif comment:
        changes["comments"] = merge_energy_comment(mf.comments or "", comment)
    changes = {f: v for f, v in changes.items() if getattr(mf, f, None) != v}
    if changes:
        action = {"type": "tags", "path": str(path), **action, **tag_snapshot(mf, fields=tuple(changes))}
        for f, v in changes.items():
            setattr(mf, f, v)
    if not action:
        return status, None
    (mf or tags).save()
    if wanted is not None:
        saved = _RawTags(path).get("Serato Markers2")
        if not saved or [e for e in parse_serato_markers2(saved) if e[0] in ("CUE", "LOOP")] != wanted:
            _undo_auto_cues(action)
            raise ValueError("the cues didn't read back correctly, so the file is as it was before")
    return status, action


def split_action(action: dict) -> tuple[dict | None, dict | None]:
    """One save's undo action as two: the tags, and the cues with the comment. So either can be
    taken back without the other."""
    tags = {f: v for f, v in action.get("tags", {}).items() if f != "comments"}
    rest = {k: v for k, v in action.items() if k in ("serato", "comments")}
    if "comments" in action.get("tags", {}):  # a format that holds no cues
        rest["tags"] = {"comments": action["tags"]["comments"]}
    path = action["path"]
    return ({"type": "tags", "path": path, "tags": tags} if tags else None,
            {"type": "auto_cues" if len(rest) > ("tags" in rest) else "tags", "path": path, **rest} if rest else None)


def _put_cues(tags: _RawTags, cues: list[dict] | None, overwrite: bool,
              loops: list[dict] | None = None) -> tuple[str, list | None, dict]:
    """Set the cues, not saved yet: (status, the entries to find there afterwards, undo action)."""
    raw = tags.get("Serato Markers2")
    old = tags.get(_SERATO_OLD_MARKERS) if tags.mp3 else None
    entries = parse_serato_markers2(raw) if raw else []
    if not overwrite and (serato_cues_from(entries) or (old and _markers1_has_cues(old))):
        return "kept", None, {}
    if not cues and not loops:
        return "none", None, {}
    action = tags.snapshot("Serato Markers2", _SERATO_OLD_MARKERS)
    if not entries:
        entries = [("COLOR", b"\0\xff\xff\xff"), ("BPMLOCK", b"\0")]
    rest = [e for e in entries if e[0] not in ("CUE", "LOOP")]
    at = 1 if rest and rest[0][0] == "COLOR" else 0
    wanted = [_cue_entry(c) for c in cues] if cues else [e for e in entries if e[0] == "CUE"]
    wanted += [_loop_entry(x) for x in loops] if loops else [e for e in entries if e[0] == "LOOP"]
    entries = rest[:at] + wanted + rest[at:]
    tags.put("Serato Markers2", encode_serato_markers2(entries))
    if tags.mp4:
        tags.put(_SERATO_OLD_MARKERS, _markers1_mp4(tags.get(_SERATO_OLD_MARKERS), entries))
    elif tags.mp3:
        tags.put(_SERATO_OLD_MARKERS, _markers1_with_cues(old or _MARKERS1_EMPTY, serato_cues_from(entries),
                                                          loops or (None if old else serato_loops_from(entries))))
    return "written", wanted, action


def copy_serato_cues(src: Path, dest: Path, mf) -> None:
    """Every cue, loop and colour of one file into ``mf``, another one that is open and not saved yet."""
    raw = _RawTags(src).get("Serato Markers2")
    if raw:
        tags, entries = _RawTags(dest, mf), parse_serato_markers2(raw)
        tags.put("Serato Markers2", encode_serato_markers2(entries))
        if tags.mp4:
            tags.put(_SERATO_OLD_MARKERS, _markers1_mp4(None, entries))


# ── energy comment ──

_ENERGY_COMMENT = re.compile(
    r"\[E(?:10|[1-9])\] \[(?:Vocal|Inst|Instrumental)\] \[\d+B Intro\](?: \[-?\d+(?:\.\d+)? LUFS\])?(?: [^\s\[\]]*→[^\s\[\]]*)?")


def energy_comment(track: dict) -> str:
    """"[E8] [Vocal] [16B Intro] [-8 LUFS] Intro→Verse→Drop→Outro"""
    flow = "→".join(s["label"].replace(" ", "-") for s in track["sections"] if s["label"] != "Trim")
    text = f"[E{track['peak_energy']}] [{track['vocal_tag']}] [{track['intro_bars']}B Intro]"
    if track.get("lufs") is not None:
        text += f" [{track['lufs']:.0f} LUFS]"
    return text + (f" {flow}" if "→" in flow else "")


def merge_energy_comment(existing: str, block: str) -> str:
    """Put CrateMate's block into a comment, keeping everything else in it."""
    existing = existing or ""
    if _ENERGY_COMMENT.search(existing):
        return _ENERGY_COMMENT.sub(lambda m: block, existing, count=1)
    return f"{existing.rstrip()} {block}" if existing.strip() else block


def write_energy_comment(filepath: str | Path, block: str) -> dict | None:
    """Update the comment tag. Returns an undo action, or None if unchanged."""
    return save_track(filepath, comment=block)[1]


def _undo_auto_cues(a: dict) -> str | None:
    path = Path(a["path"])
    if not path.exists():
        return f"Not found: {path.name}"
    mf = open_media(path) if a.get("tags") else None
    if mf:
        restore_tags(mf, a["tags"])
    tags = _RawTags(path, mf)
    tags.restore(a)
    tags.save()
    return None


# ── Serato crates ──
#
# _Serato_/Subcrates/*.crate: one file per crate, "Parent%%Child.crate" for a
# subcrate. A file is a list of chunks (4-letter tag, big-endian length, data);
# each track is an "otrk" holding a "ptrk" with its path from the drive's root.

SERATO_BACKUPS_KEPT = 20
_CRATE_HEADER_TEXT = "1.0/Serato ScratchLive Crate"


def _drive_root(path: Path) -> Path:
    """The root Serato's paths start from: the drive (on macOS, the volume)."""
    path = Path(os.path.abspath(path))
    if sys.platform == "darwin" and path.parts[:2] == ("/", "Volumes") and len(path.parts) > 2:
        return Path(*path.parts[:3])
    if path.parts[1:2] and path.parts[1] in ("media", "mnt", "run") and not IS_WINDOWS:
        for p in [*reversed(path.parents), path]:  # Linux: where the drive is mounted
            if len(p.parts) > 2 and os.path.ismount(p):
                return p
    return Path(path.anchor)


def find_serato_dirs(near: str | Path | None = None) -> list[Path]:
    """_Serato_ folders: the one chosen in the config (else the Music folder's and
    the one at the top of the library's drive), then every other drive's."""
    custom = load_config().get("serato_dir")
    drives = [d / "_Serato_" for d in mounted_drives()]
    if custom:
        if not Path(custom).is_dir():
            return []
        home = _drive_root(Path(custom))
        look = [Path(custom), *(d for d in drives if _drive_root(d) != home)]
    else:
        roots = [near] if near else []
        roots += load_config().get("music_dirs") or []
        look = [_drive_root(Path(r)) / "_Serato_" for r in roots] + \
            [Path.home() / "Music" / "_Serato_", *drives]
    found: list[Path] = []
    for c in look:
        try:
            if c.is_dir() and not any(c.samefile(f) for f in found):
                found.append(c)
        except OSError:
            pass
    return found


def _serato_chunks(data: bytes) -> list[tuple[str, bytes]]:
    out, i = [], 0
    while i < len(data):
        size = int.from_bytes(data[i + 4:i + 8], "big")
        if i + 8 + size > len(data):
            raise ValueError("damaged Serato crate")
        out.append((data[i:i + 4].decode("latin-1"), data[i + 8:i + 8 + size]))
        i += 8 + size
    return out


def _serato_chunk(tag: str, data: bytes) -> bytes:
    return tag.encode("latin-1") + len(data).to_bytes(4, "big") + data


def parse_serato_crate(data: bytes) -> list[str]:
    """Track paths of a crate, as Serato stores them (from the drive's root)."""
    return [d.decode("utf-16-be").rstrip("\0") for tag, body in _serato_chunks(data)
            if tag == "otrk" for t, d in _serato_chunks(body) if t == "ptrk"]


def _crate_track(path: str) -> bytes:
    return _serato_chunk("otrk", _serato_chunk("ptrk", path.encode("utf-16-be")))


def new_serato_crate(paths: list[str]) -> bytes:
    head = _serato_chunk("vrsn", _CRATE_HEADER_TEXT.encode("utf-16-be"))
    head += _serato_chunk("osrt", _serato_chunk("tvcn", "song".encode("utf-16-be"))
                          + _serato_chunk("brev", b"\0"))
    for col in ("song", "artist", "bpm", "key", "length", "genre", "comment"):
        head += _serato_chunk("ovct", _serato_chunk("tvcn", col.encode("utf-16-be"))
                              + _serato_chunk("tvcw", "0".encode("utf-16-be")))
    return head + b"".join(_crate_track(p) for p in paths)


def _serato_path(filepath: Path, serato_dir: Path) -> str | None:
    """A file's path as this _Serato_ folder stores it; None on another drive."""
    root = _drive_root(serato_dir)
    p = Path(os.path.abspath(filepath))
    if sys.platform == "darwin":  # é as one letter, however the disk spells it
        p = Path(unicodedata.normalize("NFC", str(p)))
    try:
        return p.relative_to(root).as_posix() if _drive_root(p) == root else None
    except ValueError:
        return None


def list_serato_crates(near: str | Path | None = None) -> list[dict]:
    """Every crate Serato has: [{name ("House › Deep"), file, tracks}]."""
    out = []
    for d in find_serato_dirs(near):
        for f in sorted((d / "Subcrates").glob("*.crate"), key=lambda x: x.name.lower()):
            try:
                n = len(parse_serato_crate(f.read_bytes()))
            except (OSError, ValueError):
                continue
            out.append({"name": f.stem.replace("%%", " › "), "file": str(f), "tracks": n})
    return out


def crate_files(crate: str | Path) -> list[Path]:
    """The music files a .crate lists that still exist, each once."""
    crate = Path(crate)
    root = _drive_root(crate)
    files = {}
    for p in parse_serato_crate(crate.read_bytes()):
        f = root / p
        if f.suffix.lower() in AUDIO_EXTENSIONS and f.is_file():
            files.setdefault(_path_key(p), f)
    return list(files.values())


ALL_CRATES = "all-crates"  # as a target: every Serato crate


def resolve_cue_targets(spec: str | Path, library_dir: str | Path) -> list[Path]:
    """Files meant by a folder, a track, a .crate file, a crate's name or
    "all-crates". A track in several crates is listed once."""
    if str(spec).strip().lower() == ALL_CRATES:
        crates = list_serato_crates(library_dir)
        if not crates:
            raise ValueError("No Serato crates found.")
        files: dict[str, Path] = {}
        for c in crates:
            for f in crate_files(c["file"]):
                files.setdefault(_path_key(str(f)), f)
        return list(files.values())
    p = Path(os.path.expanduser(_clean_path_input(str(spec))))
    if p.is_dir():
        return _music_files(p)
    if p.is_file():
        return crate_files(p) if p.suffix.lower() == ".crate" else [p]
    want = re.sub(r"\s*(?:%%|›|/)\s*", "%%", str(spec)).strip().lower()
    for c in list_serato_crates(library_dir):
        if Path(c["file"]).stem.lower() == want:
            return crate_files(c["file"])
    raise ValueError(f"No folder, track or Serato crate found: {spec}")


AUTO_REFRESH = "Crates kept up to date"


def backup_serato(serato_dir: Path, reason: str = "") -> Path:
    """ZIP of every crate and the library file, before anything changes."""
    import zipfile
    folder = CONFIG_DIR / "serato-backups"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest, n = folder / f"serato-{stamp}.zip", 1
    while dest.exists():
        n += 1
        dest = folder / f"serato-{stamp}-{n}.zip"
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for f in (serato_dir / "Subcrates").glob("*.crate"):
            z.write(f, f"Subcrates/{f.name}")
        if (serato_dir / "database V2").is_file():
            z.write(serato_dir / "database V2", "database V2")
        if (serato_dir / "neworder.pref").is_file():
            z.write(serato_dir / "neworder.pref", "neworder.pref")
        z.writestr("cratemate-backup.json", json.dumps(
            {"source": str(serato_dir), "at": stamp, "reason": reason}))
    if reason == AUTO_REFRESH:  # only the last of these, so they never push out others
        for b in list_serato_backups():
            if b["reason"] == reason and b["source"] == str(serato_dir) and b["file"] != dest.name:
                (folder / b["file"]).unlink(missing_ok=True)
    for old in sorted(folder.glob("serato-*.zip"),
                      key=lambda f: f.stat().st_mtime)[:-SERATO_BACKUPS_KEPT]:
        old.unlink(missing_ok=True)
    return dest


# CrateMate's own crate trees: a track is in one place of each, so when its genre,
# year, energy, BPM or mood changes it leaves the old crate. Only crates CrateMate
# made itself are ever taken from.
AXIS_ROOTS = ("Genres", "Decades", "Energy", "BPM", "Mood")
_ONE_OF = (("CrateMate%%Mix Ready%%16+ Bar Intro", "CrateMate%%Mix Ready%%Quick Drop (8B Intro)"),
           ("CrateMate%%Mix Ready%%Vocal Tracks", "CrateMate%%Mix Ready%%Instrumental"))


def mark_own_crates(changes: dict[Path, bytes | None]) -> None:
    """Remember how CrateMate left its own crates: undo can then tell a refresh by
    CrateMate from a change by you."""
    config = load_config()
    marks = {p: m for p, m in (config.get("crate_marks") or {}).items() if Path(p).is_file()}
    marks.update({str(p): hashlib.sha1(d).hexdigest() for p, d in changes.items() if d is not None})
    config["crate_marks"] = marks
    save_config(config)


def _own_crates() -> set[str]:
    return {_path_key(str(x)) for x in load_config().get("auto_crates") or []}


def _rebuild_crate(data: bytes, rels: list[str]) -> bytes:
    """A crate with exactly these tracks in this order; columns, sorting and
    whatever else it holds stay byte for byte."""
    entries, head, tail = {}, b"", b""
    for tag, body in _serato_chunks(data):
        if tag == "otrk":
            path = next((d.decode("utf-16-be") for t, d in _serato_chunks(body) if t == "ptrk"), "")
            entries.setdefault(_path_key(path), _serato_chunk(tag, body))
        elif entries:
            tail += _serato_chunk(tag, body)
        else:
            head += _serato_chunk(tag, body)
    return head + b"".join(entries.get(_path_key(r)) or _crate_track(r) for r in rels) + tail


def export_serato_crates(members: dict[str, list[Path]], library_dir: str | Path,
                         dry_run: bool = False, undo: list[dict] | None = None,
                         flow: dict | None = None, reason: str = "Fill crates") -> list[dict]:
    """Add tracks to crates ({crate name: files}). Existing tracks, order and
    columns are kept, and nothing is listed twice. Returns the plan; undo actions go
    into ``undo`` as each crate is written.

    With ``flow`` ({path key: {energy, bpm, camelot}}) CrateMate's own crates
    are put in playing order (crates.set_flow), and a track whose genre, year, energy,
    BPM or mood changed leaves the crate it no longer belongs in.
    """
    undo = undo if undo is not None else []
    dirs = find_serato_dirs(library_dir)
    if not dirs:
        raise ValueError("No _Serato_ folder found on the library's drive or in your Music folder.")
    if not dry_run and serato_running():
        raise ValueError("Close Serato DJ first: it rewrites its crates when it quits, which "
                         "would undo this. The analysis is saved, so running again is quick.")
    plan, writes, placed, own = [], [], set(), _own_crates()
    for d in dirs:
        gone = _moved_on(d, members, own) if flow is not None else {}
        for name, files in sorted(members.items()):
            target = d / "Subcrates" / f"{name}.crate"
            paths = {}
            for f in files:
                rel = _serato_path(f, d)
                if rel is not None and (name, str(f)) not in placed:
                    paths[_path_key(rel)] = rel
                    placed.add((name, str(f)))
            if not paths:
                continue
            before = target.read_bytes() if target.is_file() else None
            try:
                have = {_path_key(p) for p in parse_serato_crate(before)} if before else set()
            except ValueError:
                print(f"    {C_YELLOW}{target.name} looks damaged — left as it is{C_RESET}")
                continue
            new = [p for k, p in paths.items() if k not in have]
            plan.append({"crate": name.replace("%%", " › "), "file": str(target),
                         "added": len(new), "total": len(have) + len(new),
                         "new": before is None})
            after = None
            if flow is not None and (name.startswith("CrateMate%%") or before is None
                                     or _path_key(str(target)) in own):
                old = parse_serato_crate(before) if before else []
                stay = [r for r in old if _path_key(r) not in gone.get(name, ())]
                order = flow_order([*stay, *new], d, flow)
                if order != old:
                    after = _rebuild_crate(before or new_serato_crate([]), order)
            if new or after:
                writes.append((d, target, before, new, after))
        if flow is not None:
            for name in gone.keys() - {w[1].stem for w in writes}:
                target = d / "Subcrates" / f"{name}.crate"
                try:
                    before = target.read_bytes()
                    old = parse_serato_crate(before)
                except (OSError, ValueError):
                    continue
                stay = [r for r in old if _path_key(r) not in gone[name]]
                if len(stay) < len(old):  # an empty crate of CrateMate's goes away
                    writes.append((d, target, before, [], _rebuild_crate(before, stay) if stay else None))
                    plan.append({"crate": name.replace("%%", " › "), "file": str(target), "added": 0,
                                 "left": len(old) - len(stay), "total": len(stay), "new": False})
    other = sum(len(f) for f in members.values()) - len(placed)
    if other:
        print(f"    {C_YELLOW}{other} crate entries left out: those tracks are on a drive "
              f"without a _Serato_ folder{C_RESET}")
    if dry_run or not writes:
        return plan
    for d in {w[0] for w in writes}:
        backup_serato(d, reason)
    for d, target, before, new, after in writes:
        target.parent.mkdir(parents=True, exist_ok=True)
        data = after if after else before + b"".join(map(_crate_track, new)) if before and new else \
            new_serato_crate(new) if new else None
        undo.append({"type": "crate", "path": str(target), "added": new,
                     "before": base64.b64encode(before).decode() if before is not None else None,
                     "after": hashlib.sha1(data).hexdigest() if data is not None else None})
        if data is None:
            target.unlink()
        else:
            _write_atomic(target, data)
    made = [str(w[1]) for w in writes if w[2] is None and w[1].stem.split("%%")[0] in AXIS_ROOTS]
    if made:
        config = load_config()
        config["auto_crates"] = sorted({*(config.get("auto_crates") or []), *made})
        save_config(config)
    if flow is not None:
        mark_own_crates({w[1]: w[1].read_bytes() for w in writes if w[1].is_file()})
    for d in {w[0] for w in writes}:
        root = _drive_root(d)
        added = {_path_key(r): root / r for w in writes if w[0] == d for r in w[3]}
        try:
            sync_serato_database_v2(d, added.values(), undo, backup=False)
        except ValueError as e:
            print(f"    {C_YELLOW}Serato's library was left as it is ({e}){C_RESET}")
    return plan


def _moved_on(d: Path, members: dict[str, list[Path]], own: set[str]) -> dict[str, set[str]]:
    """{crate: path keys} of tracks that belong in another crate of a tree now."""
    gone: dict[str, set[str]] = {}
    for group in _ONE_OF:
        for name in group:
            for f in members.get(name, []):
                rel = _serato_path(f, d)
                for other in group:
                    if rel is not None and other != name:
                        gone.setdefault(other, set()).add(_path_key(rel))
    for root in AXIS_ROOTS:
        now: dict[str, set[str]] = {}
        for name, files in members.items():
            if name.startswith(root + "%%"):
                for f in files:
                    rel = _serato_path(f, d)
                    if rel is not None:
                        now.setdefault(_path_key(rel), set()).add(name)
        if now:
            for f in (d / "Subcrates").glob(f"{root}%%*.crate"):
                if _path_key(str(f)) in own:
                    gone.setdefault(f.stem, set()).update(k for k, names in now.items() if f.stem not in names)
    return gone


def _undo_crate(a: dict) -> str | None:
    """Put a crate back. If it changed since, only the tracks CrateMate added
    are taken out again; anything else is left as it is now."""
    path = Path(a["path"])
    now = path.read_bytes() if path.exists() else None
    now_is = hashlib.sha1(now).hexdigest() if now is not None else None
    same = now_is in (a["after"], (load_config().get("crate_marks") or {}).get(str(path), a["after"]))
    if a.get("trash"):
        Path(a["trash"]).unlink(missing_ok=True)
    if same:
        if a["before"] is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            _write_atomic(path, base64.b64decode(a["before"]))
        return None
    if now is None:
        return None if a["before"] is None else f"Not found: {path.name}"
    if not a.get("added"):
        return f"{path.stem.replace('%%', ' › ')} was changed since, so it was left as it is"
    gone = {_path_key(p) for p in a["added"]}
    keep = b""
    for tag, body in _serato_chunks(now):
        if tag == "otrk" and any(t == "ptrk" and _path_key(d.decode("utf-16-be")) in gone
                                 for t, d in _serato_chunks(body)):
            continue
        keep += _serato_chunk(tag, body)
    _write_atomic(path, keep)
    return None


# ── SERATO FOLLOWS CHANGES ──────────────────────────────────────────────────
#
# Every operation reports its file changes to _after_changes(). Renames, moves,
# conversions and tag edits are queued for Serato and written into its crates
# and library ("database V2") as soon as Serato DJ is closed. Only the paths
# and text fields concerned change; everything else is copied byte for byte.

SERATO_QUEUE_FILE = CONFIG_DIR / "serato_queue.json"
_SERATO_LOCK = threading.RLock()
_SERATO_DB_FIELDS = {"artist": "tart", "title": "tsng", "album": "talb", "genre": "tgen",
                     "year": "ttyr", "comments": "tcom", "grouping": "tgrp",
                     "bpm": "tbpm", "initial_key": "tkey"}


def _load_serato_queue() -> dict:
    try:
        q = json.loads(SERATO_QUEUE_FILE.read_text(encoding="utf-8"))
        return {"links": list(q["links"]), "tags": dict(q["tags"]),
                "replaced": dict(q.get("replaced", {}))}
    except (OSError, ValueError, KeyError, TypeError):
        return {"links": [], "tags": {}, "replaced": {}}


def _save_serato_queue(q: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if len(q["replaced"]) > 5000:
        q["replaced"] = dict(list(q["replaced"].items())[-5000:])
    _write_atomic(SERATO_QUEUE_FILE, json.dumps(q).encode("utf-8"))


def serato_queue_size() -> int:
    q = _load_serato_queue()
    return len(q["links"]) + len(q["tags"]) + serato_job_count()


def _change_links(actions: list[dict], undo: bool = False) -> list[tuple]:
    """What happened to each file: ("move"|"replace"|"restore", from, to) or
    ("tags", path, fields). ``actions`` in the order they were carried out."""
    out: list[tuple] = []
    for a in actions:
        t = a.get("type")
        if t in ("move", "rename"):
            src, dest = a["src"], a["dest"]
            if TRASH_DIRNAME in Path(dest).parts:
                if a.get("keeper"):
                    out.append(("restore" if undo else "replace", src, a["keeper"]))
            else:
                out.append(("move", dest, src) if undo else ("move", src, dest))
        elif t == "tags":
            fields = [f for f in a.get("tags", {}) if f in _SERATO_DB_FIELDS]
            out.append(("tags", a["path"], fields))
        elif t == "auto_cues":
            fields = [f for f in a.get("tags", {}) if f in _SERATO_DB_FIELDS]
            out.append(("tags", a["path"], fields + ["comments"] * ("comments" in a)))
    return out


def _after_changes(actions: list[dict], undo: bool = False, serato: bool = True) -> list[dict]:
    """Keep Serato and the track database in step with changed files. Never
    lets a problem there spoil the operation that made the change. Returns what it
    did to Serato, for undo. ``serato=False``: Serato is up to date already."""
    try:
        _library_follow(actions, undo)
    except Exception as e:  # noqa: BLE001
        print(f"  {C_YELLOW}The library list wasn't updated ({e}). Scan the library to fix it.{C_RESET}")
    try:
        links = [x for x in _change_links(actions, undo) if x[0] != "tags" or x[2]]
        if not serato or not links or not load_config().get("serato_follow", True) or \
                not find_serato_dirs(get_library_dir()):
            return []
        with _SERATO_LOCK:
            q = _load_serato_queue()
            for kind, path, extra in links:
                if kind == "tags":
                    q["tags"][path] = sorted({*q["tags"].get(path, []), *extra})
                    continue
                q["links"].append([kind, path, extra])
                if path in q["tags"]:
                    fields = q["tags"].pop(path)
                    if kind == "move":
                        q["tags"][extra] = fields
            _save_serato_queue(q)
        return flush_serato_queue().get("patches") or []
    except Exception as e:  # noqa: BLE001
        print(f"  {C_YELLOW}Serato wasn't updated: {e}{C_RESET}")
    return []


def _relink_chunks(chunks: list, tag: str, ops: list, record: dict, where: str,
                   may_remove: bool) -> tuple[list, int]:
    """Apply path changes to the tracks of a crate (tag "ptrk") or of Serato's
    library ("pfil"). ``record`` remembers replaced tracks so undo can put
    them back where they were."""
    rows: list = []
    index: dict[str, list[int]] = {}
    for name, body in chunks:
        path = None
        if name == "otrk":
            path = next((d.decode("utf-16-be").rstrip("\0") for t, d in _serato_chunks(body)
                         if t == tag), None)
        if path is not None:
            index.setdefault(_path_key(path), []).append(len(rows))
        rows.append([name, body, path, False])
    changed = 0

    def point(i: int, new: str) -> None:
        nonlocal changed
        rows[i][2], rows[i][3] = new, True
        index.setdefault(_path_key(new), []).append(i)
        changed += 1

    extra: list[tuple[int, str]] = []
    for kind, old, new in ops:
        a, b = _path_key(old), _path_key(new)
        if kind == "restore":
            how = record.get(a, {}).pop(where, None)
            if not how:
                continue
            if how[0] == "renamed" and index.get(b):
                point(index[b].pop(0), old)
            elif how[0] == "both":
                extra.append((how[1], old))
                changed += 1
            continue
        hits = index.pop(a, [])
        if a == b:  # only the case changed
            for i in hits:
                point(i, new)
            continue
        for i in hits:
            if index.get(b):
                if may_remove:
                    if kind == "replace":
                        record.setdefault(a, {})[where] = ["both", i]
                    rows[i] = None
                    changed += 1
            else:
                if kind == "replace":
                    record.setdefault(a, {})[where] = ["renamed"]
                point(i, new)
    out = []
    for row in rows:
        if row is None:
            continue
        name, body, path, dirty = row
        if dirty:
            body = b"".join(_serato_chunk(t, path.encode("utf-16-be") if t == tag else d)
                            for t, d in _serato_chunks(body))
        out.append((name, body))
    for at, path in sorted(extra):
        out.insert(min(at, len(out)), ("otrk", _serato_chunk(tag, path.encode("utf-16-be"))))
    return out, changed


def _update_db_fields(chunks: list, edits: dict[str, dict[str, str]]) -> tuple[list, int]:
    """Set text fields of tracks already in Serato's library. BPM and key are
    only filled in: Serato's own analysis always wins."""
    out, changed = [], 0
    for name, body in chunks:
        if name != "otrk":
            out.append((name, body))
            continue
        inner = _serato_chunks(body)
        path = next((d.decode("utf-16-be").rstrip("\0") for t, d in inner if t == "pfil"), "")
        want = dict(edits.get(_path_key(path)) or {})
        if want:
            have = {t: d.decode("utf-16-be", "replace").rstrip("\0") for t, d in inner
                    if t in want}
            want = {t: v for t, v in want.items() if have.get(t, "") != v
                    and not (t in ("tbpm", "tkey") and have.get(t))}
        if want:
            changed += 1
            new = [(t, want.pop(t).encode("utf-16-be") if t in want else d) for t, d in inner]
            new += [(t, v.encode("utf-16-be")) for t, v in want.items() if v]
            body = b"".join(_serato_chunk(t, d) for t, d in new)
        out.append((name, body))
    return out, changed


def flush_serato_queue(quiet: bool = False) -> dict:
    """Write waiting changes into Serato. Returns {"waiting": n} while Serato
    DJ is open, else what was updated."""
    with _SERATO_LOCK:
        q = _load_serato_queue()
        waiting = len(q["links"]) + len(q["tags"])
        if not waiting:
            return {"waiting": 0}
        dirs = find_serato_dirs(get_library_dir())
        if not dirs:
            return {"waiting": waiting}
        if serato_running():
            if not quiet:
                print(f"  {C_YELLOW}Serato DJ is open: {_many(waiting, 'change')} will reach it "
                      f"after you close it.{C_RESET}")
                _report("serato_follow", waiting=waiting, crates=0, tracks=0)
            return {"waiting": waiting}
        values: dict[str, dict[str, str]] = {}
        for path, fields in q["tags"].items():
            try:
                mf = open_media(path)
            except Exception:  # noqa: BLE001 — gone or unreadable: nothing to tell Serato
                continue
            values[path] = {_SERATO_DB_FIELDS[f]: _field_text(getattr(mf, f, None))
                            for f in fields if f in _SERATO_DB_FIELDS}
        crates = tracks = 0
        patches: list[dict] = []
        touched = [new for kind, _, new in q["links"] if kind == "move"] + list(q["tags"])
        for d in dirs:
            ops = []
            for kind, old, new in q["links"]:
                a, b = _serato_path(Path(old), d), _serato_path(Path(new), d)
                if a and b:
                    ops.append((kind, a, b))
            edits = {_path_key(rel): v for p, v in values.items()
                     if (rel := _serato_path(Path(p), d))}
            writes = []
            for f in sorted((d / "Subcrates").glob("*.crate")) if ops else []:
                try:
                    chunks = _serato_chunks(f.read_bytes())
                    new, n = _relink_chunks(chunks, "ptrk", ops, q["replaced"], str(f), True)
                except (OSError, ValueError) as e:
                    print(f"  {C_YELLOW}{f.name} left as it is ({e}){C_RESET}")
                    continue
                if n:
                    writes.append((f, new))
                    crates += 1
            db = d / "database V2"
            if db.is_file():
                try:
                    chunks = _serato_chunks(db.read_bytes())
                    new, n1 = _relink_chunks(chunks, "pfil", ops, q["replaced"], str(db), False)
                    new, n2 = _update_db_fields(new, edits)
                    data, n = updated_database(b"".join(_serato_chunk(t, b) for t, b in new), d,
                                               [f for f in touched if Path(f).is_file()])
                    if n1 or n2 or n["added"] or n["cleared"]:
                        writes.append((db, _serato_chunks(data)))
                        tracks += max(n1, n2, n["cleared"]) + n["added"]
                except ValueError as e:
                    print(f"  {C_YELLOW}Serato's library was left as it is ({e}){C_RESET}")
            if writes:
                backup_serato(d, "Before files were followed")
                for f, chunks in writes:
                    data = b"".join(_serato_chunk(t, b) for t, b in chunks)
                    _serato_chunks(data)  # must read back cleanly
                    patches.append(serato_patch(f, f.read_bytes(), data))
                    _write_atomic(f, data)
        q["links"], q["tags"] = [], {}
        _save_serato_queue(q)
        if (crates or tracks) and not quiet:
            print(f"  {C_GREEN}Serato updated: {_many(crates, 'crate')}, {_many(tracks, 'song')}{C_RESET}")
        _report("serato_follow", waiting=0, crates=crates, tracks=tracks)
        return {"waiting": 0, "crates": crates, "tracks": tracks, "patches": patches}


def _field_text(v) -> str:
    if v is None:
        return ""
    return f"{v:g}" if isinstance(v, float) else str(v)


def read_serato_database(serato_dir: Path) -> dict[str, dict[str, str]]:
    """{path key: {field: text}} of Serato's library ({} when unreadable)."""
    out = {}
    names = {v: k for k, v in _SERATO_DB_FIELDS.items()}
    try:
        for name, body in _serato_chunks((Path(serato_dir) / "database V2").read_bytes()):
            if name != "otrk":
                continue
            row, path = {}, ""
            for t, d in _serato_chunks(body):
                if t == "pfil":
                    path = d.decode("utf-16-be", "replace").rstrip("\0")
                elif t in names:
                    row[names[t]] = d.decode("utf-16-be", "replace").rstrip("\0")
            out[_path_key(path)] = row
    except (OSError, ValueError):
        return {}
    return out


# ── backups ──

def list_serato_backups() -> list[dict]:
    """Backups CrateMate made before changes, and your own Gig Snapshots, newest first."""
    import zipfile
    out = []
    for f in sorted([*(CONFIG_DIR / "serato-backups").glob("serato-*.zip"),
                     *(CONFIG_DIR / "gig-backups").glob("gig-*.zip")],
                    key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            with zipfile.ZipFile(f) as z:
                info = json.loads(z.read("cratemate-backup.json"))
                names = z.namelist()
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            continue
        out.append({"file": f.name, "at": info.get("at", ""), "reason": info.get("reason", ""),
                    "source": info.get("source") or ", ".join(info.get("sources") or []),
                    "gig": bool(info.get("gig")), "path": str(f), "size": f.stat().st_size,
                    "crates": sum(n.endswith(".crate") for n in names),
                    "database": any(n.endswith("database V2") for n in names)})
    return out


def restore_serato_backup(name: str) -> dict:
    """Put a backup's crates and library file back. The present state is
    backed up first; crates made since the backup are left alone."""
    import zipfile
    if str(name).startswith("gig-"):
        sources, files, away = gig_files(name)
        for x in away:
            print(f"  {C_YELLOW}Not connected, so left out: {x}{C_RESET}")
        if not sources:
            raise ValueError("None of the snapshot's drives is connected.")
        return _put_back(name, sources, files)
    if not re.fullmatch(r"serato-[\d-]+\.zip", str(name)):
        raise ValueError("Not a Serato backup.")
    f = CONFIG_DIR / "serato-backups" / name
    if not f.is_file():
        raise ValueError("That backup no longer exists.")
    with zipfile.ZipFile(f) as z:
        source = Path(json.loads(z.read("cratemate-backup.json"))["source"])
        if source.name != "_Serato_" or not source.is_dir():
            raise ValueError(f"Its Serato folder isn't there: {source}")
        files = {}
        for n in z.namelist():
            m = re.fullmatch(r"Subcrates/([^/\\]+\.crate)|database V2|neworder.pref", n)
            if m:
                files[source / "Subcrates" / m[1] if m[1] else source / n] = z.read(n)
    return _put_back(name, [source], files)


def _put_back(name: str, sources: list[Path], files: dict[Path, bytes]) -> dict:
    if serato_running():
        raise ValueError("Close Serato DJ first.")
    if not _confirm(f"  {C_YELLOW}Type YES to restore {_many(len(files), 'Serato file')} from "
                    f"{name}: {C_RESET}"):
        return {"restored": 0}
    with _SERATO_LOCK:
        for source in sources:
            backup_serato(source, "Before a restore")
        for path, data in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            _write_atomic(path, data)
    print(f"  {C_GREEN}Restored {_many(len(files), 'Serato file')}{C_RESET}")
    return {"restored": len(files)}


def backup_serato_now(library_dir: str | Path) -> int:
    dirs = find_serato_dirs(library_dir)
    if not dirs:
        raise ValueError("No Serato library found.")
    for d in dirs:
        print(f"  Saved {backup_serato(d, 'Made by you').name}")
    return len(dirs)


def _link() -> None:
    """Names from modules that use this one too. The package calls this once
    every module is loaded."""
    global _energy_tier, flow_order, gig_files, mounted_drives, serato_patch, sync_serato_database_v2, \
        updated_database
    from .crates import _energy_tier, flow_order
    from .safety import gig_files
    from .serato_db import (
        mounted_drives, serato_patch, sync_serato_database_v2, updated_database,
    )
