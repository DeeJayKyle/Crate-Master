"""What was dropped: the music in folders, playlists and Serato crates, whether it
may be renamed where it is, and playlists that follow renamed files."""

import base64
import hashlib
import os
import re
import urllib.parse
from html import escape, unescape
from pathlib import Path

from .core import (
    _many,
    C_YELLOW, C_RESET, TRASH_DIRNAME, _clean_path_input, _is_junk_file,
    _is_within, get_library_dir,
)
from .media import MUSIC_EXTENSIONS
from .db import _music_files, music_folders
from .dj_export import (
    _path_key, _serato_path, _write_atomic, crate_files, find_serato_dirs, list_serato_crates,
    parse_serato_crate,
)
from .playlists import match_songs, parse_song_list

PLAYLIST_EXTENSIONS = {".m3u", ".m3u8", ".pls", ".xspf", ".csv"}


# ── PLAYLIST FILES ──────────────────────────────────────────────────────────

def _read_text(path: Path) -> tuple[str, str]:
    """(text with its line ends, encoding to write it back with)."""
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"
    if raw[:3] == b"\xef\xbb\xbf":
        return raw.decode("utf-8-sig"), "utf-8-sig"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace"), "cp1252"


def _entry_path(entry: str, playlist: Path) -> Path | None:
    """The file a playlist entry means; None for web addresses and plain text."""
    text = entry.strip()
    if text.lower().startswith("file:"):
        # file:///C:/x, file://localhost/C:/x and the common but wrong file://C:\x
        text = urllib.parse.unquote(re.sub(r"(?i)^file:(//(?![a-z]:)[^/\\\\]*|//)?", "", text))
        if re.match(r"^/[A-Za-z]:", text):
            text = text[1:]
    elif re.match(r"^[a-z][a-z0-9+.-]+://", text, re.I) or not text:
        return None
    if os.sep == "/" and "\\" in text and not os.path.exists(text):
        text = text.replace("\\", "/")
    if Path(text).suffix.lower() not in MUSIC_EXTENSIONS:
        return None
    return Path(os.path.normpath(playlist.parent / text))


def _entries(text: str, kind: str) -> list[tuple[int, int, str]]:
    """Where a playlist names files: (start, end, entry), entry readable."""
    if kind in (".m3u", ".m3u8"):
        return [(m.start(), m.end(), m.group()) for m in re.finditer(r"[^\r\n]+", text)
                if not m.group().lstrip().startswith("#")]
    if kind == ".pls":
        return [(m.start(1), m.end(1), m.group(1))
                for m in re.finditer(r"(?im)^File\d+=([^\r\n]*)", text)]
    if kind == ".xspf":
        return [(m.start(1), m.end(1), unescape(m.group(1)))
                for m in re.finditer(r"<location>\s*(.*?)\s*</location>", text, re.S)]
    out = []  # CSV: any cell may hold a path
    for m in re.finditer(r'"((?:[^"]|"")*)"|[^,;\t\r\n"]+', text):
        out.append((m.start(), m.end(), m.group(1).replace('""', '"') if m.group(1) is not None
                    else m.group()))
    return out


def read_playlist_file(path: str | Path) -> list[Path]:
    """The files a playlist lists, in order. Only reads."""
    path = Path(path)
    text, _ = _read_text(path)
    found = [_entry_path(e, path) for _, _, e in _entries(text, path.suffix.lower())]
    return list(dict.fromkeys(f for f in found if f))


def _written_like(old: str, new: Path, playlist: Path, kind: str) -> str:
    """``new`` in the style of the entry it replaces."""
    if old.strip().lower().startswith("file:"):
        host = re.match(r"file:(//(?![a-z]:)[^/\\]*)?", old.strip(), re.I).group(1) or "//"
        path = new.as_posix()
        out = f"file:{host}{'' if path.startswith('/') else '/'}" + \
            urllib.parse.quote(path, safe="/:()!$&'*+,;=@~")
    elif Path(old.strip()).is_absolute() or re.match(r"^([A-Za-z]:|[\\/])", old.strip()):
        out = str(new)
    else:
        try:
            out = os.path.relpath(new, playlist.parent)
        except ValueError:  # another drive
            out = str(new)
        if "\\" in old and "/" not in old:
            out = out.replace("/", "\\")
        elif "/" in old:
            out = out.replace("\\", "/")
    if kind == ".xspf":
        return escape(out, quote=False)
    if kind == ".csv":
        return '"' + out.replace('"', '""') + '"' if re.search(r'[,;\t"]', out) else out
    return out


def update_playlist_file(path: str | Path, moved: dict[str, Path]) -> dict | None:
    """Point a playlist at renamed files ({path key: new path}); everything
    else in it stays. Returns an undo action, or None when nothing changed."""
    path = Path(path)
    kind = path.suffix.lower()
    before = path.read_bytes()
    text, encoding = _read_text(path)
    out, at, n = [], 0, 0
    for start, end, entry in _entries(text, kind):
        f = _entry_path(entry, path)
        new = moved.get(_path_key(str(f))) if f else None
        if new is None:
            continue
        written = _written_like(entry, new, path, kind)
        if kind == ".csv" and text[start] == '"' and not written.startswith('"'):
            written = f'"{written}"'
        out += [text[at:start], written]
        at, n = end, n + 1
    if not n:
        return None
    text = "".join(out) + text[at:]
    try:
        after = text.encode(encoding)
    except UnicodeEncodeError:
        after = text.encode("utf-8")
    _write_atomic(path, after)
    return {"type": "playlist", "path": str(path), "before": base64.b64encode(before).decode(),
            "after": hashlib.sha1(after).hexdigest()}


# ── WHAT WAS DROPPED ────────────────────────────────────────────────────────

def _referenced(files: list[Path]) -> set[str]:
    """Path keys of ``files`` that a Serato crate lists."""
    dirs = find_serato_dirs(get_library_dir())
    listed: dict[Path, set[str]] = {}
    for d in dirs:
        listed[d] = set()
        for c in (d / "Subcrates").glob("*.crate"):
            try:
                listed[d].update(_path_key(p) for p in parse_serato_crate(c.read_bytes()))
            except (OSError, ValueError):
                continue
    out = set()
    for f in files:
        for d in dirs:
            rel = _serato_path(f, d)
            if rel and _path_key(rel) in listed[d]:
                out.add(_path_key(str(f)))
    return out


def resolve_drop(targets) -> dict:
    """The music meant by ``targets`` (folders, files, playlists, crates):
    {"stay": files renamed where they are, "copy": files to copy into the library,
     "playlists": files that follow renames, "missing": listed but not there}.

    A file stays when it is in the library, or when a playlist or a Serato
    crate points at it: moving it would break that link."""
    stay: dict[str, Path] = {}
    loose: dict[str, Path] = {}
    playlists: list[Path] = []
    missing: list[str] = []

    def add(to: dict, f: Path) -> None:
        f = Path(os.path.abspath(f))
        if f.suffix.lower() in MUSIC_EXTENSIONS and not _is_junk_file(f) and TRASH_DIRNAME not in f.parts:
            to.setdefault(_path_key(str(f)), f)

    def add_playlist(p: Path) -> None:
        listed = read_playlist_file(p)
        for f in listed:
            add(stay, f) if f.is_file() else missing.append(str(f))
        if listed:
            playlists.append(p)
        elif p.suffix.lower() == ".csv":  # a song list: use the library's copies
            for item in match_songs(parse_song_list(_read_text(p)[0])):
                if item["status"] == "have":
                    add(stay, Path(item["path"]))
                else:
                    missing.append(f"{item['artist']} - {item['title']}")

    for t in targets:
        raw = str(t)
        p = Path(os.path.abspath(os.path.expanduser(_clean_path_input(raw))))
        kind = p.suffix.lower()
        if p.is_dir():
            for f in _music_files(p):
                add(loose, f)
            for f in sorted(x for x in p.rglob("*") if x.suffix.lower() in PLAYLIST_EXTENSIONS - {".csv"}
                            and TRASH_DIRNAME not in x.parts and x.is_file()):
                if _is_within(f, get_library_dir()):
                    playlists.append(f)  # follows the renames
        elif p.is_file() and kind == ".crate":
            for f in crate_files(p):
                add(stay, f)
        elif p.is_file() and kind in PLAYLIST_EXTENSIONS:
            add_playlist(p)
        elif p.is_file() and kind in MUSIC_EXTENSIONS:
            add(loose, p)
        elif not p.exists():
            want = re.sub(r"\s*(?:%%|›)\s*", "%%", raw).strip().lower()
            crate = next((c for c in list_serato_crates(get_library_dir())
                          if Path(c["file"]).stem.lower() == want), None)
            if crate is None:
                raise ValueError(f"Not found: {raw}")
            for f in crate_files(crate["file"]):
                add(stay, f)
        else:
            raise ValueError(f"CrateMate can't use this kind of file: {p.name}")
    homes = music_folders()
    outside = {k: f for k, f in loose.items() if not any(_is_within(f, d) for d in homes)}
    linked = _referenced(list(outside.values())) if outside else set()
    for k, f in loose.items():
        if k not in outside or k in linked:
            stay.setdefault(k, f)
    copy = [f for k, f in outside.items() if k not in stay]
    if missing:
        print(f"  {C_YELLOW}{_many(len(missing), 'listed song')} not found on this computer{C_RESET}")
    return {"stay": list(stay.values()), "copy": copy, "playlists": list(dict.fromkeys(playlists)),
            "missing": missing}
