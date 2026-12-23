"""The measurements in dsp.py give librosa's numbers (checked where it is installed)."""

import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cratemate import dsp  # noqa: E402

SR = dsp.SR


def music(seconds: int = 24, bpm: float = 124.0):
    """Kick, off-beat hats and a chord that changes every bar."""
    t = np.arange(seconds * SR) / SR
    beat = t * bpm / 60 % 1
    rng = np.random.default_rng(4)
    y = 0.7 * np.sin(2 * np.pi * 52 * t) * np.exp(-beat * 10)
    y += 0.2 * rng.normal(size=len(t)) * np.exp(-((beat + .5) % 1) * 35)
    bar = (t * bpm / 240).astype(int)
    for k in (0, 4, 7):
        y += 0.1 * np.sin(2 * np.pi * 220 * 2 ** ((k + bar % 3) / 12) * t)
    return y.astype(np.float32)


def test_same_numbers_as_librosa():
    librosa = pytest.importorskip("librosa")
    y = music()
    mag = np.abs(librosa.stft(y))
    ours = dsp.stft_mag(y)
    assert np.allclose(ours, mag, atol=2e-3)
    power = mag ** 2
    mel = librosa.feature.melspectrogram(S=power, sr=SR, n_mels=64)
    assert np.allclose(dsp.mel(power), mel, rtol=1e-3, atol=1e-5)
    mel_db = librosa.power_to_db(mel)
    assert np.allclose(dsp.db(mel), mel_db, atol=1e-3)
    assert np.allclose(dsp.db(mel, mel.max()), librosa.power_to_db(mel, ref=np.max), atol=1e-3)
    assert np.allclose(dsp.mfcc(mel_db, 13), librosa.feature.mfcc(S=mel_db, n_mfcc=13), atol=1e-2)
    assert np.allclose(dsp.onset(mel_db), librosa.onset.onset_strength(S=mel_db, sr=SR), atol=1e-3)
    assert np.allclose(dsp.chroma(power), librosa.feature.chroma_stft(S=power, sr=SR, tuning=0.0), atol=1e-3)
    assert np.allclose(dsp.flatness(mag), librosa.feature.spectral_flatness(S=mag)[0], rtol=1e-3)
    assert np.allclose(dsp.contrast(mag), librosa.feature.spectral_contrast(S=mag, sr=SR), atol=1e-2)
    assert np.allclose(dsp.centroid(mag), librosa.feature.spectral_centroid(S=mag, sr=SR)[0], rtol=1e-3)


@pytest.mark.parametrize("bpm", [84, 100, 124, 128, 150])
def test_beats_land_on_the_kick(bpm):
    env = dsp.onset(dsp.db(dsp.mel(dsp.stft_mag(music(40, bpm)) ** 2)))
    fps = SR / dsp.HOP
    at = dsp.beat_track(env, fps) / fps
    gap = float(np.median(np.diff(at)))
    assert min(abs(gap * k - 60 / bpm) for k in (.5, 1, 2)) < .03
    assert len(dsp.beat_track(np.zeros(500), fps)) == 0
