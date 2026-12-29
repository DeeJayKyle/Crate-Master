"""The in-app player: only chosen music, in pieces, with the file never held open."""

import urllib.error
import urllib.request

import numpy as np
import pytest

import cratemate as cm

ffmpeg = pytest.mark.skipif(not cm.check_ffmpeg(), reason="needs FFmpeg")


def _wav(path, secs=4, sr=44100):
    import wave
    t = np.arange(sr * secs) / sr
    y = np.sin(2 * np.pi * 220 * t) * np.where(t < secs / 2, 0.05, 0.8)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr)
        w.writeframes((y * 32000).astype("<i2").tobytes())
    return path


def _get(url, rng=None):
    req = urllib.request.Request(url, headers={"Range": rng} if rng else {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=20) as r:
        return r.status, dict(r.headers), r.read()


def test_plays_whole_and_in_pieces(tmp_path):
    f = tmp_path / "a.mp3"
    data = bytes(range(256)) * 2500  # more than one piece
    f.write_bytes(data)
    url = cm.play_url(f)
    assert url.startswith("http://127.0.0.1:") and cm.play_url(f) == url
    status, headers, body = _get(url)
    assert (status, body, headers["Content-Type"]) == (200, data, "audio/mpeg")
    status, headers, body = _get(url, "bytes=1000-1999")
    assert (status, body) == (206, data[1000:2000])
    assert headers["Content-Range"] == f"bytes 1000-1999/{len(data)}"
    assert _get(url, "bytes=639990-")[2] == data[639990:]
    assert _get(url, "bytes=-10")[2] == data[-10:]


def test_only_music_that_was_asked_for(tmp_path):
    f = tmp_path / "a.mp3"
    f.write_bytes(b"x" * 100)
    base = cm.play_url(f).rsplit("/", 1)[0]
    for bad in ("/", "/a.mp3", "/../etc/passwd"):
        with pytest.raises(urllib.error.HTTPError) as e:
            _get(base + bad)
        assert e.value.code == 404
    (tmp_path / "notes.txt").write_text("private")
    with pytest.raises(ValueError):
        cm.play_url(tmp_path / "notes.txt")
    with pytest.raises(ValueError):
        cm.play_url(tmp_path / "gone.mp3")


@ffmpeg
def test_waveform_follows_the_loudness(tmp_path):
    w = cm.waveform(_wav(tmp_path / "a.wav"))
    p = w["peaks"]
    assert w["duration"] == pytest.approx(4, abs=0.05) and len(p) == 1600
    assert max(p[:750]) < 20 < 80 < min(p[850:])


@ffmpeg
def test_aiff_is_converted_for_the_player(tmp_path):
    import subprocess
    f = tmp_path / "a.aiff"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(_wav(tmp_path / "a.wav")), str(f)], check=True)
    status, headers, body = _get(cm.play_url(f))
    assert status == 200 and headers["Content-Type"] == "audio/mpeg" and len(body) > 5000


def test_audio_as_data(tmp_path):
    import base64
    f = tmp_path / "a.mp3"
    f.write_bytes(b"abc" * 50)
    got = cm.audio_data(f)
    assert got["type"] == "audio/mpeg" and base64.b64decode(got["base64"]) == b"abc" * 50


@ffmpeg
def test_covers_are_small_and_a_song_without_one_has_none(tmp_path):
    import base64
    import subprocess

    from cratemate.media import open_media
    art = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=orange:s=900x600", "-frames:v", "1",
                          "-f", "mjpeg", "pipe:1"], capture_output=True, check=True).stdout
    paths = []
    for name in ("with", "without"):
        p = tmp_path / f"{name}.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(p)], check=True)
        paths.append(str(p))
    mf = open_media(paths[0])
    mf.art = art
    mf.save()
    got = cm.covers([*paths, str(tmp_path / "gone.mp3"), str(tmp_path / "notes.txt")])
    head, _, data = got[paths[0]].partition(",")
    assert head == "data:image/jpeg;base64" and base64.b64decode(data)[:2] == b"\xff\xd8" and len(data) < 8000
    assert [got[p] for p in list(got)[1:]] == ["", "", ""]
