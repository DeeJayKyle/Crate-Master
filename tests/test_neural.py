"""Sections, vocals and energy from separated stems: the plain arithmetic after
the models, on stems whose content is known. The models themselves are tried at
the end where they are installed."""

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cratemate as cm  # noqa: E402
from cratemate import neural, structure  # noqa: E402

SR, BPM = 44100, 128
BEAT = 60 / BPM
# label, bars, drums, bass, other, vocals (levels), riser
CLUB = [("Intro", 16, .5, 0, .02, 0, 0), ("Breakdown", 16, .0, .0, .15, 0, 0),
        ("Buildup", 8, .12, .0, .12, 0, 1), ("Drop", 16, .8, .45, .2, 0, 0),
        ("Breakdown", 16, .0, .0, .15, 0, 0), ("Buildup", 8, .12, .0, .12, 0, 1),
        ("Drop", 16, .8, .45, .2, 0, 0), ("Outro", 16, .5, 0, .02, 0, 0)]


def make(plan, offset=0.3, club=0.95, vocal_bleed=0.0, beat_noise=0.0, seed=1):
    """Stems, beat curves and section odds as neural.listen() returns them."""
    rng = np.random.default_rng(seed)
    bars = sum(p[1] for p in plan)
    n = int((offset + bars * 4 * BEAT + 0.5) * SR)
    t = np.arange(n) / SR
    stems = np.zeros((4, n), np.float32)
    downs = offset + np.arange(bars) * 4 * BEAT
    kick = np.sin(2 * np.pi * 55 * np.arange(int(.12 * SR)) / SR) * np.exp(-np.arange(int(.12 * SR)) / SR * 30)
    kick[:60] += rng.normal(0, .5, 60)
    bar, marks = 0, []
    for label, count, d, b, o, v, rise in plan:
        marks.append((label, bar))
        a, z = int(downs[bar] * SR), int((downs[bar] + count * 4 * BEAT) * SR)
        up = np.linspace(.15, 1, z - a) if rise else 1.0
        stems[1, a:z] += b * np.sin(2 * np.pi * 50 * t[a:z])
        stems[2, a:z] += o * up * sum(np.sin(2 * np.pi * f * t[a:z]) for f in (220, 277, 330)) / 2
        stems[3, a:z] += v * np.sin(2 * np.pi * 440 * t[a:z]) * (np.sin(2 * np.pi * 3 * t[a:z]) > -.8)
        for i in range(count * 4 * (4 if rise else 1)):
            s = a + int(i * BEAT / (4 if rise else 1) * SR)
            g = d * (up[min(s - a, z - a - 1)] if rise else 1)
            stems[0, s:s + len(kick)] += (g * kick)[:max(0, n - s)]
        bar += count
    stems[3] += vocal_bleed * stems[1]
    frames = int(n / SR * 50) + 1
    beat, down = np.full(frames, -6.0), np.full(frames, -6.0)
    for i in range(bars * 4):
        f = (offset + i * BEAT) * 50
        for k in range(int(f) - 2, int(f) + 4):
            if 0 <= k < frames:
                near = 6 - 5 * abs(k - f)
                beat[k] = max(beat[k], near + rng.normal(0, beat_noise))
                if i % 4 == 0:
                    down[k] = max(down[k], near)
    fr = int(n / SR * 100)
    cut = np.zeros(fr)
    pop, clubs = np.full((len(neural.POP_LABELS), fr), .02), np.full((len(neural.CLUB_LABELS), fr), .02)
    to_club = {"Intro": "intro", "Outro": "outro", "Breakdown": "breakdown", "Buildup": "breakdown",
               "Drop": "drop", "Verse": "breakdown", "Chorus": "drop"}
    to_pop = {"Intro": "intro", "Outro": "outro", "Verse": "verse", "Chorus": "chorus", "Drop": "chorus",
              "Breakdown": "break", "Buildup": "break", "Instrumental": "inst"}
    for (label, b), (_, nxt) in zip(marks, [*marks[1:], ("", bars)]):
        a, z = int((offset + b * 4 * BEAT) * 100), int((offset + nxt * 4 * BEAT) * 100)
        if label != "Buildup":                      # the models have no name for a riser
            cut[max(0, a - 2):a + 3] = .9
        pop[neural.POP_LABELS.index(to_pop[label]), a:z] = .9
        clubs[neural.CLUB_LABELS.index(to_club.get(label, "bridge")), a:z] = .9
    heard = {"stems": (np.clip(stems, -1, 1) * 32767).astype(np.int16), "beat": beat, "down": down,
             "cut": cut, "pop": pop, "club": clubs, "is_club": club}
    return heard, stems.sum(axis=0), marks, downs


@pytest.fixture(scope="module")
def club():
    heard, mix, marks, downs = make(CLUB)
    return cm.build_sections(structure.analyse(heard, mix)), marks, downs


def test_downbeats_are_exact(club):
    track, _, downs = club
    assert track["bpm"] == BPM and track["steady"]
    assert len(track["downbeats"]) == len(downs)
    assert np.abs(np.array(track["downbeats"]) - downs).max() < 0.006


def test_club_sections_with_risers_the_models_do_not_name(club):
    track, marks, _ = club
    assert [(s["label"], s["start_bar"]) for s in track["sections"] if s["label"] != "Trim"] == marks


def test_a_drop_after_a_riser_is_a_drop_whatever_the_models_say():
    heard, mix, marks, _ = make(CLUB)
    drop, groove = (neural.CLUB_LABELS.index(x) for x in ("drop", "buildup"))
    heard["club"][[drop, groove]] = heard["club"][[groove, drop]]   # the models say "groove"
    track = cm.build_sections(structure.analyse(heard, mix))
    assert [s["start_bar"] for s in track["sections"] if s["label"] == "Drop"] == \
        [b for name, b in marks if name == "Drop"]


def test_energy_follows_drums_and_bass(club):
    track, _, _ = club
    by = {}
    for s in track["sections"]:
        by.setdefault(s["label"], []).append(s["energy_1_to_10"])
    assert min(by["Drop"]) >= 8 > max(by["Breakdown"]) + 3
    assert track["peak_energy"] == max(by["Drop"])


def test_no_vocals_without_a_voice_however_loud_the_rest():
    plan = [(a, n, d, b, .9, 0, r) for a, n, d, b, o, v, r in CLUB]
    heard, mix, _, _ = make(plan)
    track = cm.build_sections(structure.analyse(heard, mix))
    assert track["vocal_segments"] == [] and track["vocal_tag"] == "Inst"
    assert not any(s["has_vocals"] for s in track["sections"])


def test_bass_leaking_into_the_vocals_is_not_a_voice():
    heard, mix, _, _ = make(CLUB, vocal_bleed=0.6)
    assert structure.analyse(heard, mix)["vocal_segments"] == []


POP = [("Intro", 8, .4, .2, .2, 0, 0), ("Verse", 16, .4, .2, .1, .3, 0),
       ("Chorus", 8, .7, .4, .2, .5, 0), ("Chorus", 8, .7, .4, .2, .5, 0),
       ("Instrumental", 8, .7, .4, .3, 0, 0), ("Verse", 16, .4, .2, .1, .3, 0),
       ("Chorus", 16, .7, .4, .2, .5, 0), ("Outro", 8, .3, .1, .1, 0, 0)]


def test_pop_song_and_its_vocal_strip():
    heard, mix, marks, downs = make(POP, club=0.02)
    track = cm.build_sections(structure.analyse(heard, mix))
    found = [(s["label"], s["start_bar"]) for s in track["sections"] if s["label"] != "Trim"]
    assert found == marks                                   # both choruses are kept apart
    assert [s["has_vocals"] for s in track["sections"] if s["label"] != "Trim"] == \
        [name in ("Verse", "Chorus") for name, _ in marks]
    a, b = track["vocal_segments"][0]
    assert abs(a - downs[8]) < 0.15 and abs(b - downs[40]) < 0.4


def test_uneven_beats_still_give_bars():
    heard, mix, marks, downs = make(CLUB, beat_noise=1.5)
    got = np.array(structure.analyse(heard, mix)["downbeats"])
    assert np.abs(got - downs).max() < 0.01


def test_silence_is_refused():
    heard, mix, _, _ = make(CLUB)
    heard["stems"] = heard["stems"] * 0
    with pytest.raises(ValueError):
        structure.analyse(heard, mix * 0)


@pytest.mark.parametrize("plan,want", [
    ([("Intro", 16), ("Drop", 32), ("Outro", 16)], (0, 48)),
    ([("Intro", 32), ("Drop", 32), ("Outro", 32)], (16, 64)),
    ([("Intro", 8), ("Verse", 24), ("Outro", 4)], (0, 16)),
    ([("Drop", 40)], (0, 24)),
])
def test_mix_points_leave_sixteen_bars(plan, want):
    music, bar = [], 0
    for label, bars in plan:
        music.append({"label": label, "start_bar": bar})
        bar += bars
    assert cm.mix_points(music, bar) == want


@pytest.mark.skipif(not neural.neural_ready(), reason="needs the listening models")
def test_the_models_hear_the_beat():
    t = np.arange(SR * 40) / SR
    y = np.zeros(len(t), np.float32)
    for i in range(int(40 / BEAT)):
        a = int(i * BEAT * SR)
        k = np.arange(int(.1 * SR)) / SR
        hit = np.sin(2 * np.pi * 55 * k) * np.exp(-k * 30) * (1.0 if i % 4 == 0 else .7)
        y[a:a + len(k)] += hit[:len(y) - a].astype(np.float32)
    y += .1 * np.sin(2 * np.pi * 220 * t).astype(np.float32)
    beat, down = neural.beat_odds(y)
    grid, bpm, steady = structure.beat_grid(beat, y, 40)
    assert steady and abs(bpm - BPM) < .5


def test_a_long_stretch_is_split_at_a_soft_turn():
    plan = [POP[0], ("Chorus", 16, .7, .4, .2, .5, 0), ("Verse", 16, .7, .4, .2, .5, 0), POP[-1]]
    heard, mix, _, _ = make(plan, club=0.02)
    at = int((0.3 + 24 * 4 * BEAT) * 100)
    heard["cut"][at - 5:at + 6] = .06                       # the models hardly notice it
    bars = [s["start_bar"] for s in cm.build_sections(structure.analyse(heard, mix))["sections"]
            if s["label"] != "Trim"]
    assert bars == [0, 8, 24, 40]


def test_kick_without_the_bass_line_is_no_drop():
    plan = [CLUB[0], ("Drop", 16, .8, 0, .1, 0, 0), CLUB[1], ("Drop", 16, .8, .45, .2, 0, 0), CLUB[-1]]
    heard, mix, _, _ = make(plan)
    assert [s["label"] for s in cm.build_sections(structure.analyse(heard, mix))["sections"]
            if s["label"] != "Trim"] == ["Intro", "Groove", "Breakdown", "Drop", "Outro"]
