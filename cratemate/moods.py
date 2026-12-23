"""The five DJ moods, worked out from how a track sounds and what the tag sources
say about it. The same track always gets the same mood; one set by hand stays."""

import re
import time

from .db import catalog
from .genres import _artists, _plain

MOODS = ["Chill & Afrosoul", "Groovy & Warmup", "Uplifting & Party", "Dark & Club", "Peak & Anthem"]
_MEANS = (  # how sources, Gemini and older versions put it; the first that fits counts
    ("Peak & Anthem", r"peak|anthem|banger|festival|explosive|euphori\w*|epic|main ?stage"),
    ("Dark & Club", r"dark|underground|aggressive|hypnotic|gritty|industrial|moody|menacing|raw|warehouse|club"),
    ("Uplifting & Party", r"uplift\w*|party|happy|feel ?good|joyful|carnival|energetic|fun|celebrat\w*|summer"),
    ("Chill & Afrosoul", r"chill\w*|relax\w*|romantic|love songs?|afro ?soul|melanchol\w*|mellow|laid[- ]back|sad|soulful|slow jam|calm"),
    ("Groovy & Warmup", r"groov\w*|warm ?up|deep|tribal|funky|bouncy"),
)
_SOFT = re.compile(r"soul|r&b|rumba|lovers|kizomba|zouk|bachata|alte|taarab|kadongo|ambient|downtempo|dub$|gospel|highlife|roots", re.I)
_HARD = re.compile(r"techno|gqom|drill|grime|drum & bass|jungle|hard|dubstep|riddim|neuro|bacardi|trap|3-step", re.I)
_BRIGHT = re.compile(r"soca|\bpop\b|dancehall|gengetone|reggaeton|afrobeats?$|soukous|ndombolo|singeli|disco|kuduro|dembow|merengue|baile", re.I)


def mood_named(text: str) -> str:
    """One of MOODS from any wording ("Afrosoul / Romantic"), or ""."""
    t = _plain(text or "")
    for m in MOODS:
        if t == m.lower():
            return m
    return next((m for m, rx in _MEANS if re.search(rf"\b(?:{rx})\b", t)), "")


def mood_from_words(words) -> str:
    """What a video's tags say ("chill mix", "party anthem"); "" when they don't agree."""
    votes: dict[str, int] = {}
    for w in words or ():
        t = _plain(w or "")
        if len(t) <= 40 and "deep house" not in t and (m := mood_named(t)):
            votes[m] = votes.get(m, 0) + 1
    top = sorted(votes.items(), key=lambda x: -x[1])
    return top[0][0] if top and (len(top) < 2 or top[0][1] > top[1][1]) else ""


def _mood_key(artist: str, title: str) -> str:
    song = re.sub(r"\s*[(\[].*", "", _plain(title)).strip()
    return f"mood:{(_artists(artist) or [''])[-1]} - {song}"


def remember_mood(artist: str, title: str, mood: str) -> None:
    if mood_named(mood) and title:
        catalog()[_mood_key(artist, title)] = {"t": int(time.time()), "mood": mood_named(mood)}


def mood_hint(artist: str, title: str) -> str:
    return (catalog().get(_mood_key(artist, title)) or {}).get("mood", "")


def classify_mood(energy: int | None, bpm: float | None = None, vocal: float | None = None, camelot: str = "",
                  sound: dict | None = None, genre: str = "", hint: str = "", lift: float = 0) -> str:
    """The mood of a track. ``energy`` 1-10; ``vocal``: share of it that is sung;
    ``sound``: {"percussive", "bright", "sub"}, each 0-1; ``lift``: how much energy the
    biggest drop or chorus adds. Without energy only the ``hint`` counts."""
    hint = mood_named(hint)
    if not energy:
        return hint
    chill, groovy, party, dark, peak = MOODS
    if energy >= 9:  # nothing else is as loud as this
        return peak
    s = sound or {}
    vocal, bpm = 0.3 if vocal is None else vocal, bpm or 115
    minor, major = camelot[-1:] == "A", camelot[-1:] == "B"
    hard, bright, sub = s.get("percussive", 0.5), s.get("bright", 0.5), s.get("sub", 0.4)
    score = {
        chill: (3.0 if energy <= 3 else 1.2 if energy <= 5 else 0) + (0.8 if bpm < 105 else 0) + 1.2 * min(1, vocal * 1.6)
        + 1.2 * (0.5 - hard) + (0.8 if _SOFT.search(genre) else 0),
        groovy: (2.6 if 4 <= energy <= 6 else 0.4) + 0.8 * (hard - 0.3) + (0.4 if 100 <= bpm <= 126 else 0),
        party: (2.2 if energy in (7, 8) else 0.6 if energy == 6 else 0) + 1.2 * min(1, vocal * 1.6) + (0.5 if major else 0)
        + 1.0 * (bright - 0.5) + (0.8 if _BRIGHT.search(genre) else 0),
        dark: (2.4 if energy >= 7 else 0) + (0.6 if minor else 0) + 1.6 * max(0, 0.3 - vocal) / 0.3
        + 0.8 * (hard - 0.5) + 0.8 * (sub - 0.4) - 0.6 * (bright - 0.5) + (0.8 if _HARD.search(genre) else 0)
        - (0.6 if energy < 5 else 0),
        peak: (1.2 if energy == 8 else 0) + min(1.2, 0.3 * lift),
    }
    if hint and not (hint == peak and energy < 7 or hint == chill and energy > 7):
        score[hint] += 1.3
    return max(MOODS, key=lambda m: round(score[m], 6))
