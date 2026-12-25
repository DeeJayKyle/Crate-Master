"""Loudness (LUFS, ReplayGain), silence at the ends, a file's true quality, and
which files hold the same recording."""

import functools
import re
import subprocess
import threading
import time
from pathlib import Path

import mediafile

from .safety import alone, reading
from .core import (
    _hold,
    C_DIM, C_GREEN, C_RESET, C_YELLOW, FORMAT_RANK, _SUBPROCESS_FLAGS, _end_progress, _report,
    _start_progress, _tool_path, check_ffmpeg, ffmpeg_install_hint, find_audio_files,
)
from .media import open_media
from .undo import UndoLog, _save_undo, tag_snapshot
from .db import catalog, save_catalog_cache
from .audio_quality import (
    CUTOFF_TO_BITRATE, LOSSLESS_EXTENSIONS, _check_numpy, classify_quality, detect_spectral_cutoff,
)

REPLAYGAIN_LUFS = -18.0        # what ReplayGain 2 players aim for
SILENCE_FLOOR_DB = -60
_GAIN_FIELDS = ("rg_track_gain", "rg_track_peak", "lufs")
_lock = threading.Lock()

if "lufs" not in vars(mediafile.MediaFile):
    mediafile.MediaFile.add_field("lufs", mediafile.MediaField(
        mediafile.MP3DescStorageStyle("LUFS"),
        mediafile.MP4StorageStyle("----:com.apple.iTunes:LUFS"),
        mediafile.StorageStyle("LUFS"), mediafile.ASFStorageStyle("LUFS")))


def _known(kind: str, filepath: Path):
    """(cache key, stored result): by the sound itself, so tags don't matter."""
    from .tracksense import _audio_fingerprint
    key = f"{kind}:{_audio_fingerprint(filepath)}"
    entry = catalog().get(key)
    return key, entry.get("v") if isinstance(entry, dict) else None


def known_loudness(filepath: str | Path) -> float | None:
    """LUFS when it was measured before. Measuring is a feature of its own: it takes seconds."""
    return (_known("lufs", Path(filepath))[1] or {}).get("lufs")


def _keep(key: str, value: dict) -> dict:
    with _lock:
        catalog()[key] = {"t": int(time.time()), "v": value}
    return value


def _once(fn):
    """Two tasks that need the same measurement share it."""
    @functools.wraps(fn)
    def run(filepath):
        with alone(f"{fn.__name__}:{filepath}"):
            return fn(filepath)
    return run


@_once
def measure_loudness(filepath: str | Path) -> dict | None:
    """{"lufs", "peak_db", "range", "silence_start", "silence_end"} of a whole
    file (EBU R128, true peak), or None when it can't be read or is silent."""
    filepath = Path(filepath)
    key, known = _known("lufs", filepath)
    if known:
        return known
    try:
        with reading(filepath):
            r = subprocess.run(
                [_tool_path("ffmpeg"), "-hide_banner", "-nostats", "-i", str(filepath), "-map", "0:a:0",
                 "-af", f"silencedetect=n={SILENCE_FLOOR_DB}dB:d=0.3,ebur128=peak=true:framelog=quiet",
                 "-f", "null", "-"],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=300, **_SUBPROCESS_FLAGS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return_text = r.stderr.decode("utf-8", "replace")
    summary = return_text[return_text.rfind("Summary:"):]

    def number(pattern: str, text: str = summary) -> float | None:
        m = re.search(pattern, text)
        return float(m.group(1)) if m else None

    lufs = number(r"I:\s+(-?[\d.]+) LUFS")
    if lufs is None or lufs <= -69:
        return None
    clock = re.search(r"Duration: (\d+):(\d+):([\d.]+)", return_text)
    total = (int(clock.group(1)) * 3600 + int(clock.group(2)) * 60 + float(clock.group(3))
             if clock else 0.0)
    quiet = re.findall(r"silence_start: (-?[\d.]+)(?:.*?silence_end: ([\d.]+))?", return_text, re.S)
    head = tail = 0.0
    if quiet:
        first, last = quiet[0], quiet[-1]
        if float(first[0]) < 0.05 and first[1]:
            head = float(first[1])
        if total and float(last[0]) > 0.05 and (not last[1] or float(last[1]) > total - 0.15):
            tail = max(0.0, total - float(last[0]))
    return _keep(key, {
        "lufs": round(lufs, 1), "peak_db": number(r"Peak:\s+(-?[\d.]+) dBFS"),
        "range": number(r"LRA:\s+(-?[\d.]+) LU"),
        "silence_start": round(head, 2), "silence_end": round(tail, 2)})


@_once
def true_quality(filepath: str | Path) -> dict:
    """What a file really is, whatever it claims: {"kbps", "claimed", "verdict",
    "lossless", "cutoff_khz"}. A FLAC made from a 128 kbps MP3 counts as 128."""
    filepath = Path(filepath)
    key, known = _known("quality", filepath)
    if known:
        return known
    lossless = filepath.suffix.lower() in LOSSLESS_EXTENSIONS
    try:
        claimed = int((open_media(filepath).bitrate or 0) / 1000)
    except Exception:  # noqa: BLE001 — a damaged file is simply the worst
        return {"kbps": 0, "claimed": 0, "verdict": "UNREADABLE", "lossless": lossless,
                "cutoff_khz": 0}
    np = _check_numpy()
    with reading(filepath):
        seen = detect_spectral_cutoff(filepath, np) if np is not None else None
    if seen is None:  # too short to tell: take its word
        return {"kbps": 1411 if lossless else claimed, "claimed": claimed, "verdict": "UNKNOWN",
                "lossless": lossless, "cutoff_khz": 0}
    ratio, cutoff, _ = seen
    vbr = claimed not in (128, 160, 192, 224, 256, 320)
    verdict, _, _ = classify_quality(ratio, cutoff, claimed, lossless, vbr)
    kbps = 1411 if lossless else claimed
    if verdict == "LIKELY FAKE":
        words = next(label for khz, label in CUTOFF_TO_BITRATE if cutoff >= khz)
        kbps = min(kbps, int(re.sub(r"\D", "", words)))
    return _keep(key, {"kbps": kbps, "claimed": claimed, "verdict": verdict, "lossless": lossless,
                       "cutoff_khz": round(float(cutoff), 1)})


def quality_rank(filepath: str | Path) -> tuple:
    """Sorts files from best to worst sound."""
    q = true_quality(filepath)
    path = Path(filepath)
    # 320 and 317 (VBR) are the same quality: compare in steps.
    return (-round(q["kbps"] / 32), q["verdict"] == "LIKELY FAKE",
            FORMAT_RANK.get(path.suffix.lower(), 99), -path.stat().st_size)


def quality_text(filepath: str | Path) -> str:
    q = true_quality(filepath)
    if q["verdict"] == "LIKELY FAKE":
        return f"fake: really about {q['kbps']} kbps"
    return "lossless" if q["lossless"] else f"{q['kbps']} kbps"


def write_loudness(filepath: str | Path, found: dict) -> dict | None:
    """Store ReplayGain and LUFS tags. Returns an undo action, or None when
    they were there already."""
    mf = open_media(filepath)
    gain = round(REPLAYGAIN_LUFS - found["lufs"], 2)
    peak = round(10 ** ((found.get("peak_db") or 0) / 20), 6)
    text = f"{found['lufs']:.1f}"
    if mf.lufs == text and mf.rg_track_gain is not None and abs(mf.rg_track_gain - gain) < 0.02:
        return None
    action = {"type": "tags", "path": str(filepath), **tag_snapshot(mf, fields=_GAIN_FIELDS)}
    mf.rg_track_gain, mf.rg_track_peak, mf.lufs = gain, peak, text
    mf.save()
    return action


def tag_loudness(targets: list[str | Path], dry_run: bool = False, quality: bool = False) -> dict:
    """Measure files (or folders) and write their loudness tags; with
    ``quality`` also check that they are the bitrate they claim to be."""
    import concurrent.futures
    import os
    if not check_ffmpeg():
        raise ValueError(f"FFmpeg not found. {ffmpeg_install_hint()}")
    files: list[Path] = []
    for t in map(Path, targets):
        files += [t] if t.is_file() else find_audio_files(t)
    files = list(dict.fromkeys(files))
    if not files:
        print("  No audio files found")
        return {"files": 0, "written": 0, "failed": 0, "fake": 0}
    print(f"\n  Measuring loudness of {len(files)} track(s)")
    undo: list[dict] = UndoLog("Loudness tags")
    failed = fake = 0

    def look(f: Path) -> tuple[dict | None, dict | None]:
        _hold()
        return measure_loudness(f), true_quality(f) if quality else None

    progress = _start_progress(len(files), "Measuring loudness")
    pool = concurrent.futures.ThreadPoolExecutor(max(1, min(8, os.cpu_count() or 2)))
    try:
        for i, (f, (found, true)) in enumerate(zip(files, pool.map(look, files)), 1):
            error = ""
            is_fake = bool(true) and true["verdict"] == "LIKELY FAKE"
            fake += is_fake
            if found is None:
                failed, error = failed + 1, "silent or unreadable"
                print(f"  {f.name}\n    {C_YELLOW}{error}{C_RESET}")
            else:
                ends = [f"{found[k]:.1f}s of silence at the {w}" for k, w in
                        (("silence_start", "start"), ("silence_end", "end")) if found[k] >= 1]
                print(f"  {f.name}  {C_DIM}{found['lufs']:.1f} LUFS"
                      f"{' · ' + ', '.join(ends) if ends else ''}{C_RESET}")
                if is_fake:
                    print(f"    {C_YELLOW}{quality_text(f)}{C_RESET}")
                if not dry_run:
                    try:
                        action = write_loudness(f, found)
                        if action:
                            undo.append(action)
                    except Exception as e:  # noqa: BLE001 — e.g. open in Serato
                        failed, error = failed + 1, str(e) or e.__class__.__name__
                        print(f"    {C_YELLOW}not changed: {error}{C_RESET}")
            _report("loudness", path=str(f), file=f.name, error=error, fake=is_fake,
                    quality=quality_text(f) if true else "", **(found or {}))
            progress.update(i, f"Measuring {f.name[:40]}")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        _end_progress(progress)
        save_catalog_cache()
        if undo:
            _save_undo("Loudness tags", undo)
    print(f"\n  {C_GREEN}Loudness tags written to {len(undo)} track(s){C_RESET}"
          + (f", {failed} skipped" if failed else ""))
    return {"files": len(files), "written": len(undo), "failed": failed, "fake": fake}


# ── THE SAME RECORDING ──────────────────────────────────────────────────────

PRINT_KEY = "sound:"
_PRINT_RATE, _PRINT_STEP, _PRINT_WINDOW, _PRINT_SMOOTH = 5512, 683, 4096, 8   # 1/8 s per step


def can_compare_sound() -> bool:
    return check_ffmpeg() and _check_numpy() is not None


def audio_fingerprint(filepath: str | Path) -> dict | None:
    """{"duration", "raw"}: 32 bits for every eighth of a second of the first two
    minutes, or None. Each bit says which of two neighbouring bands (110 Hz-2.2 kHz) is
    louder than it usually is in this song, so volume, bitrate and file type hardly
    change it. Nothing leaves this computer. Cached by size and date."""
    path = Path(filepath)
    try:
        st = path.stat()
    except OSError:
        return None
    key, stamp = f"{PRINT_KEY}{path}", [st.st_size, st.st_mtime_ns]
    known = catalog().get(key)
    if known and known.get("stamp") == stamp:
        return known["fp"]
    import numpy as np
    try:
        r = subprocess.run([_tool_path("ffmpeg"), "-v", "error", "-i", str(path), "-map", "0:a:0", "-t", "120",
                            "-ac", "1", "-ar", str(_PRINT_RATE), "-f", "f32le", "-"],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=120, **_SUBPROCESS_FLAGS)
        x = np.frombuffer(r.stdout[:len(r.stdout) // 4 * 4], "<f4")
        seconds = float(open_media(path).length or 0)
    except Exception:  # noqa: BLE001 — unreadable: it just isn't compared
        return None
    if len(x) < _PRINT_WINDOW + 60 * _PRINT_STEP:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(x, _PRINT_WINDOW)[::_PRINT_STEP]
    power = np.abs(np.fft.rfft(frames * np.hanning(_PRINT_WINDOW).astype("<f4"), axis=1)) ** 2
    freqs = np.fft.rfftfreq(_PRINT_WINDOW, 1 / _PRINT_RATE)
    edges = np.searchsorted(freqs, np.geomspace(110, 2200, 34))
    bands = np.add.reduceat(power, edges, axis=1)[:, :33]
    level = np.log(bands + 1e-9 * bands.max() + 1e-12)
    total = np.cumsum(np.vstack([np.zeros(33), level]), 0)
    smooth = (total[_PRINT_SMOOTH:] - total[:-_PRINT_SMOOTH]) / _PRINT_SMOOTH
    tilt = np.diff(smooth, axis=1)
    raw = np.packbits(tilt > np.median(tilt, 0), axis=1).view(">u4").ravel()
    out = {"duration": round(seconds or len(x) / _PRINT_RATE, 2), "raw": [int(v) for v in raw]}
    catalog()[key] = {"t": int(time.time()), "stamp": stamp, "fp": out}
    return out


# Share of equal bits. Measured on club tracks: re-encoded copies 0.89 and more, other
# songs up to 0.53.
SAME_SOUND = 0.80
OTHER_SOUND = 0.65             # below this it is another recording for certain
_VERSION_WORDS = re.compile(r"\b(clean|dirty|explicit|instrumental|acap+ella|a cappella|dub|"
                            r"intro|outro|radio|extended|short|quick hit|censored)\b", re.I)


def sound_similarity(a: list[int], b: list[int], reach: int = 80) -> float:
    """Share of equal bits of two raw fingerprints at their best alignment
    (within ``reach`` steps of an eighth of a second)."""
    import numpy as np
    x, y = (np.asarray(v, dtype=np.uint32) for v in (a, b))
    if min(len(x), len(y)) < 40:
        return 0.0
    best = 0.0
    # Equal values show which shifts are worth a full comparison.
    order = np.argsort(y, kind="stable")
    spot = np.searchsorted(y[order], x)
    ok = spot < len(y)
    ok[ok] = y[order][spot[ok]] == x[ok]
    shifts = np.arange(len(x))[ok] - order[spot[ok]]
    shifts = shifts[np.abs(shifts) <= reach]
    votes, counts = np.unique(shifts, return_counts=True)
    tries = {0, *votes[np.argsort(-counts)[:5]].tolist()}
    for s in tries:
        p, q = (x[s:], y) if s >= 0 else (x, y[-s:])
        n = min(len(p), len(q))
        if n >= 40:
            best = max(best, 1 - float(np.unpackbits((p[:n] ^ q[:n]).view(np.uint8)).sum()) / (32 * n))
    return best


def version_words(name: str) -> frozenset[str]:
    """Clean, Dirty, Intro...: versions that sound alike but that a DJ keeps."""
    return frozenset(w.lower() for w in _VERSION_WORDS.findall(name))


def sound_groups(files: list[Path], tick=None) -> tuple[list[list[Path]], dict]:
    """Files that hold the same recording from start to end, whatever they are
    called; and every fingerprint by path."""
    import concurrent.futures
    import os
    import numpy as np
    prints: dict[Path, dict] = {}
    pool = concurrent.futures.ThreadPoolExecutor(max(1, min(8, os.cpu_count() or 2)))
    try:
        for i, (f, fp) in enumerate(zip(files, pool.map(
                lambda f: _hold() or audio_fingerprint(f), files)), 1):
            if fp and len(fp["raw"]) >= 40:
                prints[f] = fp
            if tick:
                tick(i, f)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    items = sorted(prints, key=lambda f: prints[f]["duration"])
    if len(items) < 2:
        return [], prints
    # Files that share many exact values are candidates; only those are compared.
    ids = np.concatenate([np.full(len(set(prints[f]["raw"])), i) for i, f in enumerate(items)])
    vals = np.concatenate([np.array(sorted(set(prints[f]["raw"])), np.uint32) for f in items])
    order = np.argsort(vals, kind="stable")
    ids, vals = ids[order], vals[order]
    cuts = np.flatnonzero(np.diff(vals)) + 1
    shared: dict[tuple[int, int], int] = {}
    for g in np.split(ids, cuts):
        if 2 <= len(g) <= 40:  # commoner values (silence) say nothing
            for a in range(len(g)):
                for b in range(a + 1, len(g)):
                    pair = (int(min(g[a], g[b])), int(max(g[a], g[b])))
                    shared[pair] = shared.get(pair, 0) + 1
    parent = list(range(len(items)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for (a, b), n in shared.items():
        fa, fb = items[a], items[b]
        if n < 12 or abs(prints[fa]["duration"] - prints[fb]["duration"]) > 4 \
                or version_words(fa.stem) != version_words(fb.stem):
            continue
        if sound_similarity(prints[fa]["raw"], prints[fb]["raw"]) >= SAME_SOUND:
            parent[root(a)] = root(b)
    groups: dict[int, list[Path]] = {}
    for i, f in enumerate(items):
        groups.setdefault(root(i), []).append(f)
    return [g for g in groups.values() if len(g) > 1], prints
