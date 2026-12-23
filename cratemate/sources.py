"""More tag sources: Deezer, MusicBrainz, Discogs, and AcoustID (recognises a
song by its sound). Each returns the same kind of match as YouTube Music."""

import json
import subprocess
import threading
import time
from pathlib import Path

import requests

from .core import (
    ACOUSTID_API_KEY, DISCOGS_TOKEN, VERSION, _SUBPROCESS_FLAGS, _tool_path, load_config,
)
from .db import _catalog_cache, _catalog_cache_get, _catalog_cache_put, catalog
from .taggers import _catalog_lookup, _catalog_state, genre_from_words

_session = requests.Session()
_session.headers["User-Agent"] = f"CrateMate/{VERSION.lstrip('v')}"
_session.mount("https://", requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=16))


class _Pace:
    """At most one request per ``every`` seconds, over all threads."""

    def __init__(self, every: float):
        self.every, self._next, self._lock = every, 0.0, threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            at = max(now, self._next)
            self._next = at + self.every
        if at > now:
            time.sleep(at - now)


# What each service allows: Deezer 50 per 5 s, MusicBrainz 1 per second,
# Discogs 60 per minute, AcoustID 3 per second.
_PACE = {"Deezer": _Pace(0.11), "MusicBrainz": _Pace(1.0), "Discogs": _Pace(1.05),
         "AcoustID": _Pace(0.34)}
RETRY_WAITS = (2, 5)  # seconds, after "too many requests"


def _get_json(source: str, url: str, data: dict | None = None, **params) -> dict | None:
    """One answer, or None. A service that can't be reached is left alone for
    the rest of the run, so it never slows the others down."""
    off = f"{source}_disabled"
    if _catalog_state.get(off):
        return None
    for wait in (*RETRY_WAITS, None):
        _PACE[source].wait()
        try:
            r = (_session.post(url, data=data, timeout=20) if data
                 else _session.get(url, params=params, timeout=15))
        except (requests.ConnectionError, requests.Timeout):
            _catalog_state[off] = True
            _catalog_state["net_errors"] += 1
            print(f"    {source} can't be reached — skipping it for the rest of this run")
            return None
        try:
            body = r.json()
        except ValueError:
            body = None
        error = body.get("error") if isinstance(body, dict) else None
        busy = r.status_code in (429, 503) or (
            source == "Deezer" and isinstance(error, dict) and error.get("code") == 4)
        if not busy:
            # AcoustID answers 400 for a wrong key, the others 401 or 403.
            if r.status_code in (401, 403) or (source == "AcoustID" and error):
                _catalog_state[off] = True
                print(f"    {source} refused the request — check its key in Settings")
                return None
            return body if r.ok and isinstance(body, dict) and not error else None
        if wait is not None:
            after = str(r.headers.get("Retry-After") or "")
            time.sleep(min(int(after), 30) if after.isdigit() else wait)
    return None


# ── Deezer ──

def _deezer_query(artist_q: str, title_q: str) -> list:
    key = f"deezer:{artist_q} {title_q}".strip().lower()
    cached = _catalog_cache_get(key)
    if cached is not None:
        return cached
    quote = lambda s: s.replace('"', " ")  # noqa: E731
    found = None
    queries = [f'artist:"{quote(artist_q)}" track:"{quote(title_q)}"'] if artist_q else []
    for q in (*queries, f"{artist_q} {title_q}".strip()):
        found = _get_json("Deezer", "https://api.deezer.com/search", q=q, limit=10)
        if found is None:
            return []  # don't remember failures
        if found.get("data"):
            break
    out = []
    for r in found.get("data") or []:
        album = r.get("album") or {}
        out.append({"trackName": r.get("title") or r.get("title_short") or "",
                    "artistName": (r.get("artist") or {}).get("name") or "",
                    "collectionName": album.get("title") or "", "albumId": album.get("id"),
                    "artworkUrl": album.get("cover_xl") or album.get("cover_big") or ""})
    _catalog_cache_put(key, out)
    return _catalog_cache[key]


def _deezer_album(rec: dict) -> dict:
    """Year, genre and cover come with the album, not with the track."""
    aid = rec.get("albumId")
    if not aid:
        return {}
    key = f"deezer:album:{aid}"
    cached = _catalog_cache_get(key)
    if cached is None:
        a = _get_json("Deezer", f"https://api.deezer.com/album/{aid}")
        if a is None:
            return {}
        genres = [g.get("name") or "" for g in (a.get("genres") or {}).get("data") or []]
        _catalog_cache_put(key, [{
            "releaseDate": a.get("release_date") or "",
            "primaryGenreName": genre_from_words(genres),
            "albumArtist": (a.get("artist") or {}).get("name") or "",
            "albumType": "compile" if a.get("record_type") == "compile" else "",
            "artworkUrl": a.get("cover_xl") or a.get("cover_big") or ""}])
        cached = _catalog_cache[key]
    return cached[0] if cached else {}


def deezer_search(artist: str, title: str) -> dict | None:
    """Look a track up on Deezer (no key needed)."""
    return _catalog_lookup("Deezer", _deezer_query, artist, title, details=_deezer_album)


# ── MusicBrainz ──

_MB = "https://musicbrainz.org/ws/2/"


def _mb_record(r: dict) -> dict:
    """One MusicBrainz recording. The first release is the original year."""
    releases = r.get("releases") or []
    dates = [d for d in [r.get("first-release-date"),
                         *(x.get("date") for x in releases)] if d and d[:4].isdigit()]
    tags = sorted((r.get("genres") or []) + (r.get("tags") or []),
                  key=lambda t: -(t.get("count") or 0))

    def plain(x):  # an album or single of the artist, before compilations
        g = x.get("release-group") or {}
        return bool(g.get("secondary-types")), x.get("date") or "9999"

    first = min(releases, key=plain, default={})
    return {"trackName": r.get("title") or "",
            "artistName": "".join(c.get("name", "") + c.get("joinphrase", "")
                                  for c in r.get("artist-credit") or [] if isinstance(c, dict)),
            "releaseDate": min(dates, default=""),
            "collectionName": first.get("title") or "", "albumId": first.get("id") or "",
            "albumType": "compile" if first and plain(first)[0] else "",
            "primaryGenreName": genre_from_words([t.get("name", "") for t in tags])}


def _musicbrainz_query(artist_q: str, title_q: str) -> list:
    key = f"musicbrainz:{artist_q} {title_q}".strip().lower()
    cached = _catalog_cache_get(key)
    if cached is not None:
        return cached
    quote = lambda s: s.replace("\\", " ").replace('"', " ")  # noqa: E731
    q = f'recording:"{quote(title_q)}"' + (f' AND artist:"{quote(artist_q)}"' if artist_q else "")
    found = _get_json("MusicBrainz", _MB + "recording", query=q, limit=10, fmt="json")
    if found is None:
        return []
    _catalog_cache_put(key, [_mb_record(r) for r in found.get("recordings") or []])
    return _catalog_cache[key]


def musicbrainz_search(artist: str, title: str) -> dict | None:
    """Look a track up in MusicBrainz (no key needed)."""
    return _catalog_lookup("MusicBrainz", _musicbrainz_query, artist, title)


# ── Discogs ──

def _discogs_query(artist_q: str, title_q: str) -> list:
    key = f"discogs:{artist_q} {title_q}".strip().lower()
    cached = _catalog_cache_get(key)
    if cached is not None:
        return cached
    params = {"track": title_q, "type": "release", "per_page": 10, "token": DISCOGS_TOKEN}
    if artist_q:
        params["artist"] = artist_q
    found = _get_json("Discogs", "https://api.discogs.com/database/search", **params)
    if found is None:
        return []
    out = []
    for r in found.get("results") or []:
        # "Artist - Release". The search itself matched the track, whose own
        # title isn't in the answer, so it's never used to correct names.
        who, _, album = (r.get("title") or "").partition(" - ")
        year = str(r.get("year") or "")
        out.append({"trackName": title_q, "artistName": who.rstrip("*").strip(),
                    "collectionName": album, "untrusted": True,
                    "releaseDate": year if year.isdigit() else "",
                    "albumType": "compile" if "Compilation" in (r.get("format") or []) else "",
                    # Styles ("Tech House") say more than genres ("Electronic").
                    "primaryGenreName": genre_from_words([*(r.get("style") or []),
                                                          *(r.get("genre") or [])])})
    _catalog_cache_put(key, out)
    return _catalog_cache[key]


def discogs_search(artist: str, title: str) -> dict | None:
    """Look a track up on Discogs (needs a free personal token)."""
    return _catalog_lookup("Discogs", _discogs_query, artist, title) if DISCOGS_TOKEN else None


# ── AcoustID: the song recognised by its sound ──

FINGERPRINT_MIN = 0.80        # score needed to use a match at all
FINGERPRINT_RENAME = 0.85     # ... and to correct artist and title


def fpcalc_ready() -> bool:
    import shutil
    path = _tool_path("fpcalc")
    return Path(path).is_file() or shutil.which(path) is not None


def fingerprint_on() -> bool:
    """Switched on, with a key and Chromaprint's fpcalc at hand."""
    off = load_config().get("tag_sources_disabled") or []
    return "AcoustID" not in off and bool(ACOUSTID_API_KEY) and fpcalc_ready()


def audio_fingerprint(filepath: str | Path) -> dict | None:
    """{"duration", "fingerprint", "raw"} from fpcalc, or None. ``raw`` holds
    the numbers for comparing two files; both are cached by size and date."""
    path = Path(filepath)
    try:
        st = path.stat()
    except OSError:
        return None
    key, stamp = f"fpcalc:{path}", [st.st_size, st.st_mtime_ns]
    known = catalog().get(key)
    if known and known.get("stamp") == stamp:
        return known["fp"]
    out = {}
    for flags in ((), ("-raw",)):
        try:
            r = subprocess.run([_tool_path("fpcalc"), "-json", *flags, str(path)],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
                               **_SUBPROCESS_FLAGS)
            got = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None
        if not got.get("fingerprint"):
            return None
        out["duration"] = float(got.get("duration") or 0)
        out["raw" if flags else "fingerprint"] = got["fingerprint"]
    catalog()[key] = {"t": int(time.time()), "stamp": stamp, "fp": out}
    return out


def lookup_acoustid(filepath: str | Path) -> dict | None:
    """Recognise a file by its sound: AcoustID names the recording, and
    MusicBrainz knows its artist, title, year and genre."""
    if not fingerprint_on():
        return None
    fp = audio_fingerprint(filepath)
    if not fp:
        return None
    key = f"acoustid:{hash_text(fp['fingerprint'])}"
    cached = _catalog_cache_get(key)
    if cached is None:
        found = _get_json("AcoustID", "https://api.acoustid.org/v2/lookup", data={
            "client": ACOUSTID_API_KEY, "format": "json", "meta": "recordings",
            "duration": int(fp["duration"]), "fingerprint": fp["fingerprint"]})
        if found is None or found.get("status") != "ok":
            return None
        best = max((r for r in found.get("results") or [] if r.get("recordings")),
                   key=lambda r: r.get("score") or 0, default=None)
        rec = None
        if best and (best.get("score") or 0) >= FINGERPRINT_MIN:
            # One sound can have several entries; the fullest one is the best kept.
            rid = max(best["recordings"], key=lambda r: (bool(r.get("title")),
                                                         len(r.get("artists") or [])))["id"]
            r = _get_json("MusicBrainz", f"{_MB}recording/{rid}", fmt="json",
                          inc="artist-credits+releases+release-groups+tags+genres")
            if r is None:
                return None
            rec = _mb_record(r)
            rec["tags"] = [best["score"]]
        _catalog_cache_put(key, [rec] if rec else [])
        cached = _catalog_cache[key]
    if not cached:
        return None
    rec = cached[0]
    year = (rec.get("releaseDate") or "")[:4]
    aid = rec.get("albumId")
    compilation = rec.get("albumType") == "compile"
    return {"source": "AcoustID", "genre": rec.get("primaryGenreName", ""), "year": year,
            "art_url": f"https://coverartarchive.org/release/{aid}/front-500" if aid else None,
            "album_name": "" if compilation else rec.get("collectionName", ""),
            "album_artist": rec.get("artistName", ""),
            "canonical_artist": rec.get("artistName", ""),
            "canonical_title": rec.get("trackName", ""),
            "confidence": float((rec.get("tags") or [0])[0]), "is_compilation": compilation}


def hash_text(s: str) -> str:
    import hashlib
    return hashlib.sha1(s.encode("utf-8")).hexdigest()
