"""Tags in every kind of music file, video included."""

import importlib
import shutil
import subprocess

import mediafile
import pytest

import cratemate

pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs FFmpeg")

VIDEO = {"mp4": ["-c:v", "mpeg4", "-c:a", "aac"], "mov": ["-c:v", "mpeg4", "-c:a", "aac"],
         "m4v": ["-c:v", "mpeg4", "-c:a", "aac", "-f", "mp4"],
         "wmv": ["-c:v", "wmv2", "-c:a", "wmav2"], "mkv": ["-c:v", "mpeg4", "-c:a", "aac"],
         "avi": ["-c:v", "mpeg4", "-c:a", "mp2"], "mpg": ["-c:v", "mpeg2video", "-c:a", "mp2"],
         "vob": ["-c:v", "mpeg2video", "-c:a", "ac3", "-f", "vob"],
         "ts": ["-c:v", "mpeg2video", "-c:a", "mp2"],
         "flv": ["-c:v", "flv1", "-c:a", "aac", "-ar", "44100"]}
AUDIO = {"m4a": ["-c:a", "aac"], "aac": ["-c:a", "aac"], "wma": ["-c:a", "wmav2"], "mka": ["-c:a", "aac"],
         "wv": ["-c:a", "wavpack"], "mp2": ["-c:a", "mp2"], "ac3": ["-c:a", "ac3"]}
ASIDE = ("mpg", "vob", "ts", "flv", "aac", "ac3")
JPG = b"\xff\xd8\xff\xe0" + b"\0" * 6000


@pytest.fixture(scope="session")
def samples(tmp_path_factory):
    d = tmp_path_factory.mktemp("samples")
    for ext, args in (VIDEO | AUDIO).items():
        picture = ["-f", "lavfi", "-i", "testsrc=s=160x120:r=25:d=2"] if ext in VIDEO else []
        subprocess.run(["ffmpeg", "-y", "-v", "error", *picture, "-f", "lavfi", "-i", "sine=d=2", *args,
                        "-shortest", str(d / f"s.{ext}")], check=True, stdin=subprocess.DEVNULL)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64:d=1",
                    "-frames:v", "1", str(d / "cover.jpg")], check=True, stdin=subprocess.DEVNULL)
    return d


@pytest.fixture()
def cm(tmp_path, monkeypatch):
    monkeypatch.setenv("CRATEMATE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    m = importlib.reload(cratemate)
    (tmp_path / "lib").mkdir()
    m.save_config({"library_dir": str(tmp_path / "lib")})
    monkeypatch.setattr(m, "_ASSUME_YES", True)
    return m


def media(path):
    """What a file holds: a checksum of its sound and picture."""
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:V?", "-map", "0:a", "-c", "copy",
                           "-f", "streamhash", "-"], capture_output=True, check=True, stdin=subprocess.DEVNULL).stdout


@pytest.mark.parametrize("ext", [*VIDEO, *AUDIO])
def test_every_format_takes_all_tags(cm, samples, tmp_path, ext):
    f = tmp_path / "lib" / f"Artist - Song.{ext}"
    shutil.copy(samples / f"s.{ext}", f)
    before, raw, art = media(f), f.read_bytes(), (samples / "cover.jpg").read_bytes()
    want = dict(artist="Zoë & Kilo", title="Söng (Dub Mix)", album="LP", albumartist="Zoë", genre="Afro House",
                year=2021, comments="[E8] mine", bpm=122, initial_key="Am")
    mf = cm.open_media(f)
    assert 1.5 < mf.length < 3
    for k, v in want.items():
        setattr(mf, k, v)
    mf.art = art
    mf.save()

    moved = f.with_name(f"Renamed.{ext}")  # tags stay with the file
    f.rename(moved)
    got = cm.open_media(moved)
    assert {k: getattr(got, k) for k in want} == want and got.art == art
    assert media(moved) == before  # not one packet of sound or picture changed
    if ext in ASIDE:
        assert moved.read_bytes() == raw
    assert sorted(p.name for p in moved.parent.iterdir()) == [moved.name]  # nothing left behind

    got.genre, got.art = "House", None
    del got.year
    got.save()
    again = cm.open_media(moved)
    assert (again.genre, again.year, again.art, again.artist) == ("House", None, None, "Zoë & Kilo")


def test_other_programs_see_tags_in_mkv_and_avi(cm, samples, tmp_path):
    for ext in ("mkv", "avi"):
        f = tmp_path / f"x.{ext}"
        shutil.copy(samples / f"s.{ext}", f)
        mf = cm.open_media(f)
        mf.artist, mf.title, mf.genre, mf.year = "A", "T", "House", 2020
        mf.save()
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "default=nk=1:nw=1", str(f)],
                             capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.split("\n")
        assert {"A", "T", "House", "2020"} <= set(out), ext


def test_a_file_ffmpeg_cannot_copy_is_left_alone(cm, samples, tmp_path, monkeypatch):
    f = tmp_path / "x.mkv"
    shutil.copy(samples / "s.mkv", f)
    raw = f.read_bytes()
    monkeypatch.setattr(cm.MediaTags, "_media", staticmethod(lambda p, n=iter(range(99)): [next(n)]))
    mf = cm.open_media(f)
    mf.artist = "A"
    mf.save()
    assert f.read_bytes() == raw and cm.open_media(f).artist == "A"
    assert [p.name for p in tmp_path.glob("*x*")] == ["x.mkv"]


def test_unreadable_video_is_an_error(cm, tmp_path):
    for ext in ("mkv", "vob", "mp4"):
        (tmp_path / f"bad.{ext}").write_bytes(b"not a video")
        with pytest.raises(mediafile.UnreadableFileError):
            cm.open_media(tmp_path / f"bad.{ext}")


def test_dvd_parts_and_program_code_are_not_music(cm, samples, tmp_path):
    lib = tmp_path / "lib"
    for name, src in (("VTS_01_1.VOB", "vob"), ("VIDEO_TS.VOB", "vob"), ("A - Clip.vob", "vob"), ("A - Clip.ts", "ts")):
        shutil.copy(samples / f"s.{src}", lib / name)
    (lib / "main.ts").write_text("export const x = 1;\n" * 60)
    assert [f.name for f in cm._music_files(lib)] == ["A - Clip.ts", "A - Clip.vob"]


def test_fix_tags_and_undo_on_video(cm, samples, tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    for ext in ("mp4", "mkv", "mpg", "vob", "avi"):
        shutil.copy(samples / f"s.{ext}", lib / f"Nova - Song {ext}.{ext}")
    before = {f.name: media(f) for f in lib.iterdir()}
    monkeypatch.setattr(cm, "lookup_tags", lambda artist, title, *a, **k: {
        "artist": None, "title": None, "genre": "House", "year": "2019", "confidence": 1,
        "from": {"names": "YouTube", "genre": "YouTube", "year": "YouTube"}})
    monkeypatch.setattr(cm, "search_cover_art", lambda a, t: (None, None))
    cm.fix_tags(lib)
    for f in lib.iterdir():
        mf = cm.open_media(f)
        assert (mf.genre, mf.year) == ("House", 2019), f.name
    cm.scan_library(quiet=True)
    rows = cm.library_query({"kind": "video"})["tracks"]
    assert len(rows) == 5 and {r["genre"] for r in rows} == {"House"} and not any(r["error"] for r in rows)
    cm.undo_last_operation(yes=True)
    for f in lib.iterdir():
        assert cm.open_media(f).genre is None and media(f) == before[f.name], f.name


def test_a_song_and_its_video_are_not_duplicates(cm, samples, tmp_path):
    lib = tmp_path / "lib"
    shutil.copy(samples / "s.m4a", lib / "A - Song.m4a")
    for ext in ("mp4", "mkv", "vob"):
        shutil.copy(samples / f"s.{ext}", lib / f"A - Song.{ext}")
    cm.remove_duplicates(lib)
    assert len(list(lib.glob("A - Song.*"))) == 4


def test_sound_hash_ignores_tags(cm, samples, tmp_path):
    for ext in ("mp4", "mkv"):
        f = tmp_path / f"x.{ext}"
        shutil.copy(samples / f"s.{ext}", f)
        a = cm._audio_fingerprint(f)
        mf = cm.open_media(f)
        mf.title = "New"
        mf.save()
        assert cm._audio_fingerprint(f) == a and a.startswith("av-")


def test_autopilot_on_nothing_but_videos(cm, samples, tmp_path, monkeypatch):
    lib, drop = tmp_path / "lib", tmp_path / "drop"
    drop.mkdir()
    shutil.copy(samples / "s.m4a", lib / "Someone - Else.m4a")  # not part of the drop
    other = (lib / "Someone - Else.m4a").read_bytes()
    for ext, freq in (("mp4", 300), ("mkv", 400), ("vob", 500)):  # each its own sound
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x120:r=25:d=2", "-f", "lavfi", "-i",
                        f"sine={freq}:d=2", *VIDEO[ext], "-shortest", str(drop / f"01_nova_reyes-song_{ext}_(official_video).{ext}")],
                       check=True, stdin=subprocess.DEVNULL)
    originals = {f.name: f.read_bytes() for f in drop.iterdir()}
    monkeypatch.setattr(cm, "lookup_tags", lambda *a, **k: None)
    monkeypatch.setattr(cm, "search_cover_art", lambda a, t: (None, None))
    out = cm.run_autopilot([str(drop)])
    assert not [s for s in out["stages"] if s["status"] == "failed"]
    made = sorted(f for f in lib.iterdir() if f.suffix in (".mp4", ".mkv", ".vob"))
    assert [f.name for f in made] == [f"Nova Reyes - Song {x}.{x.lower()}" for x in ("Mkv", "Mp4", "Vob")]
    assert {cm.open_media(f).artist for f in made} == {"Nova Reyes"}
    assert (lib / "Someone - Else.m4a").read_bytes() == other
    assert {f.name: f.read_bytes() for f in drop.iterdir()} == originals
    cm.undo_last_operation(yes=True)
    assert [f.name for f in lib.iterdir() if f.is_file()] == ["Someone - Else.m4a"]


def test_video_words_leave_the_name(cm):
    for name, want in {
        "Nova - Song (Official Video).mp4": ("Nova", "Song", ""),
        "Nova - Song (Official Music Video) [HD].mkv": ("Nova", "Song", ""),
        "Nova - Song (Extended Mix) (Official Video 4K).mp4": ("Nova", "Song", "Extended Mix"),
        "Nova - Song [Lyric Video].mpg": ("Nova", "Song", ""),
        "Nova - Song.1080p.mkv": ("Nova", "Song", ""),
        "Nova - Video Killed It.mp4": ("Nova", "Video Killed It", ""),
        "Nova - Song (Video Edit).mp4": ("Nova", "Song", "Video Edit"),
        "The Buggles - Video.mp3": ("The Buggles", "Video", ""),
        "Nova - Official (Audio Love).mp3": ("Nova", "Official (Audio Love)", ""),
    }.items():
        assert cm.parse_filename(name) == want, name
