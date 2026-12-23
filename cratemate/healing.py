"""Tags for every track: after the fast search, whatever is still incomplete is
looked for again, harder, until it is found or known to be unfindable."""

import re
import time
import unicodedata
from collections import Counter
from pathlib import Path

from .core import (
    _hold,
    ART_GOOD_SIZE, C_DIM, C_GREEN, C_RESET, C_YELLOW, GEMINI_API_KEY, UNSORTED_GENRE,
    _end_progress, _path_key, _report, _start_progress, art_size,
)
from .media import open_media
from .undo import UndoLog, _save_undo
from .db import _catalog_cache_get, _db, _music_files, catalog, edit_tags, library_query, save_catalog_cache
from .genres import (
    artist_country, country_named, format_country_genre, normalize_country_genre, remember_country,
    split_country_genre,
)
from .importer import _apply_tags, fix_tags, library_names
from .moods import MOODS
from .taggers import (
    CATALOG_CANONICAL_CONF, GOOGLE_SEARCH_PROMPT, _active_tag_sources, _artist_tokens,
    _catalog_lookup, _catalog_state, _google_fetch_inner, _title_similarity,
    gemini_classify_genres, get_genre_list, google_styles, lookup_tags, source_stats, strip_version_info,
)

NEEDED = ("artist", "title", "genre", "year")
MAX_SPELLINGS = 5
QUOTA_WAITS = (20, 60)         # seconds, when Google says "too many requests"
_REMIXER = re.compile(r"^(.*?)(?:'s)?\s+(?:[\w-]+\s+)?(?:remix|edit|rework|bootleg|flip|refix|vip|dub)\b",
                      re.I)
_PLAIN_MIX = re.compile(r"^(?:original|extended|radio|club|short|long|clean|dirty|intro|outro|main|"
                        r"dj|full|vocal|instrumental)\b", re.I)


def missing_tags(filepath: str | Path) -> list[str]:
    """Which of artist, title, genre, year (and a good cover) a file lacks."""
    mf = open_media(filepath)
    out = [f for f in ("artist", "title") if not (getattr(mf, f) or "").strip()]
    if (mf.artist or "").strip().lower() == "unknown artist":
        out.append("artist")
    if (mf.genre or "").strip() in ("", UNSORTED_GENRE):
        out.append("genre")
    if not mf.year:
        out.append("year")
    if art_size(mf.art) < ART_GOOD_SIZE:
        out.append("cover")
    return out


def remixer_of(mix: str) -> str:
    """"Skrillex Remix" → "Skrillex"; "" for "Extended Mix"."""
    if not mix or _PLAIN_MIX.match(mix):
        return ""
    m = _REMIXER.match(mix)
    return m.group(1).strip(" -&") if m else ""


def spellings(artist: str, title: str, mix: str = "", filepath: Path | None = None
              ) -> list[tuple[str, str]]:
    """Other ways this song may be written, likeliest first; the given one is
    not among them."""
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
    if filepath:  # what the file says about itself
        try:
            mf = open_media(filepath)
            out.append(((mf.artist or "").strip(), strip_version_info(mf.title or "")))
        except Exception:  # noqa: BLE001 — then only the name counts
            pass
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
    return keep[:MAX_SPELLINGS]


_RECOVERY = """
This track could not be identified by a first search. Its file is named "{file}".
Search several times, with every spelling that could be meant:
{spellings}
Try Beatport, Traxsource, Juno, Bandcamp, SoundCloud, Audiomack, Boomplay, Apple Music, record
pools and the label's own page. It may be a regional or club release (Amapiano, Afrobeats, Gqom,
Baile Funk, Dembow, Soca, Jersey Club, UK Garage...): name its genre by that scene.
If only the original of this remix or edit is documented, give the original's year, and the genre
the remixer is known for.
"""


def _ask_google(artist: str, title: str, mix: str, filepath: Path) -> dict | None:
    """One grounded search with everything known about the file."""
    if not GEMINI_API_KEY or _catalog_state["google_disabled"] or \
            "Google Search" not in [n for n, _ in _active_tag_sources()]:
        return None
    ways = "\n".join(f"- {a or '(unknown artist)'} - {t}"
                     for a, t in [(artist, title), *spellings(artist, title, mix, filepath)])
    prompt = (GOOGLE_SEARCH_PROMPT.format(artist=artist or "(unknown)", title=title,
                                          genres=", ".join(get_genre_list()), styles=google_styles(),
                                          moods=", ".join(MOODS))
              + _RECOVERY.format(file=filepath.stem.replace('"', "'"), spellings=ways))
    key = f"google-recover:{artist} {title} {mix}".lower()

    def query(a: str, t: str) -> list:
        known = _catalog_cache_get(key)
        return known if known is not None else _google_fetch_inner(a, t, key, prompt=prompt)
    return _catalog_lookup("Google Search", query, artist, title)


def _usual_genre(name: str) -> str:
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


def recover(filepath: Path, names: tuple[str, str, str], need: list[str], count=None) -> dict | None:
    """Search again for what one file lacks, with other spellings. Returns a match
    like lookup_tags(), holding only what was found."""
    artist, title, mix = names
    out: dict = {"from": {"names": ""}, "confidence": 0.0, "covers": []}
    left = set(need)
    ways = spellings(artist, title, mix, filepath)
    if left == {"cover"}:  # worth a try, not a hunt
        ways = ways[:2]

    def take(found: dict | None, a: str, t: str) -> None:
        if not found:
            return
        sure = found.get("confidence", 0)
        real_a, real_t = found.get("canonical_artist") or "", found.get("canonical_title") or ""
        if (a, t) != (artist, title):
            # A loose spelling proves nothing by itself: the source must name this song.
            if sure < CATALOG_CANONICAL_CONF or _title_similarity(strip_version_info(real_t) or t,
                                                                  strip_version_info(t)) < 0.8:
                return
        src = found.get("from") or {}
        who = found.get("source") or src.get("names", "")
        if "artist" in left and real_a and sure >= CATALOG_CANONICAL_CONF:
            out["artist"], out["from"]["artist"] = real_a, who
            left.discard("artist")
            if a == title or (not artist and real_t):
                out["title"], out["from"]["title"] = strip_version_info(real_t) or title, who
        for f in ("genre", "year"):
            if f in left and found.get(f):
                out[f], out["from"][f] = found[f], src.get(f, who)
                left.discard(f)
        if "cover" in left and found.get("art_url"):
            out["covers"] += found.get("covers") or [(found["art_url"], src.get("art_url", who))]
            out["art_url"], out["from"]["art_url"] = out["covers"][0]
            left.discard("cover")
        out["confidence"] = max(out["confidence"], sure)
        out["from"]["names"] = out["from"]["names"] or who

    for a, t in ways:
        if not left:
            break
        if count:
            count()
        take(lookup_tags(a, t, want=("art_url",)) if left == {"cover"} else lookup_tags(a, t), a, t)
    if left - {"cover"}:
        if count:
            count()
        take(_ask_google(artist, title, mix, filepath), artist, title)
    if "genre" in left:
        remixer = remixer_of(mix)
        genre = _usual_genre(remixer) or ("" if remixer else _usual_genre(artist))
        if genre:
            out["genre"], out["from"]["genre"] = genre, f"other songs by {remixer or artist}"
            left.discard("genre")
    if len(out) <= 3:
        return None
    out["confidence"] = out["confidence"] or 0.6
    out["from"]["names"] = out["from"]["names"] or out["from"].get("genre", "")
    return out


def _pause(progress, i: int, seconds: float) -> None:
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        progress.update(i, f"Google is busy: trying again in {left:.0f}s")  # Cancel works here
        time.sleep(min(0.5, left))


def heal_tags(library_dir: str | Path, files: list[Path] | None = None, names: dict | None = None, sync=(),
              dry_run: bool = False, fill: bool = False, ready=None) -> dict:
    """Fix tags, then keep trying what is still incomplete. What can't be found is
    listed (failed_tags) for a later retry. ``files``: the whole library without it;
    ``fill``: only what is empty; ``ready(path)`` hears of files nothing more is written to. Returns {"tagged", "healed", "failed"}."""
    names = dict(names or {})
    files = _music_files(Path(library_dir)) if files is None else list(files)

    def complete(f: Path) -> None:
        try:
            if dry_run or not missing_tags(f):
                ready(f)
        except Exception:  # noqa: BLE001 — unreadable: handled below
            pass
    found = fix_tags(library_dir, dry_run, files, names, sync, fill, complete if ready else None)
    if dry_run:
        return {"tagged": sum(map(bool, found.values())), "healed": 0, "failed": 0}
    now = _where(files)
    todo: list[tuple[Path, tuple, list[str]]] = []
    healed = 0
    for f in files:
        path, match = now.get(str(f), f), found.get(str(f)) or {}
        try:
            need = missing_tags(path)
        except Exception as e:  # noqa: BLE001
            _remember_failed(path, ["everything"], f"can't be read: {e}")
            continue
        artist, title, mix = names.get(str(f)) or library_names(f)
        name = (match.get("artist") or artist, match.get("title") or title,
                mix or "")
        if need:
            todo.append((path, name, need))
        else:
            _forget_failed([f, path])
    if todo:
        healed = _recover_all(todo, fill)
    save_catalog_cache()
    failed = len({t["path"] for t in failed_tags()} & {str(p) for p in _where(files).values()})
    return {"tagged": sum(map(bool, found.values())), "healed": healed, "failed": failed}


def fix_all_tags(library_dir: str | Path, dry_run: bool = False) -> dict:
    """The tags of the whole library, as one step in History."""
    from .undo import undo_batch
    with undo_batch("Fix tags"):
        return heal_tags(library_dir, dry_run=dry_run)


def _where(files) -> dict[str, Path]:
    """Where files went during the running batch: {old path: path now}."""
    from .undo import _batch
    at = {str(f): str(f) for f in files}
    back = {v: k for k, v in at.items()}
    for a in _batch.get("actions", ()):
        if a.get("type") in ("rename", "move") and a["src"] in back:
            first = back.pop(a["src"])
            at[first] = a.get("keeper") or a["dest"]
            back.setdefault(at[first], first)
    return {k: Path(v) for k, v in at.items()}


def _recover_all(todo: list, fill: bool = False) -> int:
    """Pass C. Returns how many files got something they lacked."""
    from concurrent.futures import ThreadPoolExecutor
    print(f"\n  {len(todo)} track(s) are still incomplete: searching harder")
    tries = [0]
    healed: set[str] = set()
    undo: list[dict] = UndoLog("Search harder")
    progress = _start_progress(len(todo), "Searching harder")
    pool = ThreadPoolExecutor(6, thread_name_prefix="cm-recover")

    def count() -> None:
        _hold()
        tries[0] += 1

    def status(round_: int, left: int) -> None:
        _report("autopilot_retry", round=round_, tries=tries[0], healed=len(healed), left=left)

    try:
        for round_, wait in enumerate((0, *QUOTA_WAITS), 1):
            if wait:
                if _catalog_state.get("google_quota") == "day":
                    break  # waiting a minute doesn't help
                _pause(progress, 0, wait)
                _catalog_state["google_disabled"] = _catalog_state["google_quota"] = False
            left = []
            jobs = [pool.submit(recover, p, n, need, count) for p, n, need in todo]
            for i, ((path, name, need), job) in enumerate(zip(todo, jobs), 1):
                progress.set_message(f"Searching harder: {path.name[:40]}")
                while True:
                    try:
                        match = job.result(timeout=0.5)
                        break
                    except TimeoutError:
                        if job.done():
                            raise
                        progress.set_message(f"Searching harder: {path.name[:40]}")  # Cancel works here
                if match:
                    print(f"\n  {path.name}")
                    at = len(undo)
                    if _apply_tags(path, name, match, False, undo, fill=fill) == "updated":
                        healed.add(str(path))
                    path = next((Path(a["dest"]) for a in undo[at:] if a["type"] == "rename"), path)
                need = missing_tags(path)
                if need:
                    left.append((path, (match or {}).get("artist") and
                                 ((match or {})["artist"], match.get("title") or name[1], name[2])
                                 or name, need))
                else:
                    _forget_failed([path])
                status(round_, len(left) + len(todo) - i)
                progress.update(i)
            todo = left
            if not (_catalog_state.get("google_quota") and any(set(n) - {"cover"} for _, _, n in todo)):
                break
        # Nothing names their genre: Gemini judges by artist and title.
        ask = [t for t in todo if "genre" in t[2]]
        if ask and GEMINI_API_KEY and not _catalog_state["google_disabled"]:
            for (path, name, need), genre in zip(ask, gemini_classify_genres([n for _, n, _ in ask])):
                if genre and genre != "Other":
                    print(f"\n  {path.name}")
                    match = {"genre": genre, "confidence": 0.6,
                             "from": {"names": "Gemini", "genre": "Gemini"}}
                    if _apply_tags(path, name, match, False, undo, fill=fill) == "updated":
                        healed.add(str(path))
                        need.remove("genre")
        offline = _catalog_state["net_errors"] and not any(s["matched"] for s in source_stats())
        for path, _, need in todo:
            lacks = [n for n in need if n != "cover"]
            if lacks:
                _remember_failed(path, lacks, "Google's limit was reached" if
                                 _catalog_state.get("google_quota") else NOT_KNOWN
                                 if not offline else "the sources could not be reached")
            else:
                _forget_failed([path])
        status(round_, sum(bool(set(n) - {"cover"}) for _, _, n in todo))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        _end_progress(progress)
        _save_undo("Search harder", undo)
    print(f"\n  {C_GREEN}Completed {len(healed)} more track(s){C_RESET}  "
          f"{C_DIM}({tries[0]} extra searches){C_RESET}")
    return len(healed)


# ── WHAT COULDN'T BE FOUND ──────────────────────────────────────────────────

def _remember_failed(path: Path, missing: list[str], reason: str, quiet: bool = False) -> None:
    if not quiet:
        print(f"  {C_YELLOW}{path.name}: no {', '.join(missing)} found ({reason}){C_RESET}")
    catalog().run("INSERT INTO failed_tags VALUES(?,?,?,1,?) ON CONFLICT(path) DO UPDATE SET "
                  "missing=excluded.missing, tries=CASE WHEN reason=excluded.reason THEN tries+1 ELSE 1 END, "
                  "reason=excluded.reason, t=excluded.t",
                  (str(path), ",".join(missing), reason, int(time.time())))


def _forget_failed(paths) -> None:
    for p in paths:
        catalog().run("DELETE FROM failed_tags WHERE path=?", (str(p),))


def failed_tags() -> list[dict]:
    """Tracks whose tags couldn't be completed, newest first. Files that are
    gone, or were completed by hand since, are dropped from the list."""
    out = []
    for path, missing, reason, tries, t in catalog().run(
            "SELECT path,missing,reason,tries,t FROM failed_tags ORDER BY t DESC, path"):
        try:
            lacks = [n for n in missing_tags(path) if n != "cover"]
        except Exception:  # noqa: BLE001
            lacks = missing.split(",") if Path(path).is_file() else []
        if not lacks:
            _forget_failed([path])
            continue
        out.append({"path": path, "file": Path(path).name, "missing": lacks, "reason": reason,
                    "tries": tries, "t": t})
    return out


NOT_KNOWN = "no source knows it"
# Hours before a search is repeated by itself. A new release is often known a few days later;
# a limit or a lost connection passes sooner.
_AGAIN = {True: (24, 7 * 24, 30 * 24), False: (0.5, 2, 6, 24, 24, 72)}


def retry_due() -> list[dict]:
    """Tracks of failed_tags() whose time has come to be searched again."""
    out = []
    for t in failed_tags():
        if "everything" in t["missing"]:
            continue
        waits = _AGAIN[t["reason"] == NOT_KNOWN]
        if t["tries"] <= len(waits) and time.time() - t["t"] >= waits[t["tries"] - 1] * 3600:
            out.append(t)
    return out


def _forget_empty_answers() -> None:
    """What was not found before is asked anew, not read from the cache."""
    from .db import _catalog_cache
    for k in [k for k, v in _catalog_cache.items() if not v]:
        del _catalog_cache[k]
    catalog().run("DELETE FROM cache WHERE data LIKE '%\"r\":[]%'")


def retry_failed(dry_run: bool = False) -> dict:
    """Search again for every track on the list."""
    from .core import get_library_dir
    from .undo import undo_batch
    files = [Path(x["path"]) for x in failed_tags()]
    if not files:
        print("  Every track has its tags")
        return {"tagged": 0, "healed": 0, "failed": 0}
    if not dry_run:
        _forget_empty_answers()
    with undo_batch("Retry missing tags"):
        return heal_tags(get_library_dir(), files, dry_run=dry_run)


# ── genres that say their country ───────────────────────────────────────────

def link_countries(paths: list[str] | None = None, country: str = "", dry_run: bool = False) -> int:
    """Give genres their country: "Reggae" by an artist from Uganda becomes "Ugandan
    Reggae". Without ``country`` only artists whose country is known are changed, and
    nothing is looked up online. With it, these tracks' artists are from there: that is
    kept, and used for their other songs too."""
    if country and not (country := country_named(country)):
        raise ValueError("No such country.")
    want, changes = {_path_key(str(p)) for p in paths or ()}, {}
    if country and not want:
        raise ValueError("Choose the tracks first.")
    known, artists = library_query({}, limit=100000)["tracks"], {}
    if country:
        for t in known:
            if _path_key(t["path"]) in want and t["artist"]:
                artists[t["artist"]] = country
        if not dry_run:
            for a in artists:
                remember_country(a, country, sure=True)
    for t in known:
        mine = _path_key(t["path"]) in want
        if not t["genre"] or want and not mine and t["artist"] not in artists:
            continue
        home = country if country and (mine or t["artist"] in artists) else artist_country(t["artist"])
        said = split_country_genre(t["genre"])
        if not home or said[0] and said[0] != home and not (country and mine):
            continue
        base = said[1] if said[0] else t["genre"]
        new = format_country_genre(home, normalize_country_genre(base)["base"] or base)
        if new and new != t["genre"]:
            changes[t["path"]] = {"genre": new}
    if not changes:
        print("  Every genre with a known country says so already")
        return 0
    return edit_tags(changes, dry_run, operation="Genres by country")


def countries_to_choose(limit: int = 200) -> list[dict]:
    """Artists whose country nobody knows yet, those with most songs first."""
    out: dict[str, dict] = {}
    for t in library_query({"issue": "no_country"}, limit=100000)["tracks"]:
        if t["artist"]:
            a = out.setdefault(t["artist"].lower(), {"artist": t["artist"], "paths": [], "genres": []})
            a["paths"].append(t["path"])
            if t["genre"] and t["genre"] not in a["genres"]:
                a["genres"].append(t["genre"])
    return sorted(out.values(), key=lambda a: (-len(a["paths"]), a["artist"].lower()))[:limit]
