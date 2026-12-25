"""From what the models hear (neural.py) to a track's bars, sections, energy and vocal
strip. Everything here is plain arithmetic on their output. The bars are there to put
sections and cues in the right place: tempo and key are Serato's to measure, so none is given out."""

import math

SR = 44100
FPS = 100                 # the resolution loudness is measured at
VOCAL_GATE_DB = -38       # quieter than this under the loudest moment: no vocal
SILENCE_DB = -60


def _rms(x, hop: int = SR // FPS):
    """Power per hundredth of a second of an int16 or float signal."""
    import numpy as np
    n = len(x) // hop
    scale = 32768.0 if x.dtype.kind == "i" else 1.0
    out = np.empty(n, np.float64)
    for a in range(0, n, 8192):  # in parts, to keep memory low
        part = x[a * hop:min(n, a + 8192) * hop].astype(np.float32) / scale
        out[a:a + 8192] = (part.reshape(-1, hop) ** 2).mean(axis=1)
    return out


def _voice_band(vocals):
    """The vocals stem without its lows: bass and kick that leak into it."""
    import numpy as np
    from scipy.signal import butter, sosfilt
    x = vocals.astype(np.float32) / (32768.0 if vocals.dtype.kind == "i" else 1.0)
    return sosfilt(butter(4, 200, "highpass", fs=SR, output="sos").astype(np.float32), x)


def _db(power):
    import numpy as np
    return 10 * np.log10(np.asarray(power) + 1e-12)


def _peaks(odds, fps: float, floor: float = 0.0):
    """Times of the clear peaks of a beat curve, between frames."""
    import numpy as np
    from scipy.ndimage import maximum_filter1d
    top = maximum_filter1d(odds, 7)
    idx = np.flatnonzero((odds == top) & (odds > floor))
    idx = idx[np.diff(idx, prepend=-9) > 1]
    k = np.clip(idx, 1, len(odds) - 2)
    a, b, c = odds[k - 1], odds[k], odds[k + 1]
    bend = a - 2 * b + c
    shift = np.where(bend < -1e-6, 0.5 * (a - c) / np.where(bend < -1e-6, bend, 1), 0)
    return (idx + np.clip(shift, -0.5, 0.5)) / fps


def _straight_line(beats):
    """The one tempo most beats agree on: (first, period, share that agree)."""
    import numpy as np
    gaps = np.diff(beats)
    p = float(np.median(gaps))
    best = (float(beats[0]), p, 0.0)
    # Start from a good stretch in several places; keep the best agreement.
    for s in np.linspace(0, max(0, len(beats) - 33), 9).astype(int):
        part = beats[s:s + 32]
        i = np.round(np.cumsum(np.append(0, np.round(np.diff(part) / p))))
        if len(np.unique(i)) < 8:
            continue
        per, first = np.polyfit(i, part, 1)
        for tol in (0.07, 0.05, 0.04, 0.035):
            i = np.round((beats - first) / per)
            ok = np.abs(beats - first - i * per) < tol
            if ok.sum() < 16 or len(np.unique(i[ok])) < 8:
                break
            per, first = np.polyfit(i[ok], beats[ok], 1)
        i = np.round((beats - first) / per)
        share = float((np.abs(beats - first - i * per) < 0.035).mean())
        if share > best[2]:
            best = (float(first), float(per), share)
    return best


def _even_out(period: float, slack: float) -> float:
    """The length of a beat, exactly even where it is that already within ``slack`` BPM:
    music made on a computer runs that way, and bars counted with it don't drift."""
    pace = round(120 / period) / 2
    return 60 / pace if abs(60 / period - pace) < slack else period


def _off_line(t, first: float, period: float):
    import numpy as np
    return np.abs(t - first - np.round((t - first) / period) * period)


def _pieces(beats, least: int = 24) -> list[list[float]]:
    """[first, period, start, end] of each stretch whose beats lie on a line of its own."""
    import numpy as np
    usual = float(np.median(np.diff(beats)))
    found, s = [], 0
    while s < len(beats) - least:
        part = beats[s:s + least]
        i = np.cumsum(np.append(0, np.round(np.diff(part) / usual)))
        if len(np.unique(i)) < least * 0.6:
            s += 4
            continue
        per, first = np.polyfit(i, part, 1)
        ok = _off_line(part, first, per) < 0.03
        if ok.mean() < 0.85 or abs(per / usual - 1) > 0.08:
            s += 2
            continue
        per, first = np.polyfit(np.round((part - first) / per)[ok], part[ok], 1)
        e = s + least
        while e < len(beats) and (_off_line(beats[e:e + 12], first, per) < 0.04).mean() >= 0.5:
            e = min(len(beats), e + 4)
            part = beats[s:e]
            ok = _off_line(part, first, per) < 0.04
            per, first = np.polyfit(np.round((part - first) / per)[ok], part[ok], 1)
        while e < len(beats) and _off_line(beats[e], first, per) < 0.04:
            e += 1  # up to the very cut
        on = np.flatnonzero(_off_line(beats[s:e], first, per) < 0.04) + s
        found.append([float(first), float(per), float(beats[on[0]]), float(beats[on[-1]])])
        s = int(on[-1]) + 1
    out: list[list[float]] = []
    for q in found:  # a short disturbance doesn't end a stretch
        if out and max(_off_line(np.array(q[2:]), *out[-1][:2])) < 0.045:
            out[-1][3] = q[3]
        else:
            out.append(q)
    return out


def _spliced_grid(beats, mix, duration: float, rate: int):
    """(beats, length of a beat) of a track with one tempo whose beats were moved here and there, by an
    edit or an effect: every stretch gets its own exact grid. None when the tempo itself
    moves, as when people play."""
    import numpy as np
    parts = _pieces(beats)
    long = [q for q in parts if q[3] - q[2] >= 20]
    if not long or sum(q[3] - q[2] for q in parts) < 0.6 * (beats[-1] - beats[0]):
        return None
    period = float(np.average([q[1] for q in long], weights=[q[3] - q[2] for q in long]))
    period = _even_out(period, 0.12)
    if any(abs(q[1] / period - 1) * (q[3] - q[2]) / 2 > 0.04 for q in long):
        return None  # the shared tempo would run away from the music
    out: list[float] = []
    for q in parts:
        mine = beats[(beats >= q[2]) & (beats <= q[3])]
        middle = (q[2] + q[3]) / 2
        first = middle + float(np.median((mine - middle + period / 2) % period - period / 2))
        first = _on_the_hits(mix, rate, first, period, q[2] - 0.05, q[3] + 0.05)
        t = first + period * np.arange(math.ceil((q[2] - first) / period - 0.2),
                                       math.floor((q[3] - first) / period + 0.2) + 1)
        if not out:
            t = np.concatenate([np.arange(t[0] - period, -0.03, -period)[::-1], t])
        elif t[0] - out[-1] < 0.6 * period:
            t = t[1:]
        else:  # the few beats between two stretches
            gap = t[0] - out[-1]
            n = max(1, round(gap / period))
            out += [out[-1] + gap * i / n for i in range(1, n)]
        out += list(t)
    out += list(np.arange(out[-1] + period, duration, period))
    return np.maximum(np.asarray(out), 0.0), period


def _on_the_hits(mix, rate: int, first: float, period: float, start: float = 0.0, end: float = 1e9) -> float:
    """``first`` moved to where the hits really start. The beat curve has 20 ms steps;
    the sound itself says it exactly."""
    import numpy as np
    hop = 128 * rate // SR
    x = mix[max(0, int(start * rate)):max(0, int(min(end, len(mix) / rate) * rate))]
    x = x.astype(np.float32) / (32768.0 if mix.dtype.kind == "i" else 1.0)
    n = len(x) // hop
    if n < 100:
        return first
    level = np.log10((np.diff(x[:n * hop], prepend=0).reshape(n, hop) ** 2).mean(axis=1) + 1e-7)
    jump = np.maximum(np.diff(level, prepend=level[0]), 0)
    at = (np.arange(n) + 0.5) * hop / rate + max(0, int(start * rate)) / rate
    phase = (at - first + period / 2) % period - period / 2
    near = np.abs(phase) < 0.04
    bins = np.round((phase[near] + 0.04) / 0.002).astype(int)
    curve = np.bincount(bins, jump[near], 41) / np.maximum(np.bincount(bins, minlength=41), 1)
    curve = np.convolve(curve, [0.25, 0.5, 0.25], "same")
    if curve.max() > 2.5 * np.median(curve):
        first += (int(np.argmax(curve)) * 0.002 - 0.04)
    return first


def beat_grid(beat_odds, mix, duration: float, rate: int = SR):
    """(beat times, length of a beat, steady). A steady track gets one exact grid, like the
    grids DJ software uses; a drifting one keeps its beats as heard."""
    import numpy as np
    beats = _peaks(beat_odds, 50)
    if len(beats) < 32:
        raise ValueError("no steady beat found")
    first, period, share = _straight_line(beats)
    if share < 0.8:
        spliced = _spliced_grid(beats, mix, duration, rate)
        if spliced:
            return *spliced, False
        # Fill the holes, so that bars can be counted.
        gap = float(np.median(np.diff(beats)))
        full = [beats[0]]
        for b in beats[1:]:
            step = b - full[-1]
            k = max(1, round(step / gap)) if step < gap * 24 else 1
            if step < gap * 0.6:
                continue
            full += [full[-1] + step * j / k for j in range(1, k + 1)]
        return np.asarray(full), gap, False
    even = _even_out(period, 1.2 / float(beats[-1] - beats[0]))
    if even != period:
        middle = first + period * round((beats.mean() - first) / period)
        period = even
        first = middle - period * round((middle - first) / period)
    first = _on_the_hits(mix, rate, first, period)
    first = first % period
    if period - first < 0.03:
        first -= period
    return np.maximum(np.arange(first, duration, period), 0.0), period, True


def at_tempo(beat_odds, down_odds, tempo: float):
    """The beat odds without the beats that aren't on the count of ``tempo``, which Serato wrote
    into the file: the model sometimes counts half beats too. As they were when the music
    doesn't follow that tempo."""
    import numpy as np
    peaks = _peaks(beat_odds, 50)
    if not 30 <= tempo <= 300 or len(peaks) < 32:
        return beat_odds
    # The exact tempo, as the tag is often rounded. Counted in quarters, so half beats don't matter.
    long = max(float(peaks[-1] - peaks[0]), 1.0)
    paces = np.arange(tempo - 0.6, tempo + 0.6, 1.5 / long)
    turns = np.exp(-8j * np.pi * np.outer(paces / 60, peaks)).mean(axis=1)
    best = int(np.abs(turns).argmax())
    period = 60 / paces[best]
    first = -np.angle(turns[best]) / (8 * np.pi) * period
    heard = beat_odds > -999
    choices = []
    for quarter in range(4):
        grid = np.arange((first + quarter * period / 4) % period, len(beat_odds) / 50, period)
        at = np.minimum(np.round(grid * 50).astype(int), len(beat_odds) - 1)
        grid, at = grid[heard[at]], at[heard[at]]
        if len(grid) < 16:
            return beat_odds
        there = np.abs(grid[:, None] - peaks[None]).min(axis=1) < 0.04
        choices.append((round(float(there.mean()), 1), float(np.percentile(down_odds[at], 80)), quarter))
    share, _, quarter = max(choices)
    off = (peaks - first - quarter * period / 4) / period
    on = np.abs(off - np.round(off)) * period <= 0.045
    # Parts without drums have few beats. Then those there are must keep to the tempo.
    if share < 0.7 and (share < 0.4 or abs(turns[best]) < 0.7
                        or abs(np.median(np.diff(peaks[on])) / period - 1) > 0.1):
        return beat_odds
    out = beat_odds.copy()
    for p in peaks[~on]:
        i = round(float(p) * 50)
        near = slice(max(i - 3, 0), i + 4)
        out[near] = np.minimum(out[near], -8)
    return out


def quick_grid(beat_odds, down_odds, spans, mix, duration: float, rate: int = SR):
    """(beat times, length of a beat, indexes of bar starts) from a few stretches of a song, or None
    unless they leave no doubt: nearly all beats lie on one line, at least four stretches
    full of beats say the same beat is the first of the bar, or all six do, and none says another."""
    import numpy as np
    peaks = _peaks(beat_odds, 50)
    if len(peaks) < 32:
        return None
    first, period, share = _straight_line(peaks)
    if share < 0.9:
        return None
    ones, sure, clear = set(), 0, 0
    for lo, hi in spans:
        here = peaks[(peaks >= lo / 50) & (peaks < hi / 50)]
        i = np.round((here - first) / period)
        full = (np.abs(here - first - i * period) < 0.035).sum() >= 0.7 * (hi - lo) / 50 / period
        i = np.arange(np.ceil((lo / 50 + 0.1 - first) / period), np.floor((hi / 50 - 0.1 - first) / period) + 1).astype(int)
        f = np.clip(np.round((first + i * period) * 50).astype(int), 2, len(down_odds) - 3)
        odds = np.clip(np.stack([down_odds[f + d] for d in (-2, -1, 0, 1, 2)]).max(axis=0), -8, 8)
        score = np.array([odds[i % 4 == c].mean() for c in range(4)])
        if np.sort(score)[-1] - np.sort(score)[-2] < 1.5:
            continue  # a quiet part, say
        ones.add(int(score.argmax()))
        sure, clear = sure + full, clear + 1
        if len(ones) > 1:
            return None
    if sure < 4 and clear < max(6, len(spans)):
        return None
    beats, exact, steady = beat_grid(beat_odds, mix, duration, rate)
    if not steady:
        return None
    return beats, exact, np.flatnonzero(np.round((beats - first) / period).astype(int) % 4 == ones.pop())


def bar_starts(beats, down_odds):
    """Indexes of the beats that start a bar: the best path through a count of
    four, which may skip (an extra half bar) only on strong evidence: more of it where
    the beats are machine-made, but hardly any where such a track was cut."""
    import numpy as np
    gaps = np.diff(beats)
    usual = np.median(gaps)
    even = np.abs(gaps / usual - 1) < 0.02
    needs = np.full(len(beats), 9.0)
    if even.mean() > 0.9:
        needs[:] = 20.0
        cut = np.flatnonzero(~even) + 1
        needs[cut] = 2.0
        needs[np.minimum(cut + 1, len(beats) - 1)] = 2.0
    f = np.clip(np.round(beats * 50).astype(int), 0, len(down_odds) - 1)
    around = np.stack([down_odds[np.clip(f + d, 0, len(down_odds) - 1)] for d in (-2, -1, 0, 1, 2)])
    p = 1 / (1 + np.exp(-np.clip(around.max(axis=0), -8, 8)))
    p = np.clip(p, 0.02, 0.98)
    yes, no = np.log(p), np.log(1 - p)
    n = len(beats)
    score = np.where(np.arange(4) == 0, yes[0], no[0]).astype(float)
    back = np.zeros((n, 4), int)
    for i in range(1, n):
        come = np.roll(score, 1)          # beat 4 -> beat 1 -> beat 2 ...
        jump = int(np.argmax(score))
        skip = come < score[jump] - needs[i]
        back[i] = np.where(skip, jump, (np.arange(4) - 1) % 4)
        score = np.where(skip, score[jump] - needs[i], come) + np.where(np.arange(4) == 0, yes[i], no[i])
    s = int(np.argmax(score))
    count = np.zeros(n, int)
    for i in range(n - 1, -1, -1):
        count[i] = s
        s = back[i, s]
    downs = np.flatnonzero(count == 0)
    keep = [int(downs[0])] if len(downs) else []
    for d in downs[1:]:
        if d - keep[-1] >= 2:
            keep.append(int(d))
    return np.asarray(keep, int)


def measure(stems, downbeats, end: float):
    """What each bar holds: loudness per stem, on a scale where 0 dB is the
    track's loudest passage; drum hits; and how much of it is sung."""
    import numpy as np
    from scipy.ndimage import maximum_filter1d, minimum_filter1d, uniform_filter1d
    power = np.stack([*(_rms(s) for s in stems[:3]), _rms(_voice_band(stems[3]))])
    n = power.shape[1]
    edge = np.clip(np.round(np.append(downbeats, end) * FPS).astype(int), 0, n)
    edge = np.maximum.accumulate(edge)

    def per(row):
        total = np.concatenate([[0], np.cumsum(row)])
        return (total[edge[1:]] - total[edge[:-1]]) / np.maximum(np.diff(edge), 1)

    smooth = uniform_filter1d(power, 20, axis=1)
    peak = float(smooth.sum(axis=0).max()) + 1e-12
    voice = smooth[3]
    # Sung: above the gate, and not just a trace of the other instruments.
    rest = uniform_filter1d(power[:3].sum(axis=0), 100)
    long_voice = uniform_filter1d(power[3], 100)
    sung = (voice > peak * 10 ** (VOCAL_GATE_DB / 10)) & (long_voice > rest * 10 ** (-17 / 10))
    sung = minimum_filter1d(maximum_filter1d(sung.astype(np.uint8), 81), 81)  # breaths
    sung = maximum_filter1d(minimum_filter1d(sung, 41), 41).astype(bool)      # blips
    hits = np.maximum(np.diff(np.log10(uniform_filter1d(power[0], 3) + peak * 1e-4), prepend=-9), 0)
    hits[0] = 0
    bars = {name: _db(per(power[i]) / peak) for i, name in
            enumerate(("drums", "bass", "other", "vocals"))}
    bars["low"] = _db((per(power[0]) + per(power[1])) / peak)
    bars["all"] = _db(per(power.sum(axis=0)) / peak)
    bars["hits"] = per(hits)
    bars["sung"] = per(sung.astype(float))
    return bars, sung


def _notes(x, edges, parts: int = 8):
    """The notes in each eighth of a bar, as 12 loudnesses: bars x parts x 12."""
    import numpy as np
    from scipy import fft
    n = len(x) // 4
    x = x[:n * 4].reshape(n, 4).mean(axis=1).astype(np.float32)  # 11 kHz is enough for notes
    sr, size = SR / 4, 4096
    freqs = np.arange(size // 2 + 1) * sr / size
    use = (freqs > 80) & (freqs < 2000)
    pitch = np.round(12 * np.log2(freqs[use] / 440) + 69).astype(int) % 12
    to_note = (pitch[None] == np.arange(12)[:, None]).astype(np.float32)
    at = np.concatenate([a + (b - a) * (np.arange(parts) + 0.5) / parts for a, b in zip(edges, edges[1:])])
    start = np.clip((at * sr).astype(int) - size // 2, 0, max(0, n - size))
    window = np.hanning(size).astype(np.float32)
    out = np.zeros((len(at), 12), np.float32)
    if n < size:
        return out.reshape(-1, parts, 12)
    for a in range(0, len(at), 256):  # in parts, to keep memory low
        frames = x[start[a:a + 256, None] + np.arange(size)] * window
        out[a:a + 256] = np.sqrt(np.abs(fft.rfft(frames, axis=1))[:, use]) @ to_note.T
    return out.reshape(-1, parts, 12)


# How long a repeat must be, and how much more alike than the song is anyway.
REPEAT_BARS, REPEAT_FLOOR, REPEAT_SPAN = 6, 0.25, 0.3
REPEAT_NAMES, REPEAT_CUTS = 0.5, 1.0   # how much the repeats weigh against the bar itself


def repeats(stems, downbeats, end: float):
    """How surely bar j is bar i again, 0-1: the same melody and chords, for six
    bars in a row. A song's second verse and chorus say what the first ones are."""
    import numpy as np
    n = len(downbeats)
    edges = np.append(downbeats, end)
    parts = []
    for x in (stems[3], stems[1].astype(np.int32) + stems[2]):
        notes = _notes(x, edges)
        loud = np.linalg.norm(notes, axis=2, keepdims=True)
        notes = notes - notes.mean(axis=2, keepdims=True)
        notes = notes / (np.linalg.norm(notes, axis=2, keepdims=True) + 1e-6)
        notes = notes * np.minimum(1, loud / (np.percentile(loud, 75) + 1e-6))
        parts.append(notes.reshape(n, -1))
    v = np.concatenate(parts, axis=1)
    v = v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-6)
    same = v @ v.T
    run = np.zeros((n, n))
    size = REPEAT_BARS
    for k in range(size, n):           # along each diagonal: k bars apart
        d = np.diagonal(same, k)
        if len(d) < size:
            break
        total = np.concatenate([[0], np.cumsum(d)])
        means = (total[size:] - total[:-size]) / size
        best = np.full(len(d), -1.0)
        for o in range(size):          # the best stretch of six that holds this bar
            best[o:o + len(means)] = np.maximum(best[o:o + len(means)], means)
        i = np.arange(len(d))
        run[i, i + k] = run[i + k, i] = best
    apart = run[np.triu_indices(n, size)]
    if not len(apart):
        return run
    base = float(np.median(apart))
    return np.clip((run - base - REPEAT_FLOOR) / REPEAT_SPAN, 0, 1)


def _shared(row, again, weight: float):
    """Each bar's value, averaged with those of the bars it repeats."""
    import numpy as np
    row = np.atleast_2d(row)
    power = again ** 2
    total = power.sum(axis=1)
    others = row @ power.T / np.maximum(total, 1e-9)
    w = weight * np.minimum(1, total)
    return row * (1 - w) + others * w


def _scaled(db, top: float, depth: float):
    import numpy as np
    return np.clip(1 + (db - top) / depth, 0, 1)


def _shift(row, width: int):
    """How much a row changes at each bar line: the bars after, less those before."""
    import numpy as np
    row = np.atleast_2d(row)
    n = row.shape[1]
    total = np.concatenate([np.zeros((len(row), 1)), np.cumsum(row, axis=1)], axis=1)
    out = np.zeros((len(row), n))
    for i in range(1, n):
        w = min(width, i, n - i)
        out[:, i] = (total[:, i + w] - 2 * total[:, i] + total[:, i - w]) / w
    return out


SOFT = 0.12   # score of a turn that splits an overlong stretch


def boundaries(cut, labels, bars: dict, downbeats, longest: int = 32, again=None) -> list[int]:
    """The bars where a new section starts, always at a bar line. A stretch of
    ``longest`` bars or more is split at its clearest turn, even a soft one."""
    import numpy as np
    n = len(downbeats)
    gap = float(np.median(np.diff(downbeats)))
    reach = max(1, int(gap * FPS / 2))
    at = np.round(np.asarray(downbeats) * FPS).astype(int)
    heard = np.array([cut[max(0, a - reach):a + reach + 1].max(initial=0) for a in at])
    if again is not None:
        # A change heard in one round of the song is a change in the others too.
        heard = np.maximum(heard, _shared(heard, again, REPEAT_CUTS)[0])
    levels = np.stack([_scaled(bars[k], np.percentile(bars[k], 95), 24)
                       for k in ("drums", "bass", "other")] + [bars["sung"]])
    change = np.abs(_shift(levels, 4)).sum(axis=0)
    turn = np.abs(_shift(labels, 4)).sum(axis=0) / 2
    score = heard + 0.16 * change + 0.12 * turn
    # Sections last 8 or 16 bars far more often than not: of two bar lines that
    # are about as likely, take the one in step with the clear boundaries.
    strong = np.flatnonzero(heard > 0.25)
    if len(strong) > 2:
        fit = np.bincount(strong % 4, minlength=4) / len(strong)
        score = score * (0.8 + 0.4 * fit[np.arange(n) % 4])
    cuts = [0]
    for i in np.argsort(-score, kind="stable"):
        i = int(i)
        if score[i] < 0.2:
            break
        if heard[i] < 0.03 and change[i] < 1.0:
            continue
        room = 4 if heard[i] < 0.5 else 2
        if room <= i <= n - 2 and all(abs(i - c) >= room for c in cuts):
            cuts.append(i)
    while True:
        edges = sorted(cuts) + [n]
        soft = [i for a, b in zip(edges, edges[1:]) if b - a >= longest
                for i in range(a + 8, b - 7) if score[i] >= SOFT]
        if not soft:
            return align_to_phrases(edges[:-1], n, heard)
        cuts.append(max(soft, key=lambda i: score[i]))


def align_to_phrases(cuts: list[int], n: int, heard) -> list[int]:
    """Move a boundary by one bar where that makes the sections around it whole
    phrases (4, 8, 16 bars). ``heard``: how sure the model is of a boundary at
    each bar; one it is sure of stays, so a real 9-bar section stays 9 bars."""
    def odd(length: int, edge: bool) -> float:
        cost = 0.0 if length % 8 == 0 else 0.1 if length % 4 == 0 else 1.0
        return cost / 2 if edge else cost  # intros and outros are cut anywhere

    best = {cuts[0]: (0.0, [cuts[0]])}
    for k, c in enumerate(cuts[1:], 1):
        step = {}
        for at in (c, c - 1, c + 1):
            if at >= n - 1:
                continue
            move = 0.0 if at == c else 0.6 + 6 * max(0.0, float(heard[c] - heard[at]))
            options = [(cost + move + odd(at - a, k == 1), path) for a, (cost, path) in best.items()
                       if at - a >= 2]
            if options:
                cost, path = min(options, key=lambda o: o[0])
                step[at] = (cost, [*path, at])
        best = step or best
    return min(best.values(), key=lambda o: o[0] + odd(n - o[1][-1], True))[1]


def riser_start(bars: dict, a: int, b: int, low_top: float) -> int | None:
    """Where a build-up starts within the quiet bars a..b before a drop: hits
    and tones rise while the bass stays away. None when nothing builds."""
    import numpy as np
    best, found = 0.0, None
    for size in (4, 8, 16):
        s = b - size
        if s < a or (s > a and s - a < 4):
            continue
        def slope(v, end=b):
            t = np.linspace(-1, 1, end - s)
            return float((v[s:end] * t).sum() / (t * t).sum())
        busy = bars["hits"] / (np.percentile(bars["hits"], 90) + 1e-9)
        notes = _scaled(bars["other"], np.percentile(bars["other"], 95), 24)
        hits, tone = slope(busy), slope(notes)
        if size > 4 and max(slope(busy, s + size // 2), slope(notes, s + size // 2)) < 0.01:
            continue  # nothing rises in the first half: it starts later
        bass = float(np.mean(bars["bass"][s:b]))
        rise = 0.7 * max(hits, -0.5) + max(tone, -0.5)
        if bass < low_top - 6 and rise > 0.12 and rise * size ** 0.25 > best:
            best, found = rise * size ** 0.25, s
    return found


POP = {"intro": "Intro", "outro": "Outro", "break": "Breakdown", "bridge": "Bridge",
       "inst": "Instrumental", "solo": "Instrumental", "verse": "Verse", "chorus": "Chorus"}
# "buildup" and "cooldown" there mean the groove before the first drop and
# after the last one, not a riser.
CLUB = {"altintro": "Intro", "intro": "Intro", "altoutro": "Outro", "outro": "Outro",
        "breakdown": "Breakdown", "buildup": "Groove", "cooldown": "Groove", "drop": "Drop",
        "bridge": "Breakdown"}


def name_sections(cuts: list[int], pop, club, is_club: float, bars: dict) -> list[dict]:
    """[{label, bar}] for each section, from the models' odds per bar and from
    what the stems do. ``pop`` / ``club``: {label: odds per bar}."""
    import numpy as np
    n = len(bars["low"])
    low, sung = bars["low"], bars["sung"]
    p35, p70 = np.percentile(low, 35), np.percentile(low, 70)
    top = np.percentile(low, 95)
    # Percentiles say little when the drums and bass never change much.
    quiet, loud = min(p35, top - 5), max(min(p70, top - 1), top - 3.5)
    segs = [{"a": a, "b": b} for a, b in zip(cuts, [*cuts[1:], n])]
    club_like = is_club >= 0.5

    def fill(s):
        a, b = s["a"], s["b"]
        mean = lambda row: float(np.mean(row[a:b]))  # noqa: E731
        s.update(low=float(_db((10 ** (low[a:b] / 10)).mean())), sung=mean(sung), bars=b - a,
                 bass=float(_db((10 ** (bars["bass"][a:b] / 10)).mean())),
                 drums=float(_db((10 ** (bars["drums"][a:b] / 10)).mean())),
                 all=float(_db((10 ** (bars["all"][a:b] / 10)).mean())),
                 pop={k: mean(v) for k, v in pop.items()},
                 club={k: mean(v) for k, v in club.items()})
        odds: dict = {}
        for table, names in ((s["club"], CLUB),) if club_like else ((s["pop"], POP),):
            for k, label in names.items():
                odds[label] = odds.get(label, 0) + table.get(k, 0)
        s["odds"] = odds
        s["label"] = max(odds, key=odds.get)
        return s

    for s in segs:
        fill(s)

    main = "Drop" if club_like else "Chorus"
    if club_like:
        _name_club(segs, quiet, loud, top)
    else:
        _name_pop(segs, quiet, loud, top)

    # A riser at the end of the quiet part before a drop is its own section.
    out: list[dict] = []
    for i, s in enumerate(segs):
        nxt = segs[i + 1] if i + 1 < len(segs) else None
        before_main = nxt is not None and nxt["low"] > s["low"] + 3 and (
            nxt["label"] in ("Drop", main)
            or club_like and nxt["label"] == "Groove" and nxt["low"] >= loud)
        if before_main and s["label"] in ("Breakdown", "Break", "Groove", "Instrumental", "Bridge") \
                and (club_like or s["sung"] < 0.5):
            r = riser_start(bars, s["a"], s["b"], top)
            if r == s["a"] and i and s["bars"] <= 16:
                s["label"] = "Buildup"
            elif r is not None and r > s["a"]:
                out.append(s)
                s = {**s, "a": r, "label": "Buildup"}
        out.append(s)
    # What drops after a build-up or a gap is the drop, whatever its name was.
    for i, s in enumerate(out[1:], 1):
        if s["low"] >= loud and out[i - 1]["label"] in ("Buildup", "Break") and \
                (s["label"] == "Groove" or club_like and s["label"] not in ("Outro", "Drop")
                 or s["label"] == "Instrumental" and is_club > 0.2):
            s["label"] = "Drop"
    return [{"label": s["label"], "bar": int(s["a"])} for s in out]


def _name_club(segs: list[dict], quiet: float, loud: float, top: float) -> None:
    last_drop = max((i for i, s in enumerate(segs) if s["label"] == "Drop"), default=-1)
    first_drop = next((i for i, s in enumerate(segs) if s["label"] == "Drop"), len(segs))
    for i, s in enumerate(segs):
        odds, label = s["odds"], s["label"]
        if label == "Intro" and i and any(x["label"] != "Intro" for x in segs[:i]):
            label = "Groove" if s["low"] > quiet else "Breakdown"
        if label == "Outro" and i < last_drop:
            label = "Groove" if s["low"] > quiet else "Breakdown"
        if label in ("Drop", "Groove") and s["low"] < quiet - 2:
            label = "Breakdown"
        if i == 0 and len(segs) > 1 and label != "Drop" and first_drop > 0:
            label = "Intro"
        if label == "Drop" and s["low"] < loud - 3:
            label = "Groove"
        # The kick alone is no drop when the real ones have a bass line.
        if label == "Drop" and s["bass"] < max(x["bass"] for x in segs if x["label"] == "Drop") - 20:
            label = "Groove"
        if i == len(segs) - 1 and len(segs) > 2 and label in ("Groove", "Breakdown"):
            label = "Outro"
        if label == "Breakdown" and s["bars"] <= 4 and 0 < i < len(segs) - 1:
            label = "Break"
        if label == "Drop" and s["sung"] > 0.6 and s["pop"].get("chorus", 0) > 0.6 \
                and odds["Drop"] < 0.6:
            label = "Chorus"
        elif label in ("Groove", "Breakdown") and s["sung"] >= 0.5 and \
                max(s["pop"].get("verse", 0), s["pop"].get("chorus", 0)) > 0.6 and \
                odds[label] < 0.7:
            label = "Verse" if s["pop"].get("verse", 0) >= s["pop"].get("chorus", 0) else "Chorus"
        s["label"] = label


def _verse_or_chorus(segs: list[dict]) -> None:
    """The model leans to "verse" in some songs and to "chorus" in others. Within one
    song the two lie well apart, so the middle between them decides."""
    import numpy as np
    sung = [s for s in segs if s["sung"] > 0.2 and s["label"] in ("Verse", "Chorus")]
    lean = [float(np.log((s["odds"]["Chorus"] + 0.02) / (s["odds"]["Verse"] + 0.02))) for s in sung]
    if len(lean) < 3 or max(lean) - min(lean) < 1.2:
        return
    middle = float(np.clip(0.8 * (max(lean) + min(lean)) / 2, -1.2, 1.2))
    for s, x in zip(sung, lean):
        s["label"] = "Chorus" if x > middle else "Verse"


def _name_pop(segs: list[dict], quiet: float, loud: float, top: float) -> None:
    _verse_or_chorus(segs)
    for i, s in enumerate(segs):
        label = s["label"]
        if label == "Intro" and i and any(x["label"] != "Intro" for x in segs[:i]):
            rest = {k: v for k, v in s["odds"].items() if k not in ("Intro", "Outro")}
            label = max(rest, key=rest.get)
        if label == "Outro" and any(x["label"] in ("Chorus", "Verse") for x in segs[i + 1:]):
            rest = {k: v for k, v in s["odds"].items() if k not in ("Intro", "Outro")}
            label = max(rest, key=rest.get)
        # Sung parts need a voice; without one they are instrumental.
        if label in ("Verse", "Chorus", "Bridge") and s["sung"] < 0.2:
            before = segs[i - 1]["label"] if i else ""
            if i == 0:
                label = "Intro"
            elif label == "Chorus" and before == "Chorus" and s["bars"] <= 8:
                label = "Post-Chorus"
            else:
                label = "Instrumental"
        elif label == "Instrumental" and s["sung"] > 0.7:
            rest = {k: s["odds"].get(k, 0) for k in ("Verse", "Chorus", "Bridge")}
            if max(rest.values()) > 0.6 * s["odds"]["Instrumental"]:
                label = max(rest, key=rest.get)
        if label == "Breakdown":
            if s["sung"] >= 0.5:
                rest = {k: s["odds"].get(k, 0) for k in ("Verse", "Chorus", "Bridge")}
                label = max(rest, key=rest.get)
            elif i == 0:
                label = "Intro"
            elif s["bars"] <= 4:
                label = "Break"
            elif s["low"] > quiet:
                label = "Instrumental"
        s["label"] = label
    # The short verse that leads up into a chorus.
    for i, s in enumerate(segs[:-1]):
        if s["label"] == "Verse" and segs[i + 1]["label"] == "Chorus" and s["bars"] <= 8 and i \
                and segs[i - 1]["label"] == "Verse" and segs[i + 1]["all"] > s["all"] + 0.5 \
                and s["pop"].get("chorus", 0) > segs[i - 1]["pop"].get("chorus", 0):
            s["label"] = "Pre-Chorus"


# The names above are the ones the models and the measurements give. These are the
# names CrateMate shows; the ones not listed here keep theirs.
RENAMED = {"Groove": "Instrumental", "Post-Chorus": "Instrumental",
           "Break": "Breakdown"}
STEMS = ("drums", "bass", "vocals", "other")


def stem_levels(bars: dict) -> dict:
    """How loud each stem is in each bar, 0-1: against its own loudest bars, or
    against the whole track's for a stem that is hardly there."""
    import numpy as np
    top = np.percentile(bars["all"], 95)
    return {k: _scaled(bars[k], max(np.percentile(bars[k], 95), top - 18), 30) for k in STEMS}


def fade_start(level, a: int, n: int) -> int | None:
    """The bar where a track that ends by fading starts to: loudness (dB per bar)
    falls evenly to the end. None when it doesn't, or when parts just drop out."""
    import numpy as np
    level = np.asarray(level, float)
    found = None
    for size in (4, 8, 12, 16):
        s = n - size
        if s < 0:
            break
        part = level[s:n]
        t = np.arange(size)
        slope, base = np.polyfit(t, part, 1)
        off = part - (slope * t + base)
        spread = float(((part - part.mean()) ** 2).sum()) + 1e-9
        # Each half falls too: a single step down is a part that stops.
        halves = np.diff([x.mean() for x in np.array_split(part, 4)])
        if -slope * size >= 9 and 1 - float((off ** 2).sum()) / spread > 0.85 and \
                (halves < -0.12 * -slope * size).all():
            found = s
    return None if found is None else max(a, found)


def refine_sections(marks: list[dict], n: int, energy, sung, level=None, stems=None,
                    solo=(), club: bool = False) -> list[dict]:
    """The 14 section types from the first names and what the stems do.

    Per bar: ``energy`` 0-1, ``sung`` the share with a voice, ``level`` loudness
    in dB, ``stems`` {drums, bass, vocals, other: 0-1} (None without the models).
    ``solo``: bars where a lead instrument was heard. ``club``: a club track, where a
    verse without the beat is a break; in a song it is still the verse.
    """
    import numpy as np
    segs = [{"raw": m["label"], "a": m["bar"], "b": z} for m, z in
            zip(marks, [*(m["bar"] for m in marks[1:]), n])]

    def mean(row, s) -> float:
        return float(np.mean(row[s["a"]:s["b"]]))

    beat_heard = False  # drums and bass played together before this section
    for i, s in enumerate(segs):
        raw, voice = s["raw"], mean(sung, s)
        s["label"] = RENAMED.get(raw, raw)
        if raw == "Groove" and voice >= 0.5:
            s["label"] = "Verse"
        elif raw == "Post-Chorus" and voice >= 0.35:
            s["label"] = "Chorus"
        elif s["label"] == "Instrumental" and any(s["a"] <= b < s["b"] for b in solo):
            share = sum(s["a"] <= b < s["b"] for b in solo) / (s["b"] - s["a"])
            if share >= 0.5 and voice < 0.35:
                s["label"] = "Solo"
        if stems is not None:
            drums, bass = mean(stems["drums"], s), mean(stems["bass"], s)
            # The beat stops and a voice carries on.
            alone = drums < 0.35 and bass < 0.45 and voice >= 0.4
            if alone and beat_heard and i < len(segs) - 1 and (
                    s["label"] in ("Breakdown", "Bridge", "Instrumental")
                    or club and s["label"] in ("Verse", "Chorus") and s["b"] - s["a"] <= 8):
                s["label"] = "Vocal Break"
            beat_heard = beat_heard or drums >= 0.6 and bass >= 0.5

    if level is not None and len(segs) > 1:
        last = segs[-1]
        at = fade_start(level, last["a"], n)
        if at is not None:
            at = last["a"] + round((at - last["a"]) / 4) * 4  # from a phrase line
            if last["label"] == "Outro" or at - last["a"] < 4 or n - at < 4:
                last["label"] = "Fade Out"
            else:
                last["b"] = at
                segs.append({"a": at, "b": n, "label": "Fade Out"})

    # Of several drops, the biggest one is the main drop; of equals, the first.
    drops = [s for s in segs if s["label"] == "Drop"]
    if len(drops) > 1:
        max(drops, key=lambda s: (round(mean(energy, s) / 0.03), -s["a"]))["label"] = "Main Drop"
    return [{"label": s["label"], "bar": int(s["a"])} for s in segs]


def bar_energy(bars: dict, loudness: float):
    """0-1 per bar: drums, bass and vocals against the track's own loudest
    part, and the whole track by how loud it is."""
    import numpy as np
    top = {k: np.percentile(bars[k], 95) for k in ("drums", "bass", "vocals", "all")}
    drums = _scaled(bars["drums"], max(top["drums"], top["all"] - 14), 15)
    bass = _scaled(bars["bass"], max(top["bass"], top["all"] - 14), 15)
    voice = _scaled(bars["vocals"], max(top["vocals"], top["all"] - 14), 20)
    level = _scaled(bars["all"], top["all"], 12)
    hits = np.clip(bars["hits"] / (np.percentile(bars["hits"], 90) + 1e-9), 0, 1.1)
    inside = 0.26 * drums + 0.20 * bass + 0.10 * voice + 0.32 * level + 0.12 * hits
    whole = float(np.clip((loudness + 30) / 22, 0.25, 1.05))
    return np.clip(inside * whole, 0, 1)


def vocal_segments(sung, start: float, end: float) -> list[list[float]]:
    import numpy as np
    edge = np.flatnonzero(np.diff(np.concatenate([[0], sung.astype(int), [0]])))
    out: list[list[float]] = []
    for a, b in zip(edge[::2] / FPS, edge[1::2] / FPS):
        a, b = max(start, float(a)), min(end, float(b))
        if b - a >= 0.8:
            out.append([round(a, 2), round(b, 2)])
    return out


def sound_of(mix, stems=None, sr: int = SR) -> dict:
    """How bright, bass-heavy and percussive a track is, each 0-1."""
    import numpy as np
    n = 4096
    at = np.linspace(len(mix) * 0.1, max(0, len(mix) * 0.9 - n), 160).astype(int)
    frames = np.stack([mix[a:a + n] for a in at if a + n <= len(mix)]) * np.hanning(n)
    power = (np.abs(np.fft.rfft(frames, axis=1)) ** 2).mean(0)
    hz, total = np.fft.rfftfreq(n, 1 / sr), power.sum() + 1e-12
    bright = 10 * np.log10(power[hz >= 4000].sum() / total + 1e-9)
    out = {"bright": round(float(np.clip((bright + 32) / 22, 0, 1)), 2),
           "sub": round(float(power[(hz >= 25) & (hz < 100)].sum() / total), 2)}
    if stems is not None:
        loud = [float(np.mean(np.square(s[..., ::16].astype(np.float32)))) for s in stems]
        out["percussive"] = round(loud[0] / (loud[0] + loud[2] + loud[3] + 1e-9), 2)  # against melody and voice
    return out


def _worth_two(marks: list[dict], n: int) -> list[dict]:
    """Two parts of one kind in a row stay apart (chorus, chorus) when each lasts a
    phrase; otherwise they are one."""
    out: list[dict] = []
    for i, m in enumerate(marks):
        end = marks[i + 1]["bar"] if i + 1 < len(marks) else n
        if out and out[-1]["label"] == m["label"] and (
                m["label"] in ("Intro", "Outro", "Buildup", "Break") or end - m["bar"] < 8
                or m["bar"] - out[-1]["bar"] < 8):
            continue
        out.append(m)
    return out


def _club_view(pop, bars: dict, four: float) -> tuple:
    """(odds per bar of each club label, how club-like) where the models only know the pop
    labels. A club track has a kick on every beat (``four``: the share of its full bars that
    do) and little singing. There the loud parts are drops, and the quiet ones breakdowns."""
    import numpy as np
    from .neural import CLUB_LABELS, POP_LABELS
    odd = dict(zip(POP_LABELS, pop))
    full = _scaled(bars["low"], np.percentile(bars["low"], 95), 12)
    big = odd["chorus"] + odd["inst"] + odd["solo"]
    club = np.zeros((len(CLUB_LABELS), pop.shape[1]))
    for label, row in (("start", odd["start"]), ("end", odd["end"]), ("intro", odd["intro"]), ("outro", odd["outro"]),
                       ("drop", (big + 0.5 * odd["verse"]) * full), ("buildup", 0.5 * odd["verse"] * full + odd["break"] * full),
                       ("breakdown", (odd["break"] + big + odd["verse"]) * (1 - full) + odd["bridge"])):
        club[CLUB_LABELS.index(label)] = row
    sung = float(np.mean(bars["sung"]))
    return club, float(np.clip(four, 0, 1) * (1 if sung < 0.35 else np.clip(1 - (sung - 0.35) / 0.4, 0, 1)))


def _kicks_on_every_beat(drums, beats, period: float) -> float:
    """The share of the beats, where the drums play in full, that have a kick on them and
    none halfway to the next one: four to the floor. In a bare intro the beats may have been
    heard on the hi-hats instead; there it is the other way round, for the whole stretch.
    0 for people playing, whose beats aren't evenly spaced."""
    import numpy as np
    from scipy.signal import butter, sosfilt
    if len(beats) < 16 or (np.abs(np.diff(beats) / period - 1) < 0.02).mean() < 0.9:
        return 0.0
    x = drums.astype(np.float32) / (32768.0 if drums.dtype.kind == "i" else 1.0)
    low = _rms(sosfilt(butter(2, 120, "lowpass", fs=SR, output="sos").astype(np.float32), x))
    total = np.concatenate([[0], np.cumsum(low)])

    def at(t):
        a = np.clip(np.round(t * FPS).astype(int), 0, len(low) - 1)
        b = np.clip(a + 9, 0, len(low))
        return (total[b] - total[a]) / 9
    on, off = at(beats), at(beats + period / 2)
    hit, rest = np.maximum(on, off), np.minimum(on, off)
    loud = hit > np.percentile(hit, 90) * 0.1
    here = on > off
    usual = np.convolve(here * 2.0 - 1, np.ones(9), "same") > 0  # where the kick is in this stretch
    # Only stretches with a beat count; there every fourth beat may not be missing.
    near = np.convolve(loud, np.ones(8) / 8, "same") >= 0.25
    return float((loud & (hit > 3 * rest) & (here == usual))[near].mean()) if near.any() else 0.0


def analyse(heard: dict, mix) -> dict:
    """The analysis tracksense.py stores. ``heard``: see neural.listen;
    ``mix``: the track, mono, at 44.1 kHz."""
    import numpy as np
    from .neural import CLUB_LABELS, POP_LABELS
    stems = heard["stems"]
    dur = len(mix) / SR
    whole = _db(_rms(mix))
    if len(whole) < 100 or np.percentile(whole, 95) < -65:
        raise ValueError("silent file")
    alive = np.flatnonzero(np.max([_db(_rms(s)) for s in stems], axis=0) > SILENCE_DB)
    if not len(alive):
        raise ValueError("silent file")
    t0, t1 = alive[0] / FPS, min(dur, (alive[-1] + 1) / FPS)

    beats, beat_len, steady = beat_grid(heard["beat"], mix, dur)
    beats = beats[(beats >= t0 - 0.06) & (beats < t1 - beat_len * 0.5)]
    if len(beats) < 32:
        raise ValueError("no steady beat found")
    first_beats = bar_starts(beats, heard["down"])
    downs = beats[first_beats]
    if len(downs) > 1 and len(beats) - first_beats[-1] < 3:
        downs = downs[:-1]
    n = len(downs)
    if n < 8:
        raise ValueError("too short to find sections")
    bar_len = 4 * beat_len
    end = float(min(downs[-1] + bar_len, dur))
    bars, sung = measure(stems, downs, end)

    edge = np.clip(np.round(np.append(downs, end) * FPS).astype(int), 0, len(heard["cut"]))

    def per_bar(odds):
        total = np.concatenate([np.zeros((len(odds), 1)), np.cumsum(odds, axis=1)], axis=1)
        return (total[:, edge[1:]] - total[:, edge[:-1]]) / np.maximum(np.diff(edge), 1)

    pop = per_bar(heard["pop"])
    if heard.get("club") is None:
        club, clubness = _club_view(pop, bars, _kicks_on_every_beat(stems[0], beats, beat_len))
    else:
        club, clubness = per_bar(heard["club"]), heard["is_club"]
    is_club = clubness >= 0.5
    again = repeats(stems, downs, end)
    if not is_club:
        pop = _shared(pop, again, REPEAT_NAMES)
    cuts = boundaries(heard["cut"], club if is_club else pop, bars, downs, 32 if is_club else 24,
                      None if is_club else again)
    marks = name_sections(cuts, dict(zip(POP_LABELS, pop)), dict(zip(CLUB_LABELS, club)),
                          clubness, bars)
    kicks = bars["drums"] > np.percentile(bars["drums"], 95) - 8
    if t1 >= downs[-1] + bar_len:
        end = float(t1)
    energy = bar_energy(bars, float(np.percentile(whole, 90)))
    stem = stem_levels(bars)
    lead = pop[POP_LABELS.index("solo")]
    solo = np.flatnonzero((lead > 0.3) & (lead > pop[POP_LABELS.index("inst")])).tolist()
    marks = refine_sections(_worth_two(marks, n), n, energy, bars["sung"], bars["all"], stem, solo,
                            is_club)
    return {
        "steady": steady, "dance": bool(steady and is_club and kicks.mean() > 0.3),
        "duration": round(dur, 2), "sound": sound_of(mix, stems),
        "downbeats": [round(float(d), 3) for d in downs],
        "bar_energy": [round(float(e), 3) for e in energy],
        "bar_stems": {k: [round(float(v), 2) for v in stem[k]] for k in STEMS},
        "trim": [round(float(t0), 3) if t0 > beat_len else 0.0,
                 round(max(end, float(t1)), 3) if dur - max(end, t1) > beat_len else round(dur, 2)],
        "vocal_segments": vocal_segments(sung, t0, t1),
        "marks": marks,
    }
