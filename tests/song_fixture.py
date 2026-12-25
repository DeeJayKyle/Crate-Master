"""Synthetic songs with a known structure, for the song section tests."""

import subprocess

import mediafile
import numpy as np

SR = 22050
CHORDS = [(57, 60, 64), (53, 57, 60), (60, 64, 67), (55, 59, 62)]

# What plays in each part: kick, hats, bass, pad, vocal, riser (0–1 levels).
PARTS = {
    "intro": dict(kick=.35, hats=.10),
    "verse": dict(kick=.55, hats=.12, bass=.14, pad=.04, vocal=.22),
    "groove": dict(kick=.6, hats=.15, bass=.2, pad=.03),
    "buildup": dict(hats=.10, pad=.08, riser=.35, snare=.25),
    "drop": dict(kick=.9, hats=.3, bass=.45, pad=.12, lead=.15),
    "breakdown": dict(pad=.10),
    "outro": dict(kick=.35, hats=.08),
}


def _hz(m):
    return 440 * 2 ** ((m - 69) / 12)


def song(parts, bpm=124.0, lead_silence=0.0, tail_silence=0.0, seed=1):
    """(samples, [(name, start sec)]) for parts = [(name, bars), ...]."""
    rng = np.random.default_rng(seed)
    beat = 60 / bpm
    total = sum(b for _, b in parts) * 4 * beat
    y = np.zeros(int(total * SR) + 1)

    def add(at, sound):
        i = round(at * SR)
        n = min(len(sound), len(y) - i)
        if n > 0:
            y[i:i + n] += sound[:n]

    tk = np.arange(int(.18 * SR)) / SR
    kick = np.sin(2 * np.pi * (45 * tk + 9 * (1 - np.exp(-tk * 35)))) * np.exp(-tk * 16)
    th = np.arange(int(.05 * SR)) / SR
    marks, bar = [], 0
    for name, bars in parts:
        lv = PARTS[name]
        t0 = bar * 4 * beat
        marks.append((name, t0))
        for b in range(bars):
            chord = CHORDS[(bar + b) % 4]
            start = t0 + b * 4 * beat
            t = np.arange(int(4 * beat * SR)) / SR
            if lv.get("pad"):
                add(start, lv["pad"] * sum(np.sin(2 * np.pi * _hz(m) * t) for m in chord))
            if lv.get("lead"):
                add(start, lv["lead"] * np.sign(np.sin(2 * np.pi * _hz(chord[2] + 12) * t))
                    * (np.floor(t / beat * 4) % 2))
            if lv.get("bass"):
                add(start, lv["bass"] * np.sin(2 * np.pi * _hz(chord[0] - 24) * t)
                    * ((t / beat) % 1 > .25))
            if lv.get("vocal"):  # harmonics gliding in pitch, like a voice
                f = _hz(64) * 2 ** ((2 * np.sin(2 * np.pi * .55 * t)
                                     + .5 * np.sin(2 * np.pi * 5.5 * t)) / 12)
                ph = 2 * np.pi * np.cumsum(f) / SR
                add(start, lv["vocal"] * sum(np.sin(k * ph) / k for k in range(1, 8)))
            if lv.get("riser"):
                k = (b + t / (4 * beat)) / bars
                add(start, lv["riser"] * k * rng.standard_normal(len(t)) * .6)
            for q in range(4):
                if lv.get("kick"):
                    add(start + q * beat, lv["kick"] * kick)
                if lv.get("hats"):
                    add(start + (q + .5) * beat,
                        lv["hats"] * rng.standard_normal(len(th)) * np.exp(-th * 90))
                if lv.get("snare"):
                    for h in range(2 if b < bars / 2 else 4):
                        add(start + (q + h / (2 if b < bars / 2 else 4)) * beat, lv["snare"]
                            * (.4 + b / bars) * rng.standard_normal(len(th)) * np.exp(-th * 60))
        bar += bars
    y = np.tanh(y * .8) * .9
    y = np.concatenate([np.zeros(int(lead_silence * SR)), y, np.zeros(int(tail_silence * SR))])
    return y, [(n, t + lead_silence) for n, t in marks]


def write_audio(path, y, bpm=124):
    """Encode samples to the format of ``path``, with the BPM tag Serato would have written."""
    extra = ["-ar", "44100", "-b:a", "192k"] if path.suffix == ".mp3" else []
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "1",
                    "-i", "pipe:0", *extra, str(path)],
                   input=np.asarray(y, dtype="<f4").tobytes(), check=True)
    if bpm:
        mf = mediafile.MediaFile(str(path))
        mf.bpm = bpm
        mf.save()
    return path


CLUB = [("intro", 16), ("verse", 16), ("buildup", 8), ("drop", 16),
        ("breakdown", 16), ("buildup", 8), ("drop", 16), ("outro", 16)]
