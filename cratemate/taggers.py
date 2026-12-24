"""Tag sources: online lookups, Gemini, genres and mood."""

import base64
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path


from .core import (
    HOOKS, OperationCancelled,
    requests,
    CONFIG_DIR, C_BOLD, C_DIM, C_GREEN, C_RED, C_RESET, C_YELLOW, GEMINI_API_KEY,
    GEMINI_BATCH_SIZE, GEMINI_MODEL, _DEDUP_FEAT, _DEDUP_MIX, _DEDUP_NORM, _SUBPROCESS_FLAGS,
    _end_progress, _report, _start_progress, _tool_path, ffmpeg_install_hint,
    load_config, parse_library_filename, save_config,
)
from .media import open_media
from .names import safe_component
from .undo import UndoLog, _save_undo, tag_snapshot
from .db import (
    TRACKSENSE_CACHE_PREFIX, _catalog_cache, _catalog_cache_get, _catalog_cache_put,
    _music_files, catalog, library_query, set_track_info,
)

from .genres import (
    artist_country, country_genre_from_words, get_genre_world, normalize_country_genre, regional_styles, remember_country,
)
from .evidence import AGREE, judge, remixer_of, use_taught
from .moods import MOODS, mood_from_words, remember_mood

# ── TAG SOURCES (YOUTUBE MUSIC, YOUTUBE, GOOGLE SEARCH) ───────────────────
#
# Genre, year, artist and title come from three sources: YouTube Music
# (album tracks), YouTube (videos and their tags) and Google Search (AI) —
# Gemini answering from a live Google search. All are asked at once, and two
# must agree on a tag. BPM, key and the rest are left to DJ
# software (Serato, Rekordbox). Every source's results are normalised into
# one record shape so the same matcher scores them all.

# Genres the app files tracks under (YouTube tags and Gemini map onto these).
ELECTRONIC_GENRES = [
    "House", "Deep House", "Tech House", "Progressive House", "Afro House",
    "Techno", "Hard Techno", "Minimal Techno", "Acid Techno",
    "Drum & Bass", "Liquid DnB", "Jump Up", "Neurofunk",
    "Trance", "Progressive Trance", "Psytrance", "Uplifting Trance",
    "Breaks", "Breakbeat", "UK Garage", "Speed Garage",
    "Dubstep", "Riddim", "Future Bass",
    "Electro", "Electronica", "Downtempo", "Ambient",
    "Disco", "Nu-Disco", "Italo Disco",
    "Hardcore", "Hardstyle",
    "Other",
]
_GENRE_LOOKUP = {g.lower(): g for g in ELECTRONIC_GENRES}

# The genres tracks are filed under by default (editable in Settings → Genres):
# the electronic genres plus genres DJs often play alongside them.
DEFAULT_GENRES = [g for g in ELECTRONIC_GENRES if g != "Other"] + [
    "Afrobeats", "Amapiano", "Gqom", "Bongo Flava", "Hip Hop", "R&B",
    "Dancehall", "Reggae", "Reggaeton",
]
_catalog_state = {"ytmusic_disabled": False, "google_disabled": False,
                  "google_quota": False, "net_errors": 0, "google_structured": True, "ytmusic_client": None}


def _ytmusic_client():
    """A ytmusicapi client, or None when the library isn't available."""
    if _catalog_state["ytmusic_disabled"]:
        return None
    if _catalog_state["ytmusic_client"] is None:
        try:
            from ytmusicapi import YTMusic
            _catalog_state["ytmusic_client"] = YTMusic(language="en")
        except Exception as e:
            _catalog_state["ytmusic_disabled"] = True
            print(f"    YouTube Music unavailable ({e}) — skipping it")
            return None
    return _catalog_state["ytmusic_client"]


_YT_OFFICIAL = ("MUSIC_VIDEO_TYPE_OMV", "MUSIC_VIDEO_TYPE_ATV")


def _yt_art(thumbnails) -> str:
    if not thumbnails:
        return ""
    url = max(thumbnails, key=lambda t: t.get("width") or 0).get("url") or ""
    # Google image URLs take their size in the suffix: ask for 1000×1000.
    return re.sub(r"=w\d+-h\d+(-[a-z0-9-]+)?$", "=w1000-h1000-l90-rj", url)


def _ytmusic_query(artist_q: str, title_q: str) -> list:
    cache_key = f"ytmusic2:{artist_q} {title_q}".strip().lower()
    cached = _catalog_cache_get(cache_key)
    if cached is not None:
        return cached
    yt = _ytmusic_client()
    if yt is None:
        return []
    query = f"{artist_q} {title_q}".strip()
    try:
        items = yt.search(query, filter="songs", limit=10)
    except (requests.ConnectionError, requests.Timeout):
        _catalog_state["net_errors"] += 1
        _catalog_state["ytmusic_disabled"] = True
        print("    YouTube Music can't be reached — skipping it for the rest of this run")
        return []
    except Exception as e:
        print(f"    YouTube Music search failed: {str(e)[:120]}")
        return []  # don't cache failures
    results = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        album = it.get("album")
        album = album if isinstance(album, dict) else {}
        results.append({
            "trackName": it.get("title") or "",
            "artistName": ", ".join(a.get("name", "") for a in it.get("artists") or []
                                    if isinstance(a, dict) and a.get("name")),
            "collectionName": album.get("name") or "",
            "albumId": album.get("id"),
            "releaseDate": str(it.get("year") or ""),
            "length": it.get("duration_seconds") or 0,
            "artworkUrl": _yt_art(it.get("thumbnails")),
        })
    for r in results:  # other releases of the same recording: one of them came first
        r["peerAlbums"] = [o["albumId"] for o in sorted(results, key=_is_reissue)
                           if o["albumId"] and o["albumId"] != r["albumId"]
                           and o["trackName"].lower() == r["trackName"].lower()
                           and o["artistName"].split(",")[0].lower() == r["artistName"].split(",")[0].lower()][:2]
    _catalog_cache_put(cache_key, results)
    return _catalog_cache[cache_key]


def _ytmusic_first_year(r: dict) -> str:
    """The year of the first release that has this recording."""
    years = [y for a in (r.get("albumId"), *(r.get("peerAlbums") or ())) if (y := _ytmusic_album_year(a))]
    return min(years, default="")


def _ytmusic_album_year(album_id) -> str:
    if not album_id:
        return ""
    cache_key = f"ytmusic:album:{album_id}"
    cached = _catalog_cache_get(cache_key)
    if cached is not None:
        return (cached[0].get("releaseDate") or "") if cached else ""
    yt = _ytmusic_client()
    if yt is None:
        return ""
    try:
        year = str(yt.get_album(album_id).get("year") or "")
    except Exception:
        return ""
    _catalog_cache_put(cache_key, [{"releaseDate": year}])
    return year


_COMPILATION_WORDS = ("dj mix", "(mixed)", "top 100", "open air", "ibiza spring",
                      "ibiza summer", "edc ", "festival", " various", "compilation",
                      "residents b4b", "house hotties")


def _is_compilation_record(r: dict) -> bool:
    album = (r.get("collectionName") or "").lower()
    return (r.get("albumType") == "compile"
            or any(kw in album for kw in _COMPILATION_WORDS))


_REISSUE = re.compile(r"\b(?:remaster(?:ed)?|anniversary|deluxe|greatest hits|best of|the hits|collection|anthology|"
                      r"essentials?|re-?issue|expanded)\b", re.I)


def _is_reissue(r: dict) -> bool:
    """An album that came out after the song did."""
    return _is_compilation_record(r) or bool(_REISSUE.search(f"{r.get('collectionName') or ''} {r.get('trackName') or ''}"))


# Another recording of the song: its tags are not this file's.
_OTHER_TAKE = re.compile(r"\b(?:live|karaoke|tribute|cover|sped[ -]?up|slowed|reverb|nightcore|8d|a ?cappella|"
                         r"acapella|acoustic|orchestral|instrumental)\b", re.I)
_asked_for = threading.local()  # .length: seconds the file lasts, for the search in this thread


def _same_recording(title_q: str, r: dict) -> float:
    """1 when a result can be this very recording, less for another take or version of it."""
    name, fit = r.get("trackName") or "", 1.0
    if {w.lower() for w in _OTHER_TAKE.findall(name)} - {w.lower() for w in _OTHER_TAKE.findall(title_q)}:
        fit *= 0.75
    inside = lambda s: next((x for p in re.findall(r"[\(\[]([^\)\]]+)[\)\]]", s) if (x := remixer_of(p))), "")  # noqa: E731
    mine, theirs = inside(title_q).lower(), inside(name).lower()
    if mine and mine not in name.lower() or theirs and not mine:
        fit *= 0.95
    length, lasts = getattr(_asked_for, "length", 0), r.get("length") or 0
    if length and lasts and abs(length - lasts) > max(4, 0.03 * length):
        fit *= 0.97 if abs(length - lasts) < 0.35 * length else 0.93
    return fit


def _catalog_lookup(source: str, query, artist: str, title: str,
                    details=None) -> dict | None:
    """Find the best match for artist/title in one catalog.

    `query(artist, title)` returns normalised records; `details(record)`
    optionally fills in fields the search results lack (year, genre).

    Returns a dict with keys: source, art_url, genre, album_name, album_artist,
    year, canonical_artist, canonical_title, confidence (0–1), is_compilation.
    Returns None if no result meets the minimum confidence threshold.

    Retry strategy handles common filename patterns that confuse the query:
    - Trailing disambiguation suffixes like "(NZ)", "(UK)" stripped from artist.
    - Three-part filenames ("Artist - Album - Title") where parse_library_filename
      produces "Album - Title" as the title: we retry with just the last segment
      after the final " - ".
    """
    import difflib

    def _clean(s: str) -> str:
        s = _DEDUP_MIX.sub("", s)
        s = _DEDUP_FEAT.sub("", s)
        s = re.sub(r"\s*[\(\[][^\)\]]+[\)\]]\s*", " ", s)  # strip all parenthetical content
        return re.sub(r"\s+", " ", s).strip().lower()

    def _best_match(results: list, title_q: str, artist_q: str = ""):
        # Standalone singles/EPs before compilations, so that when title
        # scores are equal the original release wins over a festival set or mix.
        # Among equal scores, also prefer the earliest release (the original).
        results = sorted(results, key=lambda r: (_is_compilation_record(r), _is_reissue(r),
                                                 (r.get("releaseDate") or "9999")[:10]))
        parsed_clean = _clean(title_q)
        artist_lower = artist_q.lower()
        best, best_score = None, 0.0
        for r in results:
            title_score = difflib.SequenceMatcher(
                None, parsed_clean, _clean(r.get("trackName", ""))
            ).ratio()

            # Guard against same-title tracks by a different artist.
            # Check if our artist appears inside the catalog artist or vice-versa
            # (handles "Entasia" matching "Entasia & SHUFFA" correctly).
            if artist_lower:
                cat_artist = (r.get("artistName") or "").lower()
                contains = artist_lower in cat_artist or cat_artist in artist_lower
                artist_sim = difflib.SequenceMatcher(None, artist_lower, cat_artist).ratio()
                if contains or artist_sim >= 0.8:
                    pass  # same artist (or a spelling variant like Tiesto/Tiësto)
                elif artist_sim < 0.5:
                    # Almost certainly a different artist (e.g. "Leod" vs
                    # "John Lead"): never good enough to tag with.
                    title_score *= 0.4
                else:
                    # Unsure about the artist: the title must be near-perfect
                    # ("Leod - Vortex" is not "Leon Seidel - Veiled Vortex").
                    title_score *= artist_sim

            title_score *= _same_recording(title_q, r)
            if title_score > best_score:
                best_score = title_score
                best = r
        return best, best_score

    def _build_result(best: dict, score: float) -> dict:
        rec = dict(best)
        if details:
            extra = details(best) or {}
            for k, v in extra.items():
                if v and not rec.get(k):
                    rec[k] = v
            if extra.get("albumType"):
                rec["albumType"] = extra["albumType"]
        compilation = _is_compilation_record(rec)
        # Don't use a compilation/festival/mix-set as the track's album name —
        # art, genre, year, and canonical artist from those results are still fine.
        year = (rec.get("releaseDate") or "")[:4]
        return {
            "source": source,
            "art_url": rec.get("artworkUrl") or None,
            "genre": rec.get("primaryGenreName", ""),
            "country": rec.get("country", ""),
            "mood": rec.get("mood", ""),
            "album_name": "" if compilation else rec.get("collectionName", ""),
            "album_artist": rec.get("albumArtist") or rec.get("artistName", ""),
            "year": year if year.isdigit() and year != "0000" else "",
            # Names from someone else's upload are never used as corrections.
            "canonical_artist": "" if best.get("untrusted") else best.get("artistName", ""),
            "canonical_title": "" if best.get("untrusted") else best.get("trackName", ""),
            "confidence": score,
            "is_compilation": compilation,
        }

    # Strip trailing disambiguation suffixes like "(NZ)", "(UK)" from artist
    artist_search = re.sub(r"\s*\([^)]+\)\s*$", "", artist).strip() if artist else ""

    # ── Attempt 1: full artist + full title ──────────────────────────────────
    best, score = _best_match(query(artist_search, title), title, artist_search)
    if score >= 0.6:
        return _build_result(best, score)

    # ── Attempt 2: three-part filename fallback ──────────────────────────────
    # If title contains " - " it may be "Album - RealTitle" from a filename like
    # "Artist - Album - Title". Retry using only the segment after the last " - ".
    if " - " in title:
        title_last = title.rsplit(" - ", 1)[-1].strip()
        best2, score2 = _best_match(query(artist_search, title_last), title_last, artist_search)
        if score2 >= 0.6:
            return _build_result(best2, score2)

    return None


def ytmusic_search(artist: str, title: str) -> dict | None:
    """Look a track up on YouTube Music (no API key needed). See _catalog_lookup."""
    return _catalog_lookup(
        "YouTube Music", _ytmusic_query, artist, title,
        details=lambda r: {} if r.get("releaseDate")
        else {"releaseDate": _ytmusic_first_year(r)})


def _yt_norm(s: str) -> str:
    """A title reduced to letters and digits, for spotting the same track."""
    s = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", " ", s.lower())
    return re.sub(r"[^\w]+", "", s)


# Words YouTube adds to video titles that are not part of the track title.
_YT_TITLE_JUNK = re.compile(
    r"\s*[\(\[][^\)\]]*\b(?:official|video|audio|lyrics?|visuali[sz]er|hd|hq|4k|"
    r"premiere|out now|free download|full)\b[^\)\]]*[\)\]]", re.IGNORECASE)


def _youtube_query(artist_q: str, title_q: str) -> list:
    """YouTube videos for a track: official music videos and art tracks, and
    uploads titled "Artist - Title" (their tags carry genre words)."""
    cache_key = f"youtube2:{artist_q} {title_q}".strip().lower()
    cached = _catalog_cache_get(cache_key)
    if cached is not None:
        return cached
    yt = _ytmusic_client()
    if yt is None:
        return []
    try:
        items = yt.search(f"{artist_q} {title_q}".strip(), filter="videos", limit=10)
    except (requests.ConnectionError, requests.Timeout):
        _catalog_state["net_errors"] += 1
        _catalog_state["ytmusic_disabled"] = True
        print("    YouTube can't be reached — skipping it for the rest of this run")
        return []
    except Exception as e:
        print(f"    YouTube search failed: {str(e)[:120]}")
        return []  # don't cache failures
    results = []
    for it in items or []:
        if not isinstance(it, dict) or not it.get("videoId"):
            continue
        vtype = it.get("videoType")
        official = vtype in _YT_OFFICIAL
        name = _YT_TITLE_JUNK.sub("", it.get("title") or "").strip()
        channel = ", ".join(a.get("name", "") for a in it.get("artists") or []
                            if isinstance(a, dict) and a.get("name"))
        if " - " in name:
            artist_name, track = (p.strip() for p in name.split(" - ", 1))
        elif official:
            artist_name, track = channel, name
        else:
            continue  # an upload that doesn't say which track it is
        results.append({
            "trackName": track,
            "artistName": artist_name,
            "videoId": it["videoId"],
            "official": official,
            "length": it.get("duration_seconds") or 0,
            # Uploads are named by whoever uploaded them: never trusted for
            # artist/title corrections, only for their genre words.
            "untrusted": not official,
            # Art tracks show the release cover; music videos show a frame.
            "artworkUrl": (_yt_art(it.get("thumbnails"))
                           if vtype == "MUSIC_VIDEO_TYPE_ATV" else ""),
        })
    # Other videos of the same track, whose tags are read when the best
    # match's own tags name no genre.
    for r in results:
        key = _yt_norm(r["trackName"])
        r["peerIds"] = [o["videoId"] for o in results
                        if o is not r and _yt_norm(o["trackName"]) == key][:3]
    _catalog_cache_put(cache_key, results)
    return _catalog_cache[cache_key]


def _youtube_video(video_id) -> dict:
    """Tags and dates of one YouTube video (cached)."""
    if not video_id:
        return {}
    cache_key = f"youtube:video2:{video_id}"
    cached = _catalog_cache_get(cache_key)
    if cached is not None:
        return cached[0] if cached else {}
    yt = _ytmusic_client()
    if yt is None:
        return {}
    try:
        song = yt.get_song(video_id) or {}
    except Exception:
        return {}
    vd = song.get("videoDetails") or {}
    mf = (song.get("microformat") or {}).get("microformatDataRenderer") or {}
    desc = vd.get("shortDescription") or mf.get("description") or ""
    released = re.search(r"Released on:\s*(\d{4})", desc)
    info = {
        "tags": [str(t) for t in (list(mf.get("tags") or []) + list(vd.get("keywords") or []))][:40],
        "channel": str(vd.get("author") or ""),
        "videoTitle": str(vd.get("title") or mf.get("title") or ""),
        "released": released.group(1) if released else "",
        "published": (mf.get("publishDate") or mf.get("uploadDate") or "")[:4],
    }
    _catalog_cache_put(cache_key, [info])
    return _catalog_cache[cache_key][0]


# Other spellings of genres seen in YouTube tags.
_GENRE_ALIASES = {
    "dnb": "Drum & Bass", "d&b": "Drum & Bass", "d n b": "Drum & Bass",
    "drum and bass": "Drum & Bass", "drum n bass": "Drum & Bass",
    "drum'n'bass": "Drum & Bass", "drumandbass": "Drum & Bass",
    "liquid drum and bass": "Liquid DnB", "liquid dnb": "Liquid DnB",
    "liquid funk": "Liquid DnB", "jump-up": "Jump Up", "jumpup": "Jump Up",
    "techhouse": "Tech House", "deephouse": "Deep House",
    "afrohouse": "Afro House", "progressive": "Progressive House",
    "ukg": "UK Garage", "uk garage": "UK Garage", "2 step": "UK Garage",
    "psy trance": "Psytrance", "psy": "Psytrance", "goa": "Psytrance",
    "nu disco": "Nu-Disco", "nudisco": "Nu-Disco", "italo": "Italo Disco",
    "hard style": "Hardstyle", "breakbeats": "Breakbeat", "brostep": "Dubstep",
    "acid": "Acid Techno", "minimal techno": "Minimal Techno",
    "chillout": "Downtempo", "chill out": "Downtempo",
    # Beyond electronic music: genres DJs file under too.
    "afrobeats": "Afrobeats", "afrobeat": "Afrobeats", "afro beats": "Afrobeats",
    "afropop": "Afrobeats", "afro pop": "Afrobeats", "naija": "Afrobeats",
    "amapiano": "Amapiano", "gqom": "Gqom", "bongo flava": "Bongo Flava",
    "hip hop": "Hip Hop", "hiphop": "Hip Hop", "rap": "Hip Hop",
    "r&b": "R&B", "rnb": "R&B", "r and b": "R&B",
    "dancehall": "Dancehall", "reggae": "Reggae", "reggaeton": "Reggaeton",
}


# Regional and club styles, and what each is filed under: the first name that is
# in the user's genre list.
_REGIONAL_GENRES = {
    "3 step": ("3-Step", "Amapiano"), "3step": ("3-Step", "Amapiano"),
    "private school": ("Amapiano",), "piano log drum": ("Amapiano",),
    "bacardi": ("Bacardi", "Amapiano"), "barcadi": ("Bacardi", "Amapiano"),
    "sgubhu": ("Amapiano", "Gqom"), "gqom tech": ("Gqom",),
    "afro tech": ("Afro Tech", "Afro House"), "ancestral house": ("Afro House",),
    "afro deep": ("Afro House", "Deep House"), "afro latin": ("Afro House",),
    "alte": ("Afrobeats",), "afro fusion": ("Afrobeats",), "afro swing": ("Afroswing", "Afrobeats"),
    "afroswing": ("Afroswing", "Afrobeats"), "street pop": ("Afrobeats",),
    "azonto": ("Afrobeats",), "highlife": ("Highlife", "Afrobeats"), "hiplife": ("Highlife", "Afrobeats"),
    "coupe decale": ("Coupé-Décalé", "Afrobeats"), "ndombolo": ("Ndombolo", "Afrobeats"),
    "kuduro": ("Kuduro", "Afro House"), "singeli": ("Singeli", "Bongo Flava"),
    "gengetone": ("Gengetone", "Dancehall"), "arbantone": ("Gengetone", "Dancehall"),
    "kompa": ("Kompa", "Zouk"), "zouk": ("Zouk", "Kompa"), "kizomba": ("Kizomba", "Zouk"),
    "soca": ("Soca", "Dancehall"), "bouyon": ("Bouyon", "Soca", "Dancehall"),
    "dembow": ("Dembow", "Reggaeton"), "neo perreo": ("Reggaeton",), "perreo": ("Reggaeton",),
    "urbano latino": ("Reggaeton",), "baile funk": ("Baile Funk", "Brazilian Funk", "Reggaeton"),
    "funk carioca": ("Baile Funk", "Brazilian Funk", "Reggaeton"),
    "brazilian bass": ("Brazilian Bass", "Tech House"), "guaracha": ("Guaracha", "Tech House"),
    "jersey club": ("Jersey Club", "House"), "baltimore club": ("Jersey Club", "Breakbeat"),
    "trap": ("Trap", "Hip Hop"), "uk drill": ("Drill", "Hip Hop"), "drill": ("Drill", "Hip Hop"),
    "grime": ("Grime", "Hip Hop"), "boom bap": ("Hip Hop",), "new jack swing": ("R&B",),
    "neo soul": ("R&B",), "lovers rock": ("Reggae",), "ragga": ("Dancehall",),
    "bassline": ("Bassline", "Speed Garage", "UK Garage"), "uk funky": ("UK Funky", "UK Garage"),
    "organic house": ("Organic House", "Deep House"), "latin house": ("Latin House", "House"),
    "slap house": ("Slap House", "House"), "piano house": ("House",), "big room": ("Big Room", "House"),
    "electro house": ("Electro House", "House"), "french house": ("French House", "House"),
    "peak time techno": ("Techno",), "melodic house": ("Melodic House", "Progressive House"),
    "jungle": ("Jungle", "Drum & Bass"), "gabber": ("Hardcore",), "frenchcore": ("Hardcore",),
}


def get_genre_list() -> list[str]:
    """The genres tracks may be tagged with (Settings → Genres)."""
    custom = load_config().get("genres")
    if isinstance(custom, list):
        names = [str(g).strip() for g in custom if str(g).strip()]
        if names:
            return list(dict.fromkeys(names))
    return list(DEFAULT_GENRES)


def set_genre_list(genres=None) -> dict:
    """Save the genre list (None or empty: back to the default)."""
    cfg = load_config()
    names = [str(g).strip()[:40] for g in genres or [] if str(g).strip()]
    names = list(dict.fromkeys(names))[:200]
    if names and names != DEFAULT_GENRES:
        cfg["genres"] = names
    else:
        cfg.pop("genres", None)
    save_config(cfg)
    return get_genre_settings()


def get_genre_settings() -> dict:
    lst = get_genre_list()
    return {"list": lst, "default": lst == DEFAULT_GENRES}


_genre_vocab_memo: dict = {}


def _genre_vocab():
    """(names by lower case, genre words → name, regex) for the genre list."""
    genres = tuple(get_genre_list())
    v = _genre_vocab_memo.get(genres)
    if v is None:
        names = {g.lower(): g for g in genres}
        words = {**{a: next(names[t.lower()] for t in to if t.lower() in names)
                    for a, to in _REGIONAL_GENRES.items() if any(t.lower() in names for t in to)},
                 **{a: names[t.lower()] for a, t in _GENRE_ALIASES.items() if t.lower() in names},
                 **names}
        rx = re.compile(r"(?<![\w&'])(" + "|".join(
            re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")(?![\w&'])")
        v = _genre_vocab_memo[genres] = (names, words, rx)
    return v


def normalize_genre(raw: str) -> str:
    """Map a genre name from a source onto the genre list ("" if none fits):
    exact name, another spelling ("dnb"), or a listed genre it names
    ("Melodic Techno" → "Techno" when only Techno is listed)."""
    if not raw:
        return ""
    names, words, rx = _genre_vocab()
    for part in re.split(r"\s*[/,;|]\s*", str(raw).strip()):
        w = re.sub(r"[\s_\-]+", " ", part.lower()).strip()
        if w in words:
            return words[w]
        found = rx.findall(w)
        if found:
            return words[max(found, key=len)]
    return ""


def genre_from_words(words) -> str:
    """The genre YouTube tags agree on most ("" when none names one).

    A tag that is exactly a genre ("tech house") counts double a tag that
    mentions one ("best tech house 2024"); ties go to the more specific name
    ("tech house" over "house").
    """
    _names, vocab, rx = _genre_vocab()
    votes: dict[str, int] = {}
    for w in words or []:
        w = re.sub(r"[\s_\-]+", " ", str(w).lower()).strip()
        found = rx.findall(w)
        if not found:
            continue
        g = vocab[max(found, key=len)]
        votes[g] = votes.get(g, 0) + (2 if w in vocab else 1)
    if not votes:
        return ""
    return max(votes, key=lambda g: (votes[g], len(g)))


def _youtube_details(rec: dict) -> dict:
    """Genre from the video's tags (or the same track's other videos), and
    the year: the release date YouTube prints for art tracks, or the upload
    year of an official music video (never of someone else's upload)."""
    genre = year = country = mood = ""
    for vid in [rec.get("videoId")] + list(rec.get("peerIds") or []):
        info = _youtube_video(vid)
        if not info:
            continue
        if vid == rec.get("videoId"):
            year = info.get("released") or (info.get("published") if rec.get("official") else "")
        words = [*(info.get("tags") or []), info.get("channel"), info.get("videoTitle")]
        said = country_genre_from_words(words)
        country, mood = country or said["country"], mood or mood_from_words(words)
        genre = said["genre"]
        if genre:
            break
    if genre and country:
        genre = normalize_country_genre(genre, country)["genre"]
    return {"primaryGenreName": genre, "releaseDate": year, "country": country, "mood": mood}


def youtube_search(artist: str, title: str) -> dict | None:
    """Look a track up on YouTube (no API key needed). See _catalog_lookup."""
    return _catalog_lookup("YouTube", _youtube_query, artist, title, details=_youtube_details)


GOOGLE_SEARCH_PROMPT = """Search Google for this music track and report its details.
Artist: {artist}
Title: {title}

Reply with only a JSON object, no other text:
{{"found": true, "artist": "...", "title": "...", "country": "...", "genre": "...", "base_genre": "...", "canonical_genre": "...", "year": "YYYY", "mood": "..."}}

- artist and title: as officially released (spelling and capitalisation); the title without remix or mix info.
- genre: the track's main genre as listed by its label, or Beatport, given as exactly one of: {genres}. Pick the closest; use "" if none fits.
- country: the country the main artist (or the song's scene) is from, in English: "Uganda", "Nigeria", "DR Congo", "Jamaica", "United States". Look the artist up; the label's or the listener's country doesn't count.
- base_genre: the kind of music, without the country. Be specific, and listen to the difference between melodic and uptempo: Afrosoul is not Afrobeats, Roots Reggae is not Dancehall. Use the scene's own name where it has one: {styles}.
- canonical_genre: country and genre together, e.g. "Ugandan Reggae", "Kenyan Pop", "Naija Afrosoul", "Rwanda Afrobeats", "US Hip-Hop"; a style named after its home keeps its name ("Gengetone", "Amapiano").
- mood: one of {moods}; "" if unsure.
- year: the year the track was first released (not a re-release, remaster, compilation or upload date). When the title names a remix or edit, the year that remix came out.
- If the search results don't clearly identify this exact track, reply {{"found": false}}. Never guess.
"""


# Several songs in one request: the same questions, one answer for each.
GOOGLE_BATCH_PROMPT = "Search Google for each of these {count} music tracks. Search for every one " \
    "separately, and report the details of each.\n{songs}\n\nReply with only a JSON array holding one object " \
    "per track, no other text:\n[{{\"n\": 1, " + GOOGLE_SEARCH_PROMPT.split("no other text:\n{{", 1)[1].replace(
        "}}\n", "}}, ...]\n- n: the number of the track in the list above.\n", 1).replace(
        'reply {{"found": false}}', 'answer {{"n": 1, "found": false}} for it')
GOOGLE_SONGS = 5          # songs in one request; more, and Gemini searches for only some of them

# Google lookups run ahead of the file being processed, several at a time
# (prefetch_google), so most files find their answer already waiting.
GOOGLE_PARALLEL = int(os.environ.get("CRATEMATE_GOOGLE_PARALLEL", "4") or 4)
_google_inflight: dict = {}
_google_lock = threading.Lock()
_google_prefetch = {"pool": None}


# The follow-up search for tracks still missing tags: searches harder.
GOOGLE_DEEP_PROMPT = GOOGLE_SEARCH_PROMPT.replace(
    "Search Google for this music track and report its details.",
    "Search Google thoroughly for this music track and report its details. The first "
    "search didn't settle it, so try several searches: Beatport, Traxsource, Juno, "
    "Apple Music, Spotify, Bandcamp, SoundCloud, the label's and the artist's own pages, "
    "and other spellings of the artist and title (without 'feat.', with '&' or 'x', "
    "accents removed).")

# Waits (seconds) before retrying Google after "too many requests" or a server error.
# Its limits count per minute, so after these there is room again.
GOOGLE_RETRY_WAITS = (2, 6, 15, 30, 45)
GOOGLE_PATIENCE = sum(GOOGLE_RETRY_WAITS)


def _google_key(artist_q: str, title_q: str, deep: bool = False) -> str:
    return f"google{'-deep' if deep else ''}3:{artist_q} {title_q}".strip().lower()


def _google_query(artist_q: str, title_q: str, deep: bool = False) -> list:
    """Gemini with Google Search grounding: Gemini searches Google for the
    track and answers from the results. Uses the Gemini API key. `deep` is
    the harder follow-up search for tracks still missing tags."""
    if not GEMINI_API_KEY or _catalog_state["google_disabled"]:
        return []
    cache_key = _google_key(artist_q, title_q, deep)
    cached = _catalog_cache_get(cache_key)
    if cached is not None:
        return cached
    with _google_lock:
        fut = _google_inflight.get(cache_key)
    if fut is None and _catalog_cache_get(cache_key) is not None:
        return _catalog_cache_get(cache_key)  # it came in just now
    if fut is not None:  # already being looked up ahead: wait for that answer
        try:
            return fut.result(timeout=GOOGLE_PATIENCE + 60) or []
        except Exception:
            return []
    return _google_fetch_inner(artist_q, title_q, cache_key, deep)


def prefetch_google(pairs) -> None:
    """Start Google lookups for upcoming (artist, title) pairs, GOOGLE_SONGS in each
    request and GOOGLE_PARALLEL requests at a time, so the answers are ready when
    each file is reached."""
    if (not GEMINI_API_KEY or _catalog_state["google_disabled"]
            or "Google Search" not in [n for n, _ in _active_tag_sources()]):
        return
    from concurrent.futures import Future, ThreadPoolExecutor
    pool = _google_prefetch.get("pool")
    if pool is None:
        pool = ThreadPoolExecutor(max_workers=max(1, GOOGLE_PARALLEL),
                                  thread_name_prefix="cm-google-ahead")
        _google_prefetch["pool"] = pool
    songs = []
    for artist, title in pairs:
        if not title:
            continue
        # The same query lookup_tags will make (see _catalog_lookup).
        a = re.sub(r"\s*\([^)]+\)\s*$", "", artist).strip() if artist else ""
        key = _google_key(a, title)
        if _catalog_cache_get(key) is not None:
            continue
        with _google_lock:
            if key in _google_inflight:
                continue
            _google_inflight[key] = Future()
        songs.append((a, title, key))
    for i in range(0, len(songs), GOOGLE_SONGS):
        pool.submit(_google_fetch_many, songs[i:i + GOOGLE_SONGS])


def _google_fetch_many(songs: list[tuple[str, str, str]]) -> None:
    """One request for several songs. What it doesn't answer clearly is asked on its own."""
    got: dict[str, list] = {}
    try:
        if len(songs) > 1 and not _catalog_state["google_disabled"]:
            prompt = GOOGLE_BATCH_PROMPT.format(
                count=len(songs), genres=", ".join(get_genre_list()), styles=google_styles(),
                moods=", ".join(MOODS), songs="\n".join(
                    f"{n}. Artist: {a or '(unknown)'} | Title: {t}" for n, (a, t, _) in enumerate(songs, 1)))
            rows = _google_ask(prompt, many=True)
            for row in rows if isinstance(rows, list) else ():
                n = row.get("n") if isinstance(row, dict) else None
                if not str(n).isdigit() or not 0 < int(n) <= len(songs):
                    continue
                _, title, key = songs[int(n) - 1]
                if row.get("found") and _title_similarity(strip_version_info(str(row.get("title") or "")),
                                                          strip_version_info(title)) < 0.5:
                    continue  # the numbers got mixed up
                got[key] = _google_record(row)
                _catalog_cache_put(key, got[key])
    except Exception as e:  # noqa: BLE001 — each is asked on its own then
        print(f"    Google Search (AI) failed: {str(e)[:120]}")
    for _, _, key in songs:  # those that have an answer needn't wait for the rest
        if key in got:
            _google_answered(key, got[key])
    for a, t, key in songs:
        if key not in got:
            try:
                _google_answered(key, _google_fetch_inner(a, t, key))
            except Exception:  # noqa: BLE001
                _google_answered(key, [])


def _google_answered(key: str, results: list) -> None:
    with _google_lock:
        fut = _google_inflight.pop(key, None)
    if fut is not None and not fut.done():
        fut.set_result(results)


def stop_google_prefetch() -> None:
    """Drop Google lookups that haven't started (cancelled or finished run)."""
    pool = _google_prefetch.pop("pool", None)
    _google_prefetch["pool"] = None
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)
    with _google_lock:
        left = list(_google_inflight.values())
        _google_inflight.clear()
    for fut in left:
        if not fut.done():
            fut.set_result([])


# The strict answer format (structured output) for Google Search (AI).
GOOGLE_ANSWER_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "found": {"type": "BOOLEAN"},
        "artist": {"type": "STRING"},
        "title": {"type": "STRING"},
        "country": {"type": "STRING"},
        "genre": {"type": "STRING"},
        "base_genre": {"type": "STRING"},
        "canonical_genre": {"type": "STRING"},
        "year": {"type": "STRING"},
        "mood": {"type": "STRING"},
    },
    "required": ["found"],
}


class _Gate:
    """All Google requests go through here: a few at a time and, once Google says
    "too many requests", slower for everyone until it is content again."""

    def __init__(self):
        self.lock, self.slots = threading.Lock(), threading.BoundedSemaphore(max(1, GOOGLE_PARALLEL))
        self.reset()

    def reset(self) -> None:
        self.until, self.gap, self.told = 0.0, 0.0, False

    def turn(self) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                if now >= self.until:
                    self.until = now + self.gap
                    return
                left = self.until - now
            time.sleep(min(left, 0.5))
            if _catalog_state["google_disabled"]:
                return

    def refused(self, wait: float) -> None:
        with self.lock:
            self.until = max(self.until, time.monotonic() + wait)
            self.gap = min(6.0, max(0.5, self.gap * 2)) if wait else 0.0
            told, self.told = self.told, True
        if not told:
            print("    Google Search (AI) is at its limit for the moment: going slower, no song is left out")

    def answered(self) -> None:
        with self.lock:
            self.gap = self.gap * 0.85 if self.gap > 0.1 else 0.0


_google_gate = _Gate()


def _google_wait(resp, wait: float) -> float | None:
    """How long Google wants us to wait; None when its limit for today is used up."""
    try:
        wait = max(wait, min(60, int(resp.headers.get("Retry-After", 0))))
    except (TypeError, ValueError, AttributeError):
        pass
    try:
        details = (resp.json().get("error") or {}).get("details") or []
        if any("perday" in str(v.get("quotaId", "")).lower() for d in details for v in d.get("violations") or ()):
            return None
        asked = [float(str(d["retryDelay"]).rstrip("s")) for d in details if d.get("retryDelay")]
        return max([wait, *(min(60.0, a) for a in asked)])
    except (AttributeError, TypeError, ValueError):
        return wait


def _google_post(prompt: str, structured: bool = True, many: bool = False):
    """POST one grounded request; retries "too many requests" (429) and
    server errors (5xx), as long as Google asks to wait. Returns the response.
    `structured` asks for the strict answer format (GOOGLE_ANSWER_SCHEMA)."""
    config = {"temperature": 0}
    if structured:
        row = GOOGLE_ANSWER_SCHEMA
        config.update(responseMimeType="application/json", responseSchema=row if not many else {
            "type": "ARRAY", "items": {**row, "properties": {"n": {"type": "INTEGER"}, **row["properties"]},
                                       "required": ["n", "found"]}})
    resp = None
    for n, wait in enumerate((*GOOGLE_RETRY_WAITS, None)):
        _google_gate.turn()
        if _catalog_state["google_disabled"]:
            return None
        with _google_gate.slots:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{GEMINI_MODEL}:generateContent",
                headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY},
                json={"contents": [{"parts": [{"text": prompt}]}],
                      "tools": [{"google_search": {}}],
                      "generationConfig": config},
                timeout=60 if many else 25,
            )
        if resp.status_code == 429:
            wait = _google_wait(resp, wait) if wait is not None else None
            if wait is None:
                return resp
            _google_gate.refused(wait)
        elif resp.status_code >= 500:
            if wait is None or n >= 3:
                return resp
            time.sleep(wait)
        else:
            _google_gate.answered()
            return resp
    return resp


def _google_ask(prompt: str, many: bool = False):
    """Google's answer as JSON, {} or [] when it holds nothing usable, None when there is none."""
    if _catalog_state["google_disabled"]:
        return None
    try:
        resp = _google_post(prompt, _catalog_state.get("google_structured", True), many)
        if resp is not None and resp.status_code == 400 \
                and _catalog_state.get("google_structured", True):
            # This model can't combine a strict answer format with Google
            # Search: ask for plain JSON text from now on.
            _catalog_state["google_structured"] = False
            resp = _google_post(prompt, False, many)
        if resp is None:
            return None
        if resp.status_code == 429:
            # Still refused after all the waiting, or today's limit is used up.
            if not _catalog_state["google_disabled"]:
                today = _google_wait(resp, 0) is None
                _catalog_state["google_disabled"], _catalog_state["google_quota"] = True, "day" if today else True
                if today:
                    catalog()["google:rest"] = {"t": int(time.time())}
                    catalog().save()
                print("    Google Search (AI): Gemini's limit " + ("for today " if today else "") +
                      "is reached. Songs without all their tags are searched again later")
            return None
        if resp.status_code >= 500:
            print(f"    Google Search (AI) is having problems (HTTP {resp.status_code}) — "
                  f"what is missing will be searched again")
            return None  # not cached: a later run asks again
        resp.raise_for_status()
        cand = (resp.json().get("candidates") or [{}])[0]
    except requests.exceptions.HTTPError as e:
        # The key or model was refused: every request would fail the same way.
        if _catalog_state["google_disabled"]:
            return None
        _catalog_state["google_disabled"] = True
        print("    Google Search (AI) unavailable — skipping it for the rest of this run")
        _report_gemini_error(e)
        return None
    except (requests.ConnectionError, requests.Timeout):
        _catalog_state["net_errors"] += 1
        print("    Google Search (AI) didn't answer in time")
        return None
    except Exception as e:
        print(f"    Google Search (AI) failed: {str(e)[:120]}")
        return None
    text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts") or []
                   if isinstance(p, dict))
    grounding = cand.get("groundingMetadata") or {}
    empty: list | dict = [] if many else {}
    # Only answers that came from an actual Google search are used.
    if not (grounding.get("groundingChunks") or grounding.get("webSearchQueries")):
        return empty
    m = re.search(r"\[.*\]" if many else r"\{.*\}", text, re.DOTALL)
    try:
        data = json.loads(m.group(0)) if m else empty
    except json.JSONDecodeError:
        data = empty
    return data if isinstance(data, type(empty)) else empty


def google_rests() -> bool:
    """Today's searches were used up a short while ago."""
    return time.time() - (catalog().get("google:rest") or {}).get("t", 0) < 3 * 3600


def _google_record(data: dict) -> list:
    """One song's answer in the form the other sources use."""
    if not (data.get("found") and data.get("title")):
        return []
    year = str(data.get("year") or "").strip()[:4]
    if year.isdigit() and int(year) > time.localtime().tm_year:
        year = ""  # a release year can't be in the future
    said = google_genre(data)
    return [{
        "trackName": str(data.get("title") or "").strip(),
        "artistName": str(data.get("artist") or "").strip(),
        # "Afrobeats / Afro-Pop" → "Afrobeats": always a genre from the list
        "primaryGenreName": said["genre"],
        "country": said["country"],
        "mood": str(data.get("mood") or "").strip(),
        "releaseDate": year if year.isdigit() else "",
    }]


def _google_fetch_inner(artist_q: str, title_q: str, cache_key: str,
                        deep: bool = False, prompt: str = "") -> list:
    data = _google_ask(prompt or (GOOGLE_DEEP_PROMPT if deep else GOOGLE_SEARCH_PROMPT).format(
        artist=artist_q or "(unknown)", title=title_q,
        genres=", ".join(get_genre_list()), styles=google_styles(), moods=", ".join(MOODS)))
    if data is None:
        return []
    _catalog_cache_put(cache_key, _google_record(data))
    return _catalog_cache[cache_key]


def google_styles() -> str:
    """The styles to name in a prompt: with a genre list of your own, only that."""
    return ", ".join(get_genre_list() if "genres" in load_config() else regional_styles())


def google_genre(data: dict) -> dict:
    """Country and genre from Google's answer: the first of its names that fits the list."""
    got = {"country": "", "genre": ""}
    for field in ("canonical_genre", "base_genre", "genre"):
        got = normalize_country_genre(str(data.get(field) or ""), str(data.get("country") or ""))
        if got["genre"]:
            break
    return got


def google_search(artist: str, title: str) -> dict | None:
    """Look a track up with Google Search (AI) — Gemini grounded in Google
    Search results. See _catalog_lookup."""
    return _catalog_lookup("Google Search", _google_query, artist, title)


def google_search_deep(artist: str, title: str) -> dict | None:
    """The follow-up Google Search (AI) for a track still missing tags."""
    return _catalog_lookup("Google Search",
                           lambda a, t: _google_query(a, t, deep=True), artist, title)


_SETTLE = """
Other sources disagree about this track:
{said}
{length}Find out which is right, from pages that say so: the label's or the artist's own page, Discogs, Beatport,
Wikipedia, Apple Music. Later years are often re-releases, remasters or uploads of the same song; a different
song with the same title may have an earlier one. Report what the evidence supports, also when it is neither."""


def google_settle(artist: str, title: str, disputes: dict[str, list[dict]], length: float = 0) -> dict | None:
    """Gemini searches again for what the sources disagree about, and is told what each says."""
    said = "\n".join(f"- {f}: " + "; ".join(f"{o['value']} ({o['from']})" for o in options)
                     for f, options in disputes.items())
    lasts = f"The recording lasts {int(length) // 60}:{int(length) % 60:02d}. " if length else ""
    prompt = (GOOGLE_DEEP_PROMPT.format(artist=artist or "(unknown)", title=title, genres=", ".join(get_genre_list()),
                                        styles=google_styles(), moods=", ".join(MOODS))
              + _SETTLE.format(said=said, length=lasts))
    key = f"google-settle:{artist} {title} {said}".lower()

    def query(a: str, t: str) -> list:
        known = _catalog_cache_get(key)
        return known if known is not None else _google_fetch_inner(a, t, key, prompt=prompt)
    return _catalog_lookup("Google Search", query, artist, title)


# Confidence threshold for trusting a source's artist/title over the
# filename-parsed values. At/above this, the source fixes casing,
# punctuation, and garbled scene titles from messy downloads.
CATALOG_CANONICAL_CONF = 0.8


# Minimum similarity between the catalog title and the filename-parsed title for
# the catalog title to be adopted. High enough to allow casing/punctuation/typo
# fixes, low enough to reject structural changes (dropped subtitles, wrong
# matches like 'Calling (Lose My Mind)' → 'Calling').
CATALOG_TITLE_SIM_MIN = 0.7

# Mix/version descriptors stripped from an API title so the filename-parsed mix
# can be re-appended without duplication — this is what preserves Extended /
# Remix / Radio info even when the catalog lists only the original cut.
_VERSION_KEYWORDS = (r"mix|mixed|remix|edit|dub|version|extended|original|radio|"
                     r"club|vip|instrumental|vocal|acapella|rework|bootleg|"
                     r"remaster(?:ed)?")
_VERSION_PARENS = re.compile(
    rf"\s*[\(\[][^\)\]]*\b(?:{_VERSION_KEYWORDS})\b[^\)\]]*[\)\]]", re.IGNORECASE)
_VERSION_DASH = re.compile(
    rf"\s*[-–]\s*[^-–]*\b(?:{_VERSION_KEYWORDS})\b.*$", re.IGNORECASE)
# Collaboration credits the catalog bakes into titles (e.g. '(feat. X)',
# '(Avicii vs. Nicky Romero)') — stripped so filenames stay clean.
_COLLAB_PARENS = re.compile(
    r"\s*[\(\[][^\)\]]*\b(?:feat\.?|ft\.?|featuring|with|vs\.?|versus)\b[^\)\]]*[\)\]]",
    re.IGNORECASE)
# Artist-credit separators, for detecting when the catalog would drop a collaborator.
_ARTIST_SEP = re.compile(
    r"\s*(?:&|,|;|/|\+|\bx\b|\bvs\.?\b|\bfeat\.?\b|\bft\.?\b|\bfeaturing\b|"
    r"\bwith\b|\band\b)\s*", re.IGNORECASE)


def strip_version_info(title: str) -> str:
    """Remove mix/version and collaboration descriptors from an API title
    (e.g. '(Extended Mix)', ' - Radio Edit', '(feat. X)', '(A vs. B)') so a
    clean base title remains and the filename-parsed mix can be re-appended."""
    title = _VERSION_PARENS.sub("", title)
    title = _COLLAB_PARENS.sub("", title)
    title = _VERSION_DASH.sub("", title)
    return re.sub(r"\s+", " ", title).strip()


def _title_similarity(a: str, b: str) -> float:
    """Punctuation-insensitive similarity ratio between two titles."""
    import difflib
    na = re.sub(r"\s+", " ", _DEDUP_NORM.sub("", a.lower())).strip()
    nb = re.sub(r"\s+", " ", _DEDUP_NORM.sub("", b.lower())).strip()
    if not na or not nb:
        return 0.0
    return difflib.SequenceMatcher(None, na, nb).ratio()


def _artist_tokens(s: str) -> list[str]:
    """Split a credit string into normalized individual artist names."""
    return [re.sub(r"\s+", " ", p).strip().lower()
            for p in _ARTIST_SEP.split(s or "") if p.strip()]


def _drops_artist(parsed: str, canonical: str) -> bool:
    """True if adopting ``canonical`` would drop an artist present in ``parsed``
    (e.g. 'Duty Paid & Groove Decapitation' → 'Duty Paid', or losing a '(NZ)'
    disambiguator). Expansions and pure casing changes are allowed."""
    cset = _artist_tokens(canonical)
    for p in _artist_tokens(parsed):
        if not any(p == c or p in c for c in cset):
            return True
    return False


def canonical_base_title(parsed_title: str, match: dict | None) -> str:
    """Choose the base (mix-less) title to use for a track.

    Adopts the catalog's canonical title only when confident, the match is not a
    compilation, and — after stripping version/collab descriptors — it's a
    close variant of the filename-parsed title (so casing/punctuation/typos are
    fixed, but dropped subtitles and wrong matches are rejected). Otherwise
    keeps the filename-parsed title. Never returns an empty string.
    """
    if not (match and match.get("confidence", 0) >= CATALOG_CANONICAL_CONF):
        return parsed_title
    if match.get("is_compilation"):
        return parsed_title
    ct = strip_version_info(match.get("canonical_title", ""))
    if not ct:
        return parsed_title
    if _title_similarity(ct, parsed_title) < CATALOG_TITLE_SIM_MIN:
        return parsed_title
    return ct


def canonical_artist_name(parsed_artist: str, match: dict | None) -> str:
    """Choose the artist name to use for a track.

    Adopts the catalog's canonical artist only when confident, not a compilation, and
    it doesn't drop a collaborator from the parsed credit. This fixes casing and
    expands credits (e.g. 'Baron Von Trax' → 'Baron Von Trax & Centre Court')
    without losing co-artists or disambiguators. Otherwise keeps the parsed
    artist.
    """
    if not (match and match.get("confidence", 0) >= CATALOG_CANONICAL_CONF):
        return parsed_artist
    if match.get("is_compilation"):
        return parsed_artist
    ca = (match.get("canonical_artist") or "").strip()
    if not ca or _drops_artist(parsed_artist, ca):
        return parsed_artist
    return ca


# The tag sources. All are asked at the same time for every file, as a team:
# a tag that two of them agree on is taken (see lookup_tags). Google also searches a few files ahead.
TAG_SOURCES = (("Google Search", "google_search"),
               ("YouTube Music", "ytmusic_search"),
               ("YouTube", "youtube_search"))
TAG_SOURCE_NAMES = tuple(n for n, _ in TAG_SOURCES)


def tag_source_ready(name: str) -> bool:
    """False for a source that needs a key the user hasn't set."""
    if name == "Google Search":
        return bool(GEMINI_API_KEY)  # Google Search (AI) runs through Gemini
    return True


def _active_tag_sources() -> list[tuple[str, str]]:
    """All of them; Google needs its key. None in tests that mustn't go online."""
    if os.environ.get("CRATEMATE_OFFLINE"):
        return []
    return [(n, fn) for n, fn in TAG_SOURCES if tag_source_ready(n)]


# Fields the online sources supply. Genre and year are written as tags;
# artist and title are corrections (only when a source is confident, see
# canonical_artist_name / canonical_base_title); cover art is embedded.
# BPM, key and the rest are never touched: DJ software analyses those.
TAG_FIELDS = ("genre", "year", "artist", "title", "art_url")

# A few workers per source: all sources are asked at the same time, each for
# a few files at once, and a slow source never builds up a backlog (unstarted
# requests are cancelled).
_source_pools: dict = {}
_SOURCE_WORKERS = {"Google Search": 12}  # most only wait for an answer that is on its way (see _Gate)


def _source_pool(name: str):
    if name not in _source_pools:
        from concurrent.futures import ThreadPoolExecutor
        _source_pools[name] = ThreadPoolExecutor(
            max_workers=_SOURCE_WORKERS.get(name, 5), thread_name_prefix=f"cm-{name.replace(' ', '')}")
    return _source_pools[name]


# How the sources did during the current operation (reset at its start).
_source_stats: dict[str, dict] = {}
_source_stats_lock = threading.Lock()


def reset_source_stats() -> None:
    with _source_stats_lock:
        _source_stats.clear()
    # A source that was down or over its limit gets another chance in each run.
    for k in _catalog_state:
        if k.endswith("_disabled") or k in ("google_quota", "net_errors"):
            _catalog_state[k] = 0 if k == "net_errors" else False
    _google_gate.reset()


def _stat(name: str, **inc) -> None:
    with _source_stats_lock:
        st = _source_stats.setdefault(name, {"asked": 0, "answered": 0, "matched": 0,
                                             "won": 0, "rescued": 0, "seconds": 0.0})
        for k, v in inc.items():
            st[k] += v


def source_stats() -> list[dict]:
    """Per source: lookups asked, answered, matched, won and average answer time."""
    with _source_stats_lock:
        rows = []
        for name in TAG_SOURCE_NAMES:
            st = _source_stats.get(name)
            if not st or not st["asked"]:
                continue
            avg = st["seconds"] / st["answered"] if st["answered"] else None
            rows.append({"source": name, "asked": st["asked"], "answered": st["answered"],
                         "matched": st["matched"], "won": st["won"],
                         "rescued": st["rescued"],
                         "avg_seconds": round(avg, 2) if avg is not None else None})
        return rows


def report_source_stats() -> None:
    """Print and report the tag-source summary for the operation that just ran."""
    rows = source_stats()
    if not rows:
        return
    print(f"\n  {C_BOLD}Tag sources{C_RESET}  {C_DIM}(won = tagged the file first){C_RESET}")
    for r in sorted(rows, key=lambda r: -r["won"]):
        avg = f"{r['avg_seconds']:.1f}s" if r["avg_seconds"] is not None else "—"
        print(f"  {r['source']:<14} won {r['won']:>4}  matched {r['matched']:>4}/"
              f"{r['answered']:<4}  avg answer {avg}"
              + (f"  filled missing tags for {r['rescued']}" if r["rescued"] else ""))
    _report("source_stats", sources=rows)


AGREE_WAIT = 8.0    # seconds the other sources get to confirm an answer that has everything
COUNTRY_WAIT = 6.0  # seconds the other sources get to say where a new artist is from


def link_country(artist: str, title: str, match: dict, answers: list[dict]) -> None:
    """Put the artist's country into the genre: "Reggae" → "Ugandan Reggae"."""
    known = artist_country(artist)
    said = next((a["country"] for a in answers if a.get("country")), "")
    by_search = next((a["country"] for a in answers if a.get("country") and a.get("source") == "Google Search"), "")
    country = by_search or known or said
    if by_search or said and not known:
        remember_country(artist, country, sure=bool(by_search))
    match["mood"] = next((a["mood"] for a in answers if a.get("mood")), "")
    if match["mood"]:
        remember_mood(artist, title, match["mood"])
    if match.get("genre"):
        got = normalize_country_genre(match["genre"], country)
        match["genre"], country = got["genre"] or match["genre"], got["country"]
    match["country"] = country


def lookup_tags(artist: str, title: str, want=TAG_FIELDS, log=None, mix: str = "", length: float = 0) -> dict | None:
    """Ask every switched-on tag source at the same time, as a team: what two of them
    agree on tags the file.

    The rest are not waited for once genre and year are agreed, nor longer than
    AGREE_WAIT seconds after one of them had everything. Where they contradict each
    other, Google searches again and is shown what each says (google_settle); what is
    still open is in "doubts" (see evidence.py). A genre you corrected on another song of
    the artist counts more than a source that repeats the mistake. Cover art, artist and
    title corrections come from the first complete answer, or else from another one. Tags
    nobody had are looked for harder (google_search_deep). The result's `from` maps each
    tag to its source; None when no source matches.

    ``mix`` and ``length`` (seconds) say which recording it is: a remix has its own year,
    and a live take of another length is not this file.
    """
    from concurrent.futures import FIRST_COMPLETED, wait
    primary = [f for f in want if f not in ("art_url", "artist", "title")] or list(want)
    sources = _active_tag_sources()
    google_on = "Google Search" in [n for n, _ in sources]
    order = [n for n, _ in sources]
    ask = f"{title} ({mix})" if remixer_of(mix) else title

    def run(name, fn):
        t0 = time.monotonic()
        _asked_for.length = length
        try:
            found = globals()[fn](artist, ask)
        except Exception as e:
            print(f"    lookup failed: {str(e)[:120]}")
            found = None
        found = _with_corrections(artist, title, found)
        landed.append(name)
        # Counted even when the file was already tagged by another source.
        _stat(name, answered=1, matched=1 if found else 0, seconds=time.monotonic() - t0)
        return found

    def complete(found):
        return bool(found) and all(found.get(f) for f in primary)

    def agreed() -> bool:
        return all(sum(bool(r.get(f)) for _, r in arrived) > 1 and AGREE[f](arrived)[2]
                   for f in primary if f in AGREE)

    landed: list[str] = []  # who answered first, also when several are in at once
    futures = {}
    for n, fn in sources:
        _stat(n, asked=1)
        futures[_source_pool(n).submit(run, n, fn)] = n
    arrived: list[tuple[str, dict]] = []   # matches, in the order they came back
    winner = None
    pending = set(futures)
    judged = any(f in AGREE for f in primary)
    origin = artist_country(artist) or not ("genre" in want and get_genre_world()["link_country"])
    late = None  # there is a complete answer: the others get this long to confirm it
    while pending:
        if winner is not None:
            confirmed = not judged or agreed()
            if confirmed and (origin or set(futures[f] for f in pending) == {"YouTube Music"}):
                break  # YouTube Music never knows where an artist is from
            late = late or time.monotonic() + (COUNTRY_WAIT if confirmed else AGREE_WAIT)
            if time.monotonic() >= late:
                break
        done, pending = wait(pending, timeout=30 if late is None else max(0.01, late - time.monotonic()),
                             return_when=FIRST_COMPLETED)
        if not done:  # a source hung: give up on what's left
            break
        for fut in sorted(done, key=lambda f: landed.index(futures[f])):
            name, found = futures[fut], fut.result()
            if log:
                log(name, found)
            if not found:
                continue
            arrived.append((name, found))
            origin = origin or found.get("country")
            if winner is None and complete(found):
                winner = (name, found)
    for fut in pending:
        if fut.cancel():  # not started yet: dropped
            _stat(futures[fut], asked=-1)
        # running: finishes in the background into the cache

    merged = None
    if winner is None:
        # Nobody had everything: the first answer with any wanted tag wins.
        winner = next(((n, f) for n, f in arrived if any(f.get(x) for x in primary)),
                      arrived[0] if arrived else None)
    if winner is not None:
        name, found = winner
        _stat(name, won=1)
        merged = {k: v for k, v in found.items() if k not in TAG_FIELDS}
        merged["from"] = {"names": name}
        answers = [winner] + [a for a in arrived if a[1] is not found]
        for f in want:
            for src, res in answers:
                if res.get(f):
                    merged[f] = res[f]
                    merged["from"][f] = src
                    break

        def settle(disputes: dict) -> dict | None:
            if not google_on or not GEMINI_API_KEY or _catalog_state["google_disabled"]:
                return None
            t0 = time.monotonic()
            _stat("Google Search", asked=1)
            got = google_settle(artist, ask, disputes, length)
            _stat("Google Search", answered=1, matched=1 if got else 0, seconds=time.monotonic() - t0)
            if log:
                log("Google Search (deciding)", got)
            return got
        judge(merged, sorted(answers, key=lambda a: order.index(a[0]) if a[0] in order else 9), want, settle)
        # Every cover found, should the first turn out small.
        link_country(artist, title, merged, [r for _, r in answers])
        merged["covers"] = [(r["art_url"], n) for n, r in answers if r.get("art_url")]

    # Tags still missing (genre or year): Google fills only the gaps — a
    # deeper search when it already took part, otherwise (saving searches)
    # a normal search first, then the deeper one if still needed.
    tries = ["google_search_deep"] if "Google Search" in order else \
        ["google_search", "google_search_deep"]
    for fn in tries:
        missing = [f for f in ("genre", "year") if f in want and not (merged or {}).get(f)]
        if merged and "genre" in want and "Google Search" not in order and fn == "google_search" and \
                not merged.get("country") and get_genre_world()["link_country"]:
            missing.append("country")  # one search settles it for all of the artist's songs
        if not (missing and google_on and GEMINI_API_KEY
                and not _catalog_state["google_disabled"]):
            break
        t0 = time.monotonic()
        _stat("Google Search", asked=1)
        g = _with_corrections(artist, title, globals()[fn](artist, ask))
        _stat("Google Search", answered=1, matched=1 if g else 0,
              seconds=time.monotonic() - t0)
        filled = [f for f in want if g and g.get(f) and not (merged or {}).get(f)]
        if merged and g and g.get("country") and not merged.get("country"):
            link_country(artist, title, merged, [g])
        if filled:
            if log:
                log("Google Search (follow-up)", g)
            if merged is None:
                _stat("Google Search", won=1)
                merged = {k: v for k, v in g.items() if k not in TAG_FIELDS}
                merged["from"] = {"names": "Google Search"}
            for f in filled:
                merged[f] = g[f]
                merged["from"][f] = "Google Search"
            link_country(artist, title, merged, [g])
            if any(f in filled for f in missing):
                _stat("Google Search", rescued=1)
    if merged and "genre" in want:
        use_taught(artist, merged)
    return merged


class LookupAhead:
    """Looks up the next files while earlier ones are being written, several
    at a time, and has Google search for the ones after them in groups.
    ``names(file)`` gives (artist, title, mix), or None to skip a file."""

    WORKERS = 12
    GOOGLE_AHEAD = GOOGLE_PARALLEL * GOOGLE_SONGS * 2

    def __init__(self, files, names):
        from concurrent.futures import ThreadPoolExecutor
        self._files, self._names, self._at = list(files), names, 0
        self._jobs: dict = {}
        self._who: dict = {}
        self._group: list = []
        self._asked = 0
        self._pool = ThreadPoolExecutor(self.WORKERS, thread_name_prefix="cm-lookup")

    def _fill(self) -> None:
        while self._asked < min(len(self._files), self._at + self.GOOGLE_AHEAD):
            f = self._files[self._asked]
            self._asked += 1
            self._who[f] = who = self._names(f)
            if who:
                self._group.append((who[0], f"{who[1]} ({who[2]})" if remixer_of(who[2]) else who[1]))
            if len(self._group) >= GOOGLE_SONGS or self._group and self._asked == len(self._files):
                prefetch_google(self._group)
                self._group = []
        while self._at < len(self._files) and len(self._jobs) < self.WORKERS * 2:
            f = self._files[self._at]
            self._at += 1
            who = self._who.pop(f, None)
            if who:
                lines: list = []
                self._jobs[f] = (who, lines, self._pool.submit(
                    self._look, f, *who, lambda n, r, to=lines: to.append((n, r))))

    @staticmethod
    def _look(f, artist: str, title: str, mix: str, log) -> dict | None:
        try:
            length = open_media(f).length or 0
        except Exception:  # noqa: BLE001 — the name alone then
            length = 0
        return lookup_tags(artist, title, log=log, mix=mix, length=length)

    def get(self, f, artist: str, title: str, mix: str = "", log=None) -> dict | None:
        """The match for ``f``; looked up now if it wasn't searched ahead."""
        from concurrent.futures import TimeoutError
        self._fill()
        who, lines, job = self._jobs.pop(f, (None, [], None))
        if who != (artist, title, mix):
            return self._look(f, artist, title, mix, log)
        while True:
            try:
                found = job.result(timeout=0.3)
                break
            except TimeoutError:
                if job.done():
                    raise
                if HOOKS.cancelled and HOOKS.cancelled():  # also while Google makes us wait
                    raise OperationCancelled() from None
        for name, res in lines if log else ():
            log(name, res)
        return found

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


def _with_corrections(artist: str, title: str, found):
    """A source's match with its artist/title corrections: set only when the
    source would correct the parsed names (safely, see canonical_*)."""
    if not found:
        return found
    new_artist = canonical_artist_name(artist, found)
    new_title = canonical_base_title(title, found)
    return {**found, "artist": new_artist if new_artist != artist else "",
            "title": new_title if new_title != title else ""}


# ── GEMINI AI NAME FIXING ──────────────────────────────────────────────────

GEMINI_PROMPT = """You are a music filename parser for a DJ library organizer.
Extract artist, title, and mix/remix info from each raw filename.

CLEANING — remove all of these:
- Track numbers (01, A1, Track 03)
- Website watermarks (www.anything.com)
- Scene hashes (-e55b3645, -zzzz)
- BPM/key info (128, 6A 144)
- Junk tags: [FREE DOWNLOAD], (OUT NOW), [PREVIEW], [CLIP], [MASTER]
- Year tags: (2024), (2025)
- Underscores (replace with spaces)

ARTIST:
- Use proper title case (capitalize words, lowercase: a, an, the, and, or, but, in, on, at, to, for, of)
- Always uppercase: DJ, MC, VIP, UK, US
- Multiple artists: normalize "x", "X", "vs" separators to "&" (e.g. "DJ Heartstring X Southstar" → "DJ Heartstring & Southstar")
- Keep "ft.", "feat." for featured artists
- If no artist can be determined from the filename, use empty string — do NOT guess

TITLE:
- Use proper title case (same rules as artist)
- The title must NOT include mix/remix info — that goes in the "mix" field
- Do NOT rename or alter the title beyond cleaning and casing

MIX:
- Extract to separate field: Extended Mix, Original Mix, Radio Mix, Club Mix, Dub, VIP, etc.
- Remixes: "Remixer Name Remix" (e.g. "Skrillex Remix")
- If no mix info is present, use empty string
- Title case the mix info

CRITICAL:
- Only extract what is in the filename — do NOT use external knowledge to guess, correct, or add information
- Do NOT invent artist names, rename songs, or associate tracks with artists not in the filename

Return ONLY a JSON array in input order. Each object: {"artist": "", "title": "", "mix": ""}

Examples:
Input: ["01-mall_grab-you_thought-e55b3645.flac", "Peggy Gou - 1+1=11 (Spray Remix) [FREE DOWNLOAD].mp3", "green wide open.flac"]
Output: [{"artist": "Mall Grab", "title": "You Thought", "mix": ""}, {"artist": "Peggy Gou", "title": "1+1=11", "mix": "Spray Remix"}, {"artist": "", "title": "Green Wide Open", "mix": ""}]

Parse these filenames:
"""


def _report_gemini_error(e: "requests.exceptions.HTTPError") -> bool:
    """Explain a Gemini API error in plain terms. Returns True when retrying
    further batches is pointless (bad model name, key, or permissions)."""
    resp = getattr(e, "response", None)
    status = resp.status_code if resp is not None else 0
    detail = ""
    if resp is not None:
        try:
            detail = resp.json().get("error", {}).get("message", "")
        except Exception:
            pass
    print(f"    {C_RED}Gemini API error {status}{C_RESET}" + (f": {detail}" if detail else ""))
    if status == 404:
        print(f"    {C_YELLOW}The model '{GEMINI_MODEL}' wasn't found. Set GEMINI_MODEL in "
              f"{CONFIG_DIR / '.env'} to a current model (see "
              f"https://ai.google.dev/gemini-api/docs/models){C_RESET}")
        return True
    if status in (400, 401, 403) and ("key" in detail.lower() or status != 400):
        print(f"    {C_YELLOW}Check your Gemini API key in Settings (s).{C_RESET}")
        return True
    return False


def gemini_fix_names(filenames):
    """Send a batch of filenames to Gemini for AI-powered name parsing.
    Returns a dict mapping filename -> (artist, title, mix) for successful parses."""
    if not GEMINI_API_KEY:
        print("  Gemini API key not set — skipping AI name fixing")
        return {}

    results = {}
    # Process in batches
    for i in range(0, len(filenames), GEMINI_BATCH_SIZE):
        batch = filenames[i:i + GEMINI_BATCH_SIZE]
        batch_stems = [Path(f).stem for f in batch]

        print(f"  Gemini: processing batch {i // GEMINI_BATCH_SIZE + 1} "
              f"({len(batch)} files)...")

        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{GEMINI_MODEL}:generateContent",
                # Key goes in a header, not the URL — otherwise any HTTP
                # error message (printed to the console) would leak it.
                headers={"Content-Type": "application/json",
                         "x-goog-api-key": GEMINI_API_KEY},
                json={
                    "contents": [{"parts": [{"text": GEMINI_PROMPT + json.dumps(batch_stems)}]}],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "temperature": 0.1,
                    },
                },
                timeout=30,
            )
            resp.raise_for_status()

            # Extract the text response
            resp_json = resp.json()
            text = resp_json["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text)

            if not isinstance(parsed, list) or len(parsed) != len(batch):
                print(f"    Gemini returned {len(parsed) if isinstance(parsed, list) else 'invalid'} "
                      f"results for {len(batch)} files — skipping batch")
                continue

            for filepath, entry in zip(batch, parsed):
                if isinstance(entry, dict) and "artist" in entry and "title" in entry:
                    artist = (entry.get("artist") or "").strip()
                    title = (entry.get("title") or "").strip()
                    mix = (entry.get("mix") or "").strip()
                    if title:  # Must have at least a title
                        results[str(filepath)] = (artist, title, mix)

        except requests.exceptions.HTTPError as e:
            if _report_gemini_error(e):
                break  # same error for every batch — don't repeat it
        except (json.JSONDecodeError, KeyError, IndexError) as e:
            print(f"    Gemini response parsing error: {e}")
        except Exception as e:
            print(f"    Gemini request failed: {e}")

    return results


# ── GENRE ORGANIZATION VIA GEMINI AI ─────────────────────────────────────────


def gemini_genre_prompt() -> str:
    """The AI genre-tagging prompt, with the genre list from Settings."""
    extra = [] if "genres" in load_config() else [g for g in regional_styles() if g not in get_genre_list()]
    return GEMINI_GENRE_PROMPT.replace("{genre_list}", ", ".join(extra + get_genre_list() + ["Other"]))


GEMINI_GENRE_PROMPT = """You are a music genre classifier for a DJ library.

Classify each track into exactly ONE genre from this list:
{genre_list}

Also name the country the main artist is from, in English ("Uganda", "Nigeria", "DR Congo", "United States"); "" if you don't know. Never put the country in the genre.

Each track has: artist, title, mix, and a "hints" field containing genre words taken from the tags of the track's YouTube videos.

IMPORTANT — classification priority:
1. When hints are provided, use them as your PRIMARY signal. Map the hint genres/styles to the closest match in the list above.
2. Use your own music knowledge only to break ties or when hints are empty.
3. YouTube tags are written by uploaders: trust a specific hint, but let your own knowledge overrule one that clearly doesn't fit the artist.

Rules:
- Pick exactly ONE genre from the list for each track
- Prefer specific subgenres over broad parent genres (e.g. "Deep House" over "House")
- Use "Other" only when no genre in the list fits and hints are empty
- Return ONLY a JSON array in input order

Example:
Input: [{"artist": "Fisher", "title": "Losing It", "mix": "", "hints": "youtube tags: Tech House"}, {"artist": "Leod", "title": "Vortex", "mix": "", "hints": ""}]
Output: [{"genre": "Tech House", "country": "Australia"}, {"genre": "Techno", "country": ""}]

Classify these tracks:
"""


def gemini_classify_genres(tracks: list[tuple[str, str, str]],
                            hints: list[str] | None = None) -> list[str | None]:
    """Classify tracks into electronic music genres using Gemini AI.

    Takes a list of (artist, title, mix) tuples and optional genre hints
    from YouTube video tags. Returns a list of genre strings (same length
    as input). Tracks whose batch failed get None, so callers can leave
    their existing genre alone instead of overwriting it with "Other".
    """
    if not GEMINI_API_KEY:
        print("  Gemini API key not set — cannot classify genres")
        return []

    results: list[str | None] = [None] * len(tracks)
    total_batches = (len(tracks) + GEMINI_BATCH_SIZE - 1) // GEMINI_BATCH_SIZE

    for i in range(0, len(tracks), GEMINI_BATCH_SIZE):
        batch = tracks[i:i + GEMINI_BATCH_SIZE]
        batch_hints = hints[i:i + GEMINI_BATCH_SIZE] if hints else [""] * len(batch)
        batch_dicts = [
            {"artist": a, "title": t, "mix": m, "hints": h}
            for (a, t, m), h in zip(batch, batch_hints)
        ]
        batch_num = i // GEMINI_BATCH_SIZE + 1

        print(f"  Batch {batch_num}/{total_batches}: {len(batch)} tracks...", end="", flush=True)

        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{GEMINI_MODEL}:generateContent",
                # Key goes in a header, not the URL — otherwise any HTTP
                # error message (printed to the console) would leak it.
                headers={"Content-Type": "application/json",
                         "x-goog-api-key": GEMINI_API_KEY},
                json={
                    "contents": [{"parts": [{"text": gemini_genre_prompt() + json.dumps(batch_dicts)}]}],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "temperature": 0.1,
                    },
                },
                timeout=30,
            )
            resp.raise_for_status()

            text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text)

            if not isinstance(parsed, list) or len(parsed) != len(batch):
                print(f"  {C_RED}mismatch ({len(parsed) if isinstance(parsed, list) else '?'}"
                      f" results for {len(batch)} tracks){C_RESET}")
                continue

            for j, entry in enumerate(parsed):
                if isinstance(entry, dict) and "genre" in entry:
                    raw, who = str(entry["genre"] or "").strip(), batch[j][0]
                    country = str(entry.get("country") or "") or artist_country(who)
                    got = normalize_country_genre(raw, country)
                    if got["genre"] and entry.get("country") and got["country"]:
                        remember_country(who, got["country"])
                    results[i + j] = got["genre"] or "Other"

            print(f"  {C_GREEN}classified{C_RESET}")

        except requests.exceptions.HTTPError as e:
            if _report_gemini_error(e):
                break  # same error for every batch — don't repeat it
        except (json.JSONDecodeError, KeyError, IndexError) as e:
            print(f"  {C_RED}parse error: {e}{C_RESET}")
        except Exception as e:
            print(f"  {C_RED}failed: {e}{C_RESET}")

    return results


def ai_genre_tag(library_dir: str | Path, dry_run: bool = False,
                  organize: bool = False) -> None:
    """Classify library tracks by genre using Gemini AI and update tags.

    If organize=True, also moves files into genre subfolders under library_dir.
    """
    library_dir = Path(library_dir)

    if not GEMINI_API_KEY:
        print(f"  {C_RED}Gemini API key not set — configure in Settings (s){C_RESET}")
        return

    files = _music_files(library_dir)
    if not files:
        print(f"  No music files found in {library_dir}")
        return

    # Parse all library filenames into (artist, title, mix) tuples
    tracks: list[tuple[str, str, str]] = []
    for f in files:
        artist, title, mix = parse_library_filename(f)
        tracks.append((artist, title, mix))

    total = len(files)
    print(f"\n  AI Genre Tagging (Gemini + YouTube tags)")

    # Enrich tracks with genre hints from YouTube video tags
    print(f"  Collecting genre words from YouTube for {total} tracks...\n")
    hints: list[str] = []

    enrich_progress = _start_progress(total, "Looking up genre hints")
    for i, (artist, title, mix) in enumerate(tracks, 1):
        label = artist if artist else title
        enrich_progress.set_message(f"Looking up {label[:40]}")
        hint_parts: list[str] = []
        yt = youtube_search(artist, title)
        if yt and yt.get("genre"):
            hint_parts.append(f"youtube tags: {yt['genre']}")
        hints.append(" | ".join(hint_parts))
        enrich_progress.update(i)

    _end_progress(enrich_progress)
    enriched_count = sum(1 for h in hints if h)
    print(f"\n  API coverage: {enriched_count}/{total} tracks have genre hints")

    total_batches = (total + GEMINI_BATCH_SIZE - 1) // GEMINI_BATCH_SIZE
    print(f"  Classifying {total} tracks in {total_batches} batch(es)...\n")

    # Classify via Gemini with API hints
    genres = gemini_classify_genres(tracks, hints=hints)
    if not genres:
        return
    failed = sum(1 for g in genres if g is None)
    if failed == len(genres):
        print(f"\n  {C_RED}Gemini classified no tracks — nothing changed.{C_RESET}")
        return
    if failed:
        print(f"\n  {C_YELLOW}{failed} track(s) could not be classified and will be left as-is.{C_RESET}")

    # Genre breakdown
    genre_counts: dict[str, int] = {}
    for g in genres:
        if g is not None:
            genre_counts[g] = genre_counts.get(g, 0) + 1

    print(f"\n  Genre breakdown:")
    for genre, count in sorted(genre_counts.items(), key=lambda x: -x[1]):
        bar = "█" * min(count, 40)
        print(f"    {genre:<22} {count:>4}  {C_DIM}{bar}{C_RESET}")

    _report("genres", dry_run=dry_run, counts=genre_counts, tracks=[
        {"file": f.name, "genre": g} for f, g in zip(files, genres)])

    # Write genre tags. Undo is saved even if the run is cancelled midway;
    # tag changes come first so undo (newest-first) moves files back before
    # restoring their genres at the original paths.
    tag_undo: list[dict] = UndoLog("AI genre tagging")
    try:
        if dry_run:
            print(f"\n  {C_DIM}DRY RUN — no files will be modified{C_RESET}")
        else:
            print(f"\n  Writing genre tags...")
            tagged = 0
            write_progress = _start_progress(len(files), "Writing genre tags")
            for i, (filepath, genre) in enumerate(zip(files, genres), 1):
                write_progress.set_message(f"Tagging {filepath.name[:40]}")
                if genre is None:
                    write_progress.update(i)
                    continue
                try:
                    mf = open_media(filepath)
                    if mf.genre != genre:
                        snapshot = tag_snapshot(mf, fields=("genre",))
                        mf.genre = genre
                        mf.save()
                        tag_undo.append({"type": "tags", "path": str(filepath), **snapshot})
                        tagged += 1
                except Exception as e:
                    print(f"    {C_RED}Error tagging {filepath.name}: {e}{C_RESET}")
                write_progress.update(i)
            _end_progress(write_progress)
            print(f"  Updated {tagged} file(s)")

        # Organize into genre subfolders
        if not organize:
            return

        if dry_run:
            print(f"\n  {C_DIM}DRY RUN — would organize into genre folders:{C_RESET}")
        else:
            print(f"\n  Organizing into genre folders...")

        moved = 0
        skipped = 0
        # Tag changes first so undo (newest-first) moves files back before
        # restoring their genres at the original paths.
        undo_actions = tag_undo
        organize_progress = _start_progress(len(files), "Organizing into genre folders")
        for i, (filepath, genre) in enumerate(zip(files, genres), 1):
            organize_progress.set_message(f"Moving {filepath.name[:40]}")
            if genre is None:  # unclassified — leave where it is
                organize_progress.update(i)
                continue
            genre_dir = library_dir / safe_component(genre)
            dest = genre_dir / filepath.name

            # Already in the correct genre folder
            if filepath.parent == genre_dir:
                organize_progress.update(i)
                continue

            # Name collision at destination
            if dest.exists():
                print(f"    {C_YELLOW}skip{C_RESET} {filepath.name} — already exists in {genre}/")
                skipped += 1
                organize_progress.update(i)
                continue

            if dry_run:
                print(f"    {C_DIM}{filepath.name} → {genre}/{C_RESET}")
                moved += 1
            else:
                try:
                    genre_dir.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(filepath), str(dest))
                    undo_actions.append({"type": "move", "src": str(filepath), "dest": str(dest)})
                    moved += 1
                except OSError as e:
                    print(f"    {C_RED}Couldn't move {filepath.name}: {e}{C_RESET}")
                    skipped += 1
            organize_progress.update(i)

        _end_progress(organize_progress)

        if dry_run:
            print(f"\n  Would move {moved} file(s) into genre folders")
        else:
            print(f"  Moved {moved} file(s), skipped {skipped}")
    finally:
        if not dry_run:
            _save_undo("AI genre tagging + organize" if organize else "AI genre tagging",
                       tag_undo)


def _gemini_json(prompt, schema: dict | None = None, timeout: int = 60):
    """Ask Gemini for JSON. ``prompt`` is text or a list of request parts."""
    if not GEMINI_API_KEY:
        raise ValueError("This needs a Gemini API key. Add it in Settings.")
    config: dict = {"responseMimeType": "application/json", "temperature": 0.1}
    if schema:
        config["responseSchema"] = schema
    parts = [{"text": prompt}] if isinstance(prompt, str) else prompt
    for wait in (0, 3, 10):
        time.sleep(wait)
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}"
                ":generateContent", timeout=timeout,
                headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY},
                json={"contents": [{"parts": parts}], "generationConfig": config})
        except requests.RequestException as e:
            raise ValueError(f"Gemini can't be reached ({e.__class__.__name__}).") from None
        if r.status_code != 429 and r.status_code < 500:
            break
    try:
        r.raise_for_status()
    except requests.HTTPError as e:
        _report_gemini_error(e)
        raise ValueError("Gemini's limit is reached. Try again later." if r.status_code == 429
                         else f"Gemini answered with an error ({r.status_code}).") from None
    try:
        return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
    except (ValueError, KeyError, IndexError, TypeError):
        raise ValueError("Gemini's answer couldn't be read.") from None


# ── MOOD ────────────────────────────────────────────────────────────────────

def _mood_clip(path: Path) -> bytes:
    """25 seconds from the track's main part, as a small mono MP3."""
    start = None
    cache = catalog()
    known = cache.get(f"{TRACKSENSE_CACHE_PREFIX}file:{path}") or {}
    ts = analysis_of(known.get("key"))
    if ts:
        try:
            s = build_sections(ts)["sections"]
            main = next((x for x in s if x["label"] in ("Main Drop", "Drop", "Chorus")), None)
            start = max(0.0, main["start_sec"] - 6) if main else None
        except (ValueError, KeyError):
            pass
    if start is None:
        try:
            length = open_media(path).length or 0
        except Exception:  # noqa: BLE001
            length = 0
        start = max(0.0, min(length * 0.35, length - 25))
    try:
        r = subprocess.run(
            [_tool_path("ffmpeg"), "-v", "error", "-ss", f"{start:.2f}", "-t", "25", "-i", str(path),
             "-map", "0:a:0", "-map_metadata", "-1", "-ac", "1", "-ar", "24000", "-b:a", "48k",
             "-f", "mp3", "pipe:1"], stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
            **_SUBPROCESS_FLAGS)
    except FileNotFoundError:
        raise ValueError(f"FFmpeg not found. {ffmpeg_install_hint()}") from None
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("couldn't read the audio") from None
    if len(r.stdout) < 1000:
        raise ValueError("couldn't read the audio")
    return r.stdout


def detect_moods(paths: list[str] | None = None, again: bool = False, limit: int = 0) -> int:
    """Have Gemini listen to 25 seconds of each track and name its mood. The
    clip has no name or tags in it. Moods are kept in the library list only."""
    if not GEMINI_API_KEY:
        raise ValueError("This needs a Gemini API key. Add it in Settings.")
    if paths:
        tracks = [str(p) for p in paths]
    else:
        tracks = [t["path"] for t in library_query({}, limit=100000)["tracks"]
                  if again or not t["mood"]]
    if limit:
        tracks = tracks[:limit]
    if not tracks:
        print("  Every track has a mood already")
        return 0
    schema = {"type": "OBJECT", "properties": {"mood": {"type": "STRING", "enum": MOODS}},
              "required": ["mood"]}
    done = failed = 0
    progress = _start_progress(len(tracks), "Listening for moods")
    try:
        for i, p in enumerate(tracks, 1):
            name = Path(p).name
            progress.update(i - 1, f"Listening to {name[:40]}")
            try:
                clip = base64.b64encode(_mood_clip(Path(p))).decode()
            except ValueError as e:
                print(f"    {C_YELLOW}{name}: {e}{C_RESET}")
                _report("mood", path=p, file=name, mood="", error=str(e))
                continue
            try:
                got = _gemini_json([
                    {"text": "Listen to this clip from a DJ's track and choose the one mood that "
                             "fits a dance floor best: " + ", ".join(MOODS)},
                    {"inline_data": {"mime_type": "audio/mp3", "data": clip}}], schema)
                mood = got.get("mood") if isinstance(got, dict) else None
                if mood not in MOODS:
                    raise ValueError("Gemini's answer couldn't be read.")
            except ValueError as e:
                _report("mood", path=p, file=name, mood="", error=str(e))
                failed += 1
                if failed >= 3:  # a key or quota problem: every track would fail
                    raise
                continue
            failed = 0
            set_track_info([p], mood=mood)
            done += 1
            print(f"    {name}: {mood}")
            _report("mood", path=p, file=name, mood=mood)
            progress.update(i)
    finally:
        _end_progress(progress)
    print(f"  Found the mood of {done} track(s)")
    return done


def _link() -> None:
    """Names from modules that use this one too. The package calls this once
    every module is loaded."""
    global analysis_of, build_sections
    from .tracksense import analysis_of, build_sections
