"""The sound measurements behind Auto-Cue and "sounds alike", on numpy and scipy.

The formulas and default values are librosa's, so stored results stay comparable
(tests/test_dsp.py checks them against it). Librosa itself isn't used: it compiles
itself on first use, which takes seconds, adds over 50 MB to the app, and stops the
whole program when its cache of compiled code is damaged."""

from functools import lru_cache

SR = 22050
HOP = 512


def stft_mag(y, n_fft: int = 2048, hop: int = HOP):
    """Magnitudes (n_fft/2+1, frames); frame i is centred on sample i*hop."""
    import numpy as np
    from scipy import fft
    window = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n_fft) / n_fft)
    pad = np.pad(np.asarray(y, np.float32), n_fft // 2)
    frames = np.lib.stride_tricks.sliding_window_view(pad, n_fft)[::hop]
    out = np.empty((n_fft // 2 + 1, len(frames)), np.float32)
    window = window.astype(np.float32)
    for a in range(0, len(frames), 512):  # in parts: a long track is a lot of memory
        out[:, a:a + 512] = np.abs(fft.rfft(frames[a:a + 512] * window, axis=1)).T
    return out


def freqs(n_fft: int = 2048, sr: int = SR):
    import numpy as np
    return np.fft.rfftfreq(n_fft, 1 / sr)


def db(power, ref: float = 1.0):
    """Decibels, at most 80 below the loudest."""
    import numpy as np
    out = 10 * np.log10(np.maximum(1e-10, power)) - 10 * np.log10(max(1e-10, ref))
    return np.maximum(out, out.max() - 80)


@lru_cache(4)
def _mel_bank(n_mels: int, n_fft: int, sr: int):
    import numpy as np
    top = 15 + 27 * np.log(sr / 2 / 1000) / np.log(6.4)  # Slaney's scale: linear below 1 kHz
    mel = np.linspace(0, top, n_mels + 2)
    hz = np.where(mel < 15, mel * 200 / 3, 1000 * np.exp((mel - 15) * np.log(6.4) / 27))
    ramp = hz[:, None] - freqs(n_fft, sr)[None]
    step = np.diff(hz)[:, None]
    rows = np.maximum(0, np.minimum(-ramp[:-2] / step[:-1], ramp[2:] / step[1:]))
    return (rows * 2 / (hz[2:] - hz[:-2])[:, None]).astype(np.float32)


def mel(power, n_mels: int = 64, sr: int = SR):
    return _mel_bank(n_mels, 2 * (len(power) - 1), sr) @ power


def mfcc(mel_db, n: int):
    from scipy import fft
    return fft.dct(mel_db, axis=0, type=2, norm="ortho")[:n]


def onset(rows_db, lag: int = 2):
    """How much louder each frame gets, over all rows. ``lag`` lines a hit up with
    the frame that is centred on it."""
    import numpy as np
    rise = np.maximum(0, np.diff(rows_db, axis=1)).mean(axis=0)
    return np.pad(rise, (1 + lag, 0))[:rows_db.shape[1]]


def flatness(mag):
    import numpy as np
    p = np.maximum(1e-10, mag ** 2)
    return np.exp(np.log(p).mean(axis=0)) / p.mean(axis=0)


@lru_cache(2)
def _chroma_bank(n_fft: int, sr: int):
    import numpy as np
    bins = 12 * np.log2(np.linspace(0, sr, n_fft, endpoint=False)[1:] / (440 / 16))
    bins = np.concatenate([[bins[0] - 18], bins])
    width = np.concatenate([np.maximum(np.diff(bins), 1), [1]])
    d = (bins[None] - np.arange(12)[:, None] + 126) % 12 - 6
    w = np.exp(-0.5 * (2 * d / width) ** 2)
    w /= np.sqrt((w ** 2).sum(axis=0))
    w *= np.exp(-0.5 * ((bins / 12 - 5) / 2) ** 2)
    return np.roll(w, -3, axis=0)[:, :n_fft // 2 + 1].astype(np.float32)


def chroma(power, sr: int = SR):
    """How strong each of the 12 notes is (C first), against the strongest."""
    import numpy as np
    raw = _chroma_bank(2 * (len(power) - 1), sr) @ power
    top = raw.max(axis=0)
    return raw / np.where(top < np.finfo(np.float32).tiny, 1, top)


def contrast(mag, sr: int = SR):
    """Peaks against valleys in seven octave bands."""
    import numpy as np
    hz = freqs(2 * (len(mag) - 1), sr)
    edge = np.concatenate([[0], 200 * 2.0 ** np.arange(7)])
    low, high = [], []
    for k, (a, b) in enumerate(zip(edge, edge[1:])):
        band = (hz >= a) & (hz <= b)
        at = np.flatnonzero(band)
        if k:
            band[at[0] - 1] = True
        if k == 6:
            band[at[-1] + 1:] = True
        rows = np.sort(mag[band][:None if k == 6 else -1], axis=0)
        n = int(max(1, np.rint(0.02 * band.sum())))
        low.append(rows[:n].mean(axis=0))
        high.append(rows[-n:].mean(axis=0))
    return db(np.stack(high)) - db(np.stack(low))


def centroid(mag, sr: int = SR):
    import numpy as np
    total = mag.sum(axis=0)
    return (freqs(2 * (len(mag) - 1), sr)[:, None] * mag).sum(axis=0) / np.where(total > 0, total, 1)


# ── beats ──

def tempo(env, fps: float, start: float = 124):
    """The tempo hits repeat at, preferring one near ``start``."""
    import numpy as np
    from scipy import fft
    size = int(8 * fps)
    window = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(size) / size)
    at = np.lib.stride_tricks.sliding_window_view(np.pad(env, size // 2), size)[::8]
    again = fft.irfft(np.abs(fft.rfft(at * window, 2 * size, axis=1)) ** 2, axis=1)[:, :size]
    top = again.max(axis=1, keepdims=True)
    again = (again / np.where(top > 0, top, 1)).mean(axis=0)
    lag = np.arange(1, size)
    bpm = 60 * fps / lag
    score = np.log1p(1e6 * np.maximum(again[1:], 0)) - 0.5 * np.log2(bpm / start) ** 2
    score[bpm >= 320] = -np.inf
    return float(bpm[int(np.argmax(score))])


def beat_track(env, fps: float, bpm: float | None = None):
    """Beat positions in frames: the line of evenly spaced hits that is strongest over
    the whole track (Ellis 2007)."""
    import numpy as np
    env = np.asarray(env, float)
    if not env.any():
        return np.array([], int)
    gap = round(fps * 60 / (bpm or tempo(env, fps)))
    shape = np.exp(-0.5 * (np.arange(-gap, gap + 1) * 32 / gap) ** 2)
    score = np.convolve(env / (env.std(ddof=1) + 1e-9), shape, "same")
    back = np.arange(-2 * gap, -round(gap / 2) + 1)[::-1]
    cost = -100 * np.log(-back / gap) ** 2
    total, link = score.copy(), np.full(len(score), -1)
    started, floor = False, 0.01 * score.max()
    for i in range(-int(back[0]), len(score)):
        k = min(len(back), i + int(back[0]) + 1 + len(back))
        prev = i + back[:k]
        use = prev >= 0
        options = total[prev[use]] + cost[:k][use]
        j = int(np.argmax(options))
        total[i] += options[j]
        if started or score[i] >= floor:
            started = True
            link[i] = prev[use][j]
    peak = np.flatnonzero((total[1:-1] > total[:-2]) & (total[1:-1] >= total[2:])) + 1
    if not len(peak):
        return np.array([], int)
    i = int(peak[total[peak] >= 0.5 * np.median(total[peak])][-1])
    out = []
    while i >= 0:
        out.append(i)
        i = int(link[i])
    return np.array(out[::-1], int)
