"""How sure a tag is: what the sources say against each other, against the sound, and
against what the user put right before. What stays doubtful waits in one short list."""

import json
import re
import time
from pathlib import Path

from .core import UNSORTED_GENRE, _report
from .db import LIBRARY_DB, _db, catalog, edit_tags
from .genres import _artists, split_country_genre
from .media import open_media

_REMIXER = re.compile(r"^(.*?)(?:'s)?\s+(?:[\w-]+\s+)?(?:remix|edit|rework|bootleg|flip|refix|vip|dub)\b",
                      re.I)
_PLAIN_MIX = re.compile(r"^(?:original|extended|radio|club|short|long|clean|dirty|intro|outro|main|"
                        r"dj|full|vocal|instrumental)\b", re.I)


def remixer_of(mix: str) -> str:
    """"Skrillex Remix" → "Skrillex"; "" for "Extended Mix"."""
    if not mix or _PLAIN_MIX.match(mix):
        return ""
    m = _REMIXER.match(mix)
    return m.group(1).strip(" -&") if m else ""


# ── do the sources agree? ───────────────────────────────────────────────────

def _genre_words(genre: str) -> tuple[str, ...]:
    base = split_country_genre(genre)[1].lower().replace("&", "and").replace("hip-hop", "hip hop")
    return tuple(w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w
                 for w in re.findall(r"[a-z0-9]+", base))


def same_genre(a: str, b: str) -> int:
    """2: the same music, whatever the country; 1: one is a kind of the other ("Tech House"
    is House); 0: something else."""
    x, y = _genre_words(a), _genre_words(b)
    if not x or not y:
        return 0
    if x == y or "".join(x) == "".join(y):
        return 2
    return int(set(x) < set(y) or set(y) < set(x))


def _option(value: str, who: str) -> dict:
    return {"value": str(value), "from": who}


def agree_genre(answers: list[tuple[str, dict]]) -> tuple[str, str, bool, list[dict]]:
    """(genre, whose, sure, what else was said). Two that say the same are sure, and the
    more exact name of the two is taken."""
    said = [(n, a["genre"]) for n, a in answers if a.get("genre")]
    if not said:
        return "", "", False, []
    for i, (n, g) in enumerate(said):
        fits = [(m, h) for m, h in said[i + 1:] if same_genre(g, h)]
        if fits:
            who, best = max([(n, g), *fits], key=lambda x: len(_genre_words(x[1])))
            return best, who, True, []
    rest = [_option(g, n) for n, g in said[1:]]
    return said[0][1], said[0][0], not rest, rest


def agree_year(answers: list[tuple[str, dict]]) -> tuple[str, str, bool, list[dict]]:
    """The same for the year. New editions and uploads only ever make it later, so the
    earliest counts; a year apart is the single and its album."""
    said = sorted(((int(a["year"]), n) for n, a in answers if str(a.get("year") or "").isdigit()),
                  key=lambda x: x[0])
    if not said:
        return "", "", False, []
    year, who = said[0]
    near = [y for y, _ in said if y - year <= 1]
    if len(said) == 1 or len(near) > 1:
        return str(year), who, True, []
    # Nobody backs anybody. Google was asked for the first release; the others show an edition.
    year, who = next(((y, n) for y, n in said if n == "Google Search"), said[0])
    rest = {}
    for y, n in said:
        if y != year:
            rest.setdefault(y, n)
    return str(year), who, False, [_option(y, n) for y, n in rest.items()]


AGREE = {"genre": agree_genre, "year": agree_year}
_WHY = {"genre": "The sources name different genres", "year": "The sources name different years"}


def fits(field: str, a, b) -> bool:
    if field == "genre":
        return bool(same_genre(str(a), str(b)))
    return str(a).isdigit() and str(b).isdigit() and abs(int(a) - int(b)) <= 1


def judge(match: dict, answers: list[tuple[str, dict]], want, ask=None) -> None:
    """Set genre and year of ``match`` to what the answers agree on. ``ask(disputes)`` looks
    into what they don't: its answer decides, and is sure when it backs one of them. What
    is still open goes into match["doubts"]: {field: {"why", "options"}}."""
    open_: dict[str, tuple] = {}
    for f in ("genre", "year"):
        if f not in want:
            continue
        value, who, sure, rest = AGREE[f](answers)
        if not value:
            continue
        match[f], match["from"][f] = value, who
        if not sure:
            open_[f] = (_option(value, who), *rest)
    if not open_:
        return
    ruling = (ask({f: list(o) for f, o in open_.items()}) if ask else None) or {}
    doubts = match.setdefault("doubts", {})
    for f, options in open_.items():
        said = str(ruling.get(f) or "")
        if said:
            backed = [o for o in options if fits(f, o["value"], said)]
            match[f], match["from"][f] = said, "Google Search"
            if backed:
                if f == "year":
                    match[f] = min(said, *(o["value"] for o in backed))
                continue
            options = (_option(said, "Google Search"), *options)
        doubts[f] = {"why": _WHY[f], "options": list(options)}


# ── what the user put right ─────────────────────────────────────────────────

def _taught_key(artist: str) -> str:
    names = _artists(artist)
    return f"genre-of:{names[-1]}" if names and names[0] not in ("unknown artist", "various artists", "va") else ""


def teach_genre(artist: str, old: str, new: str) -> dict | None:
    """The user changed this genre: remember it for the artist's other songs. Returns the undo
    action, or None when there is nothing to learn (only the country's name changed)."""
    key = _taught_key(artist)
    if not key or not new or new == UNSORTED_GENRE or same_genre(old, new) == 2:
        return None
    before = catalog().get(key)
    instead = [g for g in (before or {}).get("instead", []) if same_genre(g, new) != 2]
    if old and old != UNSORTED_GENRE and old not in instead:
        instead.append(old)
    after = {"t": int(time.time()), "genre": new, "instead": instead[-8:]}
    catalog()[key] = after
    return {"type": "taught", "path": "", "key": key, "before": before, "after": after}


def _undo_taught(a: dict) -> str | None:
    if catalog().get(a["key"]) == a["after"]:
        catalog()[a["key"]] = a["before"] or {"t": int(time.time()), "genre": "", "instead": []}
    return None


def use_taught(artist: str, match: dict) -> None:
    """The genre the user gave this artist before, where the sources say what was wrong then,
    or can't agree."""
    key = _taught_key(artist)
    known = catalog().get(key) if key else None
    if not known or not known.get("genre"):
        return
    doubts = match.get("doubts") or {}
    said = match.get("genre") or ""
    if same_genre(said, known["genre"]) == 2:
        doubts.pop("genre", None)
        return
    if not said or "genre" in doubts or any(same_genre(said, g) == 2 for g in known["instead"]):
        match["genre"], match.setdefault("from", {})["genre"] = known["genre"], "your corrections"
        doubts.pop("genre", None)


# ── the short list ──────────────────────────────────────────────────────────

def _now(mf, field: str) -> str:
    value = getattr(mf, field, None)
    return "" if value in (None, "", UNSORTED_GENRE) else str(value)


def _row(path, field: str) -> dict | None:
    got = catalog().run("SELECT now,options,why,done FROM doubts WHERE path=? AND field=?", (str(path), field))
    return dict(zip(("now", "options", "why", "done"), (got[0][0], json.loads(got[0][1]), *got[0][2:]))) if got else None


def _put(path, field: str, now: str, options: list[dict], why: str, done: int = 0) -> None:
    catalog().run("INSERT OR REPLACE INTO doubts VALUES(?,?,?,?,?,?,?)",
                  (str(path), field, now, json.dumps(options, ensure_ascii=False), why, done, int(time.time())))


def chosen(path, field: str, mf) -> bool:
    """The user picked what this file says: no source changes it."""
    row = _row(path, field)
    return bool(row and row["done"] and row["now"] and row["now"] == _now(mf, field))


def keep_what_fits(path, mf, match: dict) -> None:
    """Before a match is written over a file's own tags: what the user chose stays, and a
    doubtful value never replaces a tag. When the file already says one of the values in
    question, that settles it."""
    doubts = match.get("doubts") or {}
    for f in ("genre", "year"):
        now = _now(mf, f)
        if not now:
            continue
        if chosen(path, f, mf):
            match[f] = ""
            doubts.pop(f, None)
        elif f in doubts:
            match[f] = ""
            if any(fits(f, o["value"], now) for o in doubts[f]["options"]):
                doubts.pop(f)


def note_doubts(path, match: dict | None) -> None:
    """After writing: list what is doubtful, and drop what was settled."""
    doubts = (match or {}).get("doubts") or {}
    try:
        mf = open_media(path)
    except Exception:  # noqa: BLE001 — unreadable files are listed elsewhere
        return
    for f in ("genre", "year"):
        row = _row(path, f)
        if chosen(path, f, mf):
            continue
        if f in doubts:
            _put(path, f, _now(mf, f), doubts[f]["options"], doubts[f]["why"])
        elif row and (match or {}).get(f):
            catalog().run("DELETE FROM doubts WHERE path=? AND field=?", (str(path), f))


def doubts() -> list[dict]:
    """Tags to look at, newest first. Those changed since, and files that are gone, drop out."""
    out = []
    for path, field, now, options, why in catalog().run(
            "SELECT path,field,now,options,why FROM doubts WHERE done=0 ORDER BY t DESC, path, field"):
        try:
            mf = open_media(path)
            still = _now(mf, field) == now
        except Exception:  # noqa: BLE001 — gone, or on a drive that isn't there
            if Path(path).exists() or not Path(path).parent.exists():
                continue
            still = False
        if not still:
            catalog().run("DELETE FROM doubts WHERE path=? AND field=?", (path, field))
            continue
        values, seen = [], {now}
        for o in json.loads(options):
            if o["value"] not in seen:
                seen.add(o["value"])
                values.append(o)
        out.append({"path": path, "file": Path(path).name, "field": field, "now": now,
                    "options": values, "why": why})
    return out


def settle_doubts(choices: list[dict], dry_run: bool = False) -> int:
    """Write what the user picked: [{path, field, value}]. The value the file has already
    keeps it. Either way it is settled for good."""
    changes: dict[str, dict] = {}
    for c in choices:
        if c.get("field") not in AGREE or not str(c.get("value") or "").strip():
            raise ValueError("Pick a value first.")
        changes.setdefault(str(c["path"]), {})[c["field"]] = str(c["value"]).strip()
    return edit_tags(changes, dry_run, operation="Check tags", learn=True)


def user_set(path, mf, fields) -> None:
    """The user typed or picked these values: they are not doubtful any more."""
    for f in fields:
        if f in AGREE:
            _put(path, f, _now(mf, f), [], "", 1)


def same_artist_doubts(artist: str, old: str, new: str, but) -> int:
    """After a correction: the artist's other songs that have the same wrong genre go on the list."""
    if not old or not _taught_key(artist) or not LIBRARY_DB.exists():
        return 0
    with _db() as con:
        rows = con.execute("SELECT path, artist, genre FROM tracks WHERE missing=0 AND coalesce(genre,'')<>''").fetchall()
    n = 0
    for path, who, genre in rows:
        if path in but or same_genre(genre, old) != 2 or _taught_key(who or "") != _taught_key(artist):
            continue
        row = _row(path, "genre")
        if not (row and row["done"] and row["now"] == genre):
            _put(path, "genre", genre, [_option(new, "your corrections")],
                 "You changed this genre on another song by the artist")
            n += 1
    return n


# ── against the sound ───────────────────────────────────────────────────────

# The tempo a style is played at. Only styles that are defined by it; the first that fits counts.
_TEMPO = [(re.compile(p, re.I), low, high) for p, low, high in (
    (r"drum & bass|dnb|jungle\b|jump up|neurofunk", 158, 186), (r"hard techno|schranz", 136, 178),
    (r"hardstyle", 138, 168), (r"psytrance", 132, 152), (r"trance", 122, 146), (r"amapiano", 104, 122),
    (r"gqom|3-step", 108, 134), (r"tech house", 116, 136), (r"afro house|afro-tech", 106, 128),
    (r"\bhouse\b", 106, 138), (r"techno", 112, 162), (r"dubstep|riddim", 128, 152),
    (r"uk garage|speed garage", 122, 146))]


def off_tempo(genre: str, bpm: float | None) -> bool:
    """A House track at 174 BPM isn't one. Counted at half or double speed it may be."""
    if not genre or not bpm:
        return False
    for rx, low, high in _TEMPO:
        if rx.search(genre):
            return not any(low * 0.98 <= bpm * k <= high * 1.02 for k in (0.5, 1, 2))
    return False


def check_by_sound(path, ts: dict) -> None:
    """Hold the genre of a file against what was heard in it: the tempo measured here, and
    the genre Gemini heard. It settles an open question, or raises one."""
    try:
        mf = open_media(path)
    except Exception:  # noqa: BLE001
        return
    now, heard, row = _now(mf, "genre"), ts.get("heard_genre") or "", _row(path, "genre")
    if not now or chosen(path, "genre", mf):
        return
    if row and not row["done"]:
        if heard and same_genre(heard, now):
            catalog().run("DELETE FROM doubts WHERE path=? AND field='genre'", (str(path),))
        elif heard:
            fit = [o for o in row["options"] if same_genre(o["value"], heard)] or [_option(heard, "the sound")]
            _put(path, "genre", now, fit + [o for o in row["options"] if o not in fit],
                 f"{row['why'].split(';')[0]}; it sounds like {heard}")
    elif ts.get("steady") and off_tempo(now, ts.get("bpm")) and not (heard and same_genre(heard, now)):
        options = [_option(heard, "the sound")] if heard and not off_tempo(heard, ts["bpm"]) else []
        _put(path, "genre", now, options, f"{now} isn't played at {ts['bpm']:g} BPM")
        _report("tag_doubt", path=str(path), field="genre", now=now, options=options)
