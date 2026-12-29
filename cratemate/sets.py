"""The set builder: which songs of a crate to play, and in what order, for a night of a given
length. Every step from one song to the next says how it mixes."""

import re
from pathlib import Path

from .core import _many
from .audio_quality import key_step, tempo_step
from .crates import crate_tracks
from .db import library_query

# How full the energy should be from the first song (0) to the last (1), as points in between.
SHAPES = {"rise": ("Build up slowly", ((0, 0.05), (1, 1))),
          "peak": ("Up, peak, and wind down", ((0, 0.1), (0.7, 1), (1, 0.35))),
          "waves": ("Two waves", ((0, 0.2), (0.35, 0.9), (0.55, 0.35), (0.9, 1), (1, 0.8))),
          "steady": ("Keep it steady", ((0, 0.6), (1, 0.6)))}
_SET_FIELDS = ("path", "artist", "title", "genre", "bpm", "camelot", "energy", "duration", "versions", "has_art")
_WIDTH = 24        # how many half-built sets are followed at once
_FAR_TEMPO = 0.08  # what a pitch fader usually reaches


def _song_of(t: dict) -> str:
    """The same for every version of a song: a set doesn't need the clean and the dirty one."""
    title = re.sub(r"\s*[(\[][^)\]]*[)\]]", "", t.get("title") or t.get("name") or t["path"])
    return re.sub(r"\W+", "", f"{t.get('artist') or ''}{title}".lower()) or t["path"]


def link(a: dict, b: dict) -> dict:
    """How ``b`` mixes after ``a``: {"why": [...], "rough": bool}."""
    why, rough = [], False
    tempo = tempo_step(a.get("bpm"), b.get("bpm"))
    if tempo:
        why.append(tempo["text"])
        rough = abs(tempo["ratio"]) > _FAR_TEMPO
    key = key_step(a.get("camelot"), b.get("camelot"))
    if key:
        why.append(key["text"])
        rough = rough or not key["points"]
    return {"why": why or ["no BPM or key yet"], "rough": rough}


def _with_links(tracks: list[dict], per_song: float) -> dict:
    rows = [{**{k: t.get(k) for k in _SET_FIELDS}, "name": Path(t["path"]).name,
             **(link(tracks[i - 1], t) if i else {"why": [], "rough": False})} for i, t in enumerate(tracks)]
    return {"tracks": rows, "minutes": round(sum(_minutes_of(t, per_song) for t in tracks)),
            "rough": sum(r["rough"] for r in rows)}


def _minutes_of(t: dict, per_song: float) -> float:
    """Minutes a song is heard: all of it, or as long as the DJ lets one run."""
    whole = (t.get("duration") or 210) / 60
    return min(whole, per_song) if per_song else whole


def build_set(crate: str = "", paths: list | None = None, minutes: float = 60, shape: str = "rise",
              per_song: float = 3) -> dict:
    """An order for a set from a crate, or from ``paths``: songs that mix in key and tempo, with
    the energy going as ``shape`` says. {"tracks", "minutes", "rough", "notes"}; nothing is written."""
    if shape not in SHAPES:
        raise ValueError(f"Unknown shape: {shape}")
    minutes, per_song = float(minutes), float(per_song or 0)
    if not 5 <= minutes <= 24 * 60:
        raise ValueError("Choose a length from 5 minutes to 24 hours.")
    if per_song and not 0.5 <= per_song <= 60:
        raise ValueError("A song can play from half a minute to an hour.")
    if paths:
        there = library_query({"paths": [str(p) for p in paths]}, limit=100000)["tracks"]
    elif crate:
        there = crate_tracks(crate)
    else:
        raise ValueError("Choose a crate first.")
    songs = [t for t in there if t.get("exists", True) and not t.get("missing") and Path(t["path"]).is_file()]
    if len(songs) < 2:
        raise ValueError("There are fewer than two playable songs in this crate.")
    order = _choose(songs, minutes, shape, per_song)
    out, notes = _with_links(order, per_song), []
    if len(there) > len(songs):
        notes.append(f"{_many(len(there) - len(songs), 'song')} left out: the file is gone.")
    if out["minutes"] < minutes * 0.9:
        notes.append(f"This crate fills only {out['minutes']} of the {round(minutes)} minutes.")
    for field, what, how in (("energy", "energy", "Run Auto-Cue on them to add it"),
                             ("bpm", "BPM", "Analyse them in Serato first"), ("camelot", "key", "Analyse them in Serato first")):
        none = sum(not t.get(field) for t in order)
        if none:
            notes.append(f"{_many(none, 'song')} without {what}. {how}.")
    return {**out, "notes": notes}


def _choose(songs: list[dict], minutes: float, shape: str, per_song: float) -> list[dict]:
    """Several sets are built side by side, song by song; those that mix worst are dropped."""
    import numpy as np
    n = len(songs)
    num = np.array([int((t.get("camelot") or "0A")[:-1]) for t in songs])
    minor = np.array([(t.get("camelot") or "")[-1:] == "A" for t in songs])
    bpm = np.array([float(t.get("bpm") or 0) for t in songs])
    energy = np.array([float(t.get("energy") or 0) for t in songs])
    heard = energy > 0
    # The calmest and the fullest songs of this crate are its 0 and 1.
    low, high = np.percentile(energy[heard], (5, 95)) if heard.any() else (0, 1)
    level = np.where(heard, np.clip((energy - low) / max(high - low, 1), 0, 1), 0.5)
    length = np.array([_minutes_of(t, per_song) for t in songs])
    same = np.unique([_song_of(t) for t in songs], return_inverse=True)[1]
    artist = np.unique([(t.get("artist") or t["path"]).lower() for t in songs], return_inverse=True)[1]
    points = SHAPES[shape][1]

    def wanted(at):
        return np.interp(np.minimum(1.0, at), *zip(*points))

    def step(i: int) -> "np.ndarray":
        """What it costs to go from song i to each other song."""
        away = np.abs(num - num[i]) % 12
        away = np.minimum(away, 12 - away).astype(float)
        far = np.where(minor == minor[i], away, np.where(away == 0, 1, away + 1))
        key = np.where((num > 0) & (num[i] > 0), np.where(far <= 1, far * 0.3, 2.5 + far * 0.5), 1.0)
        if not bpm[i]:
            return key + 1.0
        ratio = np.where(bpm > 0, bpm, bpm[i]) / bpm[i]
        ways = np.stack([np.abs(ratio * k - 1) for k in (1, 2, 0.5)])
        off = ways.min(0)
        tempo = off * 20 + np.where(off > _FAR_TEMPO, 4 + off * 30, 0) + np.where(ways[0] > off, 0.7, 0)
        return key + np.where(bpm > 0, tempo, 1.0) + (artist == artist[i]) * 1.5

    first = np.abs(level - wanted(0)) * 6
    # Each: (cost, songs so far, minutes so far, is it finished).
    sets = [(float(first[i]), [int(i)], float(length[i]), False) for i in np.argsort(first, kind="stable")[:_WIDTH]]
    steps: dict[int, np.ndarray] = {}
    while not all(s[3] for s in sets):
        more = []
        for cost, order, played, done in sets:
            left = ~np.isin(same, same[order])
            if done or played >= minutes - 0.5 or not left.any():
                more.append((cost, order, played, True))
                continue
            at = order[-1]
            if at not in steps:
                steps[at] = step(at)
            price = steps[at] + np.abs(level - wanted((played + length) / minutes)) * 6
            price = np.where(left, price, np.inf)
            for i in np.argsort(price, kind="stable")[:6]:
                if left[i]:
                    more.append((cost + float(price[i]), [*order, int(i)], played + float(length[i]), False))
        # Sets of different length are compared by what a song costs on average.
        more.sort(key=lambda s: (s[0] / len(s[1]), s[1]))
        ends, sets = {}, []
        for s in more:  # not two dozen sets that differ in one early song only
            if ends.get(s[1][-1], 0) < 4:
                ends[s[1][-1]] = ends.get(s[1][-1], 0) + 1
                sets.append(s)
            if len(sets) == _WIDTH:
                break
    return [songs[i] for i in min(sets, key=lambda s: s[0] / len(s[1]))[1]]


def set_links(paths: list, per_song: float = 3) -> dict:
    """The same set in the order the user made: how each song mixes now."""
    known = {t["path"]: t for t in library_query({"paths": [str(p) for p in paths]}, limit=100000)["tracks"]}
    return _with_links([known.get(str(p)) or {"path": str(p), "title": Path(str(p)).stem} for p in paths], float(per_song or 0))
