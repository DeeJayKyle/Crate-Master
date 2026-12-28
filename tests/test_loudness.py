"""Loudness tags, true quality and duplicates found by sound, on real audio."""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import mediafile
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cratemate as cm  # noqa: E402

if not shutil.which("ffmpeg"):
    pytest.skip("needs ffmpeg", allow_module_level=True)
SR = 44100


def tune(seed: int, secs: int = 45, bright: bool = True):
    """Chords, bass and noise up to 21 kHz, in stereo, different for each seed."""
    rng = np.random.default_rng(seed)
    t = np.arange(SR * secs) / SR
    y = np.zeros((2, len(t)))
    for i in range(secs):
        a, b = i * SR, (i + 1) * SR
        for f in rng.choice([220, 247, 262, 294, 330, 349, 392, 440, 494, 523], 3):
            y[:, a:b] += 0.12 * np.sin(2 * np.pi * f * t[a:b])
        y[:, a:b] += 0.2 * np.sin(2 * np.pi * rng.choice([55, 65, 73]) * t[a:b])
    if bright:
        y += 0.10 * rng.normal(size=y.shape)
    return y


def write(path: Path, y, *args) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(np.atleast_2d(y).T, -1, 1) * 32767).astype("<i2").tobytes()
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "s16le", "-ar", str(SR), "-ac",
                    str(len(np.atleast_2d(y))), "-i", "pipe:0", *args, str(path)], input=pcm, check=True)
    return path


def convert(src: Path, dst: Path, *args) -> Path:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), *args, str(dst)], check=True)
    return dst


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
    return cfg


@pytest.mark.parametrize("ext", [".mp3", ".flac", ".m4a"])
def test_loudness_is_measured_written_and_undone(tmp_path, ext):
    quiet = np.zeros((2, SR * 3))
    y = np.concatenate([quiet, tune(1, 20), quiet[:, :SR * 2]], axis=1)
    f = write(tmp_path / f"A - B{ext}", y)
    found = cm.measure_loudness(f)
    louder = cm.measure_loudness(write(tmp_path / f"C - D{ext}", y * 10 ** (-6 / 20)))
    assert found["lufs"] - louder["lufs"] == pytest.approx(6, abs=0.3)
    assert found["silence_start"] == pytest.approx(3, abs=0.2)
    assert found["silence_end"] == pytest.approx(2, abs=0.2)

    cm.tag_loudness([f], dry_run=True)
    assert mediafile.MediaFile(str(f)).lufs is None and not cm._load_history()
    cm.tag_loudness([f])
    mf = mediafile.MediaFile(str(f))
    assert float(mf.lufs) == found["lufs"]
    assert mf.rg_track_gain == pytest.approx(-18 - found["lufs"], abs=0.02)
    assert cm.tag_loudness([f])["written"] == 0        # nothing new to write
    cm.undo_last_operation()
    mf = mediafile.MediaFile(str(f))
    assert mf.lufs is None and mf.rg_track_gain is None


def test_silent_file_is_skipped(tmp_path):
    f = write(tmp_path / "s.flac", np.zeros(SR * 5))
    assert cm.measure_loudness(f) is None
    assert cm.tag_loudness([f])["failed"] == 1


def test_true_quality_sees_through_a_fake_flac(tmp_path):
    wav = write(tmp_path / "o.wav", tune(2))
    real = convert(wav, tmp_path / "real.flac")
    good = convert(wav, tmp_path / "good.mp3", "-b:a", "320k")
    low = convert(wav, tmp_path / "low.mp3", "-b:a", "128k")
    fake = convert(low, tmp_path / "fake.flac")
    assert cm.true_quality(real)["kbps"] == 1411
    q = cm.true_quality(fake)
    assert q["verdict"] == "LIKELY FAKE" and q["kbps"] <= 160
    order = sorted([fake, low, good, real], key=cm.quality_rank)
    assert order[:2] == [real, good]


def names(d: Path) -> set[str]:
    return {f.name for f in cm.find_audio_files(d)}


def test_a_true_320_beats_a_fake_flac(tmp_path):
    lib = tmp_path / "Library"
    wav = write(tmp_path / "o.wav", tune(3))
    low = convert(wav, tmp_path / "low.mp3", "-b:a", "128k")
    lib.mkdir()
    convert(low, lib / "DJ One - Song.flac")
    convert(wav, lib / "DJ One - Song (Original Mix).mp3", "-b:a", "320k")
    cm.remove_duplicates(lib)
    assert names(lib) == {"DJ One - Song (Original Mix).mp3"}
    cm.undo_last_operation()
    assert len(names(lib)) == 2


def test_the_same_sound_under_another_name(tmp_path):
    lib = tmp_path / "Library"
    wav = write(tmp_path / "o.wav", tune(4))
    other = write(tmp_path / "x.wav", tune(5))
    lib.mkdir()
    convert(wav, lib / "DJ One - Song.mp3", "-b:a", "320k")
    convert(wav, lib / "track 07 final.mp3", "-b:a", "128k")
    convert(wav, lib / "DJ One - Song (Clean).mp3", "-b:a", "192k")   # a DJ keeps both
    convert(other, lib / "DJ Two - Else.mp3", "-b:a", "320k")
    cm.remove_duplicates(lib)
    assert names(lib) == {"DJ One - Song.mp3", "DJ One - Song (Clean).mp3", "DJ Two - Else.mp3"}


def test_another_recording_with_the_same_name_is_kept(tmp_path):
    lib = tmp_path / "Library"
    lib.mkdir()
    write(lib / "DJ One - Song.mp3", tune(6))
    write(lib / "DJ One - Song (Original Mix).mp3", tune(7))
    cm.remove_duplicates(lib)
    assert len(names(lib)) == 2


def test_comment_has_the_loudness_and_replaces_the_old_block():
    track = {"sections": [{"label": "Intro"}, {"label": "Drop"}], "peak_energy": 8,
             "vocal_tag": "Vocal", "intro_bars": 16, "lufs": -8.4}
    block = cm.energy_comment(track)
    assert block == "[E8] [Vocal] [16B Intro] [-8 LUFS] Intro→Drop"
    old = "my note [E5] [Inst] [8B Intro] Intro→Outro more"
    once = cm.merge_energy_comment(old, block)
    assert once == f"my note {block} more"
    assert cm.merge_energy_comment(once, block.replace("-8", "-12")) == \
        f"my note {block.replace('-8', '-12')} more"
    assert len(re.findall("LUFS", once)) == 1


# ── versions of different length ──

@pytest.fixture
def edits(tmp_path):
    wav = write(tmp_path / "long.wav", tune(11))
    short = write(tmp_path / "short.wav", tune(11)[:, : 24 * SR])
    return wav, short


def test_a_radio_edit_is_no_duplicate_of_the_extended_mix(edits, tmp_path):
    music = tmp_path / "Library"
    music.mkdir()
    convert(edits[0], music / "Kato - Night (Extended Mix).mp3")
    convert(edits[1], music / "Kato - Night (Radio Edit).mp3")
    convert(edits[0], music / "Kato - Night (Original Mix).mp3", "-b:a", "64k")
    convert(edits[1], music / "Kato - Night (Radio Mix).mp3", "-b:a", "64k")
    cm.remove_duplicates(music)
    assert names(music) == {"Kato - Night (Extended Mix).mp3", "Kato - Night (Radio Edit).mp3"}


def test_clean_up_only_takes_the_same_song(edits, tmp_path):
    music, down = tmp_path / "Library", tmp_path / "Downloads"
    music.mkdir(), down.mkdir()
    convert(edits[1], music / "Kato - Night (Radio Edit).mp3")
    convert(edits[1], down / "Kato - Night (Radio Edit).flac")
    convert(edits[0], down / "Kato - Night (Extended Mix).mp3")
    convert(edits[1], down / "Kato - Night (Dirty).mp3", "-b:a", "96k")
    cm.clean_source_folder(down, music)
    assert names(down) == {"Kato - Night (Extended Mix).mp3", "Kato - Night (Dirty).mp3"}


def test_a_song_with_a_low_sample_rate_stops_nothing(edits, tmp_path):
    music = tmp_path / "Library"
    music.mkdir()
    convert(edits[0], music / "Kato - Night.mp3", "-ar", "22050")
    convert(edits[0], music / "x - Kato - Night.mp3", "-ar", "22050")
    convert(edits[0], music / "Kato - Night (Original Mix).mp3", "-b:a", "320k")
    cm.remove_duplicates(music)
    assert "Kato - Night (Original Mix).mp3" in names(music)
