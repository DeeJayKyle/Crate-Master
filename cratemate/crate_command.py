"""Reorganize crates with a sentence: "Split my Afrobeats crate by BPM (Under 105,
105-115, 115+) and sort each by key". Fixed rules read the sentence; only when they
can't, Gemini turns it into the same kind of plan (it sees the sentence and the names
of the crates, nothing else). A plan is a list of steps, checked before it is used:

  {"do": "split", "crate": name, "by": [{"field": "bpm", "bands": [[None, 105], ...]}], "sort": "camelot"}
  {"do": "sort", "crate", "by"} · {"do": "clean" | "dedup" | "delete", "crate"}
  {"do": "rename", "crate", "to"} · {"do": "merge", "crate", "into"} · {"do": "create", "name"}
  {"do": "filter", "name", "rules": [smart crate rules], "sort"}

"crate": None means every crate."""

import json
import re
from pathlib import Path

from .core import (
    _many,
    C_BOLD, C_DIM, C_RESET, C_YELLOW, _confirm, _end_progress, _path_key, _report,
    _start_progress,
)
from . import core
from .safety import after_serato
from .db import _read_track, library_query
from .taggers import _gemini_json
from .dj_export import _drive_root, _serato_path, new_serato_crate, parse_serato_crate
from .serato_db import discover_serato_roots, serato_dir_for
from .crates import (
    CRATE_ORDERS, TEMPLATE_FIELDS, _energy_tier, _ordered, _with_tracks, change_crates,
    crate_filename, crate_tracks, smart_crate_tracks, without_doubles,
)

EXAMPLES = (
    "Split my Afrobeats crate by BPM (Under 105, 105-115, 115+) and sort each by key",
    "Organize my Library crate by genre and then by energy",
    "Separate vocal and instrumental tracks inside Peak Hour",
    "Remove missing tracks from all crates and deduplicate every crate",
)
_FIELDS = {"bpm": r"bpm|tempo|speed", "genre": r"genres?|styles?", "energy": r"energy",
           "key": r"(?:camelot|harmonic|musical)?\s*keys?|camelot", "year": r"years?",
           "decade": r"decades?", "mood": r"moods?", "rating": r"ratings?|stars?",
           "country": r"countr(?:y|ies)|nations?",
           "artist": r"artists?", "vocal": r"vocals?|instrumentals?"}
_SORTS = {"camelot": r"camelot|(?:musical )?key", "bpm": r"bpm|tempo", "energy": r"energy",
          "artist": r"artist", "title": r"title|name", "year": r"year",
          "harmonic": r"harmonic(?:ally)?|mix order|flow"}
_ORDER = {"key": "camelot"}
_EVERY = r"\b(?:all|every|each)\s+(?:of\s+)?(?:my\s+|the\s+)?(?:serato\s+)?crates?\b|\beverything\b"


# ── reading the sentence ────────────────────────────────────────────────────

def _target(text: str, names: list[str]) -> tuple[str | None, str]:
    """(the crate a sentence is about, the sentence without its name)."""
    leaf: dict[str, list[str]] = {}
    for n in names:
        leaf.setdefault(n.split(" › ")[-1].lower(), []).append(n)
    best = (0, 0, None, None)
    for shown, full in [*((n, [n]) for n in names), *((k, v) for k, v in leaf.items())]:
        pat = r"\s*(?:›|/|>|%%)\s*".join(re.escape(p) for p in shown.split(" › "))
        for m in re.finditer(rf"(?<!\w){pat}(?!\w)", text, re.I):
            before, after = text[:m.start()], text[m.end():]
            sure = (3 if re.match(r"['\"”]?\s*(?:crate|folder)\b", after, re.I) else 0) \
                + (3 if re.search(r"['\"“]$", before) else 0) \
                + (2 if re.search(r"\b(?:my|the|inside|in|within|from|of|crate|split|sort|organi[sz]e|"
                                  r"separate|divide|group|break|categori[sz]e|clean|delete|rename|merge|dedup\w*)\s*['\"“]?$",
                                  before, re.I) else 0) \
                - (4 if re.search(r"\bby\s*$", before, re.I) else 0)
            if sure > 0 and (sure, len(shown)) > best[:2]:
                if len(full) > 1:
                    raise ValueError(f"Which one: {' or '.join(full[:4])}?")
                best = (sure, len(shown), full[0], m)
    if best[2] is None:
        m = re.search(r"\b(?:my|the|whole|entire)\s+library\b", text, re.I)  # the whole library
        return ("Library", text[:m.start()] + " \0 " + text[m.end():]) if m else (None, text)
    m = best[3]
    return best[2], text[:m.start()] + " \0 " + text[m.end():]


def _bands(text: str) -> list[list]:
    """"Under 105, 105-115, 115+" → [[None, 105], [105, 115], [115, None]]"""
    out = []
    num = r"(\d{2,3}(?:\.\d+)?)"
    for m in re.finditer(rf"(?:under|below|up to|less than|<)\s*{num}|{num}\s*(?:-|–|to)\s*{num}|"
                         rf"(?:over|above|from|more than|>)\s*{num}|{num}\s*(?:\+|and (?:up|over|above))",
                         text, re.I):
        lo, a, b, hi, plus = m.groups()
        out.append([None, float(lo)] if lo else [float(a), float(b)] if a else [float(hi or plus), None])
    return out


def _sort_in(text: str) -> tuple[str | None, str]:
    m = re.search(r"\b(?:sort|order|arrange)(?:ed)?\b(?:\s+(?:each|every|all|them|it|these|those|crates?|"
                  r"one|of|the|and|subcrates?|my|in|\0))*\s*(?:by|in|on)?\s+([\w ]+)", text, re.I)
    if not m:
        return None, text
    by = next((k for k, p in _SORTS.items() if re.match(rf"(?:the\s+|camelot\s+)?(?:{p})\b", m[1], re.I)), None)
    return by, (text[:m.start()] + text[m.end():] if by else text)


def read_crate_command(text: str, names: list[str]) -> list[dict] | None:
    """The plan a sentence asks for, or None when the rules don't understand it."""
    s = re.sub(r"\s+", " ", text.replace("“", '"').replace("”", '"')).strip().rstrip(".!")
    q = r"['\"]?(.+?)['\"]?"
    known = {n.lower(): n for n in names}
    known.update({n.split(" › ")[-1].lower(): n for n in names if
                  sum(o.split(" › ")[-1].lower() == n.split(" › ")[-1].lower() for o in names) == 1})

    def crate(name: str) -> str | None:
        name = re.sub(r"^(?:my|the)\s+|\s+(?:sub)?crate$", "", name.strip(" '\""), flags=re.I)
        return known.get(re.sub(r"\s*(?:%%|›|/|>)\s*", " › ", name).lower())
    for pat, make in (
        (rf"(?:rename)\s+(?:the\s+)?(?:crate\s+)?{q}\s+(?:to|into|as)\s+{q}",
         lambda a, b: {"do": "rename", "crate": crate(a), "to": b}),
        (rf"(?:move|put|nest)\s+(?:the\s+)?(?:crate\s+)?{q}\s+(?:in|into|inside|under)\s+{q}",
         lambda a, b: {"do": "rename", "crate": crate(a),
                       "to": f"{crate(b)} › {crate(a).split(' › ')[-1]}" if crate(a) and crate(b) else None}),
        (rf"merge\s+(?:the\s+)?(?:crate\s+)?{q}\s+(?:into|with|and)\s+{q}",
         lambda a, b: {"do": "merge", "crate": crate(a), "into": crate(b)}),
        (rf"(?:delete|remove)\s+(?:the\s+|my\s+)?(?:crate\s+{q}|{q}\s+crate)",
         lambda a, b: {"do": "delete", "crate": crate(a or b)}),
        (rf"(?:create|make|add)\s+(?:an?\s+)?(?:new\s+|empty\s+)*crate\s+(?:called\s+|named\s+)?{q}"
         rf"(?:\s+(?:in|inside|under)\s+{q})?",
         lambda a, b: {"do": "create", "name": f"{crate(b)} › {a}" if b and crate(b) else None if b else a})):
        m = re.fullmatch(pat, s, re.I)
        if m:
            step = make(*m.groups())
            if None not in step.values():
                return [step]
    target, rest = _target(s, names)
    every = bool(re.search(_EVERY, s, re.I))
    sort, rest = _sort_in(rest)
    steps: list[dict] = []
    if re.search(r"\b(?:remove|delete|drop|clean|take out|get rid of|clear)\b.*\b(?:missing|offline|broken|dead)\b",
                 rest, re.I):
        steps.append({"do": "clean", "crate": target})
        rest = re.sub(r"\b(?:missing|offline|broken|dead)\b", "", rest, flags=re.I)
    if re.search(r"\bde-?dup|\bdupl|\bdoubles?\b", rest, re.I):
        steps.append({"do": "dedup", "crate": target})
    split = re.search(r"\b(?:split|organi[sz]e|separate|divide|group|break|categori[sz]e)\b", rest, re.I)
    if split:
        part = rest[split.start():]
        found = sorted((m.start(), f) for f, p in _FIELDS.items()
                       if (m := re.search(rf"(?<!\w)(?:{p})(?!\w)", part, re.I)))
        levels = [{"field": f} for _, f in found]
        for x in levels:
            if x["field"] == "bpm":
                bands = _bands(part)
                if bands:
                    x["bands"] = bands
            if x["field"] == "energy" and re.search(r"\btiers?|\blevels?|\bgroups\b", part, re.I):
                x["tiers"] = True
        if not 1 <= len(levels) <= 3 or not (target or every):
            return None
        steps.append({"do": "split", "crate": target, "by": levels, "sort": sort})
    elif sort:
        steps.append({"do": "sort", "crate": target, "by": sort})
    if not steps or not target and not every:
        return None
    # "everything except House" and the like is beyond these rules.
    if re.search(r"\b(?:except|unless|but not|without|only|if|older|newer|than \d)\b", rest, re.I):
        return None
    return steps


def _ask_gemini(text: str, names: list[str]) -> list[dict]:
    got = _gemini_json(
        "Turn a DJ's request about Serato crates into a JSON list of steps. Kinds of steps:\n"
        '{"do":"split","crate":name,"by":[{"field":f,"bands":[[low|null,high|null]]}],"sort":s}  '
        "(1 to 3 levels; makes subcrates; field is one of " + ", ".join(_FIELDS) + '; "bands" only for bpm)\n'
        '{"do":"sort","crate":name,"by":s}  {"do":"clean","crate":name} (removes missing tracks)  '
        '{"do":"dedup","crate":name}  {"do":"delete","crate":name}  {"do":"create","name":name}  '
        '{"do":"rename","crate":name,"to":new name}  {"do":"merge","crate":name,"into":name}\n'
        '{"do":"filter","name":new crate,"rules":[{"field":"genre|artist|title|album|year|bpm|energy|'
        'camelot|vocal|mood|rating|label","op":"is|is_not|contains|contains_not|at_least|at_most",'
        '"value":v}],"sort":s}  (a new crate with every library track all rules fit)\n'
        "s is one of " + ", ".join(CRATE_ORDERS) + ' or null. "crate" must be one of the given names '
        'exactly, or null for all crates. " › " separates a crate from the one it is in. '
        "Answer [] when the request can't be done with these steps.\n"
        + json.dumps({"request": text, "crates": names[:2000]}, ensure_ascii=False))
    return got if isinstance(got, list) else []


def check_plan(steps, names: list[str]) -> list[dict]:
    """The same steps with only what is understood; ValueError when one makes no sense."""
    if isinstance(steps, dict):
        steps = steps.get("steps") or [steps]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 30:
        raise ValueError("Nothing to do.")
    known = {n.lower(): n for n in names}
    out = []
    for x in steps:
        do = x.get("do") if isinstance(x, dict) else None
        s: dict = {"do": do}
        if do not in ("split", "sort", "clean", "dedup", "delete", "create", "rename", "merge", "filter"):
            raise ValueError(f"Unknown step: {do}")
        if do not in ("create", "filter"):
            name = x.get("crate")
            s["crate"] = known.get(str(name).lower()) if name else None
            if name and not s["crate"] and not (do == "split" and str(name).lower() == "library"):
                raise ValueError(f"No Serato crate called {name}")
            if name and not s["crate"]:
                s["crate"] = "Library"
            if not name and do in ("delete", "rename", "merge"):
                raise ValueError(f"Which crate should this {do}?")
        if do == "split":
            s["by"] = []
            for lv in x.get("by") or []:
                if not isinstance(lv, dict) or lv.get("field") not in _FIELDS:
                    raise ValueError("Crates can't be split that way.")
                level = {"field": lv["field"]}
                if lv.get("tiers"):
                    level["tiers"] = True
                if lv["field"] == "bpm" and lv.get("bands"):
                    level["bands"] = [[None if v is None else float(v) for v in b]
                                      for b in lv["bands"] if len(b) == 2]
                s["by"].append(level)
            if not 1 <= len(s["by"]) <= 3:
                raise ValueError("Choose one to three levels.")
        if do in ("split", "filter"):
            s["sort"] = _ORDER.get(x.get("sort"), x.get("sort")) or None
        if do == "sort":
            s["by"] = _ORDER.get(x.get("by"), x.get("by"))
        for by in (s.get("sort"), s.get("by") if do == "sort" else None):
            if by and by not in CRATE_ORDERS:
                raise ValueError(f"Can't sort by {by}")
        if do in ("create", "filter"):
            s["name"] = crate_filename(x.get("name") or "")[:-6].replace("%%", " › ")
        if do == "rename":
            s["to"] = crate_filename(x.get("to") or "")[:-6].replace("%%", " › ")
        if do == "merge":
            s["into"] = known.get(str(x.get("into")).lower())
            if not s["into"] or s["into"] == s["crate"]:
                raise ValueError("Choose two different crates.")
        if do == "filter":
            s["rules"] = [{k: r.get(k) for k in ("field", "op", "value")} for r in x.get("rules") or []]
            smart_crate_tracks({"rules": s["rules"]})  # raises when a rule makes no sense
        out.append(s)
    return out


def describe_step(s: dict) -> str:
    where = s.get("crate") or "every crate"
    order = f", sorted by {CRATE_ORDERS[s['sort']].lower()}" if s.get("sort") else ""
    if s["do"] == "split":
        how = []
        for lv in s["by"]:
            name = {"vocal": "vocal or instrumental", "bpm": "BPM"}.get(lv["field"], lv["field"])
            how.append(name + (f" ({', '.join(_band_name(b) for b in lv['bands'])})" if lv.get("bands") else ""))
        return f"Split {where} by {', then '.join(how)}{order}"
    return {"sort": lambda: f"Sort {where} by {CRATE_ORDERS[s['by']].lower()}",
            "clean": lambda: f"Take missing tracks out of {where}",
            "dedup": lambda: f"Remove tracks listed twice from {where}",
            "delete": lambda: f"Delete {where} and the crates inside it",
            "create": lambda: f"Create {s['name']}",
            "rename": lambda: f"Rename {where} to {s['to']}",
            "merge": lambda: f"Put {where} into {s['into']} and delete it",
            "filter": lambda: f"Fill {s['name']} from your library" + order}[s["do"]]()


# ── carrying it out ─────────────────────────────────────────────────────────

def _band_name(b) -> str:
    lo, hi = b
    return f"Under {hi:g}" if lo is None else f"{lo:g}+" if hi is None else f"{lo:g}-{hi:g}"


def _value(level: dict, t: dict) -> str:
    """The subcrate a track belongs in at this level; "" when it isn't known."""
    f = level["field"]
    if f == "bpm" and level.get("bands"):
        bpm = t.get("bpm")
        return next((_band_name(b) + " BPM" for b in level["bands"] if bpm
                     and (b[0] is None or bpm >= b[0]) and (b[1] is None or bpm < b[1])), "")
    if f == "energy":
        e = t.get("energy")
        return "" if not e else _energy_tier(e) if level.get("tiers") else f"E{e:02d}"
    if f == "vocal":
        return {"Vocal": "Vocal", "Inst": "Instrumental"}.get(t.get("vocal") or "", "")
    if f == "artist":
        return t.get("artist") or ""
    blank = {k: t.get(k) for k in ("genre", "country", "year", "energy", "bpm", "camelot", "mood", "rating")}
    return str(TEMPLATE_FIELDS[f][1](blank) or "")


class _Work:
    """The crates as they will be. Nothing is written until everything is known."""

    def __init__(self):
        self.old: dict[Path, bytes] = {}
        for d in discover_serato_roots():
            for f in sorted((d / "Subcrates").glob("*.crate"), key=lambda f: f.stem.lower().split("%%")):
                try:
                    parse_serato_crate(data := f.read_bytes())
                except (OSError, ValueError):
                    continue
                self.old[f] = data
        self.now: dict[Path, list[str] | None] = {f: parse_serato_crate(d) for f, d in self.old.items()}
        self.base = dict(self.old)   # whose columns a crate keeps
        self.info: dict[tuple, dict] = {}

    def names(self) -> list[str]:
        return list(dict.fromkeys(self.label(f) for f, r in self.now.items() if r is not None))

    @staticmethod
    def label(f: Path) -> str:
        return f.stem.replace("%%", " › ")

    def files(self, name: str | None) -> list[Path]:
        return [f for f, r in self.now.items() if r is not None
                and (name is None or self.label(f).lower() == name.lower())]

    def family(self, name: str) -> list[Path]:
        return [f for f, r in self.now.items() if r is not None and
                (self.label(f).lower() + " › ").startswith(name.lower() + " › ")]

    def same(self, f: Path) -> Path:
        """The crate with this name already there, whatever its capitals."""
        return next((x for x in self.now if x.parent == f.parent and x.name.lower() == f.name.lower()), f)

    def load(self, f: Path, tick=None) -> None:
        """What is known about a crate's tracks; files CrateMate hasn't scanned are read."""
        root = _drive_root(f)
        want = [r for r in self.now[f] or [] if (root, _path_key(r)) not in self.info]
        if not want:
            return
        listed = {}
        if f in self.old:
            listed = {_path_key(t["rel"]): t for t in crate_tracks(f)}
        for r in want:
            t = listed.get(_path_key(r)) or {"rel": r, "path": str(root / r), "exists": (root / r).is_file()}
            if tick:
                tick(Path(r).name)
            if t["exists"] and "folder" not in t:
                try:
                    t = {**t, **{k: v for k, v in _read_track(Path(t["path"]), root).items() if v}}
                except OSError:
                    pass
            self.info[root, _path_key(r)] = {"bpm": None, "camelot": "", "energy": None, "year": None,
                                             "genre": "", "country": "", "artist": "", "title": "",
                                             "mood": "",
                                             "rating": 0, **t, "rel": r}

    def track(self, f: Path, rel: str) -> dict:
        return self.info[_drive_root(f), _path_key(rel)]

    def sort(self, f: Path, by: str) -> None:
        self.load(f)
        self.now[f] = [t["rel"] for t in _ordered([self.track(f, r) for r in self.now[f]], by)]


def _apply(w: _Work, s: dict, tick) -> int:
    """Carry out one step on the work copy. Returns how many tracks had no value."""
    left = 0
    if s["do"] == "split":
        sources = w.files(s["crate"])
        if not sources and s["crate"] == "Library":  # no such crate: the whole library
            for t in library_query({}, limit=100000)["tracks"]:
                d = serato_dir_for(t["path"])
                f, rel = d / "Subcrates" / "Library.crate", _serato_path(Path(t["path"]), d)
                if rel:
                    w.now.setdefault(f, []).append(rel)
                    w.info[_drive_root(f), _path_key(rel)] = {**t, "rel": rel, "exists": True}
            sources = w.files("Library")
            if not sources:
                raise ValueError("There is no crate called Library, and the library hasn't been scanned yet.")
        for f in sources:
            w.load(f, tick)
            made: dict[Path, list[str]] = {}
            for r in w.now[f]:
                parts = [_value(lv, w.track(f, r)) for lv in s["by"]]
                if not all(parts):
                    left += 1
                    continue
                parts = [re.sub(r'[<>:"/\\|?*%\x00-\x1f]+', "-", p).strip(" .")[:80] or "-" for p in parts]
                for n in range(1, len(parts) + 1):  # every level is a crate of its own
                    to = w.same(f.with_name("%%".join([f.stem, *parts[:n]]) + ".crate"))
                    made.setdefault(to, []).append(r)
            for to, rels in made.items():
                have = w.now.get(to) or []
                keys = {_path_key(r) for r in have}
                w.now[to] = have + [r for r in without_doubles(rels) if _path_key(r) not in keys]
                if s["sort"]:
                    w.sort(to, s["sort"])
        return left
    if s["do"] == "filter":
        for t in smart_crate_tracks({"rules": s["rules"], "order": s["sort"] or "artist"}):
            d = serato_dir_for(t["path"])
            f, rel = w.same(d / "Subcrates" / crate_filename(s["name"])), _serato_path(Path(t["path"]), d)
            rels = w.now.get(f) or []
            if rel and _path_key(rel) not in {_path_key(r) for r in rels}:
                w.now[f] = [*rels, rel]
        if not w.files(s["name"]):
            raise ValueError(f"No track in your library fits “{s['name']}”.")
    elif s["do"] == "create":
        if not w.files(s["name"]):
            dirs = discover_serato_roots()
            w.now[dirs[0] / "Subcrates" / crate_filename(s["name"])] = []
    elif s["do"] == "delete":
        for f in w.family(s["crate"]):
            w.now[f] = None
    elif s["do"] == "rename":
        if (s["to"].lower() + " › ").startswith(s["crate"].lower() + " › "):
            raise ValueError("A crate can't go inside itself.")
        for f in w.family(s["crate"]):
            to = w.same(f.with_name(crate_filename(s["to"] + w.label(f)[len(s["crate"]):])))
            if w.now.get(to) is not None:
                raise ValueError(f"{w.label(to)} already exists.")
            w.now[to], w.now[f] = w.now[f], None
            w.base[to] = w.base.get(f, b"")
    elif s["do"] == "merge":
        for f in w.files(s["crate"]):
            to = w.same(f.with_name(crate_filename(s["into"])))
            have = w.now.get(to) or []
            keys = {_path_key(r) for r in have}
            w.now[to], w.now[f] = have + [r for r in w.now[f] if _path_key(r) not in keys], None
    else:
        for f in w.files(s["crate"]):
            if s["do"] == "sort":
                w.sort(f, s["by"])
            elif s["do"] == "clean":
                root = _drive_root(f)
                w.now[f] = [r for r in w.now[f] if (root / r).is_file()]
            elif s["do"] == "dedup":
                w.now[f] = without_doubles(w.now[f])
    return left


@after_serato("Reorganize crates", ask=lambda o: not o.get("plan"))
def reorganize_crates_by_command(command: str = "", plan=None, dry_run: bool = False,
                                 ask: bool = True) -> dict:
    """Reorganize crates by a sentence or a ready ``plan`` (see above). ``dry_run`` shows
    the crates as they would be. Nothing is written unless every step worked."""
    if not discover_serato_roots():
        raise ValueError("No Serato library found.")
    w, by = _Work(), "rules"
    names = w.names()
    if plan is None:
        if not command.strip():
            raise ValueError("Say what to do, for example: " + EXAMPLES[0])
        steps = read_crate_command(command, names)
        if steps is None and core.GEMINI_API_KEY:
            steps, by = _ask_gemini(command, names), "gemini"
        if not steps:
            raise ValueError("That wasn't understood. Name the crate and what to do, for example: "
                             + EXAMPLES[0] + ("" if core.GEMINI_API_KEY else
                                              ". With a Google key in Settings, freer wording works too."))
        plan = steps
    steps = check_plan(plan, names)
    bar = _start_progress(max(1, sum(len(r) for r in w.now.values())), "Reading tracks")
    left, seen = 0, 0

    def tick(name):
        nonlocal seen
        seen += 1
        bar.update(min(seen, bar.total), name[:40])
    try:
        for s in steps:
            left += _apply(w, s, tick)
    finally:
        _end_progress(bar)
    rows, changes, lost = [], {}, 0
    for f, rels in sorted(w.now.items(), key=lambda x: x[0].stem.lower().split("%%")):
        old = parse_serato_crate(w.old[f]) if f in w.old else None
        state = ("removed" if rels is None else "new" if old is None else
                 "same" if rels == old else "sorted" if sorted(rels) == sorted(old) else "changed")
        if rels is None and old is None:
            continue
        if state != "same":
            changes[f] = None if rels is None else _with_tracks(w.base.get(f) or new_serato_crate([]), rels)
            lost += max(0, len(old or []) - len(rels or [])) if rels is None or old else 0
        rows.append({"name": w.label(f), "file": str(f), "drive": str(_drive_root(f)), "state": state,
                     "before": len(old or []), "after": len(rels or [])})
    said = [describe_step(s) for s in steps]
    for line in said:
        print(f"  {C_BOLD}{line}{C_RESET}")
    marks = {"new": "+", "removed": "-", "changed": "~", "sorted": "~"}
    for r in rows:
        if r["state"] != "same":
            depth = r["name"].count(" › ")
            print(f"    {marks[r['state']]} {'  ' * depth}{r['name'].split(' › ')[-1]}  "
                  f"{C_DIM}{r['before']} → {r['after']}{C_RESET}")
    if left:
        print(f"  {C_YELLOW}{_many(left, 'song')} without a value for this yet: left where they are. "
              f"Auto-Cue finds energy, BPM and vocals.{C_RESET}")
    _report("crate_tree_plan", dry_run=dry_run, steps=said, plan=steps, by=by, rows=rows, left_out=left,
            changed=len(changes))
    if not dry_run:
        if changes and ask and any(s["do"] in ("delete", "merge", "clean") for s in steps) and not _confirm(
                f"  {C_YELLOW}Type YES to change {_many(len(changes), 'crate')}: {C_RESET}"):
            print(f"  {C_DIM}Cancelled.{C_RESET}")
        else:
            change_crates(changes, "Reorganize crates")
    return {"steps": said, "plan": steps, "by": by, "rows": rows, "left_out": left}
