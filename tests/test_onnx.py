"""The listening models are asked once per track, in one place, and never online. The models
are stand-ins here: what counts is what they are given, and how often."""

import sys
import threading
import types
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cratemate import dsp, neural, structure  # noqa: E402


@pytest.fixture
def ort(monkeypatch):
    """An ONNX Runtime that knows the providers it is told and opens nothing."""
    def start(*providers, broken=()):
        opened = []

        class Session:
            def __init__(self, path, options=None, providers=()):
                opened.append((Path(path).name, providers[0]))
                if providers[0] in broken:
                    raise RuntimeError("driver")

            def run(self, _out, feeds):
                return [np.zeros(3)]

        fake = types.SimpleNamespace(
            get_available_providers=lambda: [*providers, "CPUExecutionProvider"], InferenceSession=Session,
            SessionOptions=lambda: types.SimpleNamespace(), ExecutionMode=types.SimpleNamespace(ORT_SEQUENTIAL=0))
        monkeypatch.setitem(sys.modules, "onnxruntime", fake)
        monkeypatch.setattr(neural, "_sessions", {})
        monkeypatch.setattr(neural, "_mode", {"name": ""})
        return opened
    monkeypatch.delenv("CRATEMATE_CPU", raising=False)
    return start


@pytest.fixture
def models(tmp_path, monkeypatch):
    for name in ("htdemucs.onnx", "htdemucs.int8.onnx", "beat_this.onnx", "allin1.onnx", "filters.npz"):
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setenv("CRATEMATE_MODELS", str(tmp_path))
    return tmp_path


def test_directml_comes_first_then_cuda_then_the_processor(ort):
    ort("CUDAExecutionProvider", "DmlExecutionProvider")
    assert [p[0] for _, p in neural._providers()] == ["DmlExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"]
    ort()
    assert [p[0] for _, p in neural._providers()] == ["CPUExecutionProvider"]


def test_a_broken_driver_falls_back(ort, models):
    opened = ort("DmlExecutionProvider", "CUDAExecutionProvider", broken=("DmlExecutionProvider", "CUDAExecutionProvider"))
    neural._run("split", {})
    assert opened == [("htdemucs.onnx", "DmlExecutionProvider"), ("htdemucs.onnx", "CUDAExecutionProvider"),
                      ("htdemucs.int8.onnx", "CPUExecutionProvider")]          # the small copy is for processors
    assert neural.hardware_mode() == "CPU"


def test_threads_are_the_real_cores(monkeypatch):
    monkeypatch.delenv("OMP_NUM_THREADS", raising=False)
    monkeypatch.setattr(neural, "physical_cores", lambda: 6)
    assert neural._threads() == 6
    monkeypatch.setenv("OMP_NUM_THREADS", "3")
    assert neural._threads() == 3


def test_stems_are_separated_once_and_shared(monkeypatch):
    calls = []
    y = np.zeros((2, 44100), np.float32)
    stems = np.zeros((4, 44100), np.int16)
    monkeypatch.setattr(neural, "split_stems", lambda x, tick=None: calls.append(("split", x is y)) or stems)
    monkeypatch.setattr(neural, "beat_odds", lambda sig, *a, **k: calls.append(("beat",)) or (np.zeros(50), np.zeros(50)))
    monkeypatch.setattr(neural, "section_odds", lambda s: calls.append(("sections", s is stems)) or {"cut": 0})
    heard = neural.listen(y)
    assert calls == [("split", True), ("beat",), ("beat",), ("sections", True)]
    assert heard["stems"] is stems


@pytest.mark.parametrize("at_once", [1, 4])
def test_each_piece_overlaps_by_a_tenth_and_is_heard_once(monkeypatch, at_once):
    seen = []
    monkeypatch.setattr(neural, "_open_session", lambda name: None)
    monkeypatch.setattr(neural, "_mode", {"name": "CPU", "pieces": at_once})

    def run(name, feeds):
        seen.append(feeds["mix"].shape)
        return [np.zeros((1, 4, 4, 2048, 336), np.float32), np.zeros((1, 4, 2, 343980), np.float32)]
    monkeypatch.setattr(neural, "_run", run)
    secs = 60
    out = neural.split_stems(np.zeros((2, 44100 * secs), np.float32))
    step = int(343980 * 0.9)
    assert neural.OVERLAP == 0.1 and out.shape == (4, 44100 * secs)
    assert len(seen) == int(np.ceil(44100 * secs / step))                      # no shifts, no second round


def test_one_thread_runs_all_models():
    names, done = set(), []

    def job(i):
        names.add(threading.current_thread().name)
        return i * 2
    crowd = [threading.Thread(target=lambda i=i: done.append(neural.worker.do(job, i))) for i in range(12)]
    [t.start() for t in crowd]
    [t.join(10) for t in crowd]
    assert names == {"cm-models"} and sorted(done) == [i * 2 for i in range(12)]
    with pytest.raises(ZeroDivisionError):
        neural.worker.do(lambda: 1 / 0)                                        # the one that asked hears of it
    assert neural.worker.do(job, 4) == 8


def test_nothing_here_estimates_tempo_or_key():
    for module, names in ((dsp, ("tempo", "beat_track")), (structure, ("camelot_of", "estimate_key", "estimate_bpm"))):
        assert not [n for n in names if hasattr(module, n)]
    source = "".join(p.read_text(encoding="utf-8") for p in Path(neural.__file__).parent.glob("*.py"))
    assert "inline_data" not in source and "inlineData" not in source          # no sound leaves the PC
    assert "min_bpm" not in source and "max_bpm" not in source
