"""Hybrid Auto-Cue with a made-up Gemini: its times are rough, the cues are not."""

import base64
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
pytest.importorskip("scipy")
import requests  # noqa: E402
import cratemate as cm  # noqa: E402
from song_fixture import song, write_audio  # noqa: E402
from test_tracksense import config  # noqa: E402,F401 — a settings folder of its own per test

LONG = [("intro", 8), ("groove", 16), ("buildup", 8), ("drop", 16), ("outro", 16)]  # 120 BPM: a bar is 2 s


def part(label, a, b, energy=5, vocals=False):
    return {"label": label, "start_sec": a, "end_sec": b, "energy_1_to_10": energy, "has_vocals": vocals}


ANSWER = {"sections": [part("Intro", 0, 15.7, 3), part("Groove", 15.7, 48.6, 6, True), part("Buildup", 48.6, 63.2, 6),
                       part("Drop", 63.2, 96.9, 9), part("Outro", 96.9, 127.5, 4)],
          "vocal_segments": [{"start_sec": 20.5, "end_sec": 40}], "peak_energy": 9, "mood": "Peak & Anthem"}


class Reply:
    def __init__(self, data=None, status=200, message="", headers=None, model="gemini-test"):
        self.status_code, self.headers = status, headers or {}
        text = data if isinstance(data, str) else json.dumps(data)
        self.body = {"error": {"message": message}} if status != 200 else {
            "modelVersion": model, "candidates": [{"content": {"parts": [{"text": text}]}}]}

    def json(self):
        return self.body


class Google:
    """Gives the replies one after the other, the last one for ever."""
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def post(self, url, headers, json, timeout):
        self.calls.append({"model": url.rsplit("/", 1)[1].partition(":")[0], "headers": headers, "body": json})
        r = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(scope="module")
def tune(tmp_path_factory):
    return write_audio(tmp_path_factory.mktemp("tune") / "a.mp3", song(LONG, bpm=120)[0])


@pytest.fixture
def lib(tmp_path, monkeypatch, tune, config):  # noqa: F811
    monkeypatch.setattr(cm.core, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(cm.core, "GEMINI_MODEL_CHOSEN", False)
    monkeypatch.setattr(cm.hybrid, "_WAITS", (0, 0))
    cm.hybrid_reset()
    d = tmp_path / "Library"
    d.mkdir()
    (d / "A - B.mp3").write_bytes(Path(tune).read_bytes())
    cm.save_config({"library_dir": str(d)})
    yield d
    cm.hybrid_reset()


@pytest.fixture(autouse=True)
def measured_once(monkeypatch):
    """The same sound is measured once for all tests here."""
    real = cm.tracksense.measure_track

    def measure(path, sung=True, tick=None):
        if sung not in MEASURED:
            MEASURED[sung] = real(path, sung, tick)
        return copy.deepcopy(MEASURED[sung])
    monkeypatch.setattr(cm.tracksense, "measure_track", measure)


MEASURED: dict = {}


@pytest.fixture
def google(monkeypatch):
    def use(*replies):
        g = Google(*replies)
        monkeypatch.setattr(cm.hybrid, "_session", lambda: g)
        return g
    return use


def heard(lib):
    return cm.build_sections(cm.analyze_tracksense(lib / "A - B.mp3"))


def test_rough_times_land_on_the_bar(lib, google):
    g = google(Reply(ANSWER))
    t = heard(lib)
    starts = {s["label"]: s["start_sec"] for s in t["sections"]}
    assert starts["Groove"] == pytest.approx(16.0, abs=0.03)  # Gemini said 15.7
    assert [starts[x] for x in ("Buildup", "Drop", "Outro")] == pytest.approx([48, 64, 96], abs=0.03)
    assert [s["start_bar"] for s in t["sections"] if s["bar_count"]] == [0, 8, 24, 32, 48]
    assert [s["energy_1_to_10"] for s in t["sections"] if s["bar_count"]] == [3, 6, 6, 9, 4]
    assert t["peak_energy"] == 9 and t["vocal_segments"] == [[20.5, 40]]
    body = g.calls[0]["body"]
    sent = body["contents"][0]["parts"][0]["inlineData"]
    sound = base64.b64decode(sent["data"])
    assert sent["mimeType"] == "audio/ogg" and sound[:4] == b"OggS" and b"OpusHead" in sound[:100]
    assert len(sound) < 128 * 64_000 / 8                               # 32 kbps on music, more on this noise
    assert "128.0 seconds" in body["contents"][0]["parts"][1]["text"]
    assert g.calls[0]["headers"] == {"x-goog-api-key": "test-key"}


def test_cues_are_written_and_the_answer_is_kept(lib, google):
    g = google(Reply(ANSWER))
    path = lib / "A - B.mp3"
    before = path.read_bytes()
    cm.auto_cue(lib, dry_run=True)
    assert path.read_bytes() == before
    done = cm.auto_cue(lib)
    assert done["cued"] == 1 and done["quick"] == {}
    cues = {c["name"]: c["sec"] for c in cm.read_serato_cues(path)}
    assert cues["Drop"] == pytest.approx(64, abs=0.03)
    from mutagen.id3 import ID3
    assert {"Serato Markers2", "Serato BeatGrid"} <= {f.desc for f in ID3(path).getall("GEOB")}
    assert len(g.calls) == 1                                            # once, though it ran twice
    cm.catalog().close()
    again = cm.analyze_tracksense(path)
    assert len(g.calls) == 1 and again["model"] == "gemini-test" and again["version"] == cm.HYBRID_VERSION
    assert cm.track_mood(again, 9, 120, "8A") == "Peak & Anthem"


def test_without_a_key_nothing_is_sent(lib, google, monkeypatch, capsys):
    monkeypatch.setattr(cm.core, "GEMINI_API_KEY", "")
    g = google(Reply(ANSWER))
    assert cm.tracksense_status()["using"] == "offline"
    assert cm.auto_cue(lib)["cued"] == 1
    assert not g.calls and "No Gemini key" in capsys.readouterr().out
    monkeypatch.setattr(cm.neural, "neural_ready", lambda: True)
    assert cm.tracksense_status()["using"] == "models"                  # as before, where they are installed
    monkeypatch.setattr(cm.core, "GEMINI_API_KEY", "test-key")          # a key later: now it listens
    assert cm.analyze_tracksense(lib / "A - B.mp3")["version"] == cm.HYBRID_VERSION


@pytest.mark.parametrize("reply, why", [
    (requests.ConnectionError(), "can't be reached"),
    (Reply(status=429), "quota is used up"),
    (Reply(status=403), "key was refused"),
    (Reply(status=400, message="API key not valid. Please pass a valid API key."), "key was refused"),
    (Reply(status=503), "has problems"),
    (Reply("not json"), "unusable"),
    (Reply({**ANSWER, "sections": [part("Intro", 0, 0.16), part("Drop", 0.16, 2.07)]}), "don't fit"),  # m.ss
])
def test_falls_back_to_this_pc(lib, google, reply, why):
    google(reply)
    ts = cm.analyze_tracksense(lib / "A - B.mp3")
    assert why in ts["note"] and len(ts["marks"]) > 2
    google(Reply(ANSWER))
    cm.hybrid_reset()
    ts = cm.analyze_tracksense(lib / "A - B.mp3")                       # the next run asks again
    assert ts["version"] == cm.HYBRID_VERSION and "note" not in ts


def test_a_refused_key_is_tried_once(lib, google, tune):
    for n in "CDE":
        (lib / f"{n}.mp3").write_bytes(Path(tune).read_bytes() + n.encode())
    g = google(Reply(status=403))
    done = cm.auto_cue(lib)
    assert done["cued"] == 4 and len(g.calls) <= cm.HYBRID_WORKERS and cm.hybrid_off()


def test_busy_and_retired_models(lib, google, monkeypatch):
    g = google(Reply(status=503), Reply(status=429, headers={"Retry-After": "0"}), Reply(ANSWER))
    assert heard(lib)["sections"] and len(g.calls) == 3
    (lib / "A - B.mp3").write_bytes((lib / "A - B.mp3").read_bytes() + b"x")
    cm.save_config({"library_dir": str(lib)})
    monkeypatch.setattr(cm, "CONFIG_DIR", lib.parent)                   # nothing remembered
    g = google(Reply(status=404, message="gone"), Reply(ANSWER, model="gemini-next"))
    ts = cm.analyze_tracksense(lib / "A - B.mp3")
    assert [c["model"] for c in g.calls] == [cm.hybrid.HYBRID_MODEL, cm.core.GEMINI_MODEL]
    assert ts["model"] == "gemini-next" == cm.tracksense_status()["model"]


def test_answers_are_checked():
    got = cm.hybrid.check_answer({"sections": [
        part("Drop", "1:04", "2:00", 7), part("Intro", 0, 64, 3, True), part("Trim", 120, 128), part("Drop", 300, 400),
        {"label": "Nonsense"}], "vocal_segments": [], "peak_energy": 10}, 128)
    assert [(s["label"], s["start_sec"], s["energy_1_to_10"]) for s in got["sections"]] == [("Intro", 0, 3), ("Drop", 64, 10)]
    assert got["vocal_segments"] == [[0, 64]]                           # from the sections with a voice


def test_sections_share_the_phrases_of_the_track():
    downs, still = [i * 2.0 for i in range(72)], [0.0] * 72
    starts = lambda *t: cm.snap_sections([{"start_sec": x} for x in t], downs, still)  # noqa: E731
    assert starts(0, 17.2, 47.1, 65.5) == [0, 8, 24, 32]
    assert starts(0, 8.6, 40.9, 57.2) == [0, 4, 20, 28]                 # the phrases start at bar 4
    changes = [1.0 if i == 26 else 0.0 for i in range(72)]              # clearly heard two bars later
    assert cm.snap_sections([{"start_sec": x} for x in (0, 16, 51, 64)], downs, changes) == [0, 8, 26, 32]


# ── the second listen ──

MISHEARD = {**ANSWER, "sections": [part("Intro", 0, 15.7, 3), part("Groove", 15.7, 48.6, 6, True),
                                   part("Drop", 48.6, 63.2, 6), part("Buildup", 63.2, 96.9, 9), part("Outro", 96.9, 127.5, 4)]}


def test_a_doubtful_change_is_listened_to_again(lib, google):
    # Drop and buildup are mixed up: the "drop" has less beat than the groove before it.
    def clips(g):
        return [p for p in g.calls[1]["body"]["contents"][0]["parts"] if "inlineData" in p]
    again = [{"clip": n, "change_sec": 12.0, "clear": True, "before": "Groove", "after": "Buildup"} for n in range(1, 7)]
    g = google(Reply(MISHEARD), Reply(again))
    marks = {m["label"]: m["bar"] for m in cm.analyze_tracksense(lib / "A - B.mp3")["marks"]}
    assert len(g.calls) == 2 and 1 <= len(clips(g)) <= cm.hybrid.AGAIN_CLIPS
    assert all(base64.b64decode(c["inlineData"]["data"])[:4] == b"OggS" for c in clips(g))
    assert "24.0" not in marks and "Buildup" in marks


def test_what_sounds_right_is_not_asked_twice(lib, google):
    g = google(Reply(ANSWER))
    heard(lib)
    assert len(g.calls) == 1


@pytest.mark.parametrize("reply", [Reply(status=503), Reply("not json"), Reply([{"clip": 99}]), Reply({"clip": 1}),
                                   Reply([{"clip": 1, "change_sec": "x", "clear": True}])])
def test_the_first_answer_stands_when_the_second_fails(lib, google, reply):
    google(Reply(MISHEARD), reply)
    ts = cm.analyze_tracksense(lib / "A - B.mp3")
    assert ts["version"] == cm.HYBRID_VERSION and len(ts["marks"]) == 5


def test_second_answers_move_and_rename():
    first = ANSWER["sections"]
    out = cm.take_second_answers(first, {2: {"sec": 44.0, "before": "Groove", "after": "Drop"},
                                         3: {"sec": 200.0, "before": "Buildup", "after": "Drop"}}, wrong=[3])
    assert out[2]["start_sec"] == out[1]["end_sec"] == 44.0 and out[2]["label"] == "Buildup"
    assert out[3]["start_sec"] == 63.2                                   # outside its neighbours: not believed
    assert first[2]["start_sec"] == 48.6


def test_the_genre_it_hears_is_kept(lib, google):
    google(Reply({**ANSWER, "genre": "Tech House"}))
    assert cm.analyze_tracksense(lib / "A - B.mp3")["heard_genre"] == "Tech House"
