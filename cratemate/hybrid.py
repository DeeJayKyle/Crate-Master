"""Hybrid Auto-Cue: Gemini listens to a small copy of the track and names the
sections; this PC measures the bars and puts every section on a real downbeat."""

import base64
import json
import random
import re
import subprocess
import threading
import time
from pathlib import Path

from . import core
from .safety import reading
from .core import _SUBPROCESS_FLAGS, _tool_path, ffmpeg_install_hint, requests
from .moods import MOODS, mood_named

HYBRID_WORKERS = 8              # tracks at once: each waits for the network most of the time
HYBRID_MODEL = "gemini-2.5-flash"
_WAITS = (2, 5, 12, 25)         # seconds between tries when Gemini is busy
_ASKED = ("Intro", "Verse", "Pre-Chorus", "Chorus", "Post-Chorus", "Bridge", "Instrumental",
          "Breakdown", "Buildup", "Drop", "Groove", "Break", "Outro", "Trim")

_SPAN = {"start_sec": {"type": "NUMBER"}, "end_sec": {"type": "NUMBER"}}
ANSWER_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "sections": {"type": "ARRAY", "items": {
            "type": "OBJECT",
            "properties": {"label": {"type": "STRING", "enum": list(_ASKED)}, **_SPAN,
                           "energy_1_to_10": {"type": "INTEGER"}, "has_vocals": {"type": "BOOLEAN"}},
            "required": ["label", "start_sec", "end_sec", "energy_1_to_10", "has_vocals"]}},
        "vocal_segments": {"type": "ARRAY", "items": {
            "type": "OBJECT", "properties": _SPAN, "required": list(_SPAN)}},
        "peak_energy": {"type": "INTEGER"},
        "mood": {"type": "STRING", "enum": list(MOODS)},
    },
    "required": ["sections", "vocal_segments", "peak_energy", "mood"],
}

PROMPT = """You are a DJ preparing a track for a set. Listen to all of it and map its structure.

The track is {duration:.1f} seconds long, at {bpm:g} BPM: one bar lasts {bar:.2f} seconds, eight bars {phrase:.2f}.

sections: every part from the first second to the last, in order and without gaps. Start a new one only where the arrangement clearly changes; most last 8, 16 or 32 bars. Use these names:
- Intro: the opening, before the first main part. Outro: the ending a DJ mixes out of.
- Verse, Pre-Chorus, Chorus (the hook that returns), Post-Chorus (the hook goes on after the chorus, often without the lead vocal), Bridge (a contrasting part that comes once).
- Instrumental: a part without lead vocals in a song. Groove: the main beat rolling on in a club track.
- Breakdown: drums or bass drop out for a while. Break: the same for 4 bars or less.
- Buildup: tension rises towards a drop or chorus. Drop: the full beat and bass land.
- Trim: silence before or after the music.
energy_1_to_10: how hard it would hit on a dance floor, across all music and not only within this track.
has_vocals: singing, rapping or speech in that section.
vocal_segments: exactly when a voice is heard. Join phrases less than two seconds apart. Vocal chops count only when they carry words. Empty for an instrumental.
peak_energy: the energy of the strongest part.
mood: what a DJ would play it for.

All times are seconds from the start as decimal numbers: 1 minute 30.5 seconds is 90.5, never 1.305 or 1:30."""


class HybridUnavailable(Exception):
    """Gemini can't be used for this track; the message says why."""


_state = {"off": "", "until": 0.0, "model": 0, "lost": 0, "used": ""}
_lock = threading.Lock()
_http: dict = {}


def hybrid_reset() -> None:
    """A new run: try Gemini again, whatever went wrong before."""
    _state.update(off="", until=0.0, model=0, lost=0, used="")


def hybrid_off() -> str:
    """Why Gemini isn't used: "" when it is."""
    return _state["off"] or ("" if core.GEMINI_API_KEY else "no Gemini key")


def _state_model() -> str:
    """The model that answered last, or the one that will be asked."""
    return _state["used"] or _models()[_state["model"]]


def _models() -> list[str]:
    """What to ask, best first: the user's own choice, the model this was written for,
    then the one the rest of the app uses, for when the first ones are retired."""
    own = [core.GEMINI_MODEL] if core.GEMINI_MODEL_CHOSEN else []
    return list(dict.fromkeys([*own, HYBRID_MODEL, core.GEMINI_MODEL]))


def _session():
    with _lock:
        if "s" not in _http:
            s = requests.Session()  # keeps connections open: no new handshake per track
            s.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=HYBRID_WORKERS))
            _http["s"] = s
        return _http["s"]


def audio_proxy(filepath: str | Path, max_secs: float) -> tuple[bytes, str]:
    """(sound, type): the track as 32 kbps mono Opus, about 1 MB for 4 minutes. Made in
    memory, without tags or cover. MP3 when this FFmpeg can't write Opus."""
    for codec, rate, box, mime in ((["libopus", "-compression_level", "2"], "32k", "ogg", "audio/ogg"),
                                   (["libmp3lame"], "48k", "mp3", "audio/mp3")):
        try:
            with reading(filepath):
                r = subprocess.run(
                    [_tool_path("ffmpeg"), "-v", "error", "-i", str(filepath), "-map", "0:a:0", "-map_metadata", "-1",
                     "-t", str(max_secs), "-ac", "1", "-b:a", rate, "-c:a", *codec, "-f", box, "pipe:1"],
                    stdin=subprocess.DEVNULL, capture_output=True, timeout=300, **_SUBPROCESS_FLAGS)
        except FileNotFoundError:
            raise ValueError(f"FFmpeg not found. {ffmpeg_install_hint()}") from None
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ValueError(f"couldn't read the audio ({e.__class__.__name__})") from e
        if r.returncode == 0 and r.stdout:
            return r.stdout, mime
    raise ValueError("couldn't read the audio")


def _pause(seconds: float, tick) -> None:
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        tick(0.6, "Waiting for Gemini")  # raises when the run is cancelled
        time.sleep(min(0.3, left))


def _give_up(why: str, for_all: bool = True):
    if for_all and not _state["off"]:
        _state["off"] = why
    return HybridUnavailable(why)


def _ask(audio: bytes, mime: str, prompt: str, tick) -> dict:
    """One answer from Gemini as a dict. Waits and tries again when it is busy, and moves
    on to the next model when one is gone."""
    body = {"contents": [{"parts": [{"inlineData": {"mimeType": mime, "data": base64.b64encode(audio).decode()}},
                                    {"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                                 "responseSchema": ANSWER_SCHEMA}}
    models, tries = _models(), 0
    while True:
        if hybrid_off():
            raise HybridUnavailable(hybrid_off())
        # One refusal for asking too fast holds back every worker.
        _pause(_state["until"] - time.monotonic(), tick)
        tick(0.6, "Gemini is listening")
        at = _state["model"]
        try:
            r = _session().post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{models[at]}:generateContent",
                headers={"x-goog-api-key": core.GEMINI_API_KEY}, json=body, timeout=(10, 180))
        except (requests.ConnectionError, requests.Timeout):
            tries += 1
            if tries < 2:
                continue
            _state["lost"] += 1
            raise _give_up("Gemini can't be reached", _state["lost"] >= 2) from None
        _state["lost"] = 0
        if r.status_code == 200:
            _state["used"] = str(r.json().get("modelVersion") or models[at])
            return _read(r.json())
        try:
            detail = str(r.json()["error"]["message"])
        except Exception:  # noqa: BLE001 — not every error comes with a text
            detail = ""
        if r.status_code == 429 or r.status_code >= 500:
            if tries >= len(_WAITS):
                raise _give_up("the Gemini quota is used up" if r.status_code == 429 else "Gemini has problems",
                               r.status_code == 429)
            wait = _WAITS[tries]
            try:
                wait = max(wait, min(60, float(r.headers.get("Retry-After") or 0)))
            except ValueError:
                pass
            tries += 1
            if r.status_code == 429:
                _state["until"] = max(_state["until"], time.monotonic() + wait)
            _pause(wait * random.uniform(1, 1.3), tick)
            continue
        if r.status_code in (401, 403) or "api key" in detail.lower():
            raise _give_up("the Gemini key was refused")
        # 404: this model is gone. 400: it can't do this, for example listen.
        with _lock:
            if _state["model"] == at:
                if at + 1 >= len(models):
                    raise _give_up(f"no usable Gemini model ({detail[:120] or r.status_code})")
                _state["model"] = at + 1


def _read(reply: dict) -> dict:
    parts = (((reply.get("candidates") or [{}])[0]).get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise ValueError("no usable answer") from None
    if not isinstance(data, dict):
        raise ValueError("no usable answer")
    return data


def _seconds(v) -> float:
    """90.5, "90.5", or "1:30.5", which it sometimes says anyway."""
    if isinstance(v, str) and re.fullmatch(r"\d+(:\d+){1,2}(\.\d+)?", v.strip()):
        total = 0.0
        for part in v.strip().split(":"):
            total = total * 60 + float(part)
        return total
    return float(v)


def check_answer(data: dict, duration: float) -> dict:
    """The answer with times in order and inside the track. Raises ValueError when they
    can't be right, for example minutes written as decimals."""
    sections = []
    for s in data.get("sections") or []:
        try:
            a, b = _seconds(s["start_sec"]), _seconds(s["end_sec"])
            label, energy = s["label"], int(s["energy_1_to_10"])
        except (KeyError, TypeError, ValueError):
            continue
        if label in _ASKED and label != "Trim" and 0 <= a < b:
            sections.append({"label": label, "start_sec": a, "end_sec": min(b, duration),
                             "energy_1_to_10": max(1, min(10, energy)), "has_vocals": bool(s.get("has_vocals"))})
    sections.sort(key=lambda s: s["start_sec"])
    sections = [s for s in sections if s["start_sec"] < duration]
    if not sections or sections[-1]["end_sec"] < 0.6 * duration or \
            (duration > 90 and len(sections) < 2):
        raise ValueError("the times don't fit the track")
    voices: list[list[float]] = []
    spans = []
    for v in data.get("vocal_segments") or []:
        try:
            spans.append((_seconds(v["start_sec"]), min(duration, _seconds(v["end_sec"]))))
        except (KeyError, TypeError, ValueError):
            continue
    if not spans:  # it only said which sections have a voice
        spans = [(s["start_sec"], s["end_sec"]) for s in sections if s["has_vocals"]]
    for a, b in sorted(spans):
        if voices and a - voices[-1][1] < 1.5:
            voices[-1][1] = max(voices[-1][1], b)
        elif b - a >= 0.5:
            voices.append([a, b])
    top = max(s["energy_1_to_10"] for s in sections)
    try:
        peak = max(1, min(10, int(data.get("peak_energy") or top)))
    except (TypeError, ValueError):
        peak = top
    if peak > top:  # the strongest part is as strong as it says
        next(s for s in sections if s["energy_1_to_10"] == top)["energy_1_to_10"] = peak
    return {"sections": sections, "vocal_segments": [[round(a, 2), round(b, 2)] for a, b in voices],
            "mood": mood_named(str(data.get("mood") or ""))}


def gemini_listen(filepath: str | Path, duration: float, bpm: float, tick=None) -> dict:
    """What Gemini hears: {sections, vocal_segments, mood, model}, times as it gave them.
    Raises HybridUnavailable when it can't be asked or makes no sense twice."""
    say = tick or (lambda share, text: None)
    if hybrid_off():
        raise HybridUnavailable(hybrid_off())
    audio, mime = audio_proxy(filepath, duration)
    prompt = PROMPT.format(duration=duration, bpm=round(bpm, 1), bar=240 / bpm, phrase=1920 / bpm)
    for last in (False, True):
        try:
            return {**check_answer(_ask(audio, mime, prompt, say), duration), "model": _state["used"]}
        except ValueError as e:
            if last:
                raise HybridUnavailable(f"Gemini's answer was unusable: {e}") from None
    raise AssertionError


def snap_sections(sections: list[dict], downbeats: list[float], change) -> list[int]:
    """The bar each section starts at. Gemini is right to about a second, so the exact
    bar is chosen near its time: on the track's 8-bar phrases, else its 4-bar ones, unless
    the music clearly changes on another downbeat. ``change``: per bar, 0-1."""
    import numpy as np
    n = len(downbeats)
    at = np.interp([s["start_sec"] for s in sections], downbeats, np.arange(n))
    change = np.asarray(change, float)

    def cost(i: int, bar: int, phase: int) -> float:
        off = (bar - phase) % 8
        return SNAP["far"] * abs(bar - at[i]) - SNAP["heard"] * change[bar] + \
            (0 if off == 0 else SNAP["half"] if off == 4 else SNAP["odd"])

    best = None
    for phase in range(8):  # where the 8-bar phrases start; all sections decide together
        bars, total = [], 0.0
        for i in range(1, len(sections)):
            near = [b for b in range(int(at[i]) - SNAP["reach"], int(at[i]) + SNAP["reach"] + 2) if 0 < b < n]
            if not near:
                bars.append(n)
                continue
            pick = min(near, key=lambda b: cost(i, b, phase))
            bars.append(pick)
            total += cost(i, pick, phase)
        if best is None or total < best[0] - 1e-9:
            best = (total, bars)
    return [0, *best[1]]


# Tuned on songs whose sections people marked, with times made about a second wrong.
SNAP = {"far": 0.35, "heard": 2.0, "half": 0.3, "odd": 0.5, "reach": 4}


def merge_sections(sections: list[dict], bars: list[int], n: int) -> list[dict]:
    """{label, bar, heard} for the stored analysis. Sections that end up on one bar, and
    neighbours of one name shorter than a phrase, become one."""
    out: list[dict] = []
    for i, (s, bar) in enumerate(zip(sections, bars)):
        if bar >= n:
            break
        mark = {"label": s["label"], "bar": int(bar), "heard": s["energy_1_to_10"]}
        if out and bar <= out[-1]["bar"]:
            before = sections[i - 1]
            if s["end_sec"] - s["start_sec"] > before["end_sec"] - before["start_sec"]:
                out[-1] = {**mark, "bar": out[-1]["bar"]}
        elif out and out[-1]["label"] == s["label"] and (
                bar - out[-1]["bar"] < 8 or (bars[i + 1] if i + 1 < len(bars) else n) - bar < 8):
            out[-1]["heard"] = max(out[-1]["heard"], mark["heard"])
        else:
            out.append(mark)
    return out
