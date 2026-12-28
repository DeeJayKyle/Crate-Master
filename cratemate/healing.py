"""Tags for every track: what the sources couldn't complete is written down, and looked for
again later by itself (see caretaker.py)."""

import json
import time
from pathlib import Path

from .core import C_RESET, C_YELLOW, _path_key, _report, no_genre
from .media import open_media
from .db import _music_files, catalog, edit_tags, library_query, save_catalog_cache
from .genres import (
    artist_country, country_named, format_country_genre, normalize_country_genre, remember_country,
    split_country_genre,
)
from .importer import fix_tags, library_names
from .taggers import _catalog_state
from .waterfall import QUOTA, UNREACHED, forget_answers, source_stats


def missing_tags(filepath: str | Path) -> list[str]:
    """Which of genre and year a file lacks."""
    mf = open_media(filepath)
    return [f for f, there in (("genre", not no_genre(mf.genre)), ("year", mf.year))
            if not there]


def is_tagged(filepath: str | Path) -> bool:
    """Whether CrateMate tagged this file before and nothing is missing."""
    try:
        return bool(open_media(filepath).cratemate) and not missing_tags(filepath)
    except Exception:  # noqa: BLE001 — unreadable: said when it is its turn
        return False


def heal_tags(library_dir: str | Path, files: list[Path] | None = None, names: dict | None = None, sync=(),
              dry_run: bool = False, fill: bool = False, cues=None, again=(), new_only: bool = False) -> dict:
    """Fix tags, and list what couldn't be completed (failed_tags) for a later try. Nothing
    is waited for: what Google's limits left open is tried again in the background.
    ``files``: the whole library without it; ``fill``: only what is empty; ``cues``: see
    fix_tags(); ``again``: files that are searched anew, whatever was answered before; ``new_only``:
    songs CrateMate has tagged already are left alone. Returns {"tagged", "healed", "failed", "done"};
    healed: only the last search, or other songs of the artist, had an answer."""
    names = dict(names or {})
    files = _music_files(Path(library_dir)) if files is None else list(files)
    if again and not dry_run:
        _forget_empty_answers()
        forget_answers([names.get(str(f)) or library_names(f) for f in again])
    ours = {p: json.loads(w) for p, w in catalog().run("SELECT path, wrote FROM failed_tags") if w}
    done = {str(f) for f in files if str(f) not in ours and is_tagged(f)} if new_only else set()
    found = fix_tags(library_dir, dry_run, files, names, sync, fill, cues, ours, done)
    tagged = sum(bool(m and any(m.get(f) for f in ("genre", "year"))) for m in found.values())
    healed = sum(bool(m and m.get("rescued")) for m in found.values())
    if dry_run:
        return {"tagged": tagged, "healed": healed, "failed": 0, "done": len(done)}
    left = sum(note_unfinished(f, found.get(str(f))) for f in files if str(f) not in done)
    save_catalog_cache()
    searched = next((s["asked"] for s in source_stats() if s["source"] == "Google Search"), 0)
    _report("autopilot_retry", round=1, tries=searched, healed=healed, left=left)
    return {"tagged": tagged, "healed": healed, "failed": left, "done": len(done)}


def note_unfinished(path: Path, match: dict | None) -> bool:
    """After writing: is this file to be tried again? Then it goes on the list, with the
    guesses that were written until something better is known."""
    match = match or {}
    try:
        mf = open_media(path)
        need = missing_tags(path)
    except Exception as e:  # noqa: BLE001
        _remember_failed(path, ["everything"], f"can't be read: {e}")
        return True
    wrote = {f: str(match[f]) for f in match.get("unsure") or () if match.get("later") and match.get(f)
             and str(getattr(mf, f) or "") == str(match[f])}
    if not need and not wrote:
        _forget_failed([path])
        return False
    offline = _catalog_state["net_errors"] and not any(s["matched"] for s in source_stats())
    _remember_failed(path, need, match.get("later") or (QUOTA if _catalog_state["quota"] else
                                                        UNREACHED if offline else NOT_KNOWN), wrote=wrote)
    return True


def fix_all_tags(library_dir: str | Path, dry_run: bool = False, everything: bool = False,
                 no_genre: bool = False, unsure: bool = False) -> dict:
    """The tags of the whole library, as one step in History. ``everything``: songs CrateMate
    has tagged already too. ``no_genre``: only songs without a genre; ``unsure``: only those
    on the list of failed_tags(). Both: songs that are either."""
    from .undo import undo_batch
    files = None
    if no_genre or unsure:
        open_ones = {t["path"] for t in failed_tags()} if unsure else set()

        def wanted(f: Path) -> bool:
            if str(f) in open_ones:
                return True
            try:
                return no_genre and "genre" in missing_tags(f)
            except Exception:  # noqa: BLE001 — unreadable: another tool's work
                return False
        files = [f for f in _music_files(Path(library_dir)) if wanted(f)]
        if not files:
            print("  No songs like that: nothing to look up.")
            return {"tagged": 0, "healed": 0, "failed": 0, "done": 0}
    with undo_batch("Fix tags"):
        return heal_tags(library_dir, files, dry_run=dry_run, new_only=not everything)


# ── WHAT COULDN'T BE FOUND ──────────────────────────────────────────────────

def _remember_failed(path: Path, missing: list[str], reason: str, quiet: bool = False, wrote: dict | None = None) -> None:
    if not quiet:
        what = f"no {', '.join(missing)} found" if missing else f"{' and '.join(wrote or ())} not sure yet"
        print(f"  {C_YELLOW}{path.name}: {what} ({reason}){C_RESET}")
    catalog().run("INSERT INTO failed_tags(path,missing,reason,tries,t,wrote) VALUES(?,?,?,1,?,?) "
                  "ON CONFLICT(path) DO UPDATE SET "
                  "missing=excluded.missing, tries=CASE WHEN reason=excluded.reason THEN tries+1 ELSE 1 END, "
                  "reason=excluded.reason, t=excluded.t, wrote=excluded.wrote",
                  (str(path), ",".join(missing), reason, int(time.time()), json.dumps(wrote) if wrote else ""))


def _forget_failed(paths) -> None:
    for p in paths:
        catalog().run("DELETE FROM failed_tags WHERE path=?", (str(p),))


def failed_tags() -> list[dict]:
    """Tracks whose tags couldn't be completed, newest first. ``guess``: they have some, but
    Google couldn't be asked about them yet. Files that are gone, or were completed by hand
    since, are dropped from the list."""
    out = []
    for path, missing, reason, tries, t, wrote in catalog().run(
            "SELECT path,missing,reason,tries,t,wrote FROM failed_tags ORDER BY t DESC, path"):
        try:
            lacks, mf = missing_tags(path), open_media(path)
            guess = [f for f, v in json.loads(wrote or "{}").items() if str(getattr(mf, f) or "") == v]
        except Exception:  # noqa: BLE001
            lacks, guess = missing.split(",") if Path(path).is_file() else [], []
        if not lacks and not guess:
            _forget_failed([path])
            continue
        out.append({"path": path, "file": Path(path).name, "missing": lacks or guess, "guess": not lacks, "reason": reason,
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
        return {"tagged": 0, "healed": 0, "failed": 0, "done": 0}
    with undo_batch("Retry missing tags"):
        return heal_tags(get_library_dir(), files, dry_run=dry_run, again=files)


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
