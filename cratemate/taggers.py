"""YouTube lookups, the genre list, and what Gemini is asked. How they work together to tag
a song is in waterfall.py."""

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path


from .core import (
    _many,
    requests,
    CONFIG_DIR, C_DIM, C_RED, C_RESET, C_YELLOW, GEMINI_API_KEY,
    GEMINI_BATCH_SIZE, GEMINI_FALLBACK, GEMINI_MODEL, GEMINI_MODEL_CHOSEN, _DEDUP_FEAT, _DEDUP_MIX, _DEDUP_NORM,
    _end_progress, _report, _start_progress,
    load_config, no_genre, parse_library_filename, save_config,
)
from .media import open_media
from .names import version_label, safe_component
from .undo import UndoLog, _save_undo, tag_snapshot
from .db import (
    _catalog_cache, _catalog_cache_get, _catalog_cache_put,
    _music_files, library_query, save_catalog_cache, set_track_info,
)
from .genres import country_genre_from_words, normalize_country_genre
from .evidence import remixer_of
from .moods import MOODS

# ── YOUTUBE MUSIC AND YOUTUBE ─────────────────────────────────────────────
#
# Free, and asked first: albums give the year, and the tags of videos the genre and
# country. Results are normalised into one record shape so one matcher scores them all.
# BPM and key are left to DJ software (Serato, Rekordbox).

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
]
_GENRE_LOOKUP = {g.lower(): g for g in ELECTRONIC_GENRES}

# The genres tracks are filed under by default (editable in Settings → Genres):
# the electronic genres plus genres DJs often play alongside them.
DEFAULT_GENRES = [
    *ELECTRONIC_GENRES,
    "Afrobeats", "Amapiano", "Gqom", "Bongo Flava", "Hip Hop", "R&B",
    "Dancehall", "Reggae", "Reggaeton",
]
_catalog_state = {"ytmusic_disabled": False, "gemini_disabled": False, "quota": False,
                  "net_errors": 0, "google_structured": True, "ytmusic_client": None, "model": ""}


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

    Returns a dict with keys: source, genre, country, year, canonical_artist, canonical_title, confidence (0–1).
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
        year = (rec.get("releaseDate") or "")[:4]
        return {
            "source": source,
            "genre": rec.get("primaryGenreName", ""),
            "country": rec.get("country", ""),
            "year": year if year.isdigit() and year != "0000" else "",
            # The song as the source names it, to tell whether it is the right one. An upload proves nothing.
            "canonical_artist": "" if best.get("untrusted") else best.get("artistName", ""),
            "canonical_title": "" if best.get("untrusted") else best.get("trackName", ""),
            "confidence": score,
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
        names = [str(g).strip() for g in custom if not no_genre(g)]
        if names:
            return list(dict.fromkeys(names))
    return list(DEFAULT_GENRES)


def set_genre_list(genres=None) -> dict:
    """Save the genre list (None or empty: back to the default)."""
    cfg = load_config()
    names = [str(g).strip()[:40] for g in genres or [] if not no_genre(g)]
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
    genre = year = country = ""
    for vid in [rec.get("videoId")] + list(rec.get("peerIds") or []):
        info = _youtube_video(vid)
        if not info:
            continue
        if vid == rec.get("videoId"):
            year = info.get("released") or (info.get("published") if rec.get("official") else "")
        words = [*(info.get("tags") or []), info.get("channel"), info.get("videoTitle")]
        said = country_genre_from_words(words)
        country = country or said["country"]
        genre = said["genre"]
        if genre:
            break
    if genre and country:
        genre = normalize_country_genre(genre, country)["genre"]
    return {"primaryGenreName": genre, "releaseDate": year, "country": country}


def youtube_search(artist: str, title: str) -> dict | None:
    """Look a track up on YouTube (no API key needed). See _catalog_lookup."""
    return _catalog_lookup("YouTube", _youtube_query, artist, title, details=_youtube_details)


# From here on a source is sure enough that it means this very song.
CATALOG_CANONICAL_CONF = 0.8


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


def gemini_model() -> str:
    """The model in use: GEMINI_MODEL, or its stand-in once Google said it doesn't have it."""
    return _catalog_state["model"] or GEMINI_MODEL


def gemini_post(prompt, config: dict, timeout: float = 60, **more):
    """One request to Gemini; the answer as it came. ``prompt``: text or a list of parts."""
    for _ in range(2):
        model = gemini_model()
        resp = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            # Key goes in a header, not the URL — otherwise any HTTP
            # error message (printed to the console) would leak it.
            headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY},
            json={"contents": [{"parts": [{"text": prompt}] if isinstance(prompt, str) else prompt}],
                  "generationConfig": config, **more}, timeout=timeout)
        if resp.status_code != 404 or GEMINI_MODEL_CHOSEN or model == GEMINI_FALLBACK:
            break
        _catalog_state["model"] = GEMINI_FALLBACK
        print(f"    {model} isn't available for this key: using {GEMINI_FALLBACK}")
    return resp


def check_gemini_key(key: str) -> bool:
    """Whether Google accepts this key. False: it couldn't be asked. Raises ValueError when it
    says no. Nothing but the key is sent, and no quota is used."""
    if re.search(r"\s", key) or len(key) < 20:
        raise ValueError("That doesn't look like a Google key. Copy all of it, without spaces.")
    if os.environ.get("CRATEMATE_OFFLINE"):
        return False
    try:
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": 1},
                         headers={"x-goog-api-key": key}, timeout=10)
    except requests.RequestException:
        return False
    if r.status_code in (400, 401, 403):
        raise ValueError("Google doesn't accept this key. Copy it again from aistudio.google.com/apikey.")
    return r.ok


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
    print(f"    {C_RED}Google answered with an error ({status}){C_RESET}" + (f": {detail}" if detail else ""))
    if status == 404:
        print(f"    {C_YELLOW}The model '{gemini_model()}' wasn't found. Set GEMINI_MODEL in "
              f"{CONFIG_DIR / '.env'} to a current model (see "
              f"https://ai.google.dev/gemini-api/docs/models){C_RESET}")
        return True
    if status in (400, 401, 403) and ("key" in detail.lower() or status != 400):
        print(f"    {C_YELLOW}Check your Google key in Settings (s).{C_RESET}")
        return True
    return False


def gemini_fix_names(filenames):
    """Send a batch of filenames to Gemini to sort out the names.
    Returns a dict mapping filename -> (artist, title, mix) for successful parses."""
    if not GEMINI_API_KEY:
        print("  No Google key: names are not looked up")
        return {}

    results = {}
    # Process in batches
    for i in range(0, len(filenames), GEMINI_BATCH_SIZE):
        batch = filenames[i:i + GEMINI_BATCH_SIZE]
        batch_stems = [Path(f).stem for f in batch]

        print(f"  Names: batch {i // GEMINI_BATCH_SIZE + 1} "
              f"({len(batch)} files)...")

        try:
            resp = gemini_post(GEMINI_PROMPT + json.dumps(batch_stems),
                               {"responseMimeType": "application/json", "temperature": 0.1}, timeout=60)
            resp.raise_for_status()

            # Extract the text response
            resp_json = resp.json()
            text = resp_json["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text)

            if not isinstance(parsed, list) or len(parsed) != len(batch):
                print(f"    Google returned {len(parsed) if isinstance(parsed, list) else 'invalid'} "
                      f"results for {len(batch)} files — skipping batch")
                continue

            for filepath, entry in zip(batch, parsed):
                if isinstance(entry, dict) and "artist" in entry and "title" in entry:
                    artist = (entry.get("artist") or "").strip()
                    title = (entry.get("title") or "").strip()
                    mix = (entry.get("mix") or "").strip()
                    # Clean, Dirty and Intro have to stay in the name, whatever Gemini thinks of them.
                    there = f"{title} {mix}".lower()
                    lost = [w for w in version_label(Path(filepath).stem).split() if w.lower() not in there]
                    mix = " ".join([mix, *lost]).strip()
                    if title:  # Must have at least a title
                        results[str(filepath)] = (artist, title, mix)

        except requests.exceptions.HTTPError as e:
            if _report_gemini_error(e):
                break  # same error for every batch — don't repeat it
        except (json.JSONDecodeError, KeyError, IndexError) as e:
            print(f"    Google's answer couldn't be read: {e}")
        except Exception as e:
            print(f"    Google couldn't be asked: {e}")

    return results


# ── GENRE ORGANIZATION VIA GEMINI AI ─────────────────────────────────────────


def ai_genre_tag(library_dir: str | Path, dry_run: bool = False,
                  organize: bool = False) -> None:
    """Classify library tracks by genre with Gemini and update tags.

    If organize=True, also moves files into genre subfolders under library_dir.
    """
    library_dir = Path(library_dir)

    if not GEMINI_API_KEY:
        print(f"  {C_RED}This needs a Google key. Add it in Settings (s){C_RESET}")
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
    print(f"\n  Tagging genres: {_many(total, 'song')}\n")
    genres: list[str | None] = []
    who = {str(f): t for f, t in zip(files, tracks)}
    progress = _start_progress(total, "Finding genres")
    reset_source_stats()
    ahead = LookupAhead(files, lambda f: who[str(f)])
    try:
        for i, f in enumerate(files, 1):
            progress.set_message(f"Looking up {f.name[:40]}")
            genres.append((ahead.get(f, *who[str(f)]) or {}).get("genre") or None)
            progress.update(i)
    finally:
        ahead.close()
        _end_progress(progress)
        save_catalog_cache()
    report_source_stats()
    if not genres:
        return
    failed = sum(1 for g in genres if g is None)
    if failed == len(genres):
        print(f"\n  {C_RED}No genre was found — nothing changed.{C_RESET}")
        return
    if failed:
        print(f"\n  {C_YELLOW}No genre found for {_many(failed, 'song')}: left as they are.{C_RESET}")

    # Genre breakdown
    genre_counts: dict[str, int] = {}
    for g in genres:
        if g is not None:
            genre_counts[g] = genre_counts.get(g, 0) + 1

    print("\n  Genre breakdown:")
    for genre, count in sorted(genre_counts.items(), key=lambda x: -x[1]):
        bar = "█" * min(count, 40)
        print(f"    {genre:<22} {count:>4}  {C_DIM}{bar}{C_RESET}")

    _report("genres", dry_run=dry_run, counts=genre_counts, tracks=[
        {"file": f.name, "genre": g} for f, g in zip(files, genres)])

    # Write genre tags. Undo is saved even if the run is cancelled midway;
    # tag changes come first so undo (newest-first) moves files back before
    # restoring their genres at the original paths.
    tag_undo: list[dict] = UndoLog("Genre tagging")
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
            print(f"  Updated {_many(tagged, 'file')}")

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
            print(f"\n  Would move {_many(moved, 'file')} into genre folders")
        else:
            print(f"  Moved {_many(moved, 'file')}, skipped {skipped}")
    finally:
        if not dry_run:
            _save_undo("Genre tagging + organize" if organize else "Genre tagging",
                       tag_undo)


def _gemini_json(prompt, schema: dict | None = None, timeout: int = 60):
    """Ask Gemini for JSON. ``prompt`` is text or a list of request parts."""
    if not GEMINI_API_KEY:
        raise ValueError("This needs a Google key. Add it in Settings.")
    config: dict = {"responseMimeType": "application/json", "temperature": 0.1}
    if schema:
        config["responseSchema"] = schema
    parts = [{"text": prompt}] if isinstance(prompt, str) else prompt
    for wait in (0, 3, 10):
        time.sleep(wait)
        try:
            r = gemini_post(parts, config, timeout)
        except requests.RequestException as e:
            raise ValueError(f"Google can't be reached ({e.__class__.__name__}).") from None
        if r.status_code != 429 and r.status_code < 500:
            break
    try:
        r.raise_for_status()
    except requests.HTTPError as e:
        _report_gemini_error(e)
        raise ValueError("Google's limit is reached. Try again later." if r.status_code == 429
                         else f"Google answered with an error ({r.status_code}).") from None
    try:
        return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
    except (ValueError, KeyError, IndexError, TypeError):
        raise ValueError("Google's answer couldn't be read.") from None


# ── MOOD ────────────────────────────────────────────────────────────────────

def detect_moods(paths: list[str] | None = None, again: bool = False, limit: int = 0) -> int:
    """Have Gemini name the mood of each track, from its artist and title: no sound is
    sent. Moods are kept in the library list only."""
    if not GEMINI_API_KEY:
        raise ValueError("This needs a Google key. Add it in Settings.")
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
    done = 0
    progress = _start_progress(len(tracks), "Finding moods")
    reset_source_stats()
    files = [Path(p) for p in tracks]
    ahead = LookupAhead(files, parse_library_filename)
    try:
        for i, f in enumerate(files, 1):
            progress.update(i - 1, f"Asking about {f.name[:40]}")
            mood = (ahead.get(f, *parse_library_filename(f)) or {}).get("mood")
            if mood in MOODS:
                set_track_info([str(f)], mood=mood)
                done += 1
                print(f"    {f.name}: {mood}")
            _report("mood", path=str(f), file=f.name, mood=mood or "", error="" if mood else "no answer")
            progress.update(i)
    finally:
        ahead.close()
        _end_progress(progress)
        save_catalog_cache()
    print(f"  Found the mood of {_many(done, 'song')}")
    return done


def _link() -> None:
    """Names from modules that use this one too. The package calls this once
    every module is loaded."""
    global LookupAhead, report_source_stats, reset_source_stats
    from .waterfall import LookupAhead, report_source_stats, reset_source_stats
