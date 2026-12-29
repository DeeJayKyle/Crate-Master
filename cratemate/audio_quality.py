"""What the sound says about a file: fake bitrates and sound-alikes."""

import concurrent.futures
import math
import os
import subprocess
import time
from pathlib import Path

from . import dsp
from .core import (
    _many,
    C_DIM, C_GREEN, C_RED, C_RESET, C_YELLOW, _SUBPROCESS_FLAGS, _end_progress, _hold, _path_key, _print,
    _report, _start_progress, _tool_path, check_ffmpeg, ffmpeg_install_hint, find_audio_files,
)
from .media import open_media
from .db import _TRACK_SELECT, _db, _track_dict, library_query, save_catalog_cache

# ── FAKE BITRATE DETECTION ─────────────────────────────────────────────────

# Lossy formats to scan by default
LOSSY_EXTENSIONS = {".mp3", ".m4a", ".ogg", ".opus", ".aac", ".wma", ".mp2"}
# Lossless formats scanned only with --lossless flag
LOSSLESS_EXTENSIONS = {".flac", ".wav", ".aiff", ".aif", ".ape", ".tta"}

# Expected frequency cutoffs (kHz) for each bitrate tier.
# Based on LAME encoder defaults; ranges account for encoder variance.
# (min_ok, suspect_below, fake_below)
BITRATE_THRESHOLDS = {
    320: (19.5, 19.5, 18.0),
    256: (19.0, 19.0, 17.0),
    224: (18.5, 18.5, 16.5),
    192: (17.0, 17.0, 15.5),
    160: (16.5, 16.5, 15.0),
    128: (15.5, 15.5, 14.0),
}

# For lossless files, we expect full-spectrum audio
LOSSLESS_THRESHOLDS = (20.0, 20.0, 18.0)

# Reverse lookup: cutoff → approximate true source bitrate
CUTOFF_TO_BITRATE = [
    (20.0, "320kbps"),
    (19.0, "256kbps"),
    (17.5, "192kbps"),
    (16.5, "160kbps"),
    (15.5, "128kbps"),
    (14.0, "96kbps"),
    (0.0,  "<96kbps"),
]


def _check_numpy():
    """Check if numpy is available. Returns the module or None."""
    try:
        import numpy
        return numpy
    except ImportError:
        return None


def _get_duration_secs(filepath: Path) -> float | None:
    """Get audio duration in seconds via ffprobe."""
    try:
        result = subprocess.run(
            [_tool_path("ffprobe"), "-v", "quiet", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(filepath)],
            capture_output=True, text=True, timeout=15, **_SUBPROCESS_FLAGS,
        )
        return float(result.stdout.strip())
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return None


def _get_sample_rate(filepath: Path) -> int | None:
    """Get the sample rate of an audio file via ffprobe."""
    try:
        result = subprocess.run(
            [_tool_path("ffprobe"), "-v", "quiet", "-select_streams", "a:0",
             "-show_entries", "stream=sample_rate",
             "-of", "csv=p=0", str(filepath)],
            capture_output=True, text=True, timeout=15, **_SUBPROCESS_FLAGS,
        )
        return int(result.stdout.strip())
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return None


def decode_to_pcm(filepath: Path, offset_secs: float, duration_secs: float,
                   sample_rate: int = 44100) -> bytes | None:
    """Decode a segment of audio to raw PCM via FFmpeg.

    Returns raw bytes (32-bit float, little-endian, mono) or None on failure.
    """
    try:
        result = subprocess.run(
            [_tool_path("ffmpeg"), "-ss", str(offset_secs), "-i", str(filepath),
             "-t", str(duration_secs),
             "-f", "f32le", "-acodec", "pcm_f32le",
             "-ac", "1", "-ar", str(sample_rate),
             "-v", "quiet", "pipe:1"],
            capture_output=True, **_SUBPROCESS_FLAGS, timeout=30,
        )
        if result.returncode != 0 or len(result.stdout) == 0:
            return None
        return result.stdout
    except (subprocess.TimeoutExpired, OSError):
        return None


def _estimate_true_bitrate(cutoff_khz: float) -> str:
    """Reverse-lookup: given a frequency cutoff, estimate the true source bitrate."""
    for threshold, label in CUTOFF_TO_BITRATE:
        if cutoff_khz >= threshold:
            return label
    return "<96kbps"


def detect_spectral_cutoff(filepath: Path, np) -> tuple[float, float, bool] | None:
    """Detect fake bitrates by comparing energy between frequency bands.

    Uses Welch's method across 3 segments. The core metric is the energy
    ratio between the 12-16kHz band (present in any 192+kbps encode) and
    the 16-20kHz band (only fully present in true 320kbps / lossless).
    A large ratio means the high-frequency band has much less energy,
    indicating a likely transcode.

    Returns (band_ratio_db, cutoff_khz, success) or None on failure.
    np is the numpy module (passed to avoid repeated imports).
    """
    duration = _get_duration_secs(filepath)
    if duration is None or duration < 15:
        return None

    sample_rate = _get_sample_rate(filepath) or 44100
    if sample_rate < 36000:  # such a file has nothing between 16 and 20 kHz to compare
        return None
    fft_size = 8192
    hop = fft_size // 2  # 50% overlap

    # Sample 3 segments at 25%, 50%, 75% of track
    segment_duration = 10.0
    positions = [0.25, 0.50, 0.75]
    segment_results = []

    for pos in positions:
        offset = max(0, duration * pos - segment_duration / 2)
        if offset + segment_duration > duration:
            offset = max(0, duration - segment_duration)

        pcm = decode_to_pcm(filepath, offset, segment_duration, sample_rate)
        if pcm is None or len(pcm) < fft_size * 4:
            continue

        samples = np.frombuffer(pcm, dtype=np.float32)

        # Check for silence / near-zero energy
        if np.max(np.abs(samples)) < 1e-6:
            continue

        # Welch's method: split into overlapping chunks, window, FFT, average power
        window = np.hanning(fft_size)
        num_chunks = (len(samples) - fft_size) // hop + 1
        if num_chunks < 1:
            continue

        power_sum = np.zeros(fft_size // 2 + 1)
        for i in range(num_chunks):
            chunk = samples[i * hop : i * hop + fft_size]
            if len(chunk) < fft_size:
                break
            spectrum = np.fft.rfft(chunk * window)
            power_sum += np.abs(spectrum) ** 2
        power_avg = power_sum / num_chunks

        # Convert to dB
        power_db = 10 * np.log10(power_avg + 1e-10)

        freq_per_bin = sample_rate / fft_size

        # Skip segments where the mid-range is too quiet (breakdown/silence)
        bin_2k = int(2000 / freq_per_bin)
        bin_8k = int(8000 / freq_per_bin)
        ref_level = np.mean(power_db[bin_2k:bin_8k + 1])
        if ref_level < -60:
            continue

        # Band A: 12-16kHz (mid-high — present in 192+kbps encodes)
        bin_12k = int(12000 / freq_per_bin)
        bin_16k = int(16000 / freq_per_bin)
        band_a = np.mean(power_db[bin_12k:bin_16k + 1])

        # Band B: 16-20kHz (high — only fully present in true 320kbps/lossless)
        bin_20k = int(20000 / freq_per_bin)
        band_b = np.mean(power_db[bin_16k:bin_20k + 1])

        # Skip if band_a itself is very quiet relative to mid-range
        if band_a < ref_level - 40:
            continue

        ratio = band_a - band_b  # positive = 16-20kHz is quieter

        # Also find a display cutoff: where the smoothed spectrum drops
        # 30dB below the 2-8kHz reference (for display purposes only)
        smooth_bins = max(1, int(500 / freq_per_bin))
        kernel = np.ones(smooth_bins) / smooth_bins
        smooth_db = np.convolve(power_db, kernel, mode='same')
        drop_threshold = ref_level - 30
        cutoff_bin = int(5000 / freq_per_bin)
        for b in range(min(len(smooth_db) - 2, int(21000 / freq_per_bin)),
                       int(5000 / freq_per_bin), -1):
            if smooth_db[b] > drop_threshold:
                cutoff_bin = b
                break
        cutoff_khz = cutoff_bin * freq_per_bin / 1000.0

        segment_results.append((ratio, cutoff_khz))

    if not segment_results:
        return None

    # Take median of both metrics across segments
    segment_results.sort(key=lambda x: x[0])
    mid = len(segment_results) // 2
    median_ratio = segment_results[mid][0]

    cutoff_values = sorted(r[1] for r in segment_results)
    median_cutoff = cutoff_values[len(cutoff_values) // 2]

    return (median_ratio, median_cutoff, True)


def classify_quality(band_ratio: float, cutoff_khz: float,
                     claimed_bitrate: int, is_lossless: bool,
                     is_vbr: bool) -> tuple[str, int, str]:
    """Classify audio quality based on the energy ratio between frequency bands.

    band_ratio: dB difference between 12-16kHz and 16-20kHz bands.
      Low (< 8dB) = healthy high-frequency content = true high bitrate.
      High (> 15dB) = very little high-frequency content = likely transcode.

    Returns (verdict, confidence_score, estimated_true_bitrate).
    verdict is one of: "OK", "SUSPECT", "LIKELY FAKE"
    confidence_score is 0-100 (100 = definitely OK, 0 = definitely fake).
    """
    # Thresholds for 320kbps / lossless files
    # Based on real-world calibration: true 320kbps files show 3-8dB ratio,
    # transcodes from 128kbps show 15-30dB+, from 192kbps show 10-15dB.
    if is_lossless:
        ok_below = 8.0       # lossless should have even less roll-off
        suspect_above = 8.0
        fake_above = 14.0
    elif claimed_bitrate >= 256:
        ok_below = 10.0
        suspect_above = 10.0
        fake_above = 15.0
    elif claimed_bitrate >= 192:
        ok_below = 14.0
        suspect_above = 14.0
        fake_above = 20.0
    else:
        # 128kbps and below — high-frequency roll-off is expected
        ok_below = 20.0
        suspect_above = 20.0
        fake_above = 30.0

    # VBR tolerance
    if is_vbr and not is_lossless:
        ok_below += 2.0
        suspect_above += 2.0
        fake_above += 2.0

    # Confidence scoring based on band ratio
    if band_ratio <= ok_below:
        # Good: high-frequency content is present
        confidence = 95
    elif band_ratio <= suspect_above + 2:
        # Borderline: some roll-off but could be mastering choice
        ratio = (band_ratio - ok_below) / max(suspect_above + 2 - ok_below, 0.1)
        confidence = 70 - int(ratio * 30)  # 70 → 40
    elif band_ratio <= fake_above:
        # Suspicious: significant high-frequency loss
        ratio = (band_ratio - suspect_above) / max(fake_above - suspect_above, 0.1)
        confidence = 40 - int(ratio * 15)  # 40 → 25
    else:
        # Very likely fake: extreme high-frequency loss
        confidence = max(5, 25 - int((band_ratio - fake_above) / 2))

    confidence = max(0, min(100, confidence))

    # Verdict
    if confidence >= 70:
        verdict = "OK"
    elif confidence >= 40:
        verdict = "SUSPECT"
    else:
        verdict = "LIKELY FAKE"

    true_bitrate = _estimate_true_bitrate(cutoff_khz)

    return (verdict, confidence, true_bitrate)


def spectrum(filepath: Path, np) -> tuple[float, float] | None:
    """(band ratio, cutoff in kHz) of a file, remembered by its sound: a second look costs nothing."""
    from .loudness import _keep, _known, reading
    key, known = _known("spectrum", filepath)
    if known:
        return known["ratio"], known["cutoff"]
    with reading(filepath):
        seen = detect_spectral_cutoff(filepath, np)
    if seen is None:
        return None
    _keep(key, {"ratio": float(seen[0]), "cutoff": float(seen[1])})
    return float(seen[0]), float(seen[1])


def _judge(files: list[Path], seen, progress, results_ok: list, results_suspect: list, results_fake: list) -> None:
    """Say of each file whether it is what it claims, as its measurement in ``seen`` comes in."""
    total = len(files)
    for i, (filepath, result) in enumerate(zip(files, seen), 1):
        name = filepath.name
        is_lossless = filepath.suffix.lower() in LOSSLESS_EXTENSIONS

        # Get claimed bitrate
        try:
            mf = open_media(filepath)
            claimed_bitrate = int(mf.bitrate / 1000) if mf.bitrate else 0
            # Detect VBR: mediafile doesn't expose this directly, so we
            # use a heuristic — non-standard bitrates are likely VBR
            is_vbr = claimed_bitrate not in (128, 160, 192, 224, 256, 320)
        except Exception:
            claimed_bitrate = 0
            is_vbr = False

        if is_lossless:
            bitrate_label = "lossless"
        elif claimed_bitrate > 0:
            bitrate_label = f"{claimed_bitrate}kbps"
        else:
            bitrate_label = "???kbps"

        if result is None:
            _print(f"  {C_DIM}{i:>4}/{total}  {name:<50} {bitrate_label:<10} skipped (too short or unreadable){C_RESET}")
            _report("bitrate", file=name, path=str(filepath), claimed=bitrate_label,
                    verdict="SKIPPED")
            progress.update(i)
            continue

        band_ratio, cutoff_khz = result
        verdict, confidence, true_br = classify_quality(
            band_ratio, cutoff_khz, claimed_bitrate, is_lossless, is_vbr)

        # Format output
        cutoff_str = f"{cutoff_khz:.1f}kHz"
        entry = (filepath, bitrate_label, cutoff_str, confidence, verdict, true_br)

        if verdict == "OK":
            color = C_GREEN
            verdict_str = f"[{confidence:>2}] OK"
            results_ok.append(entry)
        elif verdict == "SUSPECT":
            color = C_YELLOW
            verdict_str = f"[{confidence:>2}] SUSPECT"
            results_suspect.append(entry)
        else:
            color = C_RED
            true_label = f" (true ~{true_br})" if not is_lossless else f" (from ~{true_br})"
            verdict_str = f"[{confidence:>2}] LIKELY FAKE{true_label}"
            results_fake.append(entry)

        # Truncate name to fit
        max_name = 45
        display_name = name if len(name) <= max_name else name[:max_name - 2] + ".."
        _print(f"  {color}{i:>4}/{total}  {display_name:<{max_name}}  {bitrate_label:<10} cutoff: {cutoff_str:<9} {verdict_str}{C_RESET}")
        _report("bitrate", file=name, path=str(filepath), claimed=bitrate_label,
                cutoff_khz=round(cutoff_khz, 2), confidence=confidence,
                verdict=verdict, true_bitrate=true_br, lossless=is_lossless)
        progress.update(i)


def analyze_bitrate_quality(library_dir: str | Path,
                            include_lossless: bool = False,
                            target_paths: list[Path] | None = None) -> None:
    """Scan files for fake bitrates using spectral analysis.

    Analyzes lossy files by default. With include_lossless=True, also checks
    FLAC/WAV/AIFF for transcode artifacts.

    If target_paths is provided, only those files/folders are scanned instead
    of the full library.
    """
    np = _check_numpy()
    if np is None:
        print(f"  {C_RED}numpy is required for fake bitrate detection.{C_RESET}")
        print(f"  {C_DIM}Install with: pip install numpy{C_RESET}")
        return

    if not check_ffmpeg():
        print(f"  {C_RED}FFmpeg not found. {ffmpeg_install_hint()}{C_RESET}")
        return

    library_dir = Path(library_dir)
    extensions = set(LOSSY_EXTENSIONS)
    if include_lossless:
        extensions |= LOSSLESS_EXTENSIONS

    # Collect files: from target_paths if given, otherwise full library
    if target_paths:
        files = []
        for tp in target_paths:
            tp = Path(tp)
            if tp.is_file() and tp.suffix.lower() in extensions:
                files.append(tp)
            elif tp.is_dir():
                files.extend(f for f in find_audio_files(tp)
                             if f.suffix.lower() in extensions)
            elif tp.is_file():
                print(f"  {C_YELLOW}Skipping {tp.name} — not a supported audio format{C_RESET}")
        files.sort()
    else:
        all_files = find_audio_files(library_dir)
        files = [f for f in all_files if f.suffix.lower() in extensions]

    if not files:
        label = "audio" if include_lossless else "lossy audio"
        where = ", ".join(str(t) for t in target_paths) if target_paths else library_dir
        print(f"  No {label} files found in {where}")
        return

    total = len(files)
    mode = "audio" if include_lossless else "lossy"
    print(f"\n  Analyzing {mode} file quality ({total} files)...\n")

    results_ok = []
    results_suspect = []
    results_fake = []
    start_time = time.time()
    progress = _start_progress(total, "Analyzing bitrates")

    def look(f: Path) -> tuple[float, float] | None:
        _hold()
        return spectrum(f, np)

    pool = concurrent.futures.ThreadPoolExecutor(max(1, min(8, os.cpu_count() or 2)))
    try:
        _judge(files, pool.map(look, files), progress, results_ok, results_suspect, results_fake)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        _end_progress(progress)
        save_catalog_cache()
    skipped = total - len(results_ok) - len(results_suspect) - len(results_fake)
    elapsed = time.time() - start_time
    _report("bitrate_summary", ok=len(results_ok), suspect=len(results_suspect),
            fake=len(results_fake), skipped=skipped, seconds=round(elapsed, 1))

    # Summary
    print(f"\n  {'─' * 60}")
    print(f"  Results ({elapsed:.1f}s):")
    print(f"    {C_GREEN}OK:          {len(results_ok):>4} tracks{C_RESET}")
    if results_suspect:
        print(f"    {C_YELLOW}SUSPECT:     {len(results_suspect):>4} tracks  (review recommended){C_RESET}")
    if results_fake:
        print(f"    {C_RED}LIKELY FAKE: {len(results_fake):>4} tracks  (probably transcoded from lower quality){C_RESET}")
    if skipped:
        print(f"    {C_DIM}Skipped:     {skipped:>4} tracks  (too short or unreadable){C_RESET}")

    if results_suspect or results_fake:
        print(f"\n  {C_DIM}Note: SUSPECT files may be legitimate — bass-heavy tracks and vinyl")
        print(f"  rips can show lower cutoffs. Verify with Spek (https://www.spek.cc).{C_RESET}")

    # Save report
    if results_suspect or results_fake:
        report_path = Path(library_dir) / ".bitrate_report.txt"
        try:
            lines = []
            lines.append("CrateMate — Bitrate Quality Report")
            lines.append(f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S')}")
            lines.append(f"Library: {library_dir}")
            lines.append(f"Files scanned: {total}")
            lines.append("")

            if results_fake:
                lines.append(f"LIKELY FAKE ({len(results_fake)} files):")
                for fp, br, co, conf, _, true_br in results_fake:
                    lines.append(f"  {fp.name:<55} claimed: {br:<10} cutoff: {co:<9} confidence: {conf:<3} est. source: ~{true_br}")
                lines.append("")

            if results_suspect:
                lines.append(f"SUSPECT ({len(results_suspect)} files):")
                for fp, br, co, conf, _, true_br in results_suspect:
                    lines.append(f"  {fp.name:<55} claimed: {br:<10} cutoff: {co:<9} confidence: {conf:<3} est. source: ~{true_br}")
                lines.append("")

            lines.append("Note: SUSPECT files may be legitimate. Bass-heavy tracks, vinyl rips,")
            lines.append("and certain mastering styles can produce lower frequency cutoffs.")
            lines.append("Verify with a spectrogram tool like Spek (https://www.spek.cc).")

            report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            print(f"\n  Report saved to: {report_path}")
        except OSError:
            pass


# ── SOUND-ALIKES ────────────────────────────────────────────────────────────

SOUND_VERSION = 1


def _sound_vector(path: Path):
    """What a track sounds like: timbre, brightness, texture and rhythm of 60
    seconds from its middle."""
    import numpy as np
    y = _decode_mono(path)
    if len(y) < _TS_SR * 5:
        raise ValueError("too short")
    mid, half = len(y) // 2, _TS_SR * 30
    y = np.array(y[max(0, mid - half):mid + half])
    if float(np.abs(y).max()) < 1e-4:
        raise ValueError("silent")
    S = dsp.stft_mag(y, hop=1024)
    mel = dsp.mel(S ** 2)
    db = dsp.db(mel, mel.max())
    mfcc = dsp.mfcc(db, 20)[1:]
    contrast = dsp.contrast(S)
    centroid = dsp.centroid(S)
    onset = dsp.onset(db)
    low = mel[:6].sum() / max(1e-9, mel.sum())
    pulse = np.fft.rfft(onset - onset.mean(), 1024)
    pulse = np.abs(pulse[2:42])
    pulse = pulse / max(1e-9, float(pulse.sum()))
    return np.concatenate([
        mfcc.mean(1), mfcc.std(1), contrast.mean(1),
        [np.log(centroid.mean() + 1), low, onset.mean(), onset.std()],
        [pulse[i:i + 5].sum() for i in range(0, 40, 5)]]).astype("<f4")


def _sound_table(con) -> None:
    con.execute("CREATE TABLE IF NOT EXISTS sound(path TEXT PRIMARY KEY, stamp TEXT, vec BLOB)")


def analyze_sound(paths: list[str] | None = None) -> int:
    """Learn how tracks sound, for finding similar ones. Only reads files."""
    rows = library_query({}, limit=100000)["tracks"]
    if paths:
        want = set(paths)
        rows = [r for r in rows if r["path"] in want]
    with _db() as con:
        _sound_table(con)
        have = {r["path"]: r["stamp"] for r in con.execute("SELECT path,stamp FROM sound")}
    # Tags don't change the sound, so length is a better stamp than the date.
    todo = [(r["path"], f"{SOUND_VERSION}:{round(r['duration'] or 0)}") for r in rows]
    todo = [(p, s) for p, s in todo if have.get(p) != s]
    done = 0
    progress = _start_progress(max(1, len(todo)), "Listening")
    try:
        for i, (p, stamp) in enumerate(todo, 1):
            progress.update(i - 1, f"Listening to {Path(p).name[:40]}")
            try:
                vec = _sound_vector(Path(p)).tobytes()
            except (ValueError, OSError) as e:
                print(f"    {C_YELLOW}{Path(p).name}: {e}{C_RESET}")
                continue
            with _db() as con:
                con.execute("INSERT OR REPLACE INTO sound VALUES(?,?,?)", (p, stamp, vec))
            done += 1
            progress.update(i)
    finally:
        _end_progress(progress)
    print(f"  Listened to {_many(done, 'song')}; {len(rows) - len(todo)} were known already")
    _report("sound", analyzed=done, total=len(rows))
    return done


def similar_tracks(path: str = "", crate: str = "", limit: int = 30) -> dict:
    """Tracks that sound like a track, or fit in with a crate: closest sound
    first, helped by matching key, tempo and genre."""
    import numpy as np
    with _db() as con:
        _sound_table(con)
        rows = [(_track_dict(r), bytes(r["vec"])) for r in con.execute(
            f"SELECT q.*, s.vec FROM ({_TRACK_SELECT}) q JOIN sound s ON s.path=q.path "
            "WHERE q.missing=0")]
    for d, _ in rows:
        d.pop("vec", None)
    size = max((len(v) for _, v in rows), default=0)
    rows = [r for r in rows if len(r[1]) == size]
    seeds_wanted = {_path_key(path)} if path else {
        _path_key(x["path"]) for x in _crate_paths(_own_crate(crate))}
    seeds = [i for i, (d, _) in enumerate(rows) if _path_key(d["path"]) in seeds_wanted]
    if not seeds:
        raise ValueError("CrateMate hasn't listened to this yet. Press “Listen to my library” first.")
    if len(rows) < 2:
        return {"tracks": [], "listened": len(rows)}
    X = np.stack([np.frombuffer(v, "<f4") for _, v in rows]).astype(float)
    spread = X.std(0)
    X = (X - X.mean(0)) / np.where(spread < 1e-6, 1, spread)
    dist = np.sqrt(((X[:, None, :] - X[None, seeds, :]) ** 2).mean(2)) if len(rows) * len(seeds) \
        < 200000 else np.stack([np.sqrt(((X - X[s]) ** 2).mean(1)) for s in seeds[:200]], 1)
    k = min(3, dist.shape[1])
    near = np.sort(dist, 1)[:, :k].mean(1)
    src = [rows[i][0] for i in seeds]
    out = []
    for i, (d, _) in enumerate(rows):
        if i in set(seeds):
            continue
        score = math.exp(-near[i] / 1.4)
        why = []
        keys = [_camelot_distance(d["camelot"], s["camelot"]) for s in src
                if d["camelot"] and s["camelot"]]
        if keys and sum(x <= 1 for x in keys) / len(keys) >= 0.5:
            score += 0.08
            why.append("mixes in key")
        tempos = [abs(d["bpm"] / s["bpm"] - 1) for s in src if d["bpm"] and s["bpm"]]
        if tempos and sorted(tempos)[len(tempos) // 2] <= 0.04:
            score += 0.08
            why.append("same tempo")
        if d["genre"] and sum(d["genre"].lower() == (s["genre"] or "").lower() for s in src) \
                >= len(src) / 2:
            score += 0.05
            why.append("same genre")
        out.append({**d, "score": round(100 * min(1.0, score)), "why": why})
    out.sort(key=lambda t: -t["score"])
    return {"tracks": out[:limit], "listened": len(rows)}


def _link() -> None:
    """Names from modules that use this one too. The package calls this once
    every module is loaded."""
    global _TS_SR, _camelot_distance, _crate_paths, _decode_mono, _own_crate
    from .crates import _camelot_distance, _crate_paths, _own_crate
    from .tracksense import _TS_SR, _decode_mono


def _blend(me: dict, t: dict, speed: float) -> tuple[float, str]:
    """How the end of one song goes over the start of another: points and a reason.
    Two voices at once spoil it; a long outro over a long intro is the easiest mix."""
    a, b = me["shape"], t["shape"]
    if not a or not b:
        return 0.0, ""
    # At half or double tempo a bar of one lasts as long as two of the other.
    both = sum(x == "1" and b["in"][int(i / speed):int(i / speed) + 1] == "1" for i, x in enumerate(a["out"]))
    if both >= 3:
        return -14.0, "vocals overlap"
    room = min(me["outro"] or 0, t["intro"] or 0)
    return (min(room, 16) / 2, f"{me['outro']}-bar outro into {t['intro']}-bar intro") if room >= 8 else (0.0, "")


def tempo_step(a: float | None, b: float | None) -> dict | None:
    """From one tempo to another, at half or double count when that is nearer:
    {"ratio": 0.02, "speed": 1, "text": "+2.0% tempo"}. None when one isn't known."""
    if not a or not b:
        return None
    ratio, speed = min(((b * k / a - 1, k) for k in (1, 2, 0.5)), key=lambda x: abs(x[0]))
    text = "same tempo" if abs(ratio) < 0.005 else f"{ratio * 100:+.1f}% tempo"
    return {"ratio": ratio, "speed": speed, "text": ("half/double tempo, " if speed != 1 else "") + text}


_KEY_STEPS = {(0, True): (40, "same key"), (1, True): (36, "key one up"), (11, True): (34, "key one down"),
              (0, False): (33, "major/minor swap"), (2, True): (24, "energy boost, two keys up"),
              (7, True): (22, "energy boost, a semitone up")}


def key_step(a: str | None, b: str | None) -> dict | None:
    """From one Camelot key to another: {"points", "text", "far"}; no points when they clash."""
    if not a or not b:
        return None
    points, text = _KEY_STEPS.get(((int(b[:-1]) - int(a[:-1])) % 12, a[-1] == b[-1]), (0, f"keys clash, {a} to {b}"))
    return {"points": points, "text": text, "far": _camelot_distance(a, b)}


def next_tracks(path: str, limit: int = 12) -> list[dict]:
    """What mixes well after a track, best first: key by the Camelot wheel, energy the
    same or a step up, a tempo the pitch fader reaches (half and double count), and
    then genre, mood, sound and how this song's outro goes over the other's intro.
    Every track says why. When fewer than three fit, the nearest others follow, marked "close"."""
    me = library_query({"paths": [path]}, limit=1)["tracks"]
    if not me:
        raise ValueError("This song isn't in the library list yet. Scan the library first.")
    me, out, close = me[0], [], []
    near = {}
    try:
        near = {t["path"]: t["score"] for t in similar_tracks(path, limit=200)["tracks"]}
    except (ValueError, ImportError):
        pass  # not listened to yet: key, tempo and energy do
    name = f"{me['artist']}|{me['title']}".lower()
    for t in library_query({}, limit=100000)["tracks"]:
        if _path_key(t["path"]) == _path_key(path) or f"{t['artist']}|{t['title']}".lower() == name:
            continue
        tempo, key = tempo_step(me["bpm"], t["bpm"]), key_step(me["camelot"], t["camelot"])
        if not tempo and not key:
            continue
        fits = not (tempo and abs(tempo["ratio"]) > 0.08 or key and not key["points"])
        score, why = 0.0, []
        if tempo:
            score += 30 * (1 - abs(tempo["ratio"]) / 0.08) - 8 * (tempo["speed"] != 1)
            why.append(tempo["text"])
        if key:
            score += key["points"] or 12 - 6 * key["far"]
            why.append(key["text"])
        if me["energy"] and t["energy"]:
            up = t["energy"] - me["energy"]
            score += {0: 15, 1: 18, 2: 12, -1: 10}.get(up, 0)
            why.append("same energy" if not up else f"energy {up:+d}")
        if t["genre"] and t["genre"].lower() == (me["genre"] or "").lower():
            score += 7
            why.append("same genre")
        elif t["country"] and t["country"] == me["country"]:
            score += 3
        if t["mood"] and t["mood"] == me["mood"]:
            score += 4
        if near.get(t["path"], 0) >= 60:
            score += (near[t["path"]] - 50) / 5
            why.append("sounds alike")
        if not fits:
            if tempo and abs(tempo["ratio"]) > 0.08:  # said the way it is dialled in
                by = t["bpm"] * tempo["speed"] - me["bpm"]
                why[0] = f"{abs(by):.0f} BPM {'faster' if by > 0 else 'slower'}"
            close.append((score, t, why))
            continue
        points, text = _blend(me, t, tempo["speed"] if tempo else 1)
        score += points
        if text:
            why.insert(0, text)
        out.append((score, t, why))
    fields = ("path", "artist", "title", "genre", "country", "bpm", "camelot", "energy", "mood", "intro", "duration", "rating", "versions")

    def best(found: list, n: int, top: int, is_close: bool) -> list[dict]:
        found.sort(key=lambda x: (-x[0], x[1]["artist"].lower()))
        return [{**{k: t[k] for k in fields}, "score": max(1, round(min(top, score))), "why": why, "close": is_close}
                for score, t, why in found[:n]]
    good = best(out, limit, 100, False)
    # Never above a song that does fit.
    return good + (best(close, min(6, limit - len(good)), min([39, *(t["score"] for t in good)]), True) if len(good) < 3 else [])
