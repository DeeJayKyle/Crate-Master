"""Song sections, cue points, energy comments and Serato crates.

The audio is synthetic with a known structure; the crate and tag tests check
the exact bytes Serato reads."""

import base64
import json
import shutil
import struct
import sys
from pathlib import Path

import pytest

pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cratemate as cm  # noqa: E402
from song_fixture import CLUB, song, write_audio  # noqa: E402
from test_engine import EngineClient  # noqa: E402

if not shutil.which("ffmpeg"):
    pytest.skip("needs ffmpeg", allow_module_level=True)

BAR = 4 * 60 / 124


@pytest.fixture(scope="session")
def songs(tmp_path_factory):
    """The club song as WAV, MP3 and FLAC, with silence at both ends."""
    d = tmp_path_factory.mktemp("songs")
    y, marks = song(CLUB, lead_silence=2.0, tail_silence=4.0)
    return {ext: write_audio(d / f"song{ext}", y) for ext in (".wav", ".mp3", ".flac")} | {
        "marks": marks}


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    for name in dir(cm):
        value = getattr(cm, name)
        if name.isupper() and isinstance(value, Path) and value != cm.CONFIG_DIR and \
                cm.CONFIG_DIR in value.parents:
            monkeypatch.setattr(cm, name, cfg / value.name)
    monkeypatch.setattr(cm, "CONFIG_DIR", cfg)
    monkeypatch.setattr(cm, "serato_running", lambda: False)
    monkeypatch.setattr(cm, "_confirm", lambda text: True)
    monkeypatch.setattr(cm.Path, "home", lambda: tmp_path / "home")
    return cfg


@pytest.fixture(scope="session")
def club_ts(songs):
    return cm.analyze_tracksense(songs[".mp3"])


@pytest.fixture
def track(club_ts):
    return cm.build_sections(json.loads(json.dumps(club_ts)))


@pytest.fixture
def lib(tmp_path, songs, config, club_ts):
    """A library with the song in it, a Serato folder and a primed cache."""
    d = tmp_path / "Library"
    d.mkdir()
    for ext in (".mp3", ".flac"):
        shutil.copy(songs[ext], d / f"DJ - Song{ext}")
        sound = cm._tracksense_cached(d / f"DJ - Song{ext}")[0].rpartition(":")[2]
        key = f"{cm.TRACKSENSE_CACHE_PREFIX}{club_ts['version']}:{sound}"
        cm.catalog()[key] = {"t": 1, "ts": json.loads(json.dumps(club_ts))}
    serato = tmp_path / "drive" / "_Serato_"
    (serato / "Subcrates").mkdir(parents=True)
    cm.save_config({"library_dir": str(d), "serato_dir": str(serato)})
    return d


def fake_track(labels, bars=16, energy=5, vocals=()):
    """A track straight from section names, for the cue rules."""
    n = len(labels) * bars
    return cm.build_sections({
        "bpm": 120.0, "steady": True, "duration": n * 2.0, "trim": [0.0, n * 2.0],
        "downbeats": [i * 2.0 for i in range(n)], "bar_energy": [energy / 10] * n,
        "vocal_segments": list(vocals), "marks": [{"label": x, "bar": i * bars}
                                        for i, x in enumerate(labels)]})


# ── analysis ──

def test_finds_grid_and_sections(songs, track):
    assert track["bpm"] == 124 and track["steady"]
    got = [(s["label"], s["start_sec"]) for s in track["sections"]]
    assert [g[0] for g in got] == ["Trim", "Intro", "Verse", "Buildup", "Drop", "Breakdown",
                                   "Buildup", "Drop", "Outro", "Trim"]
    for (_, at), (_, want) in zip(got[1:-1], songs["marks"]):
        assert at == pytest.approx(want, abs=0.02)  # on the beat, not just near it
    assert [s["bar_count"] for s in track["sections"][1:-1]] == [16, 16, 8, 16, 16, 8, 16, 16]
    assert [s["bar_length"] for s in track["sections"][:4]] == ["", "16B", "16B", "8B"]
    assert [s["start_bar"] for s in track["sections"][1:-1]] == [0, 16, 32, 40, 56, 72, 80, 96]
    assert track["intro_bars"] == 16
    assert all(s["color"] == cm.SECTION_COLORS[s["label"]] for s in track["sections"])


def test_energy_follows_the_music(track):
    by = {s["label"]: s["energy_1_to_10"] for s in track["sections"]}
    assert by["Drop"] >= 8 and by["Drop"] == track["peak_energy"]
    assert by["Intro"] <= 4 and by["Breakdown"] <= 4 and by["Outro"] <= 4
    assert by["Intro"] < by["Verse"] < by["Drop"]


def test_vocal_strip(songs, track):
    verse = dict((n, t) for n, t in songs["marks"])["verse"]
    assert len(track["vocal_segments"]) == 1
    a, b = track["vocal_segments"][0]
    assert a == pytest.approx(verse, abs=1) and b == pytest.approx(verse + 16 * BAR, abs=1)
    assert [s["label"] for s in track["sections"] if s["has_vocals"]] == ["Verse"]
    assert track["vocal_tag"] == "Vocal"


@pytest.mark.parametrize("bpm", [100, 126, 174])
def test_other_tempos(tmp_path, bpm):
    y, marks = song([("intro", 8), ("groove", 16), ("buildup", 8), ("drop", 16), ("outro", 16)],
                    bpm=bpm)
    t = cm.build_sections(cm.analyze_tracksense(write_audio(tmp_path / "a.flac", y)))
    assert t["bpm"] == (87 if bpm == 174 else bpm) and t["steady"]  # 174 is above the range in Settings
    starts = [s["start_sec"] for s in t["sections"]]
    for _, at in marks:
        assert min(abs(s - at) for s in starts) < 0.02


def test_unusable_audio_is_refused(tmp_path):
    import numpy as np
    for name, y in (("silent", np.zeros(22050 * 40)), ("short", np.ones(22050 * 5) * .1)):
        with pytest.raises(ValueError):
            cm.analyze_tracksense(write_audio(tmp_path / f"{name}.flac", y))
    (tmp_path / "bad.mp3").write_bytes(b"not music")
    with pytest.raises(ValueError):
        cm.analyze_tracksense(tmp_path / "bad.mp3")


def test_classifier_reaches_every_section_type():
    def seg(level, bass=None, bars=16, rise=0.0, vocal=0.0):
        return {"level": level, "bass": level if bass is None else bass, "bars": bars,
                "rise": rise, "vocal": vocal}
    dance = cm.classify_sections([
        seg(.3), seg(.6), seg(.55, bars=8, rise=.5), seg(1), seg(.9), seg(.2, bars=4),
        seg(.6, vocal=.8), seg(.2), seg(.5, bars=8), seg(1), seg(.3)], dance=True)
    assert dance == ["Intro", "Groove", "Buildup", "Drop", "Groove", "Break", "Verse",
                     "Breakdown", "Buildup", "Drop", "Outro"]
    pop = cm.classify_sections([
        seg(.3), seg(.5, vocal=.9), seg(.6, bars=8, vocal=.9), seg(1, vocal=.9),
        seg(.6, bars=8), seg(.55), seg(1, vocal=.9), seg(.5, vocal=.9),
        seg(1, vocal=.9), seg(.2)], dance=False)
    assert pop == ["Intro", "Verse", "Pre-Chorus", "Chorus", "Post-Chorus", "Instrumental",
                   "Chorus", "Bridge", "Chorus", "Outro"]


def test_cache_survives_tag_changes(lib, monkeypatch):
    f = lib / "DJ - Song.mp3"
    monkeypatch.setattr(cm, "_decode_mono", lambda p: pytest.fail("analysed again"))
    cm.analyze_tracksense(f)
    cm.write_energy_comment(f, "[E5] [Inst] [8B Intro]")
    cm.analyze_tracksense(f)
    cm.save_catalog_cache()
    cm.catalog().close()
    cm.analyze_tracksense(f)  # from catalog.db
    monkeypatch.setattr(cm, "_audio_fingerprint", lambda p: pytest.fail("read again"))
    cm.analyze_tracksense(f)  # unchanged file: not even hashed


def test_the_catalog_holds_every_section(songs, config):
    cm.analyze_tracksense(songs[".flac"])
    cm.save_catalog_cache()
    cm.catalog().close()
    ts = cm._tracksense_cached(songs[".flac"])[1]     # read again from catalog.db
    built = cm.build_sections(ts)["sections"]
    assert ts["sections"] == [{k: v for k, v in s.items() if k != "color"} for s in built]
    assert [s["bar_count"] for s in ts["sections"]][1:-1] == [16, 16, 8, 16, 16, 8, 16, 16]


def test_cache_limits_keep_analyses(config):
    old = {f"k{i}": {"t": 9e9, "r": {}} for i in range(cm.CATALOG_CACHE_MAX + 10)}
    for k, v in {**old, "tracksense:1:x": {"t": 1, "ts": {}}}.items():
        cm.catalog()[k] = v
    cm.save_catalog_cache()
    assert "tracksense:1:x" in cm.catalog()
    assert cm.catalog().run("SELECT count(*) FROM cache") == [(cm.CATALOG_CACHE_MAX + 1,)]


# ── cues ──

def test_cue_names():
    assert [cm.cue_name("Buildup", 8), cm.cue_name("Verse", -2), cm.cue_name("Drop", 0)] == \
        ["Buildup + 8", "Verse - 2", "Drop"]


def test_automatic_preset(track):
    cues = cm.generate_magic_cues(track)
    assert [(c["slot"], c["name"]) for c in cues] == list(enumerate(
        ["Mix-In", "Vocal-In", "Buildup", "Drop", "Breakdown", "Buildup", "Drop", "Mix-Out"], 1))
    assert cues[3]["color"] == cm.SECTION_COLORS["Drop"]
    assert cues[0]["color"] == cm.SECTION_COLORS["Intro"]
    assert cues[-1]["color"] == cm.SECTION_COLORS["Outro"]
    assert all(c["sec"] == track["downbeats"][c["bar"]] for c in cues)


def test_vocal_warnings_stand_on_downbeats_outside_the_voice():
    t = fake_track(["Intro", "Instrumental", "Drop", "Outro"], vocals=[[37.2, 60], [70, 84.9]])
    assert (t["vocal_in"]["bar"], t["vocal_out"]["bar"]) == (18, 43)  # 36 s and 86 s
    names = {c["name"]: c for c in cm.generate_magic_cues(t)}
    assert names["Vocal-In"]["bar"] == 18 and names["Vocal-Out"]["bar"] == 43
    assert names["Vocal-In"]["color"] == names["Vocal-Out"]["color"]
    assert "Vocal-In" not in [c["name"] for c in cm.generate_magic_cues(fake_track(["Intro", "Drop"]))]


def test_special_cues_keep_their_names_when_edited():
    t = fake_track(["Intro", "Drop", "Outro"], vocals=[[37.5, 60]])
    cues = [{"slot": c["slot"], "bar": c["bar"], "name": c["name"]}
            for c in cm.generate_magic_cues(t, "mix_points")]
    assert [c["name"] for c in cm._manual_cues(t, cues)] == [c["name"] for c in cues]
    moved = cm._manual_cues(t, [{"slot": 1, "bar": 20, "name": "Mix-Out"}])
    assert moved[0]["name"] == "Drop + 4"        # no longer where one mixes out


def test_names_from_before_still_work():
    """Edits, presets and colours saved by an earlier version."""
    t = fake_track(["Intro", "Groove", "Buildup", "Drop", "Break", "Outro"])
    assert [s["label"] for s in t["sections"]] == ["Intro", "Groove", "Buildup", "Drop", "Break", "Outro"]
    cm.save_config({"section_colors": {"Buildup": "#010203", "Groove": "#040506"},
                    "cue_presets": {"Old": {"slots": [
                        {"slot": 2, "section": "Buildup", "nth": 1, "offset": 0}]}}})
    assert cm.section_colors()["Buildup"] == "#010203"
    assert [(c["slot"], c["name"]) for c in cm.generate_magic_cues(t, "Old")] == [(2, "Buildup")]


def test_mix_points_and_vocal_presets():
    t = fake_track(["Intro", "Instrumental", "Buildup", "Drop", "Breakdown", "Verse", "Outro"], 32)
    cues = cm.generate_magic_cues(t, "mix_points")
    assert [c["name"] for c in cues] == ["Intro", "Mix-In", "Buildup", "Drop", "Breakdown",
                                         "Mix-Out - 16", "Mix-Out - 8", "Mix-Out"]
    outro = cues[-1]["bar"]
    assert [c["bar"] for c in cues[-3:]] == [outro - 16, outro - 8, outro]
    t = fake_track(["Intro", "Verse", "Pre-Chorus", "Chorus", "Vocal Break", "Bridge", "Outro"])
    assert [c["name"] for c in cm.generate_magic_cues(t, "vocal_sections")] == [
        "Intro", "Verse", "Pre-Chorus", "Chorus", "Vocal Break", "Bridge", "Outro"]


def test_custom_preset_pins_pads():
    cm.save_cue_preset("Mine", [{"slot": 1, "section": "Drop", "nth": 1, "offset": -8},
                                {"slot": 4, "section": "Bridge", "nth": 1, "offset": 0},
                                {"slot": 5, "section": "Drop", "nth": 2, "offset": 0}])
    t = fake_track(["Intro", "Drop", "Breakdown", "Drop", "Outro"])
    pinned = cm.generate_magic_cues(t, "custom")
    assert [(c["slot"], c["name"], c["bar"]) for c in pinned] == [(1, "Drop - 8", 8),
                                                                  (5, "Drop", 48)]
    assert [c["slot"] for c in cm.generate_magic_cues(t, "Mine", pin_to_slots=False)] == [1, 2]
    with pytest.raises(ValueError):
        cm.save_cue_preset("automatic", [{"slot": 1, "section": "Drop"}])
    with pytest.raises(ValueError):
        cm.save_cue_preset("X", [{"slot": 9, "section": "Drop"}])


def test_edits_relabel_split_and_place_cues(club_ts):
    marks = [{"label": "Intro", "bar": 0}, {"label": "Solo", "bar": 16, "energy": 7},
             {"label": "Chorus", "bar": 24}]
    p = cm.tracksense_payload(Path("a.mp3"), club_ts, edit={
        "sections": marks, "cues": [{"slot": 3, "bar": 20}, {"slot": 1, "bar": 16}]})
    music = [s for s in p["sections"] if s["label"] != "Trim"]
    assert [(s["label"], s["bar_count"]) for s in music][:2] == [("Intro", 16), ("Solo", 8)]
    assert music[1]["energy_1_to_10"] == 7
    assert [(c["slot"], c["name"]) for c in p["cues"]] == [(1, "Solo"), (3, "Solo + 4")]
    assert music[1]["cue_slot"] == 1
    with pytest.raises(ValueError):
        cm.build_sections(club_ts, [{"label": "Nope", "bar": 0}])


# ── corrections stay ──

def labels(p):
    return [s["label"] for s in p["sections"] if s["label"] != "Trim"]


def test_corrected_sections_are_kept_everywhere(lib, monkeypatch):
    mp3 = lib / "DJ - Song.mp3"
    heard = cm.tracksense_payload(mp3, cm.analyze_tracksense(mp3))
    marks = [{"label": s["label"], "bar": s["start_bar"]} for s in heard["sections"] if s["bar_count"]]
    marks[1] = {"label": "Vocal Break", "bar": 16, "energy": 9}
    edits = {str(mp3): {"sections": marks}}
    cm.auto_cue(lib, dry_run=True, targets=[mp3], edits=edits)
    assert "corrected" in heard and not heard["corrected"]
    assert labels(cm.tracksense_payload(mp3, cm.analyze_tracksense(mp3)))[1] == "Verse"  # only a preview

    cm.auto_cue(lib, targets=[mp3], edits=edits)
    cm.catalog().close()
    moved = lib / "Elsewhere.mp3"
    mp3.rename(moved)
    p = cm.tracksense_payload(moved, cm.analyze_tracksense(moved))
    assert labels(p)[1] == "Vocal Break" and p["corrected"]
    assert p["sections"][2]["energy_1_to_10"] == 9 and p["sections"][2]["energy_set"]

    # A new version listens again, and counts its bars from one bar later.
    raw = cm.catalog().get(cm._tracksense_cached(moved)[0])["ts"]
    assert [m["label"] for m in raw["marks"]][1] == "Verse"              # what was heard is untouched
    shifted = {**raw, "version": 99, "downbeats": raw["downbeats"][1:], "bar_energy": raw["bar_energy"][1:]}
    monkeypatch.setattr(cm.tracksense, "_SIMPLE_VERSION", 99)
    monkeypatch.setattr(cm.tracksense.neural, "neural_ready", lambda: False)
    monkeypatch.setattr(cm.tracksense, "_simple_analysis", lambda f, **k: json.loads(json.dumps(shifted)))
    again = cm.build_sections(cm.analyze_tracksense(moved))
    at = next(s for s in again["sections"] if s["label"] == "Vocal Break")
    assert at["start_bar"] == 15 and at["start_sec"] == raw["downbeats"][16]


def test_corrections_can_be_undone_or_dropped(lib):
    mp3 = lib / "DJ - Song.mp3"
    edit = {"sections": [{"label": "Intro", "bar": 0}, {"label": "Solo", "bar": 16}]}
    now = lambda: labels(cm.tracksense_payload(mp3, cm._tracksense_cached(mp3)[1]))  # noqa: E731
    first = now()
    cm.auto_cue(lib, targets=[mp3], edits={str(mp3): edit})
    assert now() == ["Intro", "Solo"]
    # Seeing and then writing what was detected drops the correction ...
    ts = cm._tracksense_cached(mp3)[1]
    p = cm.tracksense_payload(mp3, ts, edit={"sections": []})
    assert labels(p) == first and not p["corrected"] and now() == ["Intro", "Solo"]
    cm.auto_cue(lib, targets=[mp3], edits={str(mp3): {"sections": []}})
    assert now() == first
    cm.undo_last_operation()                                # ... and undo brings it back
    assert now() == ["Intro", "Solo"]
    cm.undo_last_operation()
    assert now() == first and cm.read_serato_cues(mp3) == []


# ── Serato tags ──

def test_markers2_layout():
    cue = {"slot": 2, "sec": 1.5, "color": "#CC0000", "name": "Drop é"}
    raw = cm.encode_serato_markers2([("COLOR", b"\0\xff\xff\xff"), cm._cue_entry(cue)])
    assert len(raw) == 470 and raw[:2] == b"\x01\x01"
    body = base64.b64decode(raw[2:].split(b"\0")[0].replace(b"\n", b"") + b"==")
    name = "Drop é".encode() + b"\0"
    assert body.rstrip(b"\0") == (
        b"\x01\x01COLOR\0\0\0\0\x04\0\xff\xff\xffCUE\0" + struct.pack(">I", 12 + len(name))
        + b"\0\x01\x00\x00\x05\xdc\0\xcc\0\0\0\0" + name).rstrip(b"\0")
    assert cm.serato_cues_from(cm.parse_serato_markers2(raw)) == [cue]


def test_beatgrid_layout():
    raw = cm.encode_serato_beatgrid(0.5, 128)
    assert raw == b"\x01\x00\x00\x00\x00\x01" + struct.pack(">ff", .5, 128) + b"\0"
    assert cm.parse_serato_beatgrid(raw) == [(0.5, 128.0)]


@pytest.mark.parametrize("ext", [".mp3", ".flac"])
def test_cues_round_trip_and_undo(lib, track, ext):
    f = lib / f"DJ - Song{ext}"
    cues = cm.generate_magic_cues(track)
    status, action = cm.write_serato_cues(f, cues, track["bpm"], track["downbeats"])
    assert status == "written"
    got = cm.read_serato_cues(f)
    assert [(c["slot"], c["name"], c["color"]) for c in got] == \
        [(c["slot"], c["name"], c["color"]) for c in cues]
    assert all(abs(a["sec"] - b["sec"]) < 0.001 for a, b in zip(got, cues))
    grid = cm.parse_serato_beatgrid(cm._RawTags(f).get("Serato BeatGrid"))
    assert grid == [(pytest.approx(track["downbeats"][0]), 124.0)]
    assert cm.write_serato_cues(f, cues[:1])[0] == "kept"
    assert cm.write_serato_cues(f, cues[:1], overwrite=True)[0] == "written"
    assert len(cm.read_serato_cues(f)) == 1
    json.dumps(action)
    assert cm._undo_one(action) is None
    assert cm.read_serato_cues(f) == []
    assert cm._RawTags(f).get("Serato BeatGrid") is None


def test_loops_colour_grid_and_old_tag_are_kept(lib):
    f = lib / "DJ - Song.mp3"
    loop = ("LOOP", b"\0\0" + struct.pack(">II", 1000, 2000) + b"\xff" * 4 + b"\0\x27\xaa\xe1\0\0\0")
    mine = [("COLOR", b"\0\x99\0\0"), cm._cue_entry(
        {"slot": 1, "sec": 3.0, "color": "#CC0000", "name": "mine"}), loop]
    old = cm._markers1_with_cues(b"\x02\x05\0\0\0\x0e" + b"\0" * 22 * 14 + b"\x07\x7f\x7f\x7f",
                                 [{"slot": 1, "sec": 3.0, "color": "#CC0000"}])
    tags = cm._RawTags(f)
    tags.put("Serato Markers2", cm.encode_serato_markers2(mine))
    tags.put("Serato Markers_", old)
    tags.put("Serato BeatGrid", cm.encode_serato_beatgrid(1.0, 90))
    tags.save()
    before = f.read_bytes()
    new = [{"slot": 2, "sec": 5.0, "color": "#00CC00", "name": "Drop"}]
    assert cm.write_serato_cues(f, new, 124, [0.0]) == ("kept", None)
    assert f.read_bytes() == before
    status, action = cm.write_serato_cues(f, new, 124, [0.0], overwrite=True)
    tags = cm._RawTags(f)
    names = [n for n, _ in cm.parse_serato_markers2(tags.get("Serato Markers2"))]
    assert names == ["COLOR", "CUE", "LOOP"]
    assert cm.parse_serato_beatgrid(tags.get("Serato BeatGrid")) == [(1.0, 90.0)]
    v1 = tags.get("Serato Markers_")
    assert len(v1) == len(old) and v1[6] == 0x7F and v1[28] == 0  # slot 1 empty, 2 set
    assert v1[28:33] == b"\0" + bytes([0, 0, 39, 8])  # 5000 ms, 7 bits a byte
    cm._undo_one(action)
    assert cm._RawTags(f).get("Serato Markers_") == old
    assert cm.read_serato_cues(f)[0]["name"] == "mine"


# ── comments ──

def test_comment_text(track):
    assert cm.energy_comment(track) == (
        f"[E{track['peak_energy']}] [Vocal] [16B Intro] "
        "Intro→Verse→Buildup→Drop→Breakdown→Buildup→Drop→Outro")
    assert cm.merge_energy_comment(cm.energy_comment(track), "new") == "new"  # found again, whole


def test_comment_keeps_notes():
    a, b = "[E8] [Vocal] [16B Intro] Intro→Post-Chorus→Outro", "[E10] [Inst] [8B Intro] Intro→Drop"
    assert cm.merge_energy_comment("", a) == a
    both = cm.merge_energy_comment("play after midnight [vinyl]", a)
    assert both == f"play after midnight [vinyl] {a}"
    assert cm.merge_energy_comment(both + " great!", b) == f"play after midnight [vinyl] {b} great!"
    assert cm.merge_energy_comment(b, b) == b


@pytest.mark.parametrize("ext", [".mp3", ".flac", ".m4a"])
def test_comment_write_and_undo(lib, songs, ext):
    import mediafile
    f = lib / f"DJ - Song{ext}"
    if ext == ".m4a":
        write_audio(f, song([("intro", 2)])[0])
    mf = mediafile.MediaFile(str(f))
    mf.comments = "my note"
    mf.save()
    action = cm.write_energy_comment(f, "[E5] [Inst] [8B Intro]")
    assert mediafile.MediaFile(str(f)).comments == "my note [E5] [Inst] [8B Intro]"
    assert cm.write_energy_comment(f, "[E5] [Inst] [8B Intro]") is None
    assert cm._undo_one(action) is None
    assert mediafile.MediaFile(str(f)).comments == "my note"


# ── crates ──

def crate_dir():
    return Path(cm.load_config()["serato_dir"]) / "Subcrates"


def test_crate_binary():
    raw = cm.new_serato_crate(["Music/A é.mp3"])
    assert raw.startswith(b"vrsn\0\0\0\x38" + "1.0/Serato ScratchLive Crate".encode("utf-16-be"))
    p = "Music/A é.mp3".encode("utf-16-be")
    assert raw.endswith(b"otrk" + struct.pack(">I", len(p) + 8) + b"ptrk"
                        + struct.pack(">I", len(p)) + p)
    assert cm.parse_serato_crate(raw) == ["Music/A é.mp3"]
    with pytest.raises(ValueError):
        cm.parse_serato_crate(raw[:-3])


def test_energy_crates_for():
    t = fake_track(["Intro", "Drop", "Outro"], energy=10)
    def crates(t):
        return [c for c in cm.axis_crates_for({"energy": t["peak_energy"], "intro": t["intro_bars"],
                                               "vocal": t["vocal_tag"]}) if "Decades" not in c]
    assert crates(t) == ["Energy%%09-10 Banger", "CrateMate%%Mix Ready%%16+ Bar Intro",
                         "CrateMate%%Mix Ready%%Instrumental"]
    t = fake_track(["Intro", "Drop"], bars=8, energy=1)
    assert crates(t)[:2] == ["Energy%%01-03 Warmup", "CrateMate%%Mix Ready%%Quick Drop (8B Intro)"]


def test_crates_merge_and_undo(lib):
    f = lib / "DJ - Song.mp3"
    crate = crate_dir() / "CrateMate%%Energy%%07-08 Peak.crate"
    original = cm.new_serato_crate(["Other/Mine.mp3"]) + b"zzzz\0\0\0\x01x"  # unknown chunk
    crate.write_bytes(original)
    name, undo = crate.stem, []
    cm.export_serato_crates({name: [f]}, lib, dry_run=True, undo=undo)
    assert crate.read_bytes() == original and not undo
    cm.export_serato_crates({name: [f]}, lib, undo=undo)
    rel = f.relative_to(f.anchor).as_posix()
    assert crate.read_bytes().startswith(original)
    assert cm.parse_serato_crate(crate.read_bytes()) == ["Other/Mine.mp3", rel]
    assert cm.export_serato_crates({name: [f]}, lib)[0]["added"] == 0
    assert list((cm.CONFIG_DIR / "serato-backups").glob("*.zip"))
    # Serato added a track since: only CrateMate's own entry is taken out.
    crate.write_bytes(crate.read_bytes() + cm._crate_track("Later/New.mp3"))
    assert cm._undo_one(undo[0]) is None
    assert cm.parse_serato_crate(crate.read_bytes()) == ["Other/Mine.mp3", "Later/New.mp3"]


def test_serato_open_blocks_crates(lib, monkeypatch):
    monkeypatch.setattr(cm, "serato_running", lambda: True)
    with pytest.raises(ValueError, match="Close Serato"):
        cm.export_serato_crates({"CrateMate": [lib / "DJ - Song.mp3"]}, lib)
    assert cm._serato_in_process_list('"Serato DJ Pro.exe","42","Console"\n')
    assert cm._serato_in_process_list("Finder\nSerato DJ Lite\n")
    assert not cm._serato_in_process_list('"SeratoVirtualAudio.exe","1"\nfirefox\n')


def test_targets(lib):
    mp3, flac = lib / "DJ - Song.mp3", lib / "DJ - Song.flac"
    rel = [f.relative_to(f.anchor).as_posix() for f in (mp3, flac)]
    (crate_dir() / "House%%Deep.crate").write_bytes(cm.new_serato_crate(rel + ["gone.mp3"]))
    (crate_dir() / "Set.crate").write_bytes(cm.new_serato_crate(rel[:1]))
    assert cm.resolve_cue_targets("house / deep", lib) == [mp3, flac]
    assert cm.resolve_cue_targets(crate_dir() / "Set.crate", lib) == [mp3]
    assert sorted(cm.resolve_cue_targets("all-crates", lib)) == sorted([mp3, flac])  # once each
    assert cm.resolve_cue_targets(mp3, lib) == [mp3]
    with pytest.raises(ValueError):
        cm.resolve_cue_targets("nope", lib)


# ── the whole run ──

def tree(*roots):
    return {str(f): f.read_bytes() for r in roots for f in Path(r).rglob("*") if f.is_file()}


def test_preview_apply_undo(lib, capsys):
    reports = []
    old = cm.HOOKS.report
    cm.HOOKS.report = lambda kind, data: reports.append((kind, data))
    try:
        before = tree(lib, crate_dir())
        cm.auto_cue(lib, dry_run=True, serato_crates=True)
        assert tree(lib, crate_dir()) == before
        out = capsys.readouterr().out
        assert "Intro 16B  Verse 16B" in out and "[16B Intro]" in out and "to add" in out
        rows = [d for k, d in reports if k == "tracksense_track"]
        assert len(rows) == 2 and all(r["status"] == "preview" for r in rows)
        assert {"sections", "vocal_segments", "cues", "peak_energy", "intro_bars",
                "comment_preview", "serato_crates", "bpm"} <= set(rows[0])

        cm.auto_cue(lib, serato_crates=True)
    finally:
        cm.HOOKS.report = old
    assert len(cm.read_serato_cues(lib / "DJ - Song.mp3")) == 8
    banger = [f for f in crate_dir().glob("Energy%%*.crate")]
    assert len(banger) == 1 and len(cm.parse_serato_crate(banger[0].read_bytes())) == 2
    entry = cm._load_history()[-1]
    assert entry["operation"] == "Auto-cue & energy"
    cm.undo_last_operation()
    assert not list(crate_dir().glob("*.crate"))
    for f in lib.iterdir():
        assert cm.read_serato_cues(f) == [] and not cm._RawTags(f).comment()


def test_all_crates_run_and_exclude(lib):
    mp3, flac = lib / "DJ - Song.mp3", lib / "DJ - Song.flac"
    for n in ("A", "B"):
        (crate_dir() / f"{n}.crate").write_bytes(cm.new_serato_crate(
            [f.relative_to(f.anchor).as_posix() for f in (mp3, flac)]))
    cm.auto_cue(lib, targets=["all-crates"], exclude=[str(flac)])
    assert cm.read_serato_cues(mp3) and not cm.read_serato_cues(flac)


def test_learns_a_preset(lib, track):
    for f in lib.iterdir():
        t = track["downbeats"]
        cm.write_serato_cues(f, [
            {"slot": 1, "sec": t[40] + 0.03, "color": "#CC0000", "name": "x"},     # Drop
            {"slot": 2, "sec": t[40 + 8], "color": "#CC0000", "name": "y"},        # Drop + 8
            {"slot": 3, "sec": t[80], "color": "#CC0000", "name": "z"}])           # second Drop
    before = tree(lib)
    learned = cm.learn_magic_cue_preset(lib, "My cues", lib)
    assert tree(lib) == before  # only reads
    assert learned["slots"] == [{"slot": 1, "section": "Drop", "nth": 1, "offset": 0},
                                {"slot": 2, "section": "Drop", "nth": 1, "offset": 8},
                                {"slot": 3, "section": "Drop", "nth": 2, "offset": 0}]
    cues = cm.generate_magic_cues(track, "My cues")
    assert [c["bar"] for c in cues] == [40, 48, 80]
    assert [c["name"] for c in cues] == ["Drop", "Drop + 8", "Drop"]


def test_learn_needs_cues(lib):
    with pytest.raises(ValueError, match="hot cues"):
        cm.learn_magic_cue_preset(lib, "", lib)


def test_section_colours():
    cm.set_section_colors({"Drop": "#00ff00"})
    assert cm.section_colors()["Drop"] == "#00FF00"
    assert cm.generate_magic_cues(fake_track(["Intro", "Drop", "Outro"]))[1]["color"] == "#00FF00"
    with pytest.raises(ValueError):
        cm.set_section_colors({"Drop": "red"})
    assert cm.set_section_colors(None) == cm.SECTION_COLORS
    assert len(cm.SECTION_LABELS) == len(set(cm.SECTION_LABELS)) == 17  # 13 and 4 finer ones
    assert set(cm.SECTION_COLORS) == {*cm.SECTION_LABELS, "Trim"}
    assert len(set(cm.SECTION_COLORS.values())) == 18


def test_cli_flags(lib, monkeypatch, capsys):
    called = {}
    monkeypatch.setattr(cm, "auto_cue", lambda *a, **k: called.update(a=a, k=k))
    monkeypatch.setattr(sys, "argv", ["cratemate", "--tracksense", "all-crates", "--cue-preset",
                                      "mix_points", "--serato-crates", "--dry-run"])
    cm.main()
    assert called["a"][1:] == (True, ["all-crates"], "mix_points")
    assert called["k"]["serato_crates"] is True
    monkeypatch.setattr(sys, "argv", ["cratemate", "--overwrite-cues"])
    with pytest.raises(SystemExit):
        cm.main()


# ── desktop engine ──

def test_engine_protocol(lib, config):
    cm.save_catalog_cache()
    e = EngineClient(config)
    try:
        e.call("run_task", task="tracksense_analyze", options={"crates": True})
        done = e.next(lambda m: m.get("event") == "task_finished", timeout=120)
        assert done["status"] == "done", done
        rows = [m["data"] for m in e.events if m.get("kind") == "tracksense_track"]
        assert len(rows) == 2 and len(rows[0]["cues"]) == 8
        assert any(m.get("file") for m in e.events if m.get("event") == "progress")
        path = rows[0]["path"]
        edit = {"cues": [{"slot": 1, "bar": 40}]}
        new = e.call("tracksense_update", path=path, preset="automatic", edit=edit)
        new = new.get("result", new)
        assert [c["name"] for c in new["cues"]] == ["Drop"]
        e.call("run_task", task="tracksense_apply",
               options={"targets": [path], "edits": {path: edit}, "comments": False})
        done = e.next(lambda m: m.get("event") == "task_finished", timeout=120)
        assert done["status"] == "done", done
        assert [c["name"] for c in cm.read_serato_cues(path)] == ["Drop"]
        track = e.call("inspect_track", path=path)
        track = track.get("result", track)["track"]
        names = [s["label"] for s in track["sections"]]
        assert set(names) <= {*cm.SECTION_LABELS, "Trim"}
        for s in track["sections"]:
            assert {"start_sec", "end_sec", "start_bar", "bar_count", "bar_length", "has_vocals",
                    "stem_energy", "energy_1_to_10", "color"} <= set(s)
            if s["bar_count"] and s["start_bar"]:
                assert s["start_sec"] == track["downbeats"][s["start_bar"]]
        assert track["mix_out"]["bar"] == 96 and track["vocal_in"]["bar"] == 16
        e.call("run_task", task="tracksense_learn_preset", options={"source": path, "name": "L"})
        assert e.next(lambda m: m.get("event") == "task_finished", timeout=60)["status"] == "done"
        state = e.call("get_state")
        assert "L" in state.get("result", state)["cue_presets"]["custom"]
    finally:
        e.proc.kill()


# ── the style of the cues you set yourself ──

def test_automatic_cues_follow_your_own(lib, songs, club_ts, track, monkeypatch):
    monkeypatch.setattr(cm.tracksense, "analyze_tracksense", lambda f, **k: json.loads(json.dumps(club_ts)))
    monkeypatch.setattr(cm.tracksense, "measure_loudness", lambda f: {})
    downs = track["downbeats"]
    mine = [{"slot": 1, "name": "in", "sec": downs[40], "color": "#FF0000"},
            {"slot": 5, "name": "warn", "sec": downs[32], "color": "#FF0000"}]     # 8 bars before the drop
    sound = Path(songs[".mp3"]).read_bytes()
    own = [lib / f"DJ - Mine {i}.mp3" for i in range(5)]
    for i, f in enumerate(own):
        f.write_bytes(sound + bytes([65 + i]) * 40)
        cm.write_serato_cues(f, mine)
    new = lib / "DJ - A new one.mp3"
    new.write_bytes(sound + b"n" * 40)
    before = {f: f.read_bytes() for f in own}
    cm.auto_cue(lib)
    assert {f: f.read_bytes() for f in own} == {f: before[f] for f in own} or all(
        [c["sec"] for c in cm.read_serato_cues(f)] == pytest.approx([downs[40], downs[32]], abs=0.01) for f in own)
    # The new one was cued in the same run, in the same style, on the same pads.
    got = {c["slot"]: c["sec"] for c in cm.read_serato_cues(new)}
    assert got == pytest.approx({1: downs[40], 5: downs[32]}, abs=0.01)
    # A preset picked by name is that preset.
    assert len(cm.generate_magic_cues(track, "mix_points")) > 2


def test_our_own_cues_teach_nothing(lib, songs, club_ts, track, monkeypatch):
    monkeypatch.setattr(cm.tracksense, "analyze_tracksense", lambda f, **k: json.loads(json.dumps(club_ts)))
    monkeypatch.setattr(cm.tracksense, "measure_loudness", lambda f: {})
    sound = Path(songs[".mp3"]).read_bytes()
    for i in range(6):
        (lib / f"DJ - {i}.mp3").write_bytes(sound + bytes([65 + i]) * 40)
    cm.auto_cue(lib)
    cm.auto_cue(lib)
    assert cm.learned_style() == []
    f = lib / "DJ - 0.mp3"
    cues = cm.read_serato_cues(f)
    assert not cm.tracksense._set_by_user(f, cues)
    cues[0]["sec"] += 4                                                  # moved by hand: now it is theirs
    assert cm.tracksense._set_by_user(f, cues)


def test_the_list_knows_a_songs_structure(lib, track):
    """Its parts, outro and first drop are in the library list, can be sorted by, follow
    corrections, and are filled in for a list from before."""
    f = lib / "DJ - Song.mp3"
    cm._tracksense_cached(f)
    cm.scan_library(quiet=True)

    def row():
        return next(t for t in cm.library_query({})["tracks"] if t["path"] == str(f))
    music = [s for s in track["sections"] if s["label"] != "Trim"]
    t = row()
    assert [p[0] for p in t["shape"]["parts"]] == [s["label"] for s in music]
    assert t["outro"] == music[-1]["bar_count"] and music[-1]["label"] == "Outro"
    assert t["drop_sec"] == next(s["start_sec"] for s in music if s["label"] == "Drop")
    assert len(t["shape"]["in"]) == 16 and set(t["shape"]["in"] + t["shape"]["out"]) <= {"0", "1"}
    write_audio(lib / "B - Not analysed.mp3", song(CLUB)[0][:44100 * 12])
    cm.scan_library(quiet=True)
    for by in ("intro", "outro", "drop_sec"):
        known = [t[by] is not None for t in cm.library_query({}, sort=by)["tracks"]]
        assert known[0] and not known[-1] and known == sorted(known, reverse=True)       # unknown comes last
    with cm._db() as con:                                       # a list from version 3.2
        for col in ("shape", "outro", "drop_sec"):
            con.execute(f"ALTER TABLE tracks DROP COLUMN {col}")
    cm.db._db_ready.clear()                                     # the app is started again
    assert row() == t
    cm.save_sections(f, cm._tracksense_cached(f)[1], [{"label": "Intro", "bar": 0}, {"label": "Drop", "bar": 8}])
    cm.scan_library(quiet=True)
    assert [p[0] for p in row()["shape"]["parts"]] == ["Intro", "Drop"] and row()["outro"] == 0
