"""The listening models: htdemucs (four stems), Beat This! (beats, downbeats)
and All-In-One (sections). They run through ONNX Runtime: on any graphics card
(CUDA or DirectML) when there is one, otherwise on all processor cores.

packaging/export_models.py makes the model files from the original weights."""

import contextlib
import math
import os
import subprocess
import sys
import threading
from pathlib import Path

from . import core
from .core import _SCRIPT_DIR, _SUBPROCESS_FLAGS, _tool_path, ffmpeg_install_hint

SR = 44100
STEMS = ("drums", "bass", "other", "vocals")       # the order htdemucs gives them in
_SPLIT_FILE, _BEAT_FILE, _FILTER_FILE = "htdemucs.onnx", "beat_this.onnx", "filters.npz"
_BEAT_SMALL = "beat_this.int8.onnx"   # the same model with smaller numbers: faster on a processor
_SECTION_FILES = "sections-*.onnx"
SECTION_FPS, BEAT_FPS = 100, 50

# All-In-One's labels: one set learned from pop songs (Harmonix), one from
# electronic tracks (Raveform). It answers in both, and says which fits.
POP_LABELS = ("start", "end", "intro", "outro", "break", "bridge", "inst", "solo",
              "verse", "chorus")
CLUB_LABELS = ("start", "end", "altintro", "altoutro", "intro", "outro", "breakdown",
               "buildup", "cooldown", "bridge", "drop")

_sessions: dict = {}
_bank: dict = {}
_lock = threading.RLock()      # one track at a time; each uses the whole machine
_mode = {"name": ""}


def _folder(*needed: str) -> Path | None:
    for d in (os.environ.get("CRATEMATE_MODELS"), Path(getattr(sys, "_MEIPASS", _SCRIPT_DIR)) / "models",
              _SCRIPT_DIR / "models", core.CONFIG_DIR / "models"):
        if d and all(any(Path(d).glob(f)) for f in needed):
            return Path(d)
    return None


def models_dir() -> Path | None:
    """Where the models are: inside the app, next to it, or in the settings
    folder. None when they aren't installed."""
    return _folder(_SPLIT_FILE, _BEAT_FILE, _FILTER_FILE, _SECTION_FILES)


def _installed(folder: Path | None) -> bool:
    import importlib.util
    return folder is not None and importlib.util.find_spec("onnxruntime") is not None


def neural_ready() -> bool:
    """Whether all the listening models are there."""
    return _installed(models_dir())


def beats_ready() -> bool:
    """Whether the beat model is there. Alone it takes seconds, not minutes."""
    return _installed(_folder(_BEAT_FILE, _FILTER_FILE))


def _providers() -> list[tuple[str, list]]:
    """(name shown, ONNX Runtime providers), best first."""
    import onnxruntime as ort
    have, out = ort.get_available_providers(), []
    if os.environ.get("CRATEMATE_CPU") != "1":
        if "CUDAExecutionProvider" in have:
            out.append(("GPU (CUDA)", ["CUDAExecutionProvider", "CPUExecutionProvider"]))
        if "DmlExecutionProvider" in have:
            out.append(("GPU (DirectML)", ["DmlExecutionProvider", "CPUExecutionProvider"]))
    return out + [("CPU", ["CPUExecutionProvider"])]


def hardware_mode() -> str:
    """"GPU (CUDA)", "GPU (DirectML)" or "CPU"; what is in use, once it is."""
    if not _mode["name"]:
        try:
            return _providers()[0][0]
        except ImportError:
            return ""
    return _mode["name"]


def _load(name: str, providers: list):
    import onnxruntime as ort
    files = {"split": _SPLIT_FILE, "beat": _BEAT_FILE, "sections": _SECTION_FILES}[name]
    folder = _folder(files)
    if folder is None:
        raise ValueError("The listening models are not installed")
    o = ort.SessionOptions()
    o.log_severity_level = 3
    # Kept memory would grow to over 10 GB on a long track, for no speed.
    o.enable_cpu_mem_arena = o.enable_mem_pattern = False
    if "DmlExecutionProvider" in providers:   # DirectML's own requirements
        o.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    # The small section models have thousands of tiny steps: quicker on the CPU.
    if name == "beat" and "Dml" not in providers[0] and "CUDA" not in providers[0]:
        # One core for each piece of music, and as many pieces at once as there are cores:
        # that gets more done than all cores on one piece.
        o.intra_op_num_threads = 1
        small = folder / _BEAT_SMALL
        files = _BEAT_SMALL if small.is_file() else files
    open_ = lambda f, p: ort.InferenceSession(str(f), o, providers=p)  # noqa: E731
    if name == "sections":
        return [open_(f, ["CPUExecutionProvider"]) for f in sorted(folder.glob(_SECTION_FILES))]
    return open_(folder / files, providers)


def _run(name: str, feeds: dict) -> list:
    """Run a model. A graphics card that fails (old driver, too little memory)
    is given up for the processor, for the rest of the run."""
    import numpy as np
    while True:
        with _lock:
            _open_session(name)
            session, mode = _sessions[name], _mode["name"]
        try:
            # A graphics card does one thing at a time; the processor's beat pieces run side by side.
            with contextlib.nullcontext() if name == "beat" and mode == "CPU" else _lock:
                out = session.run(None, feeds)
            if all(np.isfinite(o).all() for o in out):
                return out
            raise RuntimeError("the graphics card gave no usable result")
        except Exception:  # noqa: BLE001
            if mode == "CPU":
                raise
            with _lock:
                if _mode["name"] == mode:
                    _mode.setdefault("failed", set()).add(mode)
                    _sessions.clear()


def _open_session(name: str) -> None:
    if name not in _sessions:  # each model is loaded when it is first needed
        for mode, providers in _providers():
            if mode in _mode.get("failed", ()):
                continue
            try:
                _sessions[name] = _load(name, providers)
                _mode["name"] = mode
                break
            except ValueError:
                raise
            except Exception:  # noqa: BLE001 — a driver problem: try the next
                if mode == "CPU":
                    raise


def decode_stereo(filepath: str | Path, max_secs: float):
    """The track as float32 (2, samples) at 44.1 kHz."""
    import numpy as np
    try:
        r = subprocess.run(
            [_tool_path("ffmpeg"), "-v", "error", "-i", str(filepath), "-map", "0:a:0", "-t",
             str(max_secs), "-f", "f32le", "-ac", "2", "-ar", str(SR), "pipe:1"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=300, **_SUBPROCESS_FLAGS)
    except FileNotFoundError:
        raise ValueError(f"FFmpeg not found. {ffmpeg_install_hint()}") from None
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ValueError(f"couldn't read the audio ({e.__class__.__name__})") from e
    if not r.stdout:
        raise ValueError("couldn't read the audio")
    return np.nan_to_num(np.frombuffer(r.stdout[:len(r.stdout) // 8 * 8], "<f4").reshape(-1, 2).T)


# ── stems ──

_NFFT, _HOP, _SEGMENT = 4096, 1024, 343980        # as htdemucs was trained


def _hann(n: int):
    import numpy as np
    return (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n) / n)).astype(np.float32)


def _spec(x):
    """The spectrogram htdemucs expects: (2, samples) -> (1, 4, 2048, 336)."""
    import numpy as np
    from scipy import fft
    le = math.ceil(x.shape[-1] / _HOP)
    pad = _HOP // 2 * 3
    x = np.pad(x, ((0, 0), (pad, pad + le * _HOP - x.shape[-1])), mode="reflect")
    x = np.pad(x, ((0, 0), (_NFFT // 2, _NFFT // 2)), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(x, _NFFT, axis=1)[:, ::_HOP][:, 2:2 + le]
    z = fft.rfft(frames * _hann(_NFFT), axis=-1, workers=-1)[..., :-1] / math.sqrt(_NFFT)
    z = z.transpose(0, 2, 1)
    return np.stack([z[0].real, z[0].imag, z[1].real, z[1].imag])[None].astype(np.float32)


def _unspec_mono(m, length: int):
    """Back to sound, both channels mixed: (4 stems, 4, 2048, 336) -> (4, length)."""
    import numpy as np
    from scipy import fft
    z = 0.5 * ((m[:, 0] + m[:, 2]) + 1j * (m[:, 1] + m[:, 3]))
    z = np.pad(z, ((0, 0), (0, 1), (2, 2))).transpose(0, 2, 1) * math.sqrt(_NFFT)
    w = _hann(_NFFT)
    frames = fft.irfft(z, n=_NFFT, axis=-1, workers=-1) * w
    n = frames.shape[1]
    total = np.zeros((m.shape[0], _NFFT + _HOP * (n - 1)), np.float32)
    norm = np.zeros(total.shape[1], np.float32)
    for k in range(4):  # frames 4 apart don't overlap
        part = frames[:, k::4]
        flat = part.reshape(m.shape[0], -1)
        total[:, k * _HOP:k * _HOP + flat.shape[1]] += flat
        norm[k * _HOP:k * _HOP + flat.shape[1]] += np.tile(w ** 2, part.shape[1])
    start = _NFFT // 2 + _HOP // 2 * 3
    return (total / np.maximum(norm, 1e-8))[:, start:start + length]


def split_stems(y, tick=None):
    """Vocals, drums, bass and the rest: int16 (4, samples), mono. ``tick``
    gets the share done, and may raise to cancel."""
    import numpy as np
    n = y.shape[1]
    ref = y.mean(0)
    mean, std = float(ref.mean()), float(ref.std()) + 1e-8
    step = int(_SEGMENT * 0.95)
    lap = _SEGMENT - step
    fade = np.linspace(0, 1, lap + 2, dtype=np.float32)[1:-1]
    out = np.zeros((4, n), np.int16)
    tail = None
    starts = range(0, max(1, n - lap), step)
    for i, a in enumerate(starts):
        if tick:
            tick(i / len(starts))
        part = (y[:, a:a + _SEGMENT] - mean) / std
        size = part.shape[1]
        left = (_SEGMENT - size) // 2  # a short last piece sits in the middle
        part = np.pad(part, ((0, 0), (left, _SEGMENT - size - left))).astype(np.float32)
        with _lock:
            spec, wave = _run("split", {"mix": part[None], "mag": _spec(part)})
        s = (_unspec_mono(spec[0], _SEGMENT) + wave[0].mean(1))[:, left:left + size] * std + mean
        if tail is not None:
            k = min(lap, size)
            s[:, :k] = s[:, :k] * fade[:k] + tail[:, :k] * (1 - fade[:k])
        keep = size if a + step >= n - lap or size < _SEGMENT else step
        out[:, a:a + keep] = np.clip(s[:, :keep] * 32767, -32768, 32767).astype(np.int16)
        tail = s[:, step:].copy() if size > step else None
    return out


# ── beats and sections ──

def _filters() -> dict:
    import numpy as np
    if not _bank:
        with np.load(_folder(_FILTER_FILE) / _FILTER_FILE) as z:
            _bank.update({k: z[k] for k in z.files})
    return _bank


_beat_pool: list = []


def _side_by_side(fn, items) -> None:
    """On the processor several at once, on a graphics card one after the other."""
    import concurrent.futures
    if hardware_mode() != "CPU":
        for x in items:
            fn(x)
        return
    with _lock:
        if not _beat_pool:
            _beat_pool.append(concurrent.futures.ThreadPoolExecutor(os.cpu_count() or 2, thread_name_prefix="cm-beat"))
    list(_beat_pool[0].map(fn, items))


def beat_odds(sig, rate: int = SR, enough=None):
    """Beat and downbeat odds (logits, 50 per second) of a mono float signal. With
    ``enough`` three half minutes are heard first; when ``enough(beat, down, spans)``
    says they settle it, the rest stays at -1000."""
    import numpy as np
    import soxr
    from scipy import fft
    x = sig.astype(np.float32)
    if rate != 22050:
        x = soxr.resample(x, rate, 22050)
    x = np.pad(x, (512, 512), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(x, 1024)[::441]
    size, edge = 1500, 6
    n = len(frames)
    beat, down = np.full(n, -1000, np.float32), np.full(n, -1000, np.float32)
    starts = list(range(-edge, n - edge, size - 2 * edge))
    if n > size - 2 * edge:
        starts[-1] = n - (size - edge)
    # Where the last two pieces overlap, the earlier one counts.
    ends = [min(a + size - edge, n) for a in starts]
    spans = [(max(a + edge, 0, ends[k - 1] if k else 0), ends[k]) for k, a in enumerate(starts)]

    def hear(k: int) -> None:
        a = starts[k]
        lo, hi = max(a, 0), min(a + size, n)
        mag = np.abs(fft.rfft(frames[lo:hi] * _hann(1024), axis=-1)) / math.sqrt(1024)
        part = np.zeros((size, 128), np.float32)
        part[lo - a:hi - a] = np.log1p(1000 * (mag @ _filters()["mel"]))
        b, d = _run("beat", {"spec": part[None]})
        lo, hi = spans[k]
        beat[lo:hi], down[lo:hi] = b[0][lo - a:hi - a], d[0][lo - a:hi - a]

    _filters()
    first: list[int] = []
    if enough and len(starts) > 3:
        first = sorted({round((len(starts) - 1) * x) for x in (0.25, 0.5, 0.75)})
        _side_by_side(hear, first)
        if enough(beat, down, [spans[k] for k in first]):
            return beat, down
    _side_by_side(hear, [k for k in range(len(starts)) if k not in first])
    return beat, down


def _softmax(x):
    import numpy as np
    e = np.exp(x - x.max(axis=0))
    return e / e.sum(axis=0)


def section_odds(stems) -> dict:
    """Per hundredth of a second: how likely a new section starts here, and
    how likely each pop and each club label is; and whether it's club music."""
    import numpy as np
    from scipy import fft
    w = _hann_symmetric(2048)
    bank = _filters()["log"]
    n = math.ceil(stems.shape[1] / 441)
    spec = np.zeros((4, max(n, 10240), 81), np.float32)
    for row, stem in enumerate((1, 0, 2, 3)):  # the model wants bass first
        x = np.pad(stems[stem].astype(np.float32), (1024, 1024 + 441))
        for a in range(0, n, 4096):  # in parts, to keep memory low
            b = min(n, a + 4096)
            f = np.lib.stride_tricks.sliding_window_view(x, 2048)[a * 441:(b - 1) * 441 + 1:441]
            mag = np.abs(fft.rfft(f * w, axis=-1, workers=-1)[:, :1024])
            spec[row, a:b] = np.log10(mag @ bank + 1)
    total: dict = {}
    for i, _ in enumerate(_section_models()):
        with _lock:
            s, f, _down, kind = _section_models()[i].run(None, {"spec": spec[None]})
        for k, v in (("cut", 1 / (1 + np.exp(-s[0]))), ("pop", _softmax(f[0, :10])),
                     ("club", _softmax(f[0, 10:])), ("is_club", _softmax(kind[0])[1])):
            total[k] = total.get(k, 0) + v
    out = {k: v / len(_section_models()) for k, v in total.items()}
    return {**{k: out[k][..., :n] for k in ("cut", "pop", "club")}, "is_club": float(out["is_club"])}


def _section_models() -> list:
    if "sections" not in _sessions:
        _sessions["sections"] = _load("sections", [])
    return _sessions["sections"]


def _hann_symmetric(n: int):
    import numpy as np
    return np.hanning(n).astype(np.float32) / 32767


def listen(y, tick=None) -> dict:
    """Everything the models hear in a track. ``tick(share, text)``."""
    import numpy as np
    say = tick or (lambda share, text: None)
    stems = split_stems(y, lambda s: say(0.8 * s, "Separating stems"))
    say(0.8, "Detecting downbeats")
    beat, down = beat_odds((stems[0].astype(np.float32) + stems[1]) / 32768)
    # Intros and breakdowns have no drums or bass: there the full mix decides.
    beat2, down2 = beat_odds(y.mean(0))
    say(0.9, "Mapping sections")
    return {"stems": stems, "beat": (beat + beat2) / 2, "down": (down + down2) / 2,
            **section_odds(stems)}
