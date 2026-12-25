"""Genre, mood and release year of a song, from three sources that are asked in turn, the
cheap ones first:

  0  what is known already (catalog.db, for 60 days), and what is known about the artist
  1  YouTube Music and YouTube: free, several songs at once
  2  Gemini, from what it knows: 30 songs in one request, no search
  3  Gemini with a Google search: only for songs the first two leave open

All of it happens in the background while tracks are listened to. Nothing here waits for a
quota: what Google refuses is written down and asked again later (see healing.py)."""

import difflib
import hashlib
import json
import os
import re
import threading
import time
import unicodedata
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as NotYet
from dataclasses import dataclass, field
from pathlib import Path

from .core import (
    C_BOLD, C_DIM, C_RESET, GEMINI_API_KEY, GEMINI_BATCH_SIZE, HOOKS, OperationCancelled, UNSORTED_GENRE,
    _report, load_config, requests, save_config,
)
from .db import CATALOG_CACHE_EMPTY_TTL, CATALOG_CACHE_TTL, _db, catalog
from .evidence import agree_year, fits, judge, remixer_of, same_genre, use_taught
from .genres import (
    _artists, artist_country, country_named, get_genre_world, matching_rules, normalize_country_genre,
    regional_styles, remember_country, seeded_genre,
)
from .media import open_media
from .moods import MOODS, mood_named
from .taggers import (
    CATALOG_CANONICAL_CONF, _artist_tokens, _asked_for, _catalog_lookup, _catalog_state, _report_gemini_error,
    _title_similarity, gemini_post, get_genre_list, strip_version_info, youtube_search, ytmusic_search,
)

# What the online sources supply, and nothing else: names, covers, albums, BPM and key are
# never looked up. (The artist's country is part of the genre: "Ugandan Reggae".)
TAG_FIELDS = ("genre", "year", "mood")
TIERS = ("Cache", "YouTube", "Gemini", "Google Search")
YOUTUBE_PARALLEL = 12           # requests at once; a song is up to two
GOOGLE_PARALLEL = int(os.environ.get("CRATEMATE_GOOGLE_PARALLEL", "4") or 4)
BATCH_WAIT = 20.0               # seconds a song waits at most for others to share its request

# ── when to search Google ───────────────────────────────────────────────────

SEARCH_MODES = {"ultra_fast": 0.65, "balanced": 0.80, "strict": 0.92}


def get_search_settings() -> dict:
    """How sure Gemini must be for its answer to do without a search. ``locked``: set in .env."""
    def number(value) -> float | None:
        try:
            x = float(value)
        except (TypeError, ValueError):
            return None
        return x if 0 <= x <= 1 else None
    env = number(os.environ.get("CRATEMATE_SEARCH_THRESHOLD") or None)
    own = number(load_config().get("search_confidence_threshold"))
    limit = next(x for x in (env, own, SEARCH_MODES["balanced"]) if x is not None)
    return {"threshold": limit, "mode": next((m for m, x in SEARCH_MODES.items() if abs(x - limit) < 1e-6), "custom"),
            "modes": dict(SEARCH_MODES), "locked": env is not None}


def set_search_settings(mode: str = "", threshold=None) -> dict:
    if mode:
        if mode not in SEARCH_MODES:
            raise ValueError(f"Unknown mode: {mode}")
        threshold = SEARCH_MODES[mode]
    try:
        limit = round(float(threshold), 2)
    except (TypeError, ValueError):
        raise ValueError("Give a number from 0 to 1.") from None
    if not 0 <= limit <= 1:
        raise ValueError("Give a number from 0 to 1.")
    config = load_config()
    config["search_confidence_threshold"] = limit
    save_config(config)
    return get_search_settings()


# ── a song, as it is searched ───────────────────────────────────────────────

_POOL_WORD = (r"intros?|outros?|clean|dirty|explicit|extended|original|radio|club|short|long|main|quick|hitters?|hit|hype|"
              r"in|out|edit|mix|version|dj|video|official|audio|acap+ella|acapella|acap|instrumental|inst|vocal|snip|super|"
              r"transition|break|album|single|full|promo|redo|re-?drum|\d{2,3} ?bpm|\d+")
_ALL_POOL = re.compile(rf"^(?:(?:{_POOL_WORD})\b[\s\-–/&+,.]*)+$", re.I)
_POOL_END = re.compile(r"[\s\-–/,]+(?:intro|outro|clean|dirty|explicit|extended|short|quick hit)s?$", re.I)
_NAMED = re.compile(r"\b(?:re-?mix|vip|edit|rework|bootleg|flip|refix|dub|remake|mash-?up)\b", re.I)
_BRACKETS = re.compile(r"\s*[\(\[]([^\)\]]*)[\)\]]")


def named_mix(mix: str) -> str:
    """"Skrillex Remix (Dirty)" → "Skrillex Remix"; "" for what record pools add, such as
    "Intro - Clean" or "Extended Mix". A VIP is another recording, so it stays."""
    mix = _BRACKETS.sub(lambda m: "" if _ALL_POOL.match(m[1].strip()) else f" {m[1]}", re.sub(r"\s+", " ", mix or "").strip())
    if re.fullmatch(r"vip(?: mix| edit| version)?", mix, re.I):
        return "VIP"
    if not mix or _ALL_POOL.match(mix) or not _NAMED.search(mix):
        return ""
    while (shorter := _POOL_END.sub("", mix)) != mix:
        mix = shorter
    return mix.strip(" -–")


def clean_title(title: str) -> str:
    """A title without what record pools add in brackets: "Song (Intro) [Dirty]" → "Song"."""
    out = _BRACKETS.sub(lambda m: "" if _ALL_POOL.match(m[1].strip()) else m[0], title or "")
    return re.sub(r"\s+", " ", out).strip(" -–") or title


@dataclass
class Song:
    """What is known about a song before anybody is asked."""
    artist: str
    title: str                  # without record pool words
    mix: str = ""               # only when it names a remix, an edit or a VIP
    length: float = 0           # seconds
    bpm: float | None = None    # these come from the file, as Serato wrote them
    key: str = ""
    genre: str = ""
    file: str = ""
    owner: object = None        # the LookupAhead it belongs to
    rules: dict = field(default_factory=dict)
    profile: dict = field(default_factory=dict)
    heard: list = field(default_factory=list)  # tier 1: [(source, answer)]

    @property
    def ask(self) -> str:
        return f"{self.title} ({self.mix})" if self.mix else self.title

    @property
    def cache_key(self) -> str:
        return f"{self.artist}|{self.ask}".lower()


def spellings(artist: str, title: str, mix: str = "") -> list[tuple[str, str]]:
    """Other ways this song may be written, likeliest first; the given one is not among them."""
    def plain(s: str) -> str:
        return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))

    base = strip_version_info(title)
    first = (_artist_tokens(artist) or [artist])[0] if artist else ""
    solo = re.split(r"\s*(?:,|;|&| x | vs\.? | and | feat\.? | ft\.? | with )\s*", artist,
                    maxsplit=1, flags=re.I)[0].strip() if artist else ""
    out = [(solo or first, base), (artist, re.sub(r"\s*[\(\[].*?[\)\]]", "", title).strip())]
    if remixer_of(mix):
        out.append((artist, f"{base} ({mix})"))
    out.append((plain(artist), plain(base)))
    if artist:  # "Title - Artist"
        out.append((base, artist))
    if " - " in title:
        out.append(tuple(x.strip() for x in title.split(" - ", 1)))
    seen, keep = {(artist.lower(), title.lower())}, []
    for a, t in out:
        k = (a.lower(), t.lower())
        if t and k not in seen:
            seen.add(k)
            keep.append((a, t))
    return keep[:5]


# ── what is known about the artist ──────────────────────────────────────────

def usual_genre(name: str) -> str:
    """The genre most of an artist's (or remixer's) songs in the library have."""
    if not name:
        return ""
    with _db() as con:
        rows = con.execute("SELECT genre FROM tracks WHERE missing=0 AND (artist LIKE ? OR mix LIKE ?)"
                           " AND coalesce(genre,'') NOT IN ('',?,'Other')",
                           (f"%{name}%", f"{name} %", UNSORTED_GENRE)).fetchall()
    votes = Counter(r[0] for r in rows)
    if not votes:
        return ""
    genre, n = votes.most_common(1)[0]
    return genre if n >= 2 and n * 2 > sum(votes.values()) else ""


def _profile_key(artist: str) -> str:
    names = _artists(artist)
    return names[-1] if names and names[0] not in ("unknown artist", "various artists", "va") else ""


def artist_profile(artist: str) -> dict:
    """{"artist_country", "primary_genre"} from earlier answers, the library and the genre rules."""
    key = _profile_key(artist)
    if not key:
        return {"artist_country": "", "primary_genre": ""}
    row = catalog().run("SELECT artist_country, primary_genre FROM artist_profiles WHERE artist=?", (key,))
    country, genre = row[0] if row else ("", "")
    return {"artist_country": artist_country(artist) or country or "",
            "primary_genre": usual_genre(key) or genre or seeded_genre(artist)}


def remember_artist(artist: str, country: str, genre: str) -> None:
    """A sure answer about one song says something about the artist's others."""
    key = _profile_key(artist)
    if key and (country or genre):
        catalog().run("INSERT INTO artist_profiles VALUES(?,?,?,?) ON CONFLICT(artist) DO UPDATE SET "
                      "artist_country=coalesce(nullif(excluded.artist_country,''), artist_country), "
                      "primary_genre=coalesce(nullif(primary_genre,''), excluded.primary_genre), t=excluded.t",
                      (key, country or "", genre or "", int(time.time())))


# ── how the tiers did ───────────────────────────────────────────────────────

_source_stats: dict[str, dict] = {}
_source_stats_lock = threading.Lock()
_songs = {"n": 0}


def reset_source_stats() -> None:
    with _source_stats_lock:
        _source_stats.clear()
        _songs["n"] = 0
    # A source that was down or over its limit gets another chance in each run.
    _catalog_state.update(ytmusic_disabled=False, gemini_disabled=False, quota=False, net_errors=0)
    for limit in _limits.values():
        limit.reset()


def _stat(name: str, **inc) -> None:
    with _source_stats_lock:
        st = _source_stats.setdefault(name, {"asked": 0, "answered": 0, "matched": 0, "won": 0, "rescued": 0,
                                             "requests": 0, "seconds": 0.0})
        for k, v in inc.items():
            st[k] += v


def source_stats() -> list[dict]:
    """Per tier: songs asked about, answered and matched; ``won``: songs it settled, and what
    share of all songs that is; average time of an answer."""
    with _source_stats_lock:
        rows = []
        for name in TIERS:
            st = _source_stats.get(name)
            if not st or not (st["asked"] or st["won"]):
                continue
            rows.append({"source": name, "tier": TIERS.index(name), "asked": st["asked"], "answered": st["answered"],
                         "matched": st["matched"], "won": st["won"], "rescued": st["rescued"], "requests": st["requests"],
                         "percent": round(100 * st["won"] / max(1, _songs["n"]), 1),
                         "avg_seconds": round(st["seconds"] / st["answered"], 2) if st["answered"] else None})
        return rows


def report_source_stats() -> None:
    """Print and report which tier tagged how many songs in the operation that just ran."""
    rows = source_stats()
    if not rows:
        return
    total, won = _songs["n"], sum(r["won"] for r in rows)
    left = {"songs": total, "open": max(0, total - won), "open_percent": round(100 * max(0, total - won) / max(1, total), 1)}
    print(f"\n  {C_BOLD}Tag sources{C_RESET}  {C_DIM}(share of {total} songs each one settled){C_RESET}")
    for r in rows:
        avg = f"{r['avg_seconds']:.1f}s" if r["avg_seconds"] is not None else "—"
        print(f"  {r['tier']}  {r['source']:<14} {r['percent']:>5.1f}%  {r['won']:>5} songs"
              + (f"  asked {r['asked']}  avg answer {avg}" if r["tier"] else "")
              + (f"  filled missing tags for {r['rescued']}" if r["rescued"] else ""))
    if left["open"]:
        print(f"     {'Not settled':<14} {left['open_percent']:>5.1f}%  {left['open']:>5} songs")
    _report("source_stats", sources=rows, **left)


# ── Google's limits ─────────────────────────────────────────────────────────

class _Limit:
    """After "too many requests" nobody asks again until Google wants to be asked. Nothing
    waits for that: the songs in between are queued for later."""

    def __init__(self, name: str):
        self.name, self.until, self.told = name, 0.0, False

    def reset(self) -> None:
        self.until, self.told = 0.0, False

    def resting(self) -> bool:
        return time.monotonic() < self.until or _rests(self.name)

    def refused(self, resp) -> None:
        wait = _wait_asked(resp)
        _catalog_state["quota"] = True
        if wait is None:
            catalog()[f"rest:{self.name}"] = {"t": int(time.time())}
            catalog().save()
        else:
            self.until = time.monotonic() + wait
        if not self.told:
            self.told = True
            print(f"    {self.name}: Google's limit " + ("for today " if wait is None else "") +
                  "is reached. Songs that need it are searched again later")


def _rests(name: str) -> bool:
    return time.time() - (catalog().get(f"rest:{name}") or {}).get("t", 0) < 3 * 3600


def google_rests() -> bool:
    """Today's requests were used up a short while ago."""
    return any(map(_rests, _limits))


def _wait_asked(resp) -> float | None:
    """How long Google wants us to wait; None when its limit for today is used up."""
    wait = 30.0
    try:
        wait = float(min(60, int(resp.headers.get("Retry-After", 30))))
    except (TypeError, ValueError, AttributeError):
        pass
    try:
        details = (resp.json().get("error") or {}).get("details") or []
        if any("perday" in str(v.get("quotaId", "")).lower() for d in details for v in d.get("violations") or ()):
            return None
        asked = [float(str(d["retryDelay"]).rstrip("s")) for d in details if d.get("retryDelay")]
        return min(60.0, max(asked)) if asked else wait
    except (AttributeError, TypeError, ValueError):
        return wait


_limits = {"Gemini": _Limit("Gemini"), "Google Search": _Limit("Google Search")}


class Unanswered(Exception):
    """Gemini couldn't be asked now. The reason is for the list of songs to try again."""


def _send(tier: str, prompt: str, config: dict, timeout: float, **more) -> dict:
    """One request; the first candidate of the answer. Raises Unanswered."""
    if _catalog_state["gemini_disabled"]:
        raise Unanswered("Gemini refused the key")
    if _limits[tier].resting():
        _catalog_state["quota"] = True
        raise Unanswered(QUOTA)
    _stat(tier, requests=1)
    resp = None
    for wait in (0, 2):  # a hiccup of the server, or of the connection
        time.sleep(wait)
        try:
            resp = gemini_post(prompt, config, timeout, **more)
        except (requests.ConnectionError, requests.Timeout):
            resp = None
            continue
        if resp.status_code < 500:
            break
    if resp is None:
        _catalog_state["net_errors"] += 1
        raise Unanswered(UNREACHED)
    if resp.status_code == 429:
        _limits[tier].refused(resp)
        raise Unanswered(QUOTA)
    if resp.status_code >= 500:
        raise Unanswered("Gemini had problems")
    if resp.status_code == 400 and tier == "Google Search" and "responseSchema" in config:
        return {"refused": True}
    try:
        resp.raise_for_status()
        return (resp.json().get("candidates") or [{}])[0]
    except requests.exceptions.HTTPError as e:  # key or model refused: every request would fail
        if not _catalog_state["gemini_disabled"] and _report_gemini_error(e):
            _catalog_state["gemini_disabled"] = True
        raise Unanswered("Gemini refused the request") from None
    except (ValueError, AttributeError, TypeError):
        raise Unanswered("Gemini's answer couldn't be read") from None


QUOTA = "Google's limit was reached"
UNREACHED = "the sources could not be reached"


def _text_of(candidate: dict) -> str:
    return "".join(p.get("text", "") for p in (candidate.get("content") or {}).get("parts") or [] if isinstance(p, dict))


# ── tier 1: YouTube ─────────────────────────────────────────────────────────

_pools: dict[str, ThreadPoolExecutor] = {}
_pools_lock = threading.Lock()


def _pool(name: str, size: int) -> ThreadPoolExecutor:
    with _pools_lock:
        if name not in _pools:
            _pools[name] = ThreadPoolExecutor(size, thread_name_prefix=f"cm-{name}")
        return _pools[name]


def ask_youtube(song: Song, log=None) -> list[tuple[str, dict]]:
    """What YouTube Music and YouTube say, asked at the same time. When neither knows the
    song, other spellings are tried, which must then clearly name this song."""
    def run(fn, a: str, t: str) -> dict | None:
        _asked_for.length = song.length
        try:
            return fn(a, t)
        except Exception as e:  # noqa: BLE001 — one source down must not stop the others
            print(f"    lookup failed: {str(e)[:120]}")
            return None

    t0, out = time.monotonic(), []
    _stat("YouTube", asked=1)
    for a, t in [(song.artist, song.ask), *spellings(song.artist, song.ask, song.mix)[:2]]:
        loose = (a, t) != (song.artist, song.ask)
        if loose and (_catalog_state["ytmusic_disabled"] or not song.artist):
            break
        jobs = [(n, _pool("youtube", YOUTUBE_PARALLEL).submit(run, fn, a, t))
                for n, fn in (("YouTube Music", ytmusic_search), ("YouTube", youtube_search))]
        for name, job in jobs:
            found = job.result()
            if found and loose and (
                    found.get("confidence", 0) < CATALOG_CANONICAL_CONF or
                    _title_similarity(strip_version_info(found.get("canonical_title") or "") or t, strip_version_info(t)) < 0.8):
                found = None
            if log and (found or not loose):
                log(name, found)
            if found:
                out.append((name, found))
        if any(r.get("genre") or r.get("year") for _, r in out):
            break
    _stat("YouTube", answered=1, matched=int(bool(out)), seconds=time.monotonic() - t0)
    return out


# ── tier 2: Gemini, 30 songs at a time ──────────────────────────────────────

_RULES_OF_THE_ANSWER = """- artist_country: the country the main artist (or the song's scene) is from, in English: "Uganda", "Nigeria", "DR Congo", "Jamaica", "United States"; "" if unknown. The label's or the listener's country doesn't count.
- genre: the kind of music, without the country unless that is the style's own name. Be specific, and tell melodic from uptempo: Afrosoul is not Afrobeats, Roots Reggae is not Dancehall. One of: {genres}. "" if none fits. Never let the tempo alone decide.
- mood: how it works on a dance floor, exactly one of: {moods}.
- release_year: the year this recording was first released: not a re-release, remaster, compilation or upload. For a named remix or edit, the year of that remix. {no_year}
- confidence: 0 to 1, how sure you are that genre and release_year are right for this very song."""

TAG_PROMPT = """You tag music for a DJ. For each song in the list, say from what you know:

""" + _RULES_OF_THE_ANSWER + """
- needs_search: true when you don't know this song or artist, or can't tell it from another one: somebody will look it up then. Never guess.

The songs may come with: bpm and key as measured by the DJ's software; artist_profile, which is what earlier songs of the artist showed; youtube, which is what YouTube's albums and video tags say (written by uploaders: trust a specific hint, but not one that clearly doesn't fit the artist).
{rules}
Reply with one object for each song, with its id.

Songs:
{songs}"""

ANSWER = {
    "artist_country": {"type": "STRING"},
    "genre": {"type": "STRING"},
    "mood": {"type": "STRING", "enum": MOODS},
    "release_year": {"type": "INTEGER", "nullable": True},
    "confidence": {"type": "NUMBER"},
}
TAG_SCHEMA = {"type": "ARRAY", "items": {
    "type": "OBJECT",
    "properties": {"id": {"type": "INTEGER"}, **ANSWER, "needs_search": {"type": "BOOLEAN"}},
    "required": ["id", *ANSWER, "needs_search"]}}


def genre_names() -> str:
    """The genres to choose from: with a genre list of your own, only that."""
    own = get_genre_list()
    return ", ".join(own if "genres" in load_config() else dict.fromkeys([*regional_styles(), *own]))


def rules_text(songs: list[Song]) -> str:
    """The user's genre rules that fit any of these songs, for the prompt."""
    fit: dict[str, dict] = {}
    for s in songs:
        fit.update(s.rules)
    if not fit:
        return ""
    lines = [json.dumps({"genre": g, **{k: v for k, v in r.items() if v}}, ensure_ascii=False) for g, r in fit.items()]
    return ("\nThe DJ's genre rules. A song by a seed artist, or that one of the keywords describes, usually belongs to "
            "that genre; so does the country's music that sounds like it:\n" + "\n".join(lines) + "\n")


def _hints(song: Song) -> dict:
    """What tier 1 found, in short."""
    out: dict = {}
    for name, r in song.heard:
        got = {k: r[k] for k in ("genre", "year", "country") if r.get(k)}
        if r.get("tags"):
            got["tags"] = r["tags"][:15]
        if got:
            out[name] = got
    return out


def _describe(song: Song) -> dict:
    row = {"artist": song.artist, "title": song.title, "mix": song.mix, "bpm": song.bpm, "key": song.key,
           "artist_profile": {k: v for k, v in song.profile.items() if v}, "youtube": _hints(song)}
    return {k: v for k, v in row.items() if v or k in ("artist", "title")}


def _record(data: dict, source: str) -> dict:
    """One answer of Gemini in the form all sources use."""
    got = normalize_country_genre(str(data.get("genre") or ""), str(data.get("artist_country") or ""))
    genre = "" if got["genre"] in ("Other", "Unsorted") else got["genre"]
    try:
        year = int(str(data.get("release_year") or 0)[:4])
    except ValueError:
        year = 0
    try:
        sure = min(1.0, max(0.0, float(data.get("confidence") or 0)))
    except (TypeError, ValueError):
        sure = 0.0
    mood = str(data.get("mood") or "")
    return {"source": source, "genre": genre, "country": country_named(data.get("artist_country")) or got["country"],
            # a release year can't be in the future
            "year": str(year) if 1900 <= year <= time.localtime().tm_year else "",
            "mood": mood if mood in MOODS else mood_named(mood), "confidence": sure,
            "needs_search": data.get("needs_search") is True, "canonical_artist": "", "canonical_title": ""}


def ask_gemini(songs: list[Song]) -> list[dict]:
    """One request about up to GEMINI_BATCH_SIZE songs. A song it left out has {} for an
    answer. Raises Unanswered."""
    t0 = time.monotonic()
    _stat("Gemini", asked=len(songs))
    prompt = TAG_PROMPT.format(
        genres=genre_names(), moods=", ".join(MOODS), no_year="null if you don't know it.", rules=rules_text(songs),
        songs="\n".join(json.dumps({"id": n, **_describe(s)}, ensure_ascii=False) for n, s in enumerate(songs, 1)))
    cand = _send("Gemini", prompt, {"responseMimeType": "application/json", "responseSchema": TAG_SCHEMA,
                                    "temperature": 0}, 120)
    try:
        rows = json.loads(_text_of(cand))
    except ValueError:
        raise Unanswered("Gemini's answer couldn't be read") from None
    out: list[dict] = [{} for _ in songs]
    for row in rows if isinstance(rows, list) else ():
        n = row.get("id") if isinstance(row, dict) else None
        if isinstance(n, int) and 0 < n <= len(songs) and not out[n - 1]:
            out[n - 1] = _record(row, "Gemini")
    _stat("Gemini", answered=len(songs), matched=sum(map(bool, out)), seconds=(time.monotonic() - t0) * len(songs))
    return out


class _Batches:
    """Songs come here one by one, each on a thread of its own, and wait until 30 are
    together or no more are on their way. So every request is as full as it can be."""

    def __init__(self):
        self.lock = threading.Lock()
        self.waiting: list[tuple[Song, Future, float]] = []
        self.coming = 0         # lookups that may still get here
        self.crowds: set = set()  # LookupAheads whose files haven't all begun

    def begin(self, owner=None) -> None:
        with self.lock:
            self.coming += 1
            if owner is not None:
                owner.left -= 1
                _begun.here = True

    def leave(self) -> None:
        """A song that doesn't need Gemini."""
        with self.lock:
            self.coming -= 1
        self.send()

    def ask(self, song: Song) -> dict:
        job: Future = Future()
        with self.lock:
            self.coming -= 1
            self.waiting.append((song, job, time.monotonic()))
        self.send()
        while True:
            try:
                return job.result(timeout=1)
            except NotYet:
                self.send()

    def send(self) -> None:
        ready = []
        with self.lock:
            while len(self.waiting) >= GEMINI_BATCH_SIZE:
                ready.append(self.waiting[:GEMINI_BATCH_SIZE])
                del self.waiting[:GEMINI_BATCH_SIZE]
            more = self.coming > 0 or any(c.left > 0 for c in self.crowds)
            if self.waiting and (not more or time.monotonic() - self.waiting[0][2] > BATCH_WAIT):
                ready.append(self.waiting)
                self.waiting = []
        for batch in ready:
            _pool("gemini", 3).submit(self._run, batch)

    @staticmethod
    def _run(batch: list) -> None:
        try:
            for (_, job, _), answer in zip(batch, ask_gemini([s for s, _, _ in batch])):
                job.set_result(answer)
        except Exception as e:  # noqa: BLE001 — each song hears of it
            for _, job, _ in batch:
                if not job.done():
                    job.set_exception(e if isinstance(e, Unanswered) else Unanswered(str(e)[:120] or "Gemini failed"))

    def drop(self, owner) -> None:
        """The run was stopped: its songs aren't asked about any more."""
        with self.lock:
            self.crowds.discard(owner)
            owner.left = 0
            gone = [w for w in self.waiting if w[0].owner is owner]
            self.waiting = [w for w in self.waiting if w[0].owner is not owner]
        for _, job, _ in gone:
            job.set_exception(Unanswered("cancelled"))
        self.send()


_begun = threading.local()  # .here: this thread's song was counted by begin()
_batches = _Batches()

# ── tier 3: Google search ───────────────────────────────────────────────────

SEARCH_PROMPT = """Search Google for this music track and report its details.
Artist: {artist}
Title: {title}
{about}
It could not be settled without a search{why}. Try several searches: Beatport, Traxsource, Discogs, Apple Music, Bandcamp, SoundCloud, Audiomack, Boomplay, Wikipedia, the label's and the artist's own pages, and other spellings:
{spellings}
Later years are often re-releases, remasters or uploads of the same song; a different song with the same title may have an earlier one. Report what the evidence supports, also when it contradicts what was said before.
{rules}
Reply with only a JSON object, no other text:
{{"found": true, "artist": "...", "title": "...", "artist_country": "...", "genre": "...", "mood": "...", "release_year": 2020, "confidence": 0.9}}

- artist and title: as officially released; the title without remix or mix info.
""" + _RULES_OF_THE_ANSWER + """
- If the search results don't clearly identify this exact track, reply {{"found": false}}. Never guess.
"""
SEARCH_SCHEMA = {"type": "OBJECT", "properties": {
    "found": {"type": "BOOLEAN"}, "artist": {"type": "STRING"}, "title": {"type": "STRING"}, **ANSWER}, "required": ["found"]}


def why_search(year: str, answer: dict, threshold: float) -> list[str]:
    """The reasons to search Google for a song, none when tiers 1 and 2 will do. ``year``:
    what YouTube says; ``answer``: Gemini's."""
    why = []
    if answer.get("confidence", 0) < threshold:
        why.append("confidence")
    if answer.get("needs_search"):
        why.append("needs_search")
    if not answer.get("year"):
        why.append("no_year")
    elif year and abs(int(year) - int(answer["year"])) > 1:
        why.append("years_differ")
    return why


_WHY = {"confidence": "the first answer was unsure", "needs_search": "the song wasn't known",
        "no_year": "nobody knew the year", "years_differ": "the sources name different years"}


def ask_google(song: Song, answer: dict, why: list[str]) -> dict:
    """Gemini searches Google for one song. {} when it can't be identified. Raises Unanswered."""
    said = {**_hints(song), **({"Gemini": {k: answer[k] for k in ("genre", "year", "country") if answer.get(k)}} if answer else {})}
    about = [f"It is named {song.file!r} on the DJ's disk."] if song.file else []
    if song.length:
        about.append(f"The recording lasts {int(song.length) // 60}:{int(song.length) % 60:02d}.")
    if any(said.values()):
        about.append("Said so far: " + json.dumps({k: v for k, v in said.items() if v}, ensure_ascii=False))
    prompt = SEARCH_PROMPT.format(
        artist=song.artist or "(unknown)", title=song.ask, about="\n".join(about), genres=genre_names(),
        why=f" ({'; '.join(_WHY[w] for w in why)})" if why else "", rules=rules_text([song]), moods=", ".join(MOODS),
        spellings="\n".join(f"- {a or '(unknown artist)'} - {t}" for a, t in spellings(song.artist, song.title, song.mix)),
        no_year="Leave it out if no page says it.")
    t0 = time.monotonic()
    _stat("Google Search", asked=1)
    plain, strict = {"temperature": 0}, {"temperature": 0, "responseMimeType": "application/json", "responseSchema": SEARCH_SCHEMA}
    tools = {"tools": [{"google_search": {}}]}
    cand = _send("Google Search", prompt, strict if _catalog_state["google_structured"] else plain, 60, **tools)
    if cand.get("refused"):  # this model can't search and keep to a strict format
        _catalog_state["google_structured"] = False
        cand = _send("Google Search", prompt, plain, 60, **tools)
    grounding = cand.get("groundingMetadata") or {}
    m = re.search(r"\{.*\}", _text_of(cand), re.DOTALL)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    out: dict = {}
    # Only answers that came from an actual Google search, and name this very song, are used.
    if data.get("found") and data.get("title") and (grounding.get("groundingChunks") or grounding.get("webSearchQueries")):
        row = {"trackName": str(data["title"]), "artistName": str(data.get("artist") or "")}
        hit = _catalog_lookup("Google Search", lambda a, t: [row], song.artist, song.ask)
        if hit or _same_loosely(song, row):
            out = {**_record(data, "Google Search"), "canonical_artist": row["artistName"], "canonical_title": row["trackName"]}
    _stat("Google Search", answered=1, matched=int(bool(out)), seconds=time.monotonic() - t0)
    return out


def _same_loosely(song: Song, row: dict) -> bool:
    """"Tiësto feat. Someone - Red Lights" found as "Tiësto - Red Lights"."""
    def alike(a: str, b: str) -> bool:
        return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio() >= 0.8
    return any(alike(a, row["artistName"]) and alike(strip_version_info(t), strip_version_info(row["trackName"]))
               for a, t in spellings(song.artist, song.title, song.mix) if a)


# ── putting it together ─────────────────────────────────────────────────────

def _decide(song: Song, first: dict, found: dict, why: list[str], later: str, threshold: float) -> dict | None:
    """One answer out of the tiers. ``first``: Gemini's, ``found``: Google's. A field nobody
    is sure of goes into "unsure" (it fills a gap, but replaces nothing) and, when the
    sources name different values, into "doubts" for the user to look at."""
    heard = song.heard
    lead = [("Google Search", found)] if found else [("Gemini", first)] if first else []
    match: dict = {"from": {}, "genre": "", "year": "", "mood": "", "doubts": {}, "unsure": []}

    def doubt(f: str, options: list, reason: str) -> None:
        match["doubts"][f] = {"why": reason, "options": [{"value": str(v), "from": n} for n, v in options]}

    if not lead:
        judge(match, heard, ("genre", "year"))
    else:
        order = [*lead, *([("Gemini", first)] if found and first else []), *heard]
        genres = [(n, r["genre"]) for n, r in order if r.get("genre")]
        if genres:
            match["from"]["genre"], match["genre"] = genres[0]
            other = [(n, g) for n, g in genres[1:] if not same_genre(g, match["genre"])]
            backed = len(other) < len(genres) - 1
            unsure = found.get("confidence", 0) < threshold if found and found.get("genre") else \
                bool({"confidence", "needs_search"} & set(why))
            if unsure and other and not backed:
                doubt("genre", [genres[0], *other], "The sources name different genres")
            elif unsure and not backed:
                match["unsure"].append("genre")
        if found.get("year"):
            who, year = "Google Search", int(found["year"])
            near = [int(r["year"]) for _, r in order if str(r.get("year") or "").isdigit() and abs(int(r["year"]) - year) <= 1]
            match["year"], match["from"]["year"] = str(min(near)), who
            others = [(n, r["year"]) for n, r in order[1:] if r.get("year") and not fits("year", r["year"], year)]
            if found["confidence"] < threshold and len(near) == 1 and others:
                doubt("year", [(who, year), *others], "The sources name different years")
        else:
            # A year apart is the single and its album: the earliest counts.
            value, who, sure, rest = agree_year(order)
            if value:
                match["year"], match["from"]["year"] = value, who
                if not sure:
                    doubt("year", [(who, value), *((o["from"], o["value"]) for o in rest)], "The sources name different years")
                elif {"confidence", "needs_search"} & set(why) and len([1 for _, r in order if r.get("year")]) < 2:
                    match["unsure"].append("year")
        mood = next(((n, r["mood"]) for n, r in order if r.get("mood")), None)
        if mood:
            match["from"]["mood"], match["mood"] = mood
    # Where the artist is from: a search knows best, then what was known before.
    searched, told = found.get("country", ""), next((r["country"] for _, r in [*lead, *heard] if r.get("country")), "")
    country = searched or artist_country(song.artist) or told
    if country:
        remember_country(song.artist, country, sure=bool(searched))
    if not match["genre"]:
        remixer = remixer_of(song.mix)
        usual = usual_genre(remixer) or ("" if remixer else usual_genre(_profile_key(song.artist)))
        stands = "" if remixer else seeded_genre(song.artist)
        if usual or stands:
            match["genre"] = usual or stands
            match["from"]["genre"] = f"other songs by {remixer or song.artist}" if usual else "your genre rules"
            match["rescued"] = True
    if match["genre"]:
        got = normalize_country_genre(match["genre"], country)
        match["genre"], country = got["genre"] or match["genre"], got["country"] or country
    match["country"] = country
    if not any(match[f] for f in TAG_FIELDS):
        return None
    best = found or first or max((r for _, r in heard), key=lambda r: r.get("confidence", 0), default={})
    named = next((r for r in (found, *(r for _, r in heard)) if r.get("canonical_title")), {})
    match["from"]["names"] = lead[0][0] if lead else heard[0][0] if heard else match["from"].get("genre", "")
    match["confidence"] = best.get("confidence") or 0.6
    match["source"] = match["from"]["names"]
    match["canonical_artist"], match["canonical_title"] = named.get("canonical_artist", ""), named.get("canonical_title", "")
    if later:
        match["later"] = later
        match["unsure"] = sorted({*match["unsure"], *(f for f in ("genre", "year") if match[f] and (
            f == "year" or {"confidence", "needs_search"} & set(why) or not first))} - set(match["doubts"]))
    if not match["doubts"]:
        match.pop("doubts")
    return match


def _stamp(song: Song) -> str:
    """Changes with the settings that a song's answer depends on."""
    config = load_config()
    text = json.dumps([config.get("genres"), song.rules, bool(GEMINI_API_KEY)], sort_keys=True)
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def _known(kind: str, song: Song) -> dict | None:
    """An earlier answer: 60 days for one with tags in it, a week for none."""
    entry = catalog().get(f"{kind}:{song.cache_key}")
    if not isinstance(entry, dict) or entry.get("for") != _stamp(song):
        return None
    ttl = CATALOG_CACHE_TTL if entry.get("r") else CATALOG_CACHE_EMPTY_TTL
    return entry if time.time() - entry.get("t", 0) <= ttl else None


def _keep(kind: str, song: Song, answer) -> None:
    catalog()[f"{kind}:{song.cache_key}"] = {"t": int(time.time()), "for": _stamp(song),
                                              "r": json.loads(json.dumps(answer))}


def forget_answers(names) -> None:
    """These songs are to be searched anew: [(artist, title, mix)]."""
    for artist, title, mix in names:
        song = Song(artist, clean_title(title), named_mix(mix))
        for kind in ("tags", "tier2"):
            if catalog().get(f"{kind}:{song.cache_key}"):
                catalog()[f"{kind}:{song.cache_key}"] = {"t": 0, "r": None}


def lookup_tags(artist: str, title: str, log=None, mix: str = "", length: float = 0, bpm: float | None = None,
                key: str = "", genre: str = "", file: str = "", owner=None) -> dict | None:
    """Genre, mood and year of one song, through the tiers. Call it for many songs at the
    same time (LookupAhead does): then they share their requests to Gemini.

    ``from`` says who each tag is from. ``later``: Google couldn't be asked now, so this is
    only the best there is for the moment. None when nobody knows the song."""
    song = Song(artist or "", clean_title(title), named_mix(mix), length, bpm, key, genre, file, owner)
    _batches.begin(owner)
    here = True  # still on the way to tier 2
    with _source_stats_lock:
        _songs["n"] += 1
    try:
        online = not os.environ.get("CRATEMATE_OFFLINE")
        song.profile = artist_profile(song.artist)
        song.rules = matching_rules(song.artist, (song.title, song.mix, song.genre), song.profile["artist_country"])
        known = _known("tags", song)
        if known:
            match = json.loads(json.dumps(known["r"]))
            if match:
                _stat("Cache", won=1, matched=1)
            return _finish(song, match)
        if not online:
            return None
        song.heard = ask_youtube(song, log)
        stamp_rules, words = song.rules, [t for _, r in song.heard for t in (r.get("genre"), *(r.get("tags") or ()))]
        told = song.profile["artist_country"] or next((r["country"] for _, r in song.heard if r.get("country")), "")
        song.rules = matching_rules(song.artist, (song.title, song.mix, song.genre, *words), told)
        first, found, why, later = {}, {}, [], ""
        threshold = get_search_settings()["threshold"]
        if GEMINI_API_KEY:
            try:
                before = _known("tier2", song)
                if before and before["r"]:
                    first = before["r"]
                else:
                    here = False
                    first = _batches.ask(song)
                    if first:
                        _keep("tier2", song, first)
                if log:
                    log("Gemini", first or None)
                why = why_search(agree_year(song.heard)[0], first, threshold)
                if why:
                    if here:  # let the others go on without this one
                        here = False
                        _batches.leave()
                    found = _pool("google", max(1, GOOGLE_PARALLEL)).submit(ask_google, song, first, why).result()
                    if log:
                        log("Google Search", found or None)
            except Unanswered as e:
                later = str(e)
        match = _decide(song, first, found, why, later, threshold)
        if match:
            tier = "Google Search" if found else "Gemini" if first else "YouTube" if song.heard else ""
            if tier:
                _stat(tier, won=1)
            if found and any(found.get(f) and not first.get(f) and not any(r.get(f) for _, r in song.heard)
                             for f in ("genre", "year")):
                match["rescued"] = True
                _stat("Google Search", rescued=1)
        song.rules = stamp_rules  # as they were when the cache was asked
        if not later and not (_catalog_state["ytmusic_disabled"] and not first):
            _keep("tags", song, match)
            if match and match["genre"] and "genre" not in (*match["unsure"], *match.get("doubts", ())):
                remember_artist(song.artist, match["country"], match["genre"])
        return _finish(song, match)
    finally:
        if here:
            _batches.leave()


def _finish(song: Song, match: dict | None) -> dict | None:
    """The user's own corrections count more than any source, and are never cached."""
    if match:
        if not get_genre_world()["link_country"] and match.get("genre"):
            match["genre"] = normalize_country_genre(match["genre"])["base"] or match["genre"]
        use_taught(song.artist, match)
    return match


class LookupAhead:
    """Looks up files in the background while earlier ones are listened to and written.
    ``names(file)`` gives (artist, title, mix), or None to skip a file."""

    WORKERS = 3 * GEMINI_BATCH_SIZE  # nearly all of them only wait: for YouTube, or for a full request

    def __init__(self, files, names):
        self._names, self._jobs, self._stopped = names, {}, False
        files = list(files)
        self.left = len(files)  # not begun yet
        _batches.crowds.add(self)
        self._pool = ThreadPoolExecutor(max(1, min(self.WORKERS, len(files))), thread_name_prefix="cm-lookup")
        for f in files:
            if f in self._jobs:
                self.left -= 1
                continue
            lines: list = []
            self._jobs[f] = (lines, self._pool.submit(self._run, f, lambda n, r, to=lines: to.append((n, r))))

    def _run(self, f, log) -> tuple:
        _begun.here = False
        try:
            who = None if self._stopped else self._names(f)
            return who, self._look(f, *who, log, self) if who else None
        finally:
            with _batches.lock:
                if self.left > 0 and not _begun.here:
                    self.left -= 1  # it never got as far as a lookup
            if not self.left:
                _batches.send()

    @staticmethod
    def _look(f, artist: str, title: str, mix: str, log=None, owner=None) -> dict | None:
        about: dict = {}
        try:
            mf = open_media(f)
            about = {"length": mf.length or 0, "bpm": float(mf.bpm) if mf.bpm else None, "key": mf.initial_key or "",
                     "genre": mf.genre or ""}
        except Exception:  # noqa: BLE001 — the name alone then
            pass
        return lookup_tags(artist, title, log=log, mix=mix, file=Path(f).name, owner=owner, **about)

    def get(self, f, artist: str, title: str, mix: str = "", log=None) -> dict | None:
        """The match for ``f``; looked up now if it wasn't searched ahead under this name."""
        lines, job = self._jobs.pop(f, ([], None))
        while job:
            try:
                who, found = job.result(timeout=0.3)
                break
            except NotYet:
                if job.done():  # just now, or a time-out of its own
                    who, found = job.result()
                    break
                if HOOKS.cancelled and HOOKS.cancelled():
                    raise OperationCancelled() from None
        if not job or who != (artist, title, mix):
            return self._look(f, artist, title, mix, log)
        for name, res in lines if log else ():
            log(name, res)
        return found

    def close(self) -> None:
        self._stopped = True
        self._pool.shutdown(wait=False, cancel_futures=True)
        _batches.drop(self)
