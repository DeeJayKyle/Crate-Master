"""The listening models: htdemucs (four stems), Beat This! (beats, downbeats)
and All-In-One (sections). They run on this computer only, through ONNX Runtime: on
any graphics card (DirectML or CUDA) when there is one, otherwise on the processor.

Tracks are decoded by the threads that ask for them; one thread runs the models, one
track after the other. The stems are separated once and used for everything after.

packaging/export_onnx.py makes the model files from the original weights."""

import collections
import concurrent.futures
import contextlib
import math
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

from . import core
from .core import _SCRIPT_DIR, _SUBPROCESS_FLAGS, _tool_path, ffmpeg_install_hint

SR = 44100
STEMS = ("drums", "bass", "other", "vocals")       # the order htdemucs gives them in
_SPLIT_FILE, _BEAT_FILE, _FILTER_FILE = "htdemucs.onnx", "beat_this.onnx", "filters.npz"
_SECTION_FILE = "allin1.onnx"         # harmonix-fold0
_SECTION_FILES = "sections-*.onnx"    # the set of eight that version 3.3 came with; used when it is there alone
SECTION_FPS, BEAT_FPS = 100, 50
PIECE_MEMORY, SPARE_MEMORY = 2_400_000_000, 2_500_000_000   # for one piece in htdemucs; left to other programs
OVERLAP = 0.1                         # of each piece htdemucs hears with the next one; no shifts

# All-In-One's labels. The Harmonix models know the pop ones; the older set answers in
# the club ones (learned from Raveform) too, and says which fits.
POP_LABELS = ("start", "end", "intro", "outro", "break", "bridge", "inst", "solo",
              "verse", "chorus")
CLUB_LABELS = ("start", "end", "altintro", "altoutro", "intro", "outro", "breakdown",
               "buildup", "cooldown", "bridge", "drop")

_sessions: dict = {}
_bank: dict = {}
_lock = threading.RLock()
_mode = {"name": ""}


def physical_cores() -> int:
    """Real processor cores: two threads on one core only get in each other's way here."""
    found = 0
    with contextlib.suppress(Exception):  # any oddity: the guess below
        if sys.platform == "win32":
            found = _windows_cores()
        elif sys.platform == "darwin":
            found = int(subprocess.run(["sysctl", "-n", "hw.physicalcpu"], capture_output=True, timeout=5).stdout)
        else:
            chip, pairs = "0", set()
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
                name, _, value = line.partition(":")
                if name.strip() == "physical id":
                    chip = value.strip()
                elif name.strip() == "core id":
                    pairs.add((chip, value.strip()))
            found = len(pairs)
    most = os.cpu_count() or 2
    with contextlib.suppress(AttributeError, OSError):  # a container may be allowed fewer
        most = len(os.sched_getaffinity(0))
    return max(1, min(found or (most + 1) // 2, most))


def _windows_cores() -> int:
    """How many "processor core" records Windows lists."""
    import ctypes
    from ctypes import wintypes
    ask, size = ctypes.windll.kernel32.GetLogicalProcessorInformationEx, wintypes.DWORD(0)
    ask(0, None, ctypes.byref(size))  # 0: RelationProcessorCore
    data = ctypes.create_string_buffer(size.value)
    if not ask(0, data, ctypes.byref(size)):
        return 0
    n = at = 0
    while at < size.value:
        n, at = n + 1, at + int.from_bytes(data.raw[at + 4:at + 8], "little")
    return n


def free_memory() -> int:
    """Bytes of memory programs can still have; 0 when that can't be told."""
    with contextlib.suppress(Exception):  # any oddity: not known
        if sys.platform == "win32":
            import ctypes
            data = (ctypes.c_ulonglong * 8)()  # MEMORYSTATUSEX: two 32-bit numbers, then seven of 64 bits
            ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))[0] = 64
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(data)):
                return int(data[2])
        elif sys.platform == "darwin":
            return int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, timeout=5, check=False).stdout) // 2
        else:
            for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    return 0


def _pieces_at_once() -> int:
    """How many pieces of a song htdemucs hears side by side on the processor. A core for
    each gets a third more done than all cores on one piece, but each piece takes memory."""
    if _mode.get("tight"):
        return 1
    return max(1, min(_threads(), (free_memory() - SPARE_MEMORY) // PIECE_MEMORY))


def _threads() -> int:
    """Threads for a model on the processor. OMP_NUM_THREADS decides when it is set."""
    os.environ.setdefault("OMP_NUM_THREADS", str(physical_cores()))
    try:
        return max(1, int(os.environ["OMP_NUM_THREADS"].split(",")[0]))
    except ValueError:
        return physical_cores()


def _folder(*needed: str) -> Path | None:
    chosen = os.environ.get("CRATEMATE_MODELS")  # a folder named there is the only one used
    for d in [chosen] if chosen else (
            Path(getattr(sys, "_MEIPASS", _SCRIPT_DIR)) / "models",
            _SCRIPT_DIR / "models", _SCRIPT_DIR / "packaging" / "models", core.CONFIG_DIR / "models"):
        if all(any(Path(d).glob(f)) for f in needed):
            return Path(d)
    return None


def models_dir() -> Path | None:
    """Where the models are: inside the app, next to it, or in the settings
    folder. None when they aren't installed."""
    rest = (_SPLIT_FILE, _BEAT_FILE, _FILTER_FILE)
    return _folder(*rest, _SECTION_FILE) or _folder(*rest, _SECTION_FILES)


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
        if "DmlExecutionProvider" in have:
            out.append(("GPU (DirectML)", ["DmlExecutionProvider", "CPUExecutionProvider"]))
        if "CUDAExecutionProvider" in have:
            out.append(("GPU (CUDA)", ["CUDAExecutionProvider", "CPUExecutionProvider"]))
    return out + [("CPU", ["CPUExecutionProvider"])]


def hardware_mode() -> str:
    """"GPU (CUDA)", "GPU (DirectML)" or "CPU"; what is in use, once it is."""
    if not _mode["name"]:
        try:
            return _providers()[0][0]
        except ImportError:
            return ""
    return _mode["name"]


def _small(folder: Path, name: str) -> Path:
    """The same model with smaller numbers (int8), which is quicker on a processor, where there is one."""
    small = folder / name.replace(".onnx", ".int8.onnx")
    return small if small.is_file() else folder / name


def _load(name: str, providers: list):
    threads = _threads()  # before ONNX Runtime starts
    import onnxruntime as ort
    files = {"split": _SPLIT_FILE, "beat": _BEAT_FILE, "sections": _SECTION_FILE}[name]
    folder = _folder(files) or (_folder(_SECTION_FILES) if name == "sections" else None)
    if folder is None:
        raise ValueError("The listening models are not installed")
    o = ort.SessionOptions()
    o.log_severity_level = 3
    # Kept memory would grow to over 10 GB on a long track, for no speed.
    o.enable_cpu_mem_arena = o.enable_mem_pattern = False
    o.intra_op_num_threads = threads
    if "DmlExecutionProvider" in providers:   # DirectML's own requirements
        o.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    open_ = lambda f, p: ort.InferenceSession(str(f), o, providers=p)  # noqa: E731
    # The small section models have thousands of tiny steps: quicker on the processor, always.
    if name == "sections":
        one = _small(folder, _SECTION_FILE)
        return [open_(f, ["CPUExecutionProvider"]) for f in ([one] if one.is_file() else sorted(folder.glob(_SECTION_FILES)))]
    if providers[0] != "CPUExecutionProvider":
        return open_(folder / files, providers)
    if name == "beat":
        # One core for each piece of music, and as many pieces at once as there are cores:
        # that gets more done than all cores on one piece.
        o.intra_op_num_threads = 1
        o.enable_cpu_mem_arena = o.enable_mem_pattern = True  # pieces of one length: it stays small
    if name == "split":  # the same idea, as far as there is memory for it
        _mode["pieces"] = _pieces_at_once()
        o.intra_op_num_threads = max(1, threads // _mode["pieces"])
    return open_(_small(folder, files), providers)


def _run(name: str, feeds: dict) -> list:
    """Run a model. A graphics card that fails (old driver, too little memory)
    is given up for the processor, for the rest of the run."""
    import numpy as np
    while True:
        with _lock:
            _open_session(name)
            session, mode = _sessions[name], _mode["name"]
        try:
            # A graphics card does one thing at a time; on the processor pieces run side by side.
            with contextlib.nullcontext() if mode == "CPU" else _lock:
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
    with _lock:
        _open_session("split")
    at_once = _mode.get("pieces", 1) if _mode["name"] == "CPU" else 1
    try:
        return _split(y, tick, at_once)
    except (MemoryError, RuntimeError) as e:
        # Other programs took the memory meanwhile: one piece at a time then. ONNX Runtime's own
        # errors are RuntimeErrors, and so is a cancelled run, which goes on up.
        if at_once == 1 or str(e) == "cancelled":
            raise
        with _lock:
            _mode["tight"] = True
            _sessions.pop("split", None)
        return _split(y, tick, 1)


def _split(y, tick, at_once: int):
    import numpy as np
    n = y.shape[1]
    ref = y.mean(0)
    mean, std = float(ref.mean()), float(ref.std()) + 1e-8
    step = int(_SEGMENT * (1 - OVERLAP))
    lap = _SEGMENT - step
    fade = np.linspace(0, 1, lap + 2, dtype=np.float32)[1:-1]
    out = np.zeros((4, n), np.int16)
    tail = None
    starts = range(0, max(1, n - lap), step)

    def hear(a: int):
        part = (y[:, a:a + _SEGMENT] - mean) / std
        size = part.shape[1]
        left = (_SEGMENT - size) // 2  # a short last piece sits in the middle
        part = np.pad(part, ((0, 0), (left, _SEGMENT - size - left))).astype(np.float32)
        spec, wave = _run("split", {"mix": part[None], "mag": _spec(part)})
        return (_unspec_mono(spec[0], _SEGMENT) + wave[0].mean(1))[:, left:left + size] * std + mean

    with concurrent.futures.ThreadPoolExecutor(at_once, thread_name_prefix="cm-split") as pool:
        waiting = collections.deque(pool.submit(hear, a) for a in starts[:at_once])
        try:
            for i, a in enumerate(starts):
                if tick:
                    tick(i / len(starts))
                s = waiting.popleft().result()
                if i + at_once < len(starts):
                    waiting.append(pool.submit(hear, starts[i + at_once]))
                size = s.shape[1]
                if tail is not None:
                    k = min(lap, size)
                    s[:, :k] = s[:, :k] * fade[:k] + tail[:, :k] * (1 - fade[:k])
                keep = size if a + step >= n - lap or size < _SEGMENT else step
                out[:, a:a + keep] = np.clip(s[:, :keep] * 32767, -32768, 32767).astype(np.int16)
                tail = s[:, step:].copy() if size > step else None
        finally:
            for job in waiting:
                job.cancel()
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
    if hardware_mode() != "CPU":
        for x in items:
            fn(x)
        return
    with _lock:
        if not _beat_pool:
            _beat_pool.append(concurrent.futures.ThreadPoolExecutor(_threads(), thread_name_prefix="cm-beat"))
    list(_beat_pool[0].map(fn, items))


TASTES = 6                     # places in a song that are heard before all of it


def _piece() -> int:
    """How many fiftieths of a second the beat model hears at once."""
    with _lock:
        _open_session("beat")
        return _sessions["beat"].get_inputs()[0].shape[1]


def beat_odds(sig, rate: int = SR, enough=None):
    """Beat and downbeat odds (logits, 50 per second) of a mono float signal. With
    ``enough`` a few places all over the song are heard first; when ``enough(beat, down, spans)``
    says they settle it, the rest stays at -1000."""
    import numpy as np
    import soxr
    from scipy import fft
    x = sig.astype(np.float32)
    if rate != 22050:
        x = soxr.resample(x, rate, 22050)
    x = np.pad(x, (512, 512), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(x, 1024)[::441]
    size, edge = _piece(), 20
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
    if enough and len(starts) > 2 * TASTES:
        first = [round((len(starts) - 1) * (i + 1) / (TASTES + 1)) for i in range(TASTES)]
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
    """Per hundredth of a second: how likely a new section starts here, and how likely each
    pop label is. The older set of models also tells each club label and whether it's club
    music; "club" and "is_club" are None without it."""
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
    models = _section_models()
    for model in models:
        out = dict(zip((o.name for o in model.get_outputs()), model.run(None, {"spec": spec[None]})))
        label = out["function"][0]
        parts = {"cut": 1 / (1 + np.exp(-out["section"][0])), "pop": _softmax(label[:10])}
        if "kind" in out and len(label) > 10:
            parts.update(club=_softmax(label[10:]), is_club=_softmax(out["kind"][0])[1])
        for k, v in parts.items():
            total[k] = total.get(k, 0) + v / len(models)
    return {"cut": total["cut"][:n], "pop": total["pop"][:, :n],
            "club": total["club"][:, :n] if "club" in total else None,
            "is_club": float(total["is_club"]) if "is_club" in total else None}


def _section_models() -> list:
    with _lock:
        if "sections" not in _sessions:
            _sessions["sections"] = _load("sections", [])
        return _sessions["sections"]


def _hann_symmetric(n: int):
    import numpy as np
    return np.hanning(n).astype(np.float32) / 32767


def listen(y, tick=None) -> dict:
    """Everything the models hear in a track. ``tick(share, text)``. The stems are separated
    once: the beats and the sections both come from them."""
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


# ── one thread for the models ──

READY = 2                      # decoded tracks that may wait; each takes up to 100 MB or so


class _Worker:
    """The threads that decode put their tracks in a short queue; one thread takes them out
    and runs the models. So the next track is always ready, and no two tracks fight over
    the graphics card or the processor."""

    def __init__(self):
        self._jobs: queue.Queue = queue.Queue(READY)
        self._thread = None
        self._start = threading.Lock()

    def do(self, fn, *args):
        """Run ``fn(*args)`` on the models' thread and wait for what it gives (or raises)."""
        if threading.current_thread() is self._thread:
            return fn(*args)
        with self._start:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, name="cm-models", daemon=True)
                self._thread.start()
        done: concurrent.futures.Future = concurrent.futures.Future()
        self._jobs.put((done, fn, args))
        del args  # the sound is the worker's now
        return done.result()

    def _work(self) -> None:
        while True:
            done, fn, args = self._jobs.get()
            try:
                done.set_result(fn(*args))
            except BaseException as e:  # noqa: BLE001 — the thread that asked gets it
                done.set_exception(e)
            del done, fn, args


worker = _Worker()
