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


def named(marks):
    """The known structure in the names CrateMate shows; of equal drops the first is the main one."""
    out = [(structure.RENAMED.get(name, name), bar) for name, bar in marks]
    drops = [i for i, (name, _) in enumerate(out) if name == "Drop"]
    if len(drops) > 1:
        out[drops[0]] = ("Main Drop", out[drops[0]][1])
    return out


@pytest.fixture(scope="module")
def club():
    heard, mix, marks, downs = make(CLUB)
    return cm.build_sections(structure.analyse(heard, mix)), marks, downs


def test_downbeats_are_exact(club):
    track, _, downs = club
    assert track["steady"]
    assert len(track["downbeats"]) == len(downs)
    assert np.abs(np.array(track["downbeats"]) - downs).max() < 0.006


def test_club_sections_with_risers_the_models_do_not_name(club):
    track, marks, _ = club
    assert [(s["label"], s["start_bar"]) for s in track["sections"] if s["label"] != "Trim"] == named(marks)


def test_drops_are_found_when_the_model_only_knows_pop_labels():
    """harmonix-fold0 has no name for a drop: the kick on every beat says it's club music."""
    heard, mix, marks, _ = make(CLUB)
    heard.update(club=None, is_club=None)
    track = cm.build_sections(structure.analyse(heard, mix))
    assert [s["start_bar"] for s in track["sections"] if s["label"] in ("Drop", "Main Drop")] == \
        [b for name, b in marks if name == "Drop"]
    assert [s["start_bar"] for s in track["sections"] if s["label"] == "Breakdown"] == \
        [b for name, b in marks if name == "Breakdown"]


def test_a_kick_on_every_beat():
    beats = 0.3 + np.arange(160) * BEAT
    x = np.zeros(int(80 * SR), np.float32)
    k = np.arange(int(.1 * SR)) / SR
    kick = (np.sin(2 * np.pi * 55 * k) * np.exp(-k * 30)).astype(np.float32)

    def played(at):
        y = x.copy()
        for t in at:
            y[int(t * SR):int(t * SR) + len(kick)] += kick
        return y
    club = played(beats)
    heard = beats.copy()
    heard[:32] += BEAT / 2                                       # the intro was heard on the hi-hats
    assert structure._kicks_on_every_beat(club, beats, BEAT) > 0.95
    assert structure._kicks_on_every_beat(club, heard, BEAT) > 0.85
    rock = np.concatenate([beats[::4], beats[2::4], beats[2::4] + BEAT / 2])
    assert structure._kicks_on_every_beat(played(rock), beats, BEAT) < 0.5
    loose = beats + np.random.default_rng(1).normal(0, .03, len(beats))
    assert structure._kicks_on_every_beat(played(loose), loose, BEAT) == 0      # people playing


def test_a_drop_after_a_riser_is_a_drop_whatever_the_models_say():
    heard, mix, marks, _ = make(CLUB)
    drop, groove = (neural.CLUB_LABELS.index(x) for x in ("drop", "buildup"))
    heard["club"][[drop, groove]] = heard["club"][[groove, drop]]   # the models say "groove"
    track = cm.build_sections(structure.analyse(heard, mix))
    assert [s["start_bar"] for s in track["sections"] if s["label"] in ("Drop", "Main Drop")] == \
        [b for name, b in marks if name == "Drop"]


def test_energy_follows_drums_and_bass(club):
    track, _, _ = club
    by = {}
    for s in track["sections"]:
        by.setdefault(s["label"], []).append(s["energy_1_to_10"])
    drops = by["Drop"] + by["Main Drop"]
    assert min(drops) >= 8 > max(by["Breakdown"]) + 3
    assert track["peak_energy"] == max(drops)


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
    grid, period, steady = structure.beat_grid(beat, y, 40)
    assert steady and abs(60 / period - BPM) < .5


# ── a few stretches of a steady song are enough ──

def odds(n=12000, per=25, first=10, one=2, skip=None):
    """Beat and bar odds, 50 per second: a beat every ``per`` frames."""
    beat, down = np.full(n, -8, np.float32), np.full(n, -8, np.float32)
    for i, at in enumerate(range(first, n, per)):
        beat[at] = 6
        if (i + (2 if skip and at > skip else 0)) % 4 == one:
            down[at] = 6
    return beat, down


def heard_only(odds_, spans):
    out = np.full(len(odds_), -1000, np.float32)
    for lo, hi in spans:
        out[lo:hi] = odds_[lo:hi]
    return out


SPANS = [(a, a + 460) for a in range(1500, 11000, 1800)]


def test_bars_of_a_steady_song_come_from_a_few_stretches():
    beat, down = odds()
    got = structure.quick_grid(heard_only(beat, SPANS), heard_only(down, SPANS), SPANS, np.zeros(240 * SR, np.float32), 240)
    beats, period, ones = got
    assert abs(60 / period - 120) < .1 and beats[0] < 1 and beats[-1] > 238            # the whole song, not only those
    assert len(ones) > 110 and all(abs((t - 1.2 + 1) % 2 - 1) < .03 for t in beats[ones])


def test_a_few_stretches_are_not_enough_when_they_disagree():
    mix = np.zeros(240 * SR, np.float32)
    beat, down = odds(skip=8000)                                                # two extra beats before the last one
    assert structure.quick_grid(heard_only(beat, SPANS), heard_only(down, SPANS), SPANS, mix, 240) is None
    beat, down = odds()
    for n, (a, b) in enumerate(SPANS[:3], 1):                                   # one or two have no beat to hear
        beat[a:b] = down[a:b] = -8
        got = structure.quick_grid(heard_only(beat, SPANS), heard_only(down, SPANS), SPANS, mix, 240)
        assert (got is None) == (n == 3)


def test_the_rest_is_heard_only_when_needed(monkeypatch):
    calls = []

    def run(name, feeds):
        calls.append(1)
        return [np.zeros((1, 500), np.float32)] * 2
    monkeypatch.setattr(neural, "_run", run)
    monkeypatch.setattr(neural, "_piece", lambda: 500)
    monkeypatch.setattr(neural, "_filters", lambda: {"mel": np.zeros((513, 128), np.float32)})
    y = np.zeros(22050 * 240, np.float32)
    beat, _ = neural.beat_odds(y, 22050, lambda b, d, spans: len(spans) == neural.TASTES)
    assert len(calls) == neural.TASTES and (beat == -1000).any()
    calls.clear()
    beat, _ = neural.beat_odds(y, 22050, lambda b, d, spans: False)
    assert len(calls) == 27 and (beat == 0).all()                                # each piece once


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
            if s["label"] != "Trim"] == ["Intro", "Instrumental", "Breakdown", "Drop", "Outro"]


# ── the 14 section types ──

def refined(plan, level=None, club=False, solo=(), energy=None):
    """[(first name, bars, drums, bass, vocals, other)] -> [(section type, bar)]"""
    marks, rows = [], {k: [] for k in structure.STEMS}
    for name, bars, *stems in plan:
        marks.append({"label": name, "bar": len(rows["drums"])})
        for k, v in zip(("drums", "bass", "vocals", "other"), stems):
            rows[k] += [v] * bars
    n = len(rows["drums"])
    rows = {k: np.array(v, float) for k, v in rows.items()}
    e = (rows["drums"] + rows["bass"] + rows["other"]) / 3 if energy is None else energy
    out = structure.refine_sections(marks, n, e, (rows["vocals"] > .3).astype(float), level, rows,
                                    solo, club)
    return [(m["label"], m["bar"]) for m in out]


def test_the_biggest_drop_is_the_main_drop():
    plan = [("Intro", 16, .8, 0, 0, .2), ("Buildup", 8, .4, 0, 0, .6), ("Drop", 16, .8, .7, 0, .5),
            ("Breakdown", 16, 0, 0, 0, .5), ("Buildup", 8, .4, 0, 0, .6), ("Drop", 16, 1, 1, 0, .9),
            ("Outro", 16, .8, 0, 0, .1)]
    assert [x for x, _ in refined(plan, club=True)] == [
        "Intro", "Buildup", "Drop", "Breakdown", "Buildup", "Main Drop", "Outro"]
    assert "Main Drop" not in dict(refined(plan[:4] + plan[6:], club=True))  # one drop is the drop


def test_a_voice_without_the_beat_is_a_vocal_break():
    beat = ("Drop", 16, .9, .9, 0, .5)
    plan = [("Intro", 8, .8, 0, 0, .2), beat, ("Breakdown", 16, .1, .1, .9, .4), beat,
            ("Breakdown", 16, .1, .1, 0, .6), beat, ("Verse", 8, .1, .1, .9, .3), beat]
    assert [x for x, _ in refined(plan, club=True)][2::2] == ["Vocal Break", "Breakdown", "Vocal Break"]
    # In a song the verse stays the verse, and nothing breaks before the beat came.
    assert dict((b, x) for x, b in refined(plan))[88] == "Verse"
    assert refined([("Breakdown", 8, 0, 0, .9, .4), beat])[0][0] == "Breakdown"


def test_solos_and_grooves():
    plan = [("Verse", 16, .8, .8, .9, .3), ("Instrumental", 8, .8, .8, 0, .9),
            ("Groove", 8, .8, .8, 0, .4), ("Groove", 8, .8, .8, .9, .4),
            ("Post-Chorus", 8, .8, .8, .9, .4), ("Outro", 8, .5, 0, 0, 0)]
    assert [x for x, _ in refined(plan, solo=range(16, 24))] == [
        "Verse", "Solo", "Instrumental", "Verse", "Chorus", "Outro"]


def test_fade_out_is_an_even_fall_not_a_part_that_stops():
    chorus = [("Verse", 16, .8, .8, .9, .3), ("Chorus", 24, .9, .9, .9, .9)]
    level = np.zeros(40)
    assert refined(chorus, level)[-1] == ("Chorus", 16)
    level[24:] = np.linspace(0, -24, 16)
    assert refined(chorus, level)[-2:] == [("Chorus", 16), ("Fade Out", 24)]
    level[24:32], level[32:] = 0, -12                     # the drums stop: no fade
    assert refined(chorus, level)[-1] == ("Chorus", 16)
    level[32:] = np.linspace(-2, -26, 8)
    assert refined([("Chorus", 32, .9, .9, 0, .9), ("Outro", 8, .5, .5, 0, .5)], level)[-1] == ("Fade Out", 32)


def test_every_type_can_be_reached():
    seen = {"Main Drop", "Drop", "Buildup", "Breakdown", "Vocal Break", "Solo", "Instrumental",
            "Verse", "Chorus", "Fade Out", "Intro", "Outro"}           # by the tests above
    assert seen | {"Pre-Chorus", "Bridge", "Post-Chorus", "Groove", "Break"} == set(cm.SECTION_LABELS)


# ── repeats ──

def test_a_round_of_the_song_that_comes_back_is_recognised():
    rng = np.random.default_rng(5)
    bar = int(4 * BEAT * SR)
    t = np.arange(bar // 4) / SR
    def tune(bars):      # a melody: four notes a bar
        return np.concatenate([np.sin(2 * np.pi * 220 * 2 ** (k / 12) * t) for k in rng.integers(0, 12, 4 * bars)])
    a, b, c = tune(8), tune(8), tune(8)
    song = np.concatenate([a, b, c, a, b])
    stems = np.zeros((4, len(song)), np.int16)
    stems[3] = song * 12000
    downs = np.arange(40) * len(a) / 8 / SR
    again = structure.repeats(stems, downs, len(song) / SR)
    assert all(again[i, i + 24] > .9 for i in range(16))       # a and b, 24 bars later
    assert again[16:24].max() < .3                             # c comes once
    assert np.allclose(again, again.T)
    # What is heard clearly in one round counts in the other.
    cut = np.zeros(40)
    cut[8] = .8
    assert structure._shared(cut, again, 1.0)[0][32] > .7
    assert structure._shared(cut, again, 1.0)[0][20] < .1


def test_a_change_the_model_missed_in_the_second_round_is_found():
    """Bars 0-15 come again as 16-31. Nothing gets louder or quieter at bar 24, so
    only the first round can tell that something new starts there."""
    n = 32
    downs = np.arange(n) * 2.0
    cut = np.zeros(int(n * 2.0 * structure.FPS))
    for bar, sure in ((0, .9), (8, .8), (16, .9), (24, .02)):
        cut[int(bar * 2 * structure.FPS)] = sure
    level = {k: np.zeros(n) for k in ("drums", "bass", "other", "sung")}
    again = np.zeros((n, n))
    for i in range(16):
        again[i, i + 16] = again[i + 16, i] = 1
    labels = np.ones((2, n)) / 2
    assert structure.boundaries(cut, labels, level, downs) == [0, 8, 16]
    assert structure.boundaries(cut, labels, level, downs, again=again) == [0, 8, 16, 24]


def test_each_song_has_its_own_line_between_verse_and_chorus():
    def seg(v, c):
        return {"sung": .9, "label": "Chorus" if c > v else "Verse", "odds": {"Verse": v, "Chorus": c}}
    shy = [seg(.9, .02), seg(.5, .4), seg(.9, .03), seg(.52, .38), seg(.3, .6)]
    structure._verse_or_chorus(shy)
    assert [s["label"] for s in shy] == ["Verse", "Chorus", "Verse", "Chorus", "Chorus"]
    alike = [seg(.55, .4), seg(.5, .42), seg(.6, .35)]        # one kind only: nothing to compare
    structure._verse_or_chorus(alike)
    assert {s["label"] for s in alike} == {"Verse"}


# ── bars and phrases ──

def test_boundaries_heard_off_the_beat_snap_to_the_nearest_downbeat():
    heard, mix, marks, downs = make(CLUB)
    cut = np.zeros_like(heard["cut"])
    rng = np.random.default_rng(3)
    for name, b in marks:
        if name != "Buildup":
            at = int((downs[b] + rng.uniform(-.4, .4) * 4 * BEAT) * 100)  # up to 1.6 beats off
            cut[max(0, at - 2):max(3, at + 3)] = .9
    heard["cut"] = cut
    track = cm.build_sections(structure.analyse(heard, mix))
    music = [s for s in track["sections"] if s["label"] != "Trim"]
    assert [(s["label"], s["start_bar"]) for s in music] == named(marks)
    assert all(s["start_sec"] == track["downbeats"][s["start_bar"]] for s in music[1:])
    assert [s["bar_length"] for s in music] == [f"{p[1]}B" for p in CLUB]


def test_phrases_win_over_a_doubtful_bar_but_not_over_a_sure_one():
    heard = np.zeros(64)
    heard[[16, 33, 48]] = .3, .1, .3
    heard[32] = .08
    assert structure.align_to_phrases([0, 16, 33, 48], 64, heard) == [0, 16, 32, 48]
    heard[33] = .9
    assert structure.align_to_phrases([0, 16, 33, 48], 64, heard) == [0, 16, 33, 48]
    # A song with an extra bar shifts everything after it: only one odd section.
    assert structure.align_to_phrases([0, 16, 25, 41], 57, np.zeros(57)) == [0, 16, 25, 41]


def test_stem_energy_and_vocal_flags_per_section():
    heard, mix, marks, _ = make(POP, club=0.02)
    track = cm.build_sections(structure.analyse(heard, mix))
    by = {s["label"]: s for s in track["sections"]}
    assert set(by["Verse"]["stem_energy"]) == {"drums", "bass", "vocals", "other"}
    assert all(0 <= v <= 1 for s in track["sections"] if s["bar_count"] for v in s["stem_energy"].values())
    assert by["Chorus"]["stem_energy"]["vocals"] > .8 > .2 > by["Instrumental"]["stem_energy"]["vocals"]
    assert by["Chorus"]["stem_energy"]["drums"] > by["Verse"]["stem_energy"]["drums"]
    assert by["Verse"]["has_vocals"] and not by["Instrumental"]["has_vocals"]
    flat = cm.build_sections({**structure.analyse(heard, mix), "bar_stems": None})
    assert flat["sections"][1]["stem_energy"] is None      # an analysis without the models


# ── songs that were cut, and songs that are played ──

def peaks_at(times, seconds, fps=50):
    """A beat curve with a peak at each time."""
    at = np.arange(int(seconds * fps)) / fps
    return 12 * np.exp(-0.5 * (np.abs(at[:, None] - np.asarray(times)[None]).min(1) / 0.02) ** 2) - 6


def test_a_cut_song_gets_an_exact_grid_on_each_side():
    beat, silent = 60 / 126, np.zeros(200 * 8000, np.float32)
    first, second = 0.30 + beat * np.arange(210), 100.17 + beat * np.arange(205)
    rng = np.random.default_rng(3)
    true = np.concatenate([first[first < 99.9], second])
    off = structure.beat_grid(peaks_at(true + rng.normal(0, 0.006, len(true)), 200), silent, 200, 8000)
    beats, period, steady = off
    assert period == pytest.approx(60 / 126) and not steady                                     # one grid for Serato would be wrong
    mine = beats[beats < true[-1] + 0.1]
    assert np.abs(mine[:, None] - true[None]).min(1).max() < 0.01


def test_people_playing_are_followed_beat_by_beat():
    pace = 0.5 + 0.03 * np.sin(np.arange(380) / 40)
    true = 0.5 + np.cumsum(pace)
    beats, _, steady = structure.beat_grid(peaks_at(true, 192), np.zeros(192 * 8000, np.float32), 192, 8000)
    assert not steady and np.abs(beats[:, None] - true[None]).min(1)[2:-4].max() < 0.03


def test_the_count_of_four_survives_a_weak_stretch():
    beats = 0.5 * np.arange(400)
    down = np.full(int(200 * 50) + 9, -4.0)
    for i in range(0, 400):  # for a while the third beat sounds like the first
        if i % 4 == (2 if 250 < i < 268 else 0):
            down[int(round(beats[i] * 50))] = 1.2
    ones = structure.bar_starts(beats, down)
    assert set(np.diff(ones)) == {4} and ones[0] == 0
