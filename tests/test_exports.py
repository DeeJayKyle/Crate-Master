"""Playing order of CrateMate's crates, rekordbox and Traktor files, key estimate."""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cratemate as cm  # noqa: E402
from cratemate import structure  # noqa: E402
from test_tracksense import club_ts, config, crate_dir, lib, songs  # noqa: E402,F401


def test_playing_order_climbs_in_matching_keys():
    t = [{"energy": e, "bpm": b, "camelot": k} for e, b, k in (
        (9, 128, "8A"), (3, 120, "5A"), (3, 121, "8A"), (4, 122, "6A"), (7, 126, "8B"),
        (5, 124, "7A"), (9, 127, "9A"))]
    out = cm.set_flow(t)
    assert sorted(map(id, out)) == sorted(map(id, t))
    energy = [x["energy"] for x in out]
    assert energy == sorted(energy)
    steps = [cm._camelot_distance(a["camelot"], b["camelot"]) for a, b in zip(out, out[1:])]
    assert sum(s <= 1 for s in steps) >= 4


def test_playing_order_with_little_known():
    assert cm.set_flow([]) == []
    t = [{"energy": None, "bpm": None, "camelot": ""} for _ in range(5)]
    assert len(cm.set_flow(t)) == 5


def test_crates_are_sorted_and_tiers_are_left(lib):  # noqa: F811
    files = [lib / f"T{i}.mp3" for i in range(4)]
    rel = [f.relative_to(f.anchor).as_posix() for f in files]
    warm, peak = "Energy%%01-03 Warmup", "Energy%%07-08 Peak"
    user = crate_dir() / "Mine.crate"
    user.write_bytes(cm.new_serato_crate(rel[::-1]))
    old = cm.new_serato_crate([rel[3], rel[0]]) + b"zzzz\0\0\0\x01x"
    (crate_dir() / f"{warm}.crate").write_bytes(old)
    cm.save_config({**cm.load_config(), "auto_crates": [str(crate_dir() / f"{warm}.crate")]})
    flow = {cm._path_key(str(f)): {"energy": e, "bpm": 120 + i, "camelot": "8A"}
            for i, (f, e) in enumerate(zip(files, (3, 2, 1, 7)))}
    undo = []
    cm.export_serato_crates({warm: files[:3], peak: [files[3]]}, lib, undo=undo, flow=flow)
    now = (crate_dir() / f"{warm}.crate").read_bytes()
    assert cm.parse_serato_crate(now) == [rel[2], rel[1], rel[0]]     # 3 moved up a tier
    assert now.endswith(b"zzzz\0\0\0\x01x")                           # the rest is untouched
    assert cm.parse_serato_crate((crate_dir() / f"{peak}.crate").read_bytes()) == [rel[3]]
    assert cm.parse_serato_crate(user.read_bytes()) == rel[::-1]
    for a in reversed(undo):
        assert cm._undo_crate(a) is None
    assert (crate_dir() / f"{warm}.crate").read_bytes() == old
    assert not (crate_dir() / f"{peak}.crate").exists()


def test_a_tier_is_left_even_when_nothing_joins_it(lib):  # noqa: F811
    f = lib / "T.mp3"
    warm, peak = "Energy%%01-03 Warmup", "Energy%%07-08 Peak"
    (crate_dir() / f"{warm}.crate").write_bytes(cm.new_serato_crate([f.relative_to(f.anchor).as_posix()]))
    cm.export_serato_crates({peak: [f]}, lib, flow={})
    assert (crate_dir() / f"{warm}.crate").exists()                   # a crate of the user's own
    cm.save_config({**cm.load_config(), "auto_crates": [str(crate_dir() / f"{warm}.crate")]})
    undo = []
    cm.export_serato_crates({peak: [f]}, lib, flow={}, undo=undo)
    assert not (crate_dir() / f"{warm}.crate").exists()               # CrateMate's: never left empty
    cm._undo_crate(undo[0])
    assert (crate_dir() / f"{warm}.crate").exists()


def test_genre_crates():
    t = {"peak_energy": 5, "intro_bars": 0, "vocal_tag": "Inst"}
    assert cm.axis_crates_for({**t, "genre": "UK Drum & Bass", "country": "United Kingdom"})[0] == \
        "Genres%%United Kingdom%%UK Drum & Bass"
    assert cm.axis_crates_for({**t, "genre": "Fuji / Juju", "country": "Nigeria"})[0] == "Genres%%Nigeria%%Fuji Juju"
    assert not any("Genre" in c for c in cm.axis_crates_for({**t, "genre": ""}))


def test_rekordbox_and_traktor_files(lib, tmp_path):  # noqa: F811
    cm.auto_cue(lib)
    cm.scan_library(quiet=True)
    cm.export_dj_software(["rekordbox", "traktor"], dry_run=True)
    assert not (lib / "_CrateMate").exists()
    made = cm.export_dj_software(["rekordbox", "traktor"])
    assert [m["tracks"] for m in made] == [2, 2]
    cues = cm.read_serato_cues(lib / "DJ - Song.mp3")

    x = ET.parse(lib / "_CrateMate" / "rekordbox.xml").getroot()
    track = next(t for t in x.iter("TRACK") if t.get("Location", "").endswith(".mp3"))
    assert track.get("Location").startswith("file://localhost/") and "%20" in track.get("Location")
    marks = track.findall("POSITION_MARK")
    assert [(m.get("Name"), int(m.get("Num")) + 1) for m in marks] == \
        [(c["name"], c["slot"]) for c in cues]
    assert float(marks[0].get("Start")) == pytest.approx(cues[0]["sec"], abs=0.002)
    assert float(track.find("TEMPO").get("Bpm")) == 124
    ids = {t.get("TrackID") for t in x.find("COLLECTION")}
    assert {t.get("Key") for t in x.find("PLAYLISTS").iter("TRACK")} == ids

    n = ET.parse(lib / "_CrateMate" / "traktor.nml").getroot()
    entry = next(e for e in n.find("COLLECTION") if e.find("LOCATION").get("FILE").endswith(".mp3"))
    hot = [c for c in entry.findall("CUE_V2") if c.get("HOTCUE") != "-1"]
    assert [c.get("NAME") for c in hot] == [c["name"] for c in cues]
    assert float(hot[0].get("START")) == pytest.approx(cues[0]["sec"] * 1000, abs=2)
    loc = entry.find("LOCATION")
    keys = {k.get("KEY") for k in n.iter("PRIMARYKEY")}
    assert loc.get("VOLUME") + loc.get("DIR") + loc.get("FILE") in keys


def test_odd_characters_dont_break_the_file():
    t = {"path": "/m/a.mp3", "file": Path("/m/a & b.mp3"), "title": "A\x00B <é>", "artist": "",
         "album": None, "genre": None, "size": 1, "duration": None, "year": None, "bitrate": None,
         "bpm": None, "comment": "x\x07", "camelot": "", "grid": None, "cues": []}
    assert ET.fromstring(cm.rekordbox_xml([t], {})).find("COLLECTION")[0].get("Name") == "AB <é>"
    ET.fromstring(cm.traktor_nml([t], {"P": [t]}))


@pytest.mark.parametrize("shift,want", [(0, "8A"), (7, "9A"), (3, "5A")])
def test_key_estimate(shift, want):
    t = np.arange(44100 * 20) / 44100
    y = np.zeros(len(t))
    for i, chord in enumerate([(57, 60, 64), (62, 65, 69), (64, 67, 71), (57, 60, 64)] * 5):
        a, b = i * 44100, (i + 1) * 44100
        for m in chord:
            for h in (1, 2, 3):
                y[a:b] += np.sin(2 * np.pi * 440 * 2 ** ((m + shift - 69) / 12) * h * t[a:b]) / h
    z = (y / abs(y).max() * 20000).astype(np.int16)
    assert structure.camelot_of(z) == structure.camelot_of(z[::2] / 32768, 22050) == want
