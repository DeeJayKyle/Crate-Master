"""Auto-Cue: beats, sections, energy, vocals, and the cue points made from them."""

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from . import core, dsp, neural, structure
from .core import (
    AUDIO_EXTENSIONS, C_DIM, C_GREEN, C_RED, C_RESET, C_YELLOW, _SUBPROCESS_FLAGS, _end_progress,
    _path_key, _report, _start_progress, _tool_path, check_ffmpeg, ffmpeg_install_hint,
    find_audio_files, get_library_dir, load_config, save_config,
)
from .media import REMUXED, VIDEO_EXTENSIONS, content_id, open_media, sound_hash
from .safety import alone, reading
from .undo import UndoLog, _save_undo
from .loudness import measure_loudness, true_quality
from .db import TRACKSENSE_CACHE_PREFIX, camelot_key, catalog, fold_bpm, save_catalog_cache, user_mood
from .crate_manager import axis_crates_for
from .genres import artist_country, split_country_genre
from .evidence import check_by_sound
from .moods import classify_mood, mood_hint, mood_named
from .hybrid import (
    HYBRID_WORKERS, HybridUnavailable, _state_model, doubtful_changes, gemini_listen, hybrid_off, hybrid_reset,
    listen_again, merge_sections, snap_sections, take_second_answers,
)
from .dj_export import (
    SERATO_CUE_EXTENSIONS, energy_comment, export_serato_crates,
    read_serato_cues, resolve_cue_targets, write_energy_comment, write_serato_cues,
)

# ── SONG SECTIONS & CUE POINTS ──────────────────────────────────────────────
#
# Finds a track's beats, bars and sections (Intro, Buildup, Drop...), scores
# energy 1–10, marks where vocals are active, and turns the sections into hot
# cues for Serato. Beats, bars and energy are measured; the section names are
# an estimate, which is why everything can be previewed and edited first.

SECTION_COLORS = {  # default colours; Trim is the silence around the music, not a section
    "Intro": "#22C55E", "Verse": "#3B82F6", "Pre-Chorus": "#6366F1", "Chorus": "#EC4899",
    "Post-Chorus": "#F43F5E", "Bridge": "#A855F7", "Instrumental": "#14B8A6",
    "Breakdown": "#06B6D4", "Buildup": "#F59E0B", "Drop": "#EF4444", "Groove": "#10B981",
    "Break": "#F97316", "Outro": "#64748B",
    # Finer kinds, which only the listening models tell apart.
    "Main Drop": "#B91C1C", "Solo": "#84CC16", "Vocal Break": "#E879F9", "Fade Out": "#94A3B8",
    "Trim": "#334155",
}
SECTION_LABELS = tuple(k for k in SECTION_COLORS if k != "Trim")
# Special kinds that also count as the plainer one: "the second drop" of a cue
# preset is the second drop, whether or not it is the main one.
_KIND_OF = {"Main Drop": "Drop", "Fade Out": "Outro", "Vocal Break": "Breakdown",
            "Break": "Breakdown", "Solo": "Instrumental", "Post-Chorus": "Instrumental"}
# Raise one to have tracks analysed that way again. Each way has a number of its own, as
# results are stored under it.
HYBRID_VERSION = 5              # Gemini listens, this PC measures
TRACKSENSE_VERSION = 4          # the listening models
_SIMPLE_VERSION = 6             # quick, on this PC alone
_LISTENS = {"hybrid": "with Gemini", "models": "with the models on this PC",
            "offline": "the quick way on this PC"}
TRACKSENSE_MIN_SECS = 30
TRACKSENSE_MAX_SECS = 20 * 60    # longer files are mixes, not songs
VOCAL_SHARE = 0.2               # of a section's bars, to call it vocal
_TS_SR, _TS_HOP = dsp.SR, dsp.HOP


def section_label(name) -> str | None:
    """A section type by its name, or by the one it had in 3.1."""
    name = "Buildup" if name == "Build-Up" else name
    return name if name in SECTION_COLORS else None


def section_colors() -> dict[str, str]:
    """The palette in use: the defaults plus the user's own colours."""
    saved = load_config().get("section_colors")
    out = dict(SECTION_COLORS)
    for k, v in (saved.items() if isinstance(saved, dict) else ()):
        k = section_label(k) or k
        if k in out and isinstance(v, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", v):
            out[k] = v.upper()
    return out


def set_section_colors(colors: dict | None) -> dict[str, str]:
    """Save custom section colours ({label: "#RRGGBB"}); None resets them."""
    config = load_config()
    if colors is None:
        config.pop("section_colors", None)
    else:
        for k, v in colors.items():
            if k not in SECTION_COLORS or not re.fullmatch(r"#[0-9A-Fa-f]{6}", str(v)):
                raise ValueError(f"Not a section colour: {k} {v}")
        merged = {**(config.get("section_colors") or {}), **colors}
        config["section_colors"] = {k: v.upper() for k, v in merged.items()
                                    if v.upper() != SECTION_COLORS.get(k)}
    save_config(config)
    return section_colors()


def _audio_fingerprint(filepath: Path) -> str:
    """A hash of the sound only, so writing tags never causes a re-analysis."""
    filepath = Path(filepath)
    if filepath.suffix.lower() == ".flac":
        try:
            from mutagen.flac import FLAC
            info = FLAC(str(filepath)).info
            if info.md5_signature:
                return f"flac-{info.md5_signature:032x}"
        except Exception:
            pass
    if filepath.suffix.lower() in VIDEO_EXTENSIONS | REMUXED:
        return sound_hash(filepath) or f"file-{content_id(filepath)}"
    with reading(filepath):
        data = filepath.read_bytes()
    if data[:3] == b"ID3" and len(data) > 10:
        size = 0
        for b in data[6:10]:
            size = (size << 7) | (b & 0x7F)
        data = data[10 + size + (10 if data[5] & 0x10 else 0):]
    if data[-128:-125] == b"TAG":
        data = data[:-128]
    return "sha1-" + hashlib.sha1(data).hexdigest()


def _remember_audio(filepath: Path, key: str) -> None:
    """Note which analysis a file has, so it needn't be read again while its
    size and date stay the same."""
    st = Path(filepath).stat()
    catalog()[f"{TRACKSENSE_CACHE_PREFIX}file:{filepath}"] = {
        "t": int(time.time()), "stamp": [st.st_size, st.st_mtime_ns], "key": key}


def _tracksense_cached(filepath: Path) -> tuple[str, dict | None]:
    cache = catalog()
    st = Path(filepath).stat()
    known = cache.get(f"{TRACKSENSE_CACHE_PREFIX}file:{filepath}") or {}
    key = str(known.get("key", ""))
    sound = key[len(TRACKSENSE_CACHE_PREFIX):].partition(":")[2]
    if known.get("stamp") != [st.st_size, st.st_mtime_ns] or not sound:
        sound = _audio_fingerprint(filepath)
        key = ""
    # A track is analysed once: whichever good analysis there is counts, before a quick one.
    keys = [f"{TRACKSENSE_CACHE_PREFIX}{v}:{sound}" for v in (HYBRID_VERSION, TRACKSENSE_VERSION, _SIMPLE_VERSION)]
    best = next((k for k in keys if k in catalog()), keys[0])
    if key != best:
        _remember_audio(filepath, best)
    return best, analysis_of(best)


def _usable_mode() -> str:
    """How tracks are listened to now: with Gemini. Without a key the models do it; a lost
    connection doesn't turn seconds per track into minutes."""
    if not hybrid_off():
        return "hybrid"
    return "models" if not core.GEMINI_API_KEY and neural.neural_ready() else "offline"


def tracksense_status() -> dict:
    """For the app and the start of a run."""
    return {"using": _usable_mode(), "models": neural.neural_ready(), "beats": neural.beats_ready(),
            "hardware": neural.hardware_mode() if neural.beats_ready() else "",
            "hybrid_off": hybrid_off(), "model": _state_model()}


# ── corrections: sections put right by hand stay right ──
#
# They are kept in catalog.db by the sound's own hash, apart from the analysis: so
# they outlive renaming, moving, new tags and a new analysis.

def _edit_key(key: str) -> str:
    """tracksense:4:sha1-… -> tracksense:edit:sha1-…"""
    return f"{TRACKSENSE_CACHE_PREFIX}edit:{key[len(TRACKSENSE_CACHE_PREFIX):].partition(':')[2]}"


def analysis_of(key: str | None) -> dict | None:
    """A stored analysis with the user's corrections in place of what was heard."""
    entry = catalog().get(key) if key else None
    ts = entry.get("ts") if isinstance(entry, dict) else None
    return _corrected(key, ts) if isinstance(ts, dict) else None


def _corrected(key: str, ts: dict) -> dict:
    saved = (catalog().get(_edit_key(key)) or {}).get("marks")
    downs = ts.get("downbeats")
    if not saved or not downs:
        return ts
    marks, used = [], set()
    for m in saved:  # by time: another analysis may count its bars differently
        bar = min(range(len(downs)), key=lambda i: abs(downs[i] - m["sec"]))
        if bar not in used:
            used.add(bar)
            marks.append({"label": m["label"], "bar": bar, "energy": m.get("energy")})
    return {**ts, "marks": marks, "heard_marks": ts["marks"]}


def save_sections(filepath: str | Path, ts: dict, marks: list[dict]) -> dict | None:
    """Keep corrected sections; an empty list goes back to the detected ones.
    Returns an undo action, or None when nothing changes."""
    key = _edit_key(_tracksense_cached(Path(filepath))[0])
    before = (catalog().get(key) or {}).get("marks")
    after = [{"label": section_label(m["label"]), "sec": ts["downbeats"][int(m["bar"])],
              "energy": m.get("energy")} for m in sorted(marks, key=lambda m: int(m["bar"]))] or None
    if after == before:
        return None
    catalog()[key] = {"t": int(time.time()), "marks": after}
    return {"type": "sections", "path": str(filepath), "key": key, "before": before, "after": after}


def _undo_sections(a: dict) -> str | None:
    now = (catalog().get(a["key"]) or {}).get("marks")
    if now != a["after"]:
        return f"Skipped: the sections of {Path(a['path']).name} were changed again since"
    catalog()[a["key"]] = {"t": int(time.time()), "marks": a["before"]}
    save_catalog_cache()
    return None


def _decode_mono(filepath: Path):
    import numpy as np
    try:
        with reading(filepath):
            r = subprocess.run(
                [_tool_path("ffmpeg"), "-v", "error", "-i", str(filepath), "-map", "0:a:0",
                 "-t", str(TRACKSENSE_MAX_SECS + 5), "-f", "f32le", "-ac", "1", "-ar", str(_TS_SR), "pipe:1"],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=300, **_SUBPROCESS_FLAGS)
    except FileNotFoundError:
        raise ValueError(f"FFmpeg not found. {ffmpeg_install_hint()}") from None
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ValueError(f"couldn't read the audio ({e.__class__.__name__})") from e
    if not r.stdout:
        raise ValueError("couldn't read the audio")
    return np.frombuffer(r.stdout[:len(r.stdout) // 4 * 4], dtype="<f4")


def _fold(env, fps: float, period: float, bins: int):
    """Mean of ``env`` at each phase of a beat ``period`` (seconds)."""
    import numpy as np
    pos = (np.arange(len(env)) / fps / period) % 1.0
    idx = np.minimum((pos * bins).astype(int), bins - 1)
    total = np.bincount(idx, env, bins)
    return total / np.maximum(np.bincount(idx, minlength=bins), 1)


def _beat_grid(y, onset, beats):
    """(beat times, bpm, steady). A steady track gets one exact grid, as DJ
    software uses; a drifting one keeps the beats as they were tracked."""
    import numpy as np
    dur = len(y) / _TS_SR
    fps = _TS_SR / _TS_HOP
    period0 = float(np.median(np.diff(beats)))
    bpm0 = 60.0 / period0
    from scipy.ndimage import uniform_filter1d
    from scipy.signal import butter, find_peaks, sosfilt, zoom_fft
    # Tempos whose beats, halves and quarters line up over the whole track.
    env = (onset - onset.mean()).astype(np.float32)

    def strength(bpms):
        total = np.zeros(len(bpms))
        for h in (1, 2, 4):
            out = np.abs(zoom_fft(env, [h * bpms[0] / 60, h * bpms[-1] / 60], len(bpms), fs=fps, endpoint=True))
            total += out / (out.max() + 1e-9)
        return total

    step = 60.0 * 0.08 / dur
    wide = np.arange(bpm0 * 0.96, bpm0 * 1.04, step)
    score = strength(wide)
    peaks, _ = find_peaks(np.pad(score, 1))
    top = wide[peaks[np.argsort(-score[peaks - 1])[:6]] - 1]

    # Sound jumps in 3 ms steps. With the right tempo they keep the same
    # position against the grid in every part (compared at sixteenth notes).
    block = 64
    ffps = _TS_SR / block
    flux = dsp.onset(np.log1p(200 * dsp.stft_mag(y, 512, block)), lag=0)
    flux = np.maximum(flux - np.median(flux), 0)
    hits = np.flatnonzero(flux)
    size = max(int(ffps * 15), 1)

    def hold(bpm):
        turn = flux[hits] * np.exp(-2j * np.pi * 4 * hits / ffps * bpm / 60)
        n = len(flux) // size + 1
        re_, im = (np.bincount(hits // size, v, n) for v in (turn.real, turn.imag))
        return float(np.hypot(re_.sum(), im.sum()) / (np.hypot(re_, im).sum() + 1e-9))

    best = max(top, key=hold)
    for width in (step, step / 8):
        best = max(best + np.linspace(-width, width, 17), key=hold)
    bpm = float(best)
    if abs(bpm - round(bpm * 2) / 2) < 3.0 / dur:
        bpm = round(bpm * 2) / 2
    period = 60.0 / bpm
    steady = hold(bpm) > 0.8

    # Exact position of the beat.
    low = sosfilt(butter(2, 130, "low", fs=_TS_SR, output="sos"), y)
    n = len(low) // block
    level = uniform_filter1d((low[:n * block].reshape(n, block) ** 2).mean(axis=1), 9)
    level = np.log10(np.maximum(level, np.percentile(level, 98) * 1e-4 + 1e-12))
    bins = max(32, int(period * ffps))
    centers = (np.arange(bins) + 0.5) / bins
    sharp = _fold(flux, ffps, period, bins)
    lows = _fold(level, ffps, period, bins)

    def near(p, tol):
        return np.abs((centers - p + 0.5) % 1 - 0.5) * period < tol

    def kick(p):  # how much the low end jumps at p
        return lows[near(p + 0.045 / period, 0.035)].mean() - lows[near(p - 0.03 / period, 0.025)].mean()

    # The tracker often locks to off-beat hats. The kick tells which it is.
    p1 = centers[int(np.argmax(sharp))]
    phase = max((p1, (p1 + 0.5) % 1), key=lambda p: kick(p)
                + 0.1 * sharp[near(p, 0.05)].max() / (sharp.max() + 1e-9))
    phase = centers[int(np.argmax(np.where(near(phase, 0.05), sharp, -1)))]
    phase = (phase + 0.0075 / period) % 1  # a jump shows up this much early

    if steady:
        first = phase * period
        return np.maximum(np.arange(first - period if period - first < 0.03 else first,
                                    dur, period), 0.0), round(bpm, 3), True
    return np.asarray(beats), round(bpm0, 2), False


def _novelty_phase(novelty, cycle: int) -> int:
    """Which position in a ``cycle`` the big changes fall on."""
    import numpy as np
    from scipy.signal import find_peaks
    if len(novelty) < cycle * 2:
        return 0
    peaks, _ = find_peaks(novelty, distance=cycle, height=float(np.median(novelty)) * 1.5)
    score = np.zeros(cycle)
    for p in peaks:
        score[p % cycle] += novelty[p] ** 2
    return int(np.argmax(score)) if score.any() else 0


def _change_curve(F, width: int):
    """How different the ``width`` columns before and after each point are."""
    import numpy as np
    n = F.shape[1]
    csum = np.concatenate([np.zeros((F.shape[0], 1)), np.cumsum(F, axis=1)], axis=1)
    out = np.zeros(n)
    for i in range(2, n - 1):
        a, b = max(0, i - width), min(n, i + width)
        left = (csum[:, i] - csum[:, a]) / (i - a)
        right = (csum[:, b] - csum[:, i]) / (b - i)
        out[i] = np.linalg.norm(left - right) * min(i - a, b - i, width) / width
    return out


def _checkerboard_novelty(S, half: int):
    """Foote novelty: a checkerboard kernel slid along a self-similarity matrix."""
    import numpy as np
    n = S.shape[0]
    ax = np.arange(-half, half) + 0.5
    g = np.exp(-(ax / (half * 0.7)) ** 2)
    kernel = np.outer(g, g) * np.sign(np.outer(ax, ax))
    P = np.pad(S, half, mode="edge")
    return np.maximum([(P[i:i + 2 * half, i:i + 2 * half] * kernel).sum()
                       for i in range(n)], 0) / np.abs(kernel).sum()


def _vocal_activity(mag, freqs):
    """Per-frame vocal likelihood 0–1. Voices are harmonic, sit between 300 Hz
    and 3.4 kHz, and glide in pitch where synths hold still."""
    import numpy as np
    from scipy.ndimage import median_filter, uniform_filter1d
    band = (freqs >= 300) & (freqs <= 3400)
    B = mag[band]
    # Held notes are level along time, hits along frequency.
    held, hits = median_filter(B, (1, 17)) ** 2, median_filter(B, (31, 1)) ** 2
    harm = B * held / (held + hits + 1e-20)
    he, pe = (harm ** 2).sum(0), ((B - harm) ** 2).sum(0)
    total = (mag[(freqs >= 120)] ** 2).sum(0) + 1e-9
    share = he / total
    tonal = he / (he + pe + 1e-9)
    # Pitch movement of the strongest harmonic, in semitones per frame.
    k = np.clip(np.argmax(harm, axis=0), 1, harm.shape[0] - 2)
    cols = np.arange(harm.shape[1])
    a, b, c = harm[k - 1, cols], harm[k, cols], harm[k + 1, cols]
    pos = k + 0.5 * (a - c) / (a - 2 * b + c - 1e-9)
    hz = freqs[band][0] + pos * (freqs[1] - freqs[0])
    move = np.abs(np.diff(12 * np.log2(np.maximum(hz, 1)), prepend=0))
    clear = b > 6 * (np.median(harm, axis=0) + 1e-9)
    glide = ((move > 0.06) & (move < 1.5) & clear).astype(float)
    win = max(3, int(_TS_SR / _TS_HOP * 1.5))
    glide = uniform_filter1d(glide, win)
    loud = he > np.percentile(he, 95) * 0.02
    score = np.clip(glide * 1.6, 0, 1) * np.clip(share * 1.6, 0, 1) * np.clip(tonal * 1.3, 0, 1)
    return uniform_filter1d(score * loud, win)


def _vocal_segments(score, fps: float, start: float, end: float,
                    on: float = 0.3) -> list[list[float]]:
    out: list[list[float]] = []
    active = score > on
    i = 0
    while i < len(active):
        if not active[i]:
            i += 1
            continue
        j = i
        while j < len(active) and active[j]:
            j += 1
        a, b = max(start, i / fps), min(end, j / fps)
        if out and a - out[-1][1] < 1.5:
            out[-1][1] = b
        elif b > a:
            out.append([a, b])
        i = j
    return [[round(a, 2), round(b, 2)] for a, b in out if b - a >= 1.5]


def classify_sections(segs: list[dict], dance: bool) -> list[str]:
    """Name each segment from its measurements.

    A segment holds: bars, level (loudness against the loudest part, 0–1),
    bass (same, for the low end), rise (loudness change across it, -1–1),
    vocal (share of it with vocals, 0–1). ``dance`` = a steady club beat.
    structure.refine_sections turns these names into the 14 section types.
    """
    n = len(segs)
    high = [s["level"] >= 0.72 and s["bass"] >= 0.6 for s in segs]
    low = [not h and (s["level"] < 0.4 or s["bass"] < 0.35) for h, s in zip(high, segs)]
    sung = [s["vocal"] >= 0.35 for s in segs]
    out = [""] * n
    for i, s in enumerate(segs):
        nxt = high[i + 1] if i + 1 < n else False
        prev = out[i - 1] if i else ""
        later = any(high[i + 1:])
        if i == 0 and n > 1 and not (high[0] and sung[0]):
            out[i] = "Intro"
        elif i == n - 1 and n > 2 and (not high[i] or s["level"] < segs[i - 1]["level"] - 0.05
                                       or s["rise"] < -0.25):
            out[i] = "Outro"
        elif nxt and not high[i] and s["bars"] <= 16 and (s["rise"] > 0.15 or prev == "Breakdown") \
                and (dance or not sung[i]):
            out[i] = "Buildup"
        elif high[i]:
            if not dance and (sung[i] or not any(sung)):
                out[i] = "Chorus"
            elif not dance:
                out[i] = "Post-Chorus" if prev == "Chorus" else "Instrumental"
            elif prev in ("Drop", "Groove") or (prev == "Intro" and not low[i - 1]
                                                and segs[i - 1]["level"] > 0.6):
                out[i] = "Groove"
            elif sung[i] and prev == "Pre-Chorus":
                out[i] = "Chorus"
            else:
                out[i] = "Drop"
        elif low[i] and (dance or not sung[i]):
            out[i] = "Break" if s["bars"] <= 4 else "Breakdown"
        elif sung[i]:
            if nxt and s["bars"] <= 8:
                out[i] = "Pre-Chorus"
            elif not dance and i > n * 0.55 and "Chorus" in out[:i] and \
                    prev in ("Chorus", "Post-Chorus") and later:
                out[i] = "Bridge"
            else:
                out[i] = "Verse"
        elif dance:
            out[i] = "Groove"
        else:
            out[i] = "Post-Chorus" if prev == "Chorus" and s["bars"] <= 8 else "Instrumental"
    return out


def analyze_tracksense(filepath: str | Path, use_cache: bool = True, tick=None, wait: bool = False) -> dict:
    """Beats, bars, sections, energy and vocal activity of one track, in the way chosen
    in Settings; the quick analysis on this PC when that isn't possible. ``tick(share, stage)`` hears how
    far it is and may raise to stop. Raises ValueError with a readable reason
    when a track can't be analysed. ``wait``: rather leave it for later (HybridUnavailable)
    than take the quick analysis while Gemini can't be used. Results are cached by the audio's hash in
    catalog.db.
    """
    filepath = Path(filepath)
    with alone(f"sections:{filepath}"):  # it may be listened to already, ahead of its turn
        return _analyze(filepath, use_cache, tick, wait)


def _analyze(filepath: Path, use_cache: bool, tick, wait: bool) -> dict:
    key, cached = _tracksense_cached(filepath)
    mode, note = _usable_mode(), ""
    sound = key.rpartition(":")[2]
    quick = f"{TRACKSENSE_CACHE_PREFIX}{_SIMPLE_VERSION}:{sound}"
    if cached and use_cache and (key != quick or mode == "offline"):
        return json.loads(json.dumps(cached))
    if mode == "hybrid":
        try:
            ts = analyze_tracksense_hybrid(filepath, tick)
        except HybridUnavailable as e:
            if wait:
                raise
            mode, note = "offline", str(e)
            if cached and use_cache:
                return {**json.loads(json.dumps(cached)), "note": note}
    if mode == "models":
        y = neural.decode_stereo(filepath, TRACKSENSE_MAX_SECS + 5)
        _check_length(y.shape[1] / neural.SR)
        if float(abs(y).max()) < 1e-3:
            raise ValueError("silent file")
        heard = neural.listen(y, tick)
        ts = {"version": TRACKSENSE_VERSION, **structure.analyse(heard, y.mean(axis=0))}
    elif mode == "offline":
        ts = _simple_analysis(filepath, tick=tick)
    # Stored as what it is: after a quick one, a later run still asks Gemini.
    key = f"{TRACKSENSE_CACHE_PREFIX}{ts['version']}:{sound}"
    # The finished list too, for anything that reads catalog.db.
    ts["sections"] = [{k: v for k, v in s.items() if k != "color"}
                      for s in build_sections(ts)["sections"]]
    catalog()[key] = {"t": int(time.time()), "ts": ts}
    _remember_audio(filepath, key)
    return {**json.loads(json.dumps(_corrected(key, ts))), **({"note": note} if note else {})}


def _listeners(mode: str) -> int:
    """How many tracks at once. The models use the whole machine for one track; a second one is
    prepared. Gemini takes many, while the tracks after them are being measured."""
    return 2 if mode == "models" else HYBRID_WORKERS if mode == "hybrid" else max(1, min(4, (os.cpu_count() or 2) - 1))


class ListenAhead:
    """Listens to songs while something else still goes on with others, such as the search
    for tags. What it finds is kept, so the later steps have it at once."""

    def __init__(self):
        from concurrent.futures import ThreadPoolExecutor
        self._stop = threading.Event()
        hybrid_reset()
        self._pool = ThreadPoolExecutor(_listeners(_usable_mode()), thread_name_prefix="cm-ahead")

    def add(self, f: Path) -> None:
        if f.suffix.lower() in AUDIO_EXTENSIONS and not self._stop.is_set():
            self._pool.submit(self._listen, f)

    def _listen(self, f: Path) -> None:
        def tick(share: float = 0, stage: str = "") -> None:
            core._hold()
            if self._stop.is_set():
                raise RuntimeError("stopped")
        try:
            tick()
            measure_loudness(f)
            true_quality(f)
            if not hybrid_off() or _usable_mode() != "hybrid":
                analyze_tracksense(f, tick=tick, wait=True)
        except Exception:  # noqa: BLE001 — its own step says what is wrong with it
            pass

    def close(self, now: bool = False) -> None:
        """Take on nothing new. ``now``: also stop what is running."""
        if now:
            self._stop.set()
        self._pool.shutdown(wait=False, cancel_futures=True)


def analyze_tracksense_hybrid(filepath: str | Path, tick=None) -> dict:
    """Gemini names the sections, vocals, energy and mood; the bars are measured here, and
    every section starts on one of them. Raises HybridUnavailable when Gemini can't be used."""
    filepath = Path(filepath)
    if hybrid_off():
        raise HybridUnavailable(hybrid_off())
    with _MEASURING:  # the network waits for many tracks at once, the processor doesn't
        ts = measure_track(filepath, sung=False, tick=tick)
    heard = gemini_listen(filepath, ts["duration"], ts["bpm"], tick)
    downs = ts["downbeats"]
    music = ts.pop("bars")
    sections = heard["sections"]
    bars = snap_sections(sections, downs, music["change"])
    unsure = doubtful_changes(sections, downs, music, bars)
    if unsure:
        again = listen_again(filepath, sections, downs, ts["bpm"], unsure, bars, tick)
        sections = take_second_answers(sections, again, unsure)
        bars = snap_sections(sections, downs, music["change"])
    start, end = ts["trim"]
    voices = [[max(start, a), min(end, b)] for a, b in heard["vocal_segments"] if b > start and a < end]
    return {**ts, "version": HYBRID_VERSION, "model": heard["model"], "mood": heard["mood"],
            "heard_genre": heard.get("genre", ""),
            "vocal_segments": voices, "marks": merge_sections(sections, bars, len(downs))}


_MEASURING = threading.Semaphore(max(1, min(6, (os.cpu_count() or 2) // 2)))


def _check_length(dur: float) -> None:
    if dur < TRACKSENSE_MIN_SECS:
        raise ValueError(f"too short ({dur:.0f}s)")
    if dur > TRACKSENSE_MAX_SECS:
        raise ValueError("longer than 20 minutes — looks like a mix, not a song")


def _fold_bars(downbeats, bpm: float, change, genre: str):
    """Counts bars at half or double speed where the tempo is outside the range set in
    Settings. Of every two bars, the one where the music changes more starts the long one."""
    import numpy as np
    want = fold_bpm(bpm, genre)
    while want < bpm * 0.75:
        bpm, downbeats = bpm / 2, downbeats[_novelty_phase(change, 2)::2]
        change = change[_novelty_phase(change, 2)::2]
    while want > bpm * 1.5:
        half = np.append(np.diff(downbeats), 240 / bpm) / 2
        bpm, downbeats = bpm * 2, np.stack([downbeats, downbeats + half], 1).ravel()
    return downbeats, round(bpm, 3)


def measure_track(filepath: Path, sung: bool = True, tick=None) -> dict:
    """Beats, bars, loudness and changes, measured on this PC. ``sung``: also look for
    voices. The beat model finds the beats and bars where it is installed; without it
    they come from the kick and the changes in the music, which goes wrong more often."""
    import numpy as np

    say = tick or (lambda share, text: None)
    y = _decode_mono(filepath)
    dur = len(y) / _TS_SR
    _check_length(dur)
    fps = _TS_SR / _TS_HOP
    mag = dsp.stft_mag(y)
    freqs = dsp.freqs()
    power = mag ** 2
    rms_db = 10 * np.log10(power.sum(0) / (2048 ** 2 * 0.1875) + 1e-10)
    top_db = float(np.percentile(rms_db, 95))
    if top_db < -65:
        raise ValueError("silent file")
    audible = np.flatnonzero(rms_db > max(top_db - 45, -70))
    t0, t1 = audible[0] / fps, min(dur, (audible[-1] + 1) / fps)

    mel_db = dsp.db(dsp.mel(power))
    onset = dsp.onset(mel_db)
    bar_at = None
    if neural.beats_ready():
        say(0.1, "Finding downbeats")
        quick = []

        def enough(beat, down, spans) -> bool:
            quick.append(structure.quick_grid(beat, down, spans, y, dur, _TS_SR))
            return quick[0] is not None
        beat_odds, down_odds = neural.beat_odds(y, _TS_SR, enough)
        if quick and quick[0]:
            beats, bpm, ones = quick[0]
            steady, bar_at = True, beats[ones]
        else:
            beats, bpm, steady = structure.beat_grid(beat_odds, y, dur, _TS_SR)
            bar_at = beats[structure.bar_starts(beats, down_odds)]
    else:
        beats = dsp.beat_track(onset, fps) / fps
        if len(beats) < 32:
            raise ValueError("no steady beat found")
        beats, bpm, steady = _beat_grid(y, onset, beats)
    beat_len = 60.0 / bpm
    beats = beats[(beats >= t0 - 0.06) & (beats < t1 - beat_len * 0.5)]
    if len(beats) < 32:
        raise ValueError("no steady beat found")

    # ── features per beat ──
    bass = 10 * np.log10(power[(freqs >= 30) & (freqs < 150)].sum(0) + 1e-6)
    treble = 10 * np.log10(power[freqs >= 4000].sum(0) + 1e-6)
    chroma = dsp.chroma(power)
    mfcc = dsp.mfcc(mel_db, 13)[1:]
    flat = dsp.flatness(mag)
    vocal = _vocal_activity(mag, freqs) if sung else np.zeros(mag.shape[1])
    fb = np.clip(np.round(np.append(beats, beats[-1] + beat_len) * fps).astype(int),
                 0, mag.shape[1] - 1)

    def per(row, edges):
        return np.stack([row[..., a:max(a + 1, b)].mean(axis=-1)
                         for a, b in zip(edges[:-1], edges[1:])], axis=-1)

    def scaled(rows, weight, floor):
        rows = np.atleast_2d(rows)
        s = np.maximum(rows.std(axis=1, keepdims=True), floor)
        return (rows - rows.mean(axis=1, keepdims=True)) / s * weight / np.sqrt(len(rows))

    def features(edges):
        clip = lambda r: np.maximum(r, r.max() - 50)  # noqa: E731
        return np.vstack([
            scaled(per(clip(rms_db), edges), 1.5, 1.5), scaled(per(clip(bass), edges), 1.3, 3),
            scaled(per(clip(treble), edges), 0.9, 3), scaled(per(onset, edges), 0.8, 0.15),
            scaled(per(flat, edges), 0.4, 0.01), scaled(per(mfcc, edges), 1.0, 5),
            scaled(per(chroma, edges), 0.8, 0.1), scaled(per(vocal, edges), 0.6, 0.15)])

    # ── bars: the downbeat is where the music changes ──
    change = _change_curve(features(fb), 8)
    at = np.arange(_novelty_phase(change, 4), len(beats), 4) if bar_at is None \
        else np.flatnonzero(np.isin(beats, bar_at))
    downbeats = beats[at]
    # Up to three beats before the first downbeat belong to an earlier bar.
    if len(downbeats) > 1 and len(beats) - at[-1] < 3:
        downbeats, at = downbeats[:-1], at[:-1]
    try:
        genre = open_media(filepath).genre or ""
    except Exception:  # noqa: BLE001 — no readable tags
        genre = ""
    downbeats, bpm = _fold_bars(downbeats, bpm, change[at], genre)
    beat_len = 60.0 / bpm
    n_bars = len(downbeats)
    if n_bars < 8:
        raise ValueError("too short to find sections")
    bar_len = 4 * beat_len
    edges_t = np.append(downbeats, min(downbeats[-1] + bar_len, dur))
    be = np.clip(np.round(edges_t * fps).astype(int), 0, mag.shape[1] - 1)
    F = features(be)

    # ── how much the music changes at each bar: self-similarity, checkerboard novelty ──
    dist = np.sqrt(np.maximum(((F[:, :, None] - F[:, None, :]) ** 2).sum(0), 0))
    S = np.exp(-dist / (np.median(dist[dist > 0]) if (dist > 0).any() else 1.0))
    nov = _checkerboard_novelty(S, 4) + _checkerboard_novelty(S, 8)
    nov = nov / (nov.max() + 1e-9) + 0.6 * (lambda c: c / (c.max() + 1e-9))(_change_curve(F, 4))
    # ── measurements per bar ──
    b_rms, b_bass, b_treb = per(rms_db, be), per(bass, be), per(treble, be)
    b_on = per(onset, be)
    b_voc = per((vocal > 0.3).astype(float), be)
    ref, ref_bass = np.percentile(b_rms, 90), np.percentile(b_bass, 90)
    level = np.clip(1 - (ref - b_rms) / 14, 0, 1)
    basslv = np.clip(1 - (ref_bass - b_bass) / 18, 0, 1)
    ref_on = max(np.percentile(b_on, 90), 1e-6)
    energy = (0.55 * np.clip((b_rms + 34) / 26, 0, 1)      # how loud, on an absolute scale
              + 0.20 * basslv
              + 0.15 * np.clip(b_on / max(ref_on, 1.2), 0, 1)
              + 0.10 * np.clip(1 - (np.percentile(b_treb, 90) - b_treb) / 24, 0, 1))
    # A club beat: low-end hits on all four beats of the bar.
    low_on = np.maximum(np.diff(np.maximum(bass, bass.max() - 40), prepend=bass[0]), 0)
    folded = _fold(low_on, fps, beat_len, 8) if steady else np.ones(8)
    dance = bool(steady and folded.max() > 2.2 * folded.mean() and 100 <= bpm <= 180)

    end = float(edges_t[-1]) if t1 < edges_t[-1] + bar_len else float(t1)
    return {
        "bpm": bpm, "steady": steady, "dance": dance, "duration": round(dur, 2),
        "downbeats": [round(float(d), 3) for d in downbeats],
        "bar_energy": [round(float(e), 3) for e in energy],
        "trim": [round(float(t0), 3) if t0 > beat_len else 0.0,
                 round(max(end, float(t1)), 3) if dur - max(end, t1) > beat_len else round(dur, 2)],
        "camelot": structure.camelot_of(y, _TS_SR), "sound": structure.sound_of(y, sr=_TS_SR),
        "vocal_segments": _vocal_segments(vocal, fps, t0, t1) if sung else [],
        # For naming the sections; not stored.
        "bars": {"change": nov / (nov.max() + 1e-9), "level": level, "bass": basslv, "sung": b_voc,
                 "hits": np.clip(b_on / ref_on, 0, 1.5),
                 "treble": np.clip(1 - (b_treb.max() - b_treb) / 24, 0, 1)},
    }


def _simple_analysis(filepath: Path, measured: dict | None = None, tick=None) -> dict:
    """The quick analysis on this PC: sections from where the mix changes and how loud,
    deep and sung each part is."""
    import numpy as np
    from scipy.signal import find_peaks
    ts = measured or measure_track(filepath, tick=tick)
    bars = ts["bars"]
    nov, level = bars["change"], bars["level"]
    n_bars = len(ts["downbeats"])
    phrase = _novelty_phase(nov, 8) if n_bars >= 24 else 0
    peaks, _ = find_peaks(np.concatenate([[0], nov, [0]]), prominence=0.16 * nov.max(),
                          distance=3)
    cuts = {0}
    for p in sorted(peaks - 1, key=lambda q: -nov[q]):
        p = int(p)
        near8 = phrase + round((p - phrase) / 8) * 8
        near4 = phrase + round((p - phrase) / 4) * 4
        cut = near8 if abs(near8 - p) <= 1 else near4 if abs(near4 - p) <= 1 else p
        if 4 <= cut <= n_bars - 2 and all(abs(cut - c) >= 4 for c in cuts if c):
            cuts.add(cut)
    cuts = sorted(cuts) + [n_bars]

    segs = []
    for a, b in zip(cuts[:-1], cuts[1:]):
        q = max(1, (b - a) // 4)
        lift = lambda x: float(x[b - q:b].mean() - x[a:a + q].mean())  # noqa: E731
        rise = lift(level) + 0.5 * lift(bars["hits"]) + 0.3 * lift(bars["treble"])
        segs.append({"bars": b - a, "level": float(level[a:b].mean()),
                     "bass": float(bars["bass"][a:b].mean()), "rise": max(-1.0, min(1.0, rise)),
                     "vocal": float(bars["sung"][a:b].mean())})
    marks = [{"label": lab, "bar": int(a)} for lab, a in zip(classify_sections(segs, ts["dance"]), cuts)]
    # Neighbours with the same name are one section.
    marks = [m for i, m in enumerate(marks) if not i or m["label"] != marks[i - 1]["label"]]
    return {**{k: v for k, v in ts.items() if k != "bars"}, "version": _SIMPLE_VERSION,
            "marks": marks}


def build_sections(ts: dict, marks: list[dict] | None = None) -> dict:
    """The full section list and track totals from an analysis.

    ``marks`` (label, start bar, optional energy) replaces the detected ones:
    that is how relabelled, split and merged sections are applied.
    """
    colors = section_colors()
    downs = ts["downbeats"]
    n = len(downs)
    clean: dict[int, dict] = {}
    for m in marks if marks is not None else ts["marks"]:
        label, bar = section_label(m.get("label")), int(m.get("bar", -1))
        if label is None or not 0 <= bar < n:
            raise ValueError(f"Not a valid section: {m.get('label')} at bar {bar}")
        clean[bar] = {"label": label, "bar": bar, "energy": m.get("energy"), "heard": m.get("heard")}
    rows = [clean[b] for b in sorted(clean)]
    if not rows:
        raise ValueError("A track needs at least one section")
    rows[0]["bar"] = 0
    trim_a, trim_b = ts["trim"]
    vocals = ts["vocal_segments"]
    stems = ts.get("bar_stems")  # only with the listening models

    def section(label, start, end, bar, bars, energy, by_hand=False):
        # Sung bars: at least a quarter of the bar has a voice in it.
        lines = [*downs[bar:bar + bars], end] if bars else [start, end]
        sung = sum(sum(max(0.0, min(z, b) - max(y, a)) for a, b in vocals) >= 0.25 * (z - y)
                   for y, z in zip(lines, lines[1:]))
        return {"label": label, "start_sec": round(start, 3), "end_sec": round(end, 3),
                "start_bar": bar, "bar_count": bars, "bar_length": f"{bars}B" if bars else "",
                "stem_energy": {k: round(sum(v[bar:bar + bars]) / bars, 2)
                                for k, v in stems.items()} if stems and bars else None,
                "energy_1_to_10": energy, "energy_set": by_hand,
                "has_vocals": sung > 0 and sung >= VOCAL_SHARE * max(1, len(lines) - 1),
                "color": colors[label]}

    out = []
    if trim_a > 0:
        out.append(section("Trim", 0.0, downs[0], 0, 0, 1))
    for i, m in enumerate(rows):
        stop = rows[i + 1]["bar"] if i + 1 < len(rows) else n
        part = ts["bar_energy"][m["bar"]:stop] or [0]
        energy = m["energy"]
        energy = (max(1, min(10, int(energy))) if energy
                  else m["heard"] if m["heard"]
                  else max(1, min(10, round(1 + 9 * sum(part) / len(part)))))
        end = downs[stop] if stop < n else max(trim_b, downs[-1])
        start = downs[m["bar"]] if i or trim_a > 0 else 0.0
        out.append(section(m["label"], start, end, m["bar"], stop - m["bar"], energy,
                           bool(m["energy"])))
    if trim_b < ts["duration"] - 0.05:
        out.append(section("Trim", trim_b, ts["duration"], n, 0, 1))

    music = [s for s in out if s["label"] != "Trim"]
    length = sum(s["end_sec"] - s["start_sec"] for s in music) or 1
    sung = sum(b - a for a, b in vocals)
    intro = 0
    for s in music:
        if s["label"] != "Intro":
            break
        intro += s["bar_count"]
    mix_in, mix_out = mix_points(music, n)
    vocal_in, vocal_out = vocal_points(vocals, downs)
    return {
        "mix_in": {"bar": mix_in, "sec": downs[mix_in]},
        "mix_out": {"bar": mix_out, "sec": downs[mix_out]},
        "vocal_in": None if vocal_in is None else {"bar": vocal_in, "sec": downs[vocal_in]},
        "vocal_out": None if vocal_out is None else {"bar": vocal_out, "sec": downs[vocal_out]},
        "bpm": ts["bpm"], "steady": ts["steady"], "duration": ts["duration"],
        "downbeats": downs, "sections": out, "vocal_segments": vocals,
        "peak_energy": max((s["energy_1_to_10"] for s in music), default=1),
        "average_energy": round(sum(s["energy_1_to_10"] * (s["end_sec"] - s["start_sec"])
                                    for s in music) / length),
        "intro_bars": intro, "vocal_ratio": round(min(1.0, sung / length), 2),
        "vocal_tag": "Vocal" if sung / length >= 0.12 else "Inst",
    }


def track_shape(ts: dict, track: dict) -> dict:
    """A song's structure in short, for lists and for matching songs: its parts, how long
    its outro is, when the first drop comes, and in which bars somebody sings during a
    blend into it and out of it."""
    music = [s for s in track["sections"] if s["label"] != "Trim"]
    downs, stop = ts["downbeats"], max(ts["trim"][1], ts["downbeats"][-1])
    lines = [*downs, stop]

    def sung(first: int) -> str:
        return "".join("1" if sum(max(0.0, min(z, b) - max(y, a)) for a, b in ts["vocal_segments"]) >= 0.25 * (z - y)
                       else "0" for y, z in zip(lines[first:first + MIX_BARS], lines[first + 1:first + MIX_BARS + 1]))
    outro = 0
    for s in reversed(music):
        if s["label"] not in ("Outro", "Fade Out"):
            break
        outro += s["bar_count"]
    return {"outro": outro,
            "drop_sec": next((s["start_sec"] for s in music if _KIND_OF.get(s["label"], s["label"]) == "Drop"), None),
            "shape": json.dumps({
                "parts": [[s["label"], round(s["start_sec"], 1), round(s["end_sec"], 1), s["bar_count"]] for s in music],
                "in": sung(track["mix_in"]["bar"]), "out": sung(track["mix_out"]["bar"])})}


def track_mood(ts: dict | None, energy: int | None, bpm: float | None, camelot: str, vocal: str = "",
               genre: str = "", hint: str = "") -> str:
    """The mood from everything known: the analysis when there is one, or the energy
    comment, the genre and what the tag sources said."""
    if ts and mood_named(ts.get("mood") or ""):
        return ts["mood"]  # Gemini listened to the whole track
    sung, lift = (None if not vocal else 0.35 if vocal == "Vocal" else 0.05), 0.0
    if ts:
        try:
            t = build_sections(ts)
            sung = t["vocal_ratio"]
            calm = [s["energy_1_to_10"] for s in t["sections"] if s["label"] in ("Breakdown", "Break", "Buildup", "Vocal Break", "Verse")]
            lift = max(0, t["peak_energy"] - min(calm)) if calm else 0
        except (ValueError, KeyError, IndexError):
            pass
    return classify_mood(energy, bpm, sung, camelot or "", (ts or {}).get("sound"), genre, hint, lift)


MIX_BARS = 16


def mix_points(music: list[dict], n: int) -> tuple[int, int]:
    """The bars to start a 16-bar blend at: into this track, so that its first main
    part lands when the blend ends; and out of it, on the last phrase line that
    leaves 16 bars."""
    first = next((s["start_bar"] for s in music if s["label"] != "Intro"), 0)
    mix_in = max(0, first - MIX_BARS)
    outro = next((s for s in music if s["label"] in ("Outro", "Fade Out")), None)
    if outro and n - outro["start_bar"] >= MIX_BARS:
        return mix_in, outro["start_bar"]
    latest = max(0, n - MIX_BARS)
    home = [s["start_bar"] for s in music if s["start_bar"] <= latest]
    start = home[-1] if home else 0
    return mix_in, max(mix_in, start + (latest - start) // 8 * 8)


def vocal_points(vocals: list, downs: list[float]) -> tuple[int | None, int | None]:
    """The bar line the first voice comes in at, and the one where the last has gone:
    between them another singer would clash. A pickup or a tail of up to a beat
    belongs to the bar line it leads to or hangs over."""
    if not vocals:
        return None, None
    beat = (downs[-1] - downs[0]) / max(1, len(downs) - 1) / 4
    start = max((i for i, d in enumerate(downs) if d <= vocals[0][0] + beat), default=0)
    end = next((i for i, d in enumerate(downs) if d >= vocals[-1][1] - beat), None)
    return start, end


# ── cue points from sections ──

CUE_PRESETS = {"automatic": "Automatic", "mix_points": "Mix points",
               "vocal_sections": "Vocal sections"}
MAX_CUES = 8
# Points that are no section starts: {name: (in build_sections(), its colour)}.
_POINTS = {"Mix-In": ("mix_in", "Intro"), "Mix-Out": ("mix_out", "Outro"),
           "Vocal-In": ("vocal_in", "Vocal Break"), "Vocal-Out": ("vocal_out", "Vocal Break")}
_BIG = ("Buildup", "Drop", "Main Drop", "Chorus", "Breakdown", "Vocal Break")
# (section or point, which one, bars from its start), most important first.
_PRESET_RULES = {
    "mix_points": [("Mix-In", 1, 0), ("Mix-Out", 1, 0), ("Drop", 1, 0), ("Chorus", 1, 0),
                   ("Vocal-In", 1, 0), ("Vocal-Out", 1, 0), ("Breakdown", 1, 0), ("Buildup", 1, 0),
                   ("Mix-Out", 1, -16), ("Mix-Out", 1, -8), ("Drop", 2, 0), ("Intro", 1, 0),
                   ("Instrumental", 1, 0)],
    "vocal_sections": [("Intro", 1, 0), ("Verse", 1, 0), ("Chorus", 1, 0), ("Outro", 1, 0),
                       ("Pre-Chorus", 1, 0), ("Bridge", 1, 0), ("Vocal Break", 1, 0),
                       ("Verse", 2, 0), ("Chorus", 2, 0)],
}
_CUE_WEIGHT = {"Main Drop": 6, "Drop": 5, "Intro": 4.5, "Chorus": 4.5, "Outro": 4, "Breakdown": 3.5,
               "Vocal Break": 3.5, "Fade Out": 3, "Buildup": 3, "Verse": 2.5, "Bridge": 2,
               "Pre-Chorus": 2, "Solo": 2, "Groove": 2, "Instrumental": 2, "Post-Chorus": 1.5, "Break": 1.5}


def cue_name(label: str, offset: int) -> str:
    """"Drop", "Buildup + 8", "Groove - 2"."""
    return label if not offset else f"{label} {'+' if offset > 0 else '-'} {abs(offset)}"


def custom_cue_presets() -> dict[str, dict]:
    saved = load_config().get("cue_presets")
    if not isinstance(saved, dict):
        return {}
    return {name: {**p, "slots": [{**r, "section": section_label(r.get("section")) or r.get("section")}
                                  for r in p.get("slots", [])]} for name, p in saved.items()}


def _valid_rules(slots) -> list[dict]:
    out, used = [], set()
    for r in slots or []:
        slot, nth, offset = int(r.get("slot", 0)), int(r.get("nth", 1)), int(r.get("offset", 0))
        section = section_label(r.get("section"))
        if section not in SECTION_LABELS:
            raise ValueError(f"Not a section: {r.get('section')}")
        if not 1 <= slot <= MAX_CUES or slot in used or nth < 1 or abs(offset) > 128:
            raise ValueError(f"Not a valid rule for pad {slot}")
        used.add(slot)
        out.append({"slot": slot, "section": section, "nth": nth, "offset": offset})
    return sorted(out, key=lambda r: r["slot"])


def save_cue_preset(name: str, slots) -> dict[str, dict]:
    """Save (or, with slots None, delete) a custom cue preset."""
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:40]
    if not name or name.lower() in {*CUE_PRESETS, "custom"} or \
            name.lower() in {v.lower() for v in CUE_PRESETS.values()}:
        raise ValueError("Choose another name for the preset.")
    config = load_config()
    presets = dict(custom_cue_presets())
    presets.pop(name, None)
    if slots is not None:
        rules = _valid_rules(slots)
        if not rules:
            raise ValueError("A preset needs at least one pad.")
        presets[name] = {"slots": rules}  # newest last: "custom" means this one
    config["cue_presets"] = presets
    save_config(config)
    return presets


def resolve_cue_preset(preset: str | None) -> str:
    """A usable preset name ("custom" = the custom preset saved last)."""
    preset = preset or "automatic"
    if preset in CUE_PRESETS:
        return preset
    saved = custom_cue_presets()
    if preset == "custom":
        if not saved:
            raise ValueError("There is no custom cue preset yet. Learn one from tracks "
                             "you have cued yourself (--learn-cues).")
        return list(saved)[-1]
    if preset not in saved:
        raise ValueError(f"Unknown cue preset: {preset}")
    return preset


def generate_magic_cues(track: dict, preset: str = "automatic",
                        pin_to_slots: bool = True) -> list[dict]:
    """Up to 8 cues for a track from build_sections().

    Built-in presets fill the pads in track order. A custom preset puts each
    cue on its own pad, leaving a pad empty when the track lacks that section;
    with pin_to_slots False the cues move up in track order instead.
    """
    preset = resolve_cue_preset(preset)
    secs = [s for s in track["sections"] if s["label"] != "Trim"]
    downs = track["downbeats"]
    colors = section_colors()
    where = {}
    for s in secs:
        for kind in {s["label"], _KIND_OF.get(s["label"], s["label"])}:
            where[kind, sum(k == kind for k, _ in where) + 1] = s

    def cue(label, which, offset):
        if label in _POINTS:
            point, color = track[_POINTS[label][0]], colors[_POINTS[label][1]]
            start, name = (point or {}).get("bar"), label
        else:
            s = where.get((label, which))
            start, name, color = (s["start_bar"], s["label"], s["color"]) if s else (None, "", "")
        if start is None or not 0 <= start + offset < len(downs):
            return None
        bar = start + offset
        return {"slot": 0, "name": cue_name(name, offset), "section": name,
                "offset": offset, "bar": bar, "sec": downs[bar], "color": color}

    if preset in CUE_PRESETS:
        style = learned_style() if preset == "automatic" else []
        if preset == "automatic":
            # Where to mix comes first, then the big moments and the voice, then the
            # sections by weight and by how much the energy changes there.
            ranked = [(-20.0, 0, "Mix-In", 1), (-19.0, 0, "Mix-Out", 1),
                      (-5.4, 0, "Vocal-In", 1), (-4.2, 0, "Vocal-Out", 1)]
            nth: dict[str, int] = {}
            for i, s in enumerate(secs):
                label, kind = s["label"], _KIND_OF.get(s["label"], s["label"])
                nth[kind] = nth.get(kind, 0) + 1
                jump = abs(s["energy_1_to_10"] - secs[i - 1]["energy_1_to_10"]) if i else 0
                again = 2 if i and secs[i - 1]["label"] == label else 0  # chorus, chorus
                ranked.append((-(_CUE_WEIGHT[label] + 0.4 * jump - again), i, kind, nth[kind]))
            rules = [(label, which, 0) for _, _, label, which in sorted(ranked)]
        else:
            rules = _PRESET_RULES[preset]
        # On the first bar of a big moment, its own name says more than "Vocal-Out".
        big = {s["start_bar"] for s in secs if s["label"] in _BIG}
        cues: list[dict] = []
        for r in rules:
            c = cue(*r)
            if c and c["name"] in ("Vocal-In", "Vocal-Out") and c["bar"] in big:
                continue
            if c and len(cues) < MAX_CUES and all(c["bar"] != o["bar"] for o in cues):
                cues.append(c)
        pinned = bool(style)
        if style:  # your pads first; one this track has no place for gets what matters most here
            mine = {r["slot"]: cue(r["section"], r["nth"], r["offset"]) for r in style}
            bars = {c["bar"] for c in mine.values() if c}
            spare = iter([c for c in cues if c["bar"] not in bars])
            cues = [{**c, "slot": slot} for slot, own in sorted(mine.items()) if (c := own or next(spare, None))]
    else:
        cues = []
        for r in custom_cue_presets()[preset]["slots"]:
            c = cue(r["section"], r["nth"], r["offset"])
            if c:
                cues.append({**c, "slot": r["slot"]})
        pinned = pin_to_slots
    if not pinned:
        cues.sort(key=lambda c: c["bar"])
        for i, c in enumerate(cues, 1):
            c["slot"] = i
    return sorted(cues, key=lambda c: c["slot"])


def _manual_cues(track: dict, wanted: list[dict]) -> list[dict]:
    """Cues placed by hand in the preview: [{slot, bar}], named after the
    section they fall in."""
    out: dict[int, dict] = {}
    secs = [s for s in track["sections"] if s["label"] != "Trim"]
    for w in wanted:
        slot, bar = int(w["slot"]), int(w["bar"])
        if not 1 <= slot <= MAX_CUES or not 0 <= bar < len(track["downbeats"]):
            raise ValueError(f"Not a valid cue: pad {slot}, bar {bar}")
        s = ([x for x in secs if x["start_bar"] <= bar] or secs[:1] or [None])[-1]
        if s is None:
            continue
        offset, name = bar - s["start_bar"], w.get("name")
        point = _POINTS.get(re.sub(r" - \d+$", "", str(name or "")))
        if point and track[point[0]]:  # "Mix-Out - 8" keeps its name where it still fits
            label = re.sub(r" - \d+$", "", name)
            away = bar - track[point[0]]["bar"]
            if cue_name(label, away) == name:
                out[slot] = {"slot": slot, "name": name, "section": label, "offset": away, "bar": bar,
                             "sec": track["downbeats"][bar], "color": section_colors()[point[1]]}
                continue
        nxt = re.fullmatch(r"(.+) - (\d+)", str(name or ""))
        if nxt:  # a warning cue keeps its "Outro - 8" name while it still fits
            for x in secs:
                if x["label"] == nxt[1] and x["start_bar"] - bar == int(nxt[2]):
                    s, offset = x, -int(nxt[2])
                    break
        out[slot] = {"slot": slot, "name": cue_name(s["label"], offset), "section": s["label"],
                     "offset": offset, "bar": bar, "sec": track["downbeats"][bar],
                     "color": s["color"]}
    return [out[k] for k in sorted(out)]


# ── learning a preset from tracks the DJ cued ──

def learn_magic_cue_preset(source: str | Path, preset_name: str = "",
                           library_dir: str | Path | None = None) -> dict:
    """Find the pattern in cues the DJ set: for each pad, the section and bar
    offset it lands on most often. Saved as a custom preset. Only reads files.
    """
    files = resolve_cue_targets(source, library_dir or get_library_dir())
    cued = []
    for f in files:
        try:
            cues = [c for c in read_serato_cues(f) if c["slot"] <= MAX_CUES]
        except Exception as e:  # noqa: BLE001 — one odd file must not stop the rest
            print(f"  {C_YELLOW}{f.name}: {e}{C_RESET}")
            continue
        if cues:
            cued.append((f, cues))
    if not cued:
        raise ValueError("None of these tracks has Serato hot cues to learn from.")
    print(f"  Learning from {len(cued)} cued track(s) of {len(files)}")
    votes: dict[int, dict[tuple, int]] = {}
    seen: dict[int, int] = {}
    used = 0
    progress = _start_progress(len(cued), "Learning your cues")
    try:
        for i, (f, cues) in enumerate(cued, 1):
            progress.file = f.name
            progress.update(i - 1, f"Reading {f.name[:40]}")
            try:
                track = build_sections(analyze_tracksense(f))
            except ValueError as e:
                print(f"  {C_YELLOW}{f.name}: {e}{C_RESET}")
                continue
            used += 1
            _count_votes(votes, seen, [(c["slot"], _cue_rules_at(track, c["sec"])) for c in cues])
            progress.update(i)
    finally:
        _end_progress(progress)
        save_catalog_cache()
    slots, support = [], []
    for slot in sorted(votes):
        rule, n = _usual_place(votes[slot])
        if used >= 4 and n / seen[slot] < 0.25:
            print(f"  Pad {slot}: no clear pattern")
            continue
        slots.append({"slot": slot, "section": rule[0], "nth": rule[1], "offset": rule[2]})
        support.append({"slot": slot, "name": cue_name(rule[0], rule[2]), "nth": rule[1],
                        "tracks": n, "of": seen[slot]})
        print(f"  Pad {slot}: {cue_name(rule[0], rule[2])}"
              + (f" (number {rule[1]})" if rule[1] > 1 else "")
              + f"  {C_DIM}{n} of {seen[slot]} tracks{C_RESET}")
    if not slots:
        raise ValueError("No clear pattern found in these cues.")
    name = preset_name.strip() or f"Learned from {Path(str(source)).stem.replace('%%', ' ')}"[:40]
    save_cue_preset(name, slots)
    print(f"\n  {C_GREEN}Saved cue preset “{name}”{C_RESET}")
    _report("tracksense_preset", name=name, slots=slots, support=support, tracks=used)
    return {"name": name, "slots": slots, "support": support, "tracks": used}


def _count_votes(votes: dict, seen: dict, places: list) -> None:
    """Add one track's cues, [(pad, [rule, ...])], to the count per pad."""
    for slot, rules in places:
        seen[slot] = seen.get(slot, 0) + 1
        for rule in rules:
            v = votes.setdefault(slot, {})
            v[tuple(rule)] = v.get(tuple(rule), 0) + 1


def _usual_place(votes: dict) -> tuple[tuple, int]:
    """Ties go to the simplest rule: on the section's start, then nearest."""
    return min(votes.items(), key=lambda kv: (-kv[1], abs(kv[0][2]), kv[0][1]))


# ── the user's own style, learned while listening ──
#
# Where a track has cues the user set (or moved), Auto-Cue keeps them and notes which section
# each pad is on. Once enough tracks show a pattern, the automatic cues follow it.

STYLE_TRACKS = 5                # so many tracks, before it is a habit
_STYLE_PREFIX, _WROTE_PREFIX = "cue-style:", "cues-by-us:"
_style: dict = {"catalog": None, "rules": []}


def _sound_of(filepath: Path) -> str:
    return _tracksense_cached(filepath)[0].rpartition(":")[2]


def _places(cues: list[dict]) -> list[list]:
    return sorted([int(c["slot"]), round(float(c["sec"]), 1)] for c in cues)


def note_our_cues(filepath: Path, cues: list[dict]) -> None:
    catalog()[_WROTE_PREFIX + _sound_of(filepath)] = {"t": int(time.time()), "cues": _places(cues)}


def _set_by_user(filepath: Path, cues: list[dict]) -> bool:
    ours = catalog().get(_WROTE_PREFIX + _sound_of(filepath))
    if ours:
        return len(ours["cues"]) != len(cues) or any(
            a[0] != b[0] or abs(a[1] - b[1]) > 0.25 for a, b in zip(ours["cues"], _places(cues)))
    # Written before CrateMate kept count: then they have its names.
    names = "|".join(map(re.escape, [*_CUE_WEIGHT, *_POINTS]))
    return not all(re.fullmatch(rf"(?:{names})(?: [+-] \d+)?", c.get("name") or "") for c in cues)


def note_own_cues(filepath: Path, track: dict, cues: list[dict]) -> None:
    """Remember where the user set the cues of this track, if it was the user."""
    cues = [c for c in cues if c["slot"] <= MAX_CUES]
    if len(cues) < 2 or not _set_by_user(filepath, cues):
        return
    catalog()[_STYLE_PREFIX + _sound_of(filepath)] = {
        "t": int(time.time()), "places": [[c["slot"], _cue_rules_at(track, c["sec"])] for c in cues]}
    _style["catalog"] = None


def learned_style() -> list[dict]:
    """The user's own pads as rules like those of a cue preset; [] while there is no habit."""
    if _style["catalog"] is catalog():
        return _style["rules"]
    save_catalog_cache()
    rows = catalog().run("SELECT data FROM cache WHERE key>=? AND key<?", (_STYLE_PREFIX, _STYLE_PREFIX + "\uffff"))
    votes, seen, rules = {}, {}, []
    for (data,) in rows:
        _count_votes(votes, seen, json.loads(data).get("places") or [])
    if len(rows) >= STYLE_TRACKS:
        for slot in sorted(votes):
            rule, n = _usual_place(votes[slot])
            if n >= 3 and n >= 0.5 * seen[slot] and seen[slot] >= 0.4 * len(rows):
                rules.append({"slot": slot, "section": rule[0], "nth": rule[1], "offset": rule[2]})
    _style.update(catalog=catalog(), rules=rules if len(rules) > 1 else [])
    return _style["rules"]


def _own_first(files: list[Path]) -> list[Path]:
    """Tracks with cues first, so that the rest of the library gets the style they show."""
    def has(f: Path) -> bool:
        try:
            return bool(read_serato_cues(f))
        except Exception:  # noqa: BLE001 — its own turn says what is wrong
            return False
    return files if learned_style() or len(files) < STYLE_TRACKS else sorted(files, key=lambda f: not has(f))


def _cue_rules_at(track: dict, sec: float) -> list[tuple[str, int, int]]:
    """Ways to describe a position: (section, which one, bars from its start)."""
    downs = track["downbeats"]
    bar = min(range(len(downs)), key=lambda i: abs(downs[i] - sec))
    if abs(downs[bar] - sec) > 0.75 * (downs[1] - downs[0]):
        return []
    count: dict[str, int] = {}
    out = []
    for s in track["sections"]:
        if s["label"] == "Trim":
            continue
        kind = _KIND_OF.get(s["label"], s["label"])
        count[kind] = count.get(kind, 0) + 1
        start, end = s["start_bar"], s["start_bar"] + s["bar_count"]
        if start <= bar < end:
            out.append((kind, count[kind], bar - start))
        elif 0 < start - bar <= 32:
            out.append((kind, count[kind], bar - start))
            break
    exact = [r for r in out if r[2] == 0]
    return exact or out


# ── the tool ──

def tracksense_payload(filepath: Path, ts: dict, preset: str = "automatic",
                       pin_to_slots: bool = True, edit: dict | None = None) -> dict:
    """Everything the preview shows for one track. ``edit`` holds changes made
    there: {"sections": [{label, bar, energy?}] (empty: as detected), "cues": [{slot, bar, name?}]}."""
    edit = edit or {}
    if edit.get("sections") == []:  # back to what was heard
        ts = {**ts, "marks": ts.get("heard_marks", ts["marks"]), "heard_marks": None}
    track = build_sections(ts, edit.get("sections") or None)
    track["corrected"] = bool(edit.get("sections") or ts.get("heard_marks"))
    cues = (_manual_cues(track, edit["cues"]) if edit.get("cues") is not None
            else generate_magic_cues(track, preset, pin_to_slots))
    by_bar = {c["bar"]: c["slot"] for c in cues}
    for s in track["sections"]:
        s["cue_slot"] = by_bar.get(s["start_bar"]) if s["label"] != "Trim" else None
    track["lufs"] = ts.get("lufs")
    track["source"] = {HYBRID_VERSION: "hybrid", TRACKSENSE_VERSION: "models"}.get(ts.get("version"), "offline")
    track["model"] = ts.get("model", "")
    facts = _facts(Path(filepath), track, ts)
    return {"path": str(filepath), "file": Path(filepath).name, **track, "cues": cues,
            "mood": facts["mood"], "country": facts["country"], "genre": facts["genre"], "year": facts["year"],
            "can_cue": Path(filepath).suffix.lower() in SERATO_CUE_EXTENSIONS,
            "comment_preview": energy_comment(track),
            "serato_crates": [c.replace("%%", " › ") for c in
                              axis_crates_for(facts)]}


def _facts(filepath: Path, track: dict, ts: dict) -> dict:
    """What the crates go by: tags, where the artist is from, and the analysis."""
    try:
        mf = open_media(filepath)
        artist, title, genre, year = mf.artist or "", mf.title or "", mf.genre or "", mf.year or None
        bpm, camelot = mf.bpm, camelot_key(mf.initial_key)
    except Exception:  # noqa: BLE001 — no readable tags: only what was heard counts
        artist = title = genre = camelot = ""
        year = bpm = None
    bpm = float(bpm) if bpm else fold_bpm(track["bpm"], genre)
    camelot = camelot or ts.get("camelot") or ""
    mood = user_mood(filepath) or track_mood(ts, track["peak_energy"], bpm, camelot, track["vocal_tag"], genre,
                                             mood_hint(artist, title))
    return {"genre": genre, "country": split_country_genre(genre)[0] or artist_country(artist), "year": year,
            "energy": track["peak_energy"], "bpm": bpm, "mood": mood, "intro": track["intro_bars"],
            "vocal": track["vocal_tag"]}


def _bar_text(track: dict) -> str:
    return "  ".join(f"{s['label']} {s['bar_count']}B" for s in track["sections"]
                     if s["label"] != "Trim")


def _clock(sec: float) -> str:
    return f"{int(sec) // 60}:{int(sec) % 60:02d}"


def auto_cue(library_dir: str | Path, dry_run: bool = False, targets=None,
               preset: str = "automatic", pin_to_slots: bool = True,
               write_cues: bool = True, overwrite_cues: bool | None = None,
               write_comments: bool = True, serato_crates: bool = False,
               edits: dict | None = None, exclude=None, quiet: bool = False) -> dict:
    """Find song sections, then write Serato cues, an energy comment and
    (optionally) energy crates. ``targets``: folders, tracks or Serato crates;
    the whole library when empty. ``edits``: {path: edit}, see
    tracksense_payload. ``exclude``: paths to leave alone.
    ``quiet``: only say what changed. Returns what the summary reports."""
    import concurrent.futures
    library_dir = Path(library_dir)
    preset = resolve_cue_preset(preset)
    if overwrite_cues is None:
        overwrite_cues = bool(load_config().get("overwrite_existing_cues", False))
    if not check_ffmpeg():
        raise ValueError(f"FFmpeg not found. {ffmpeg_install_hint()}")
    if targets:
        files = list({_path_key(str(f)): f for t in targets
                      for f in resolve_cue_targets(t, library_dir)}.values())
    else:
        files = find_audio_files(library_dir)
    skip = {_path_key(str(p)) for p in exclude or ()}
    files = [f for f in files if _path_key(str(f)) not in skip]
    if not files:
        print("  No audio files found")
        return {"quick": {}, "tracks": 0, "failed": 0, "kept": 0, "cued": 0, "commented": 0, "crates": [],
                "crate_error": ""}
    if preset == "automatic" and write_cues and not overwrite_cues:
        files = _own_first(files)
    if not quiet:  # Autopilot's later steps go on with what the first one found out
        hybrid_reset()
    now = tracksense_status()
    mode, models, hybrid = now["using"], now["using"] == "models", now["using"] == "hybrid"
    def say(text: str) -> None:
        if not quiet:
            print(text)

    say(f"\n  Finding song sections in {len(files)} track(s)"
          f"  {C_DIM}· cue preset: {CUE_PRESETS.get(preset, preset)}"
          f" · {_LISTENS[mode]}{C_RESET}")
    if not hybrid:
        why = now["hybrid_off"]
        say(f"  {C_YELLOW}{why[0].upper() + why[1:]}: listening {_LISTENS[mode]}"
            f"{' (less accurate)' if mode == 'offline' else ''}{C_RESET}")
    if not quiet:
        _report("tracksense_mode", **now)
    if dry_run:
        print("  DRY RUN — no files will be changed\n")

    done = kept = failed = cued = commented = 0
    undo_actions: list[dict] = UndoLog("Auto-cue & energy")
    members: dict[str, list[Path]] = {}
    flow: dict[str, dict] = {}
    plan: list[dict] = []
    crate_error = ""
    workers = _listeners(mode)
    notes: dict[str, int] = {}
    stages: dict[int, str] = {}
    stop = threading.Event()

    def listen(j: int) -> dict:
        def tick(share: float, stage: str) -> None:
            core._hold()
            if stop.is_set():
                raise RuntimeError("cancelled")
            stages[j] = f"{stage}... {share:.0%}"
        ts = analyze_tracksense(files[j], tick=tick)
        return {**ts, "lufs": (measure_loudness(files[j]) or {}).get("lufs")}

    pool = concurrent.futures.ThreadPoolExecutor(workers)
    pending: dict[int, "concurrent.futures.Future"] = {}
    progress = _start_progress(len(files), "Finding sections")
    try:
        for i, f in enumerate(files):
            # A few tracks are analysed ahead, on other processor cores.
            for j in range(i, min(len(files), i + workers + (not models))):
                if j not in pending:
                    pending[j] = pool.submit(listen, j)
            progress.file = f.name
            progress.update(i, f"Listening to {f.name[:40]}")
            job = pending.pop(i)
            while True:  # keeps Cancel responsive during a long track
                try:
                    ts = job.result(timeout=0.3)
                    break
                except concurrent.futures.TimeoutError:
                    if job.done():
                        raise
                    progress.update(i, stages.get(i))
                except Exception as e:  # noqa: BLE001 — one bad file must not stop the run
                    ts = None
                    reason = str(e) or e.__class__.__name__
                    break
            if ts is None:
                failed += 1
                print(f"  {f.name}\n    {C_YELLOW}skipped: {reason}{C_RESET}")
                _report("tracksense_track", path=str(f), file=f.name, status="failed",
                        error=reason)
                progress.update(i + 1)
                continue
            status, error = "preview", ""
            if ts.get("note"):
                if ts["note"] not in notes:
                    print(f"  {C_YELLOW}{ts['note'][0].upper() + ts['note'][1:]}: quick analysis on this PC instead{C_RESET}")
                notes[ts["note"]] = notes.get(ts["note"], 0) + 1
            try:
                can_cue = f.suffix.lower() in SERATO_CUE_EXTENSIONS
                there = read_serato_cues(f) if can_cue else []
                own = bool(there)
                if own:
                    note_own_cues(f, build_sections(ts), there)
                track = tracksense_payload(f, ts, preset, pin_to_slots,
                                           (edits or {}).get(str(f)))
                track["has_cues"], track["can_cue"] = own, can_cue
                will = write_cues and can_cue and (overwrite_cues or not own)
                say(f"  {f.name}  {C_DIM}{track['bpm']:g} BPM · E{track['peak_energy']} · "
                      f"{track['vocal_tag']}{C_RESET}")
                say(f"    {_bar_text(track)}")
                if write_cues:
                    say("    cues: " + (", ".join(
                        f"{c['slot']} {c['name']} {_clock(c['sec'])}" for c in track["cues"])
                        if will else "kept — this track has cues of its own" if own
                        else f"not possible in {f.suffix[1:].upper()} files"))
                if write_comments:
                    say(f"    comment: {track['comment_preview']}")
                if not dry_run:
                    check_by_sound(f, ts)
                    status = "analyzed"
                    key = _tracksense_cached(f)[0]
                    marks = ((edits or {}).get(str(f)) or {}).get("sections")
                    action = save_sections(f, ts, marks) if marks is not None else None
                    if action:
                        undo_actions.append(action)
                        status = "written"
                    if write_cues and can_cue:
                        grid = (track["bpm"], track["downbeats"]) if track["steady"] else (None, None)
                        result, action = write_serato_cues(f, track["cues"], *grid,
                                                           overwrite=overwrite_cues)
                        if action:
                            undo_actions.append(action)
                            cued += 1
                            note_our_cues(f, track["cues"])
                            status = "written"
                        elif result == "kept":
                            status = "kept"
                    if write_comments:
                        action = write_energy_comment(f, track["comment_preview"])
                        if action:
                            undo_actions.append(action)
                            commented += 1
                            status = "written" if status == "analyzed" else status
                    if status == "written":
                        _remember_audio(f, key)  # new tags, same sound
                kept += bool(write_cues and own and not overwrite_cues)
                done += 1
                for c in track["serato_crates"]:
                    members.setdefault(c.replace(" › ", "%%"), []).append(f)
                flow[_path_key(str(f))] = {"energy": track["peak_energy"], "bpm": track["bpm"],
                                           "camelot": ts.get("camelot", "")}
            except Exception as e:  # noqa: BLE001 — e.g. the file is open in Serato
                status, error = "failed", str(e) or e.__class__.__name__
                track = {"path": str(f), "file": f.name}
                failed += 1
                print(f"    {C_RED}not changed: {error}{C_RESET}")
            if not quiet or error:
                _report("tracksense_track", **track, status=status, error=error)
            if (i + 1) % 25 == 0:
                save_catalog_cache()  # hours of work: never lose it to a crash
            progress.update(i + 1)
        if serato_crates and members:
            try:
                plan = export_serato_crates(members, library_dir, dry_run, undo_actions, flow)
            except (ValueError, OSError) as e:
                crate_error = str(e)
                print(f"\n  {C_RED}Serato crates not changed: {e}{C_RESET}")
            for c in plan:
                print(f"    {c['crate']}: {c['added']} track(s) "
                      f"{'to add' if dry_run else 'added'}, {c['total']} in total")
    finally:
        stop.set()
        pool.shutdown(wait=False, cancel_futures=True)
        _end_progress(progress)
        save_catalog_cache()
        if not dry_run:
            _save_undo("Auto-cue & energy", undo_actions)
    summary = {"quick": notes, "tracks": done, "failed": failed, "kept": kept, "cued": cued,
               "commented": commented, "crates": plan, "crate_error": crate_error}
    if quiet:
        return summary
    _report("tracksense_summary", dry_run=dry_run, **summary)
    if dry_run:
        print(f"\n  {done} track(s) ready, {kept} keep their own cues, {failed} skipped")
    else:
        print(f"\n  {C_GREEN}Cues written to {cued} track(s), comments to {commented}{C_RESET}"
              f", {kept} kept their own cues, {failed} skipped")
        if undo_actions:
            print(f"  {C_DIM}Undo with 'u' in the menu or --undo{C_RESET}")
    return summary

