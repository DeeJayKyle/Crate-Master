"""Deezer, MusicBrainz, Discogs and AcoustID. No network: every service is
played by `Web`, which answers with the shapes the real ones send."""

import importlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from test_cratemate import make_mp3  # noqa: E402

DEEZER_HIT = {"data": [{"title": "Losing It", "artist": {"name": "FISHER"}, "album": {
    "id": 7, "title": "Losing It", "cover_xl": "https://img/dz.jpg"}}]}
DEEZER_ALBUM = {"release_date": "2019-02-01", "record_type": "single", "artist": {"name": "FISHER"},
                "genres": {"data": [{"name": "Tech House"}]}, "cover_xl": "https://img/dz.jpg"}


def recording(title="Losing It", artist="FISHER", year="2018", genre="tech house", kind=None):
    return {"id": "rec-1", "title": title, "first-release-date": f"{year}-07-13",
            "artist-credit": [{"name": artist, "joinphrase": ""}],
            "tags": [{"name": genre, "count": 3}] if genre else [],
            "releases": [{"id": "rel-1", "title": title, "date": f"{year}-07-13",
                          "release-group": {"secondary-types": kind or []}}]}


class Web:
    def __init__(self):
        self.answers, self.calls = {}, []

    def __call__(self, url, params=None, data=None, timeout=None):
        self.calls.append((url, params or data or {}))
        for part in sorted(self.answers, key=len, reverse=True):
            if part in url:
                a = self.answers[part]
                a = a.pop(0) if isinstance(a, list) else a
                a = a(params or data or {}) if callable(a) else a
                status, body = a if isinstance(a, tuple) else (200, a)
                return _Resp(status, body)
        return _Resp(200, {})


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body, self.ok, self.headers = status, body, status < 400, {}

    def json(self):
        return json.loads(json.dumps(self._body))


@pytest.fixture
def cm(tmp_path, monkeypatch):
    monkeypatch.setenv("CRATEMATE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("NO_COLOR", "1")
    for k in ("GEMINI_API_KEY", "ACOUSTID_API_KEY", "DISCOGS_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    import cratemate
    mod = importlib.reload(cratemate)
    for name in ("google_search", "google_search_deep", "ytmusic_search", "youtube_search"):
        monkeypatch.setattr(mod, name, lambda *a, **k: None)
    monkeypatch.setattr(mod, "fetch_art", lambda url, *a, **k: None)
    monkeypatch.setattr(mod, "RETRY_WAITS", (0, 0))
    for pace in mod._PACE.values():
        pace.every = 0
    return mod


@pytest.fixture
def web(cm, monkeypatch):
    w = Web()
    monkeypatch.setattr(cm._session, "get", w)
    monkeypatch.setattr(cm._session, "post", w)
    return w


@pytest.fixture
def sound(cm, web, monkeypatch):
    """AcoustID is ready, and hears `score` of Fisher - Losing It."""
    monkeypatch.setattr(cm, "ACOUSTID_API_KEY", "key")
    monkeypatch.setattr(cm, "fpcalc_ready", lambda: True)
    monkeypatch.setattr(cm, "audio_fingerprint",
                        lambda f: {"duration": 200.0, "fingerprint": "AQAA", "raw": [1, 2]})
    state = {"score": 0.97}
    web.answers["api.acoustid.org"] = lambda p: {"status": "ok", "results": [
        {"score": state["score"], "recordings": [{"id": "rec-1", "title": "Losing It"}]}]}
    web.answers["/recording/rec-1"] = recording()
    return state


@pytest.mark.parametrize("name, expected", [
    ("124 - 8A - Artist - Title [https://pool.com].mp3", ("Artist", "Title", "")),
    ("8A - 124 - Artist - Title (Extended Mix) [Clean].mp3", ("Artist", "Title", "Extended Mix")),
    ("03 - 128 - 5B - Fisher - Losing It [Promo] www.djpool.net.mp3", ("Fisher", "Losing It", "")),
    ("Artist - Title [Extended].mp3", ("Artist", "Title", "Extended")),
    ("Drake - Hotline Bling (Dirty) [Intro].mp3", ("Drake", "Hotline Bling", "")),
    ("50 Cent - In Da Club (Clean).mp3", ("50 Cent", "In Da Club", "")),
    ("01 50 Cent - In Da Club.mp3", ("50 Cent", "In Da Club", "")),
    ("U2 - One.mp3", ("U2", "One", "")),
    ("112 - Peaches & Cream.mp3", ("112", "Peaches & Cream", "")),
    ("Will.i.am - Scream.mp3", ("Will.i.am", "Scream", "")),
    ("12 - Artist - Title.mp3", ("Artist", "Title", "")),
])
def test_names_without_pool_marks(cm, name, expected):
    assert cm.parse_filename(name) == expected


def test_deezer_genre_and_cover_with_musicbrainz_year(cm, web):
    web.answers.update({"deezer.com/search": DEEZER_HIT, "deezer.com/album/7": DEEZER_ALBUM,
                        "musicbrainz.org": {"recordings": [recording(genre="")]}})
    m = cm.lookup_tags("Fisher", "Losing It")
    assert (m["genre"], m["year"], m["art_url"]) == ("Tech House", "2018", "https://img/dz.jpg")
    assert m["from"]["genre"] == "Deezer" and m["from"]["year"] == "MusicBrainz"
    assert m["artist"] == "FISHER"  # the artist's own spelling


def test_deezer_asks_again_without_quotes(cm, web):
    web.answers["deezer.com/search"] = lambda p: {"data": []} if '"' in p["q"] else DEEZER_HIT
    web.answers["deezer.com/album/7"] = DEEZER_ALBUM
    assert cm.deezer_search("Fisher", "Losing It")["genre"] == "Tech House"
    assert [p["q"] for u, p in web.calls if "search" in u] == [
        'artist:"Fisher" track:"Losing It"', "Fisher Losing It"]


def test_discogs_style_beats_genre_and_never_renames(cm, web, monkeypatch):
    assert cm.discogs_search("Fisher", "Losing It") is None and not web.calls  # no token
    monkeypatch.setattr(cm, "DISCOGS_TOKEN", "t")
    web.answers["discogs.com"] = {"results": [{"title": "Fisher (3) - Losing It", "year": "2018",
                                               "genre": ["Electronic"], "style": ["Tech House"]}]}
    m = cm.discogs_search("Fisher", "Losing It")
    assert (m["genre"], m["year"], m["canonical_artist"]) == ("Tech House", "2018", "")


def test_wrong_song_is_not_used(cm, web):
    web.answers["deezer.com/search"] = {"data": [{"title": "Other Tune", "artist": {
        "name": "Somebody"}, "album": {"id": 7}}]}
    assert cm.lookup_tags("Fisher", "Losing It") is None


def test_answers_are_remembered(cm, web):
    web.answers.update({"deezer.com/search": DEEZER_HIT, "deezer.com/album/7": DEEZER_ALBUM})
    cm.deezer_search("Fisher", "Losing It")
    cm.catalog().close()
    cm._catalog_cache.clear()
    n = len(web.calls)
    assert cm.deezer_search("Fisher", "Losing It")["genre"] == "Tech House"  # from catalog.db
    assert len(web.calls) == n


def test_busy_service_is_asked_again_and_a_dead_one_left_alone(cm, web, monkeypatch):
    web.answers["deezer.com/search"] = [{"error": {"code": 4, "message": "Quota"}}, DEEZER_HIT]
    web.answers["deezer.com/album/7"] = DEEZER_ALBUM
    assert cm.deezer_search("Fisher", "Losing It")
    calls = []

    def dead(*a, **k):
        calls.append(1)
        raise cm.requests.ConnectionError()
    monkeypatch.setattr(cm._session, "get", dead)
    assert cm.musicbrainz_search("A", "B") is None and cm.musicbrainz_search("C", "D") is None
    assert len(calls) == 1


def test_musicbrainz_keeps_one_request_per_second(cm):
    import time
    pace = cm._Pace(0.05)
    from concurrent.futures import ThreadPoolExecutor
    t = time.monotonic()
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: pace.wait(), range(5)))
    assert time.monotonic() - t >= 0.19
    agent = cm._session.headers["User-Agent"]
    assert agent == f"CrateMate/{cm.VERSION[1:]}"  # nothing about the user


def test_sound_names_a_file_whose_name_says_nothing(cm, sound, tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "_ASSUME_YES", True)
    src = make_mp3(tmp_path / "in" / "01_unknown_audio.mp3")
    lib = tmp_path / "lib"
    cm.process_folder(src.parent, lib)
    f = lib / "FISHER - Losing It.mp3"
    assert f.exists() and src.exists()
    mf = cm.mediafile.MediaFile(str(f))
    assert (mf.artist, mf.title, mf.genre, mf.year) == ("FISHER", "Losing It", "Tech House", 2018)
    cm.undo_last_operation()
    assert not f.exists()


def test_sound_fixes_a_library_file_and_undo_restores_it(cm, sound, tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "_ASSUME_YES", True)
    lib = tmp_path / "lib"
    f = make_mp3(lib / "Track 7.mp3")
    cm.fix_tags(lib)
    assert (lib / "FISHER - Losing It.mp3").exists() and not f.exists()
    cm.undo_last_operation()
    assert f.exists()
    assert not cm.mediafile.MediaFile(str(f)).genre


def test_sound_below_the_limits(cm, sound):
    sound["score"] = 0.82  # good enough for tags, not for a new name
    m = cm.lookup_tags("", "Unknown Audio", filepath="a.mp3")
    assert m["genre"] == "Tech House" and not m.get("artist") and not m.get("title")
    cm._catalog_cache.clear()
    cm.catalog().run("DELETE FROM cache")
    cm.catalog()._new.clear()
    sound["score"] = 0.6
    assert cm.lookup_tags("", "Unknown Audio", filepath="a.mp3") is None


def test_sound_is_only_asked_when_needed(cm, sound, web, monkeypatch):
    web.answers.update({"deezer.com/search": DEEZER_HIT, "deezer.com/album/7": DEEZER_ALBUM})
    cm.lookup_tags("Fisher", "Losing It", filepath="a.mp3")
    assert not any("acoustid" in u for u, _ in web.calls)
    cm.lookup_tags("Fisher", "Losing It", filepath="a.mp3", fingerprint=True)
    assert any("acoustid" in u for u, _ in web.calls)
    cm.set_tag_source_settings(disabled=["AcoustID"])
    assert not cm.fingerprint_on()


def test_confident_name_wins_over_a_different_sound(cm, sound, web):
    other = json.loads(json.dumps(DEEZER_HIT).replace("Losing It", "Yeah The Girls"))
    web.answers.update({"deezer.com/search": other, "deezer.com/album/7": DEEZER_ALBUM})
    m = cm.lookup_tags("Fisher", "Yeah The Girls", filepath="a.mp3", fingerprint=True)
    assert m.get("title") in (None, "") and "sound_title" not in m


def test_remix_name_from_the_sound_is_kept(cm, sound, web, tmp_path):
    web.answers["/recording/rec-1"] = recording(title="Losing It (Skream remix)")
    make_mp3(tmp_path / "in" / "x1.mp3")
    cm.process_folder(tmp_path / "in", tmp_path / "lib")
    assert (tmp_path / "lib" / "FISHER - Losing It (Skream remix).mp3").exists()


def test_fpcalc_is_found_next_to_the_program_or_inside_it(cm, tmp_path, monkeypatch):
    exe = "fpcalc" + (".exe" if cm.IS_WINDOWS else "")
    beside, inside = tmp_path / "app", tmp_path / "bundle"
    for d in (beside, inside):
        d.mkdir()
        (d / exe).write_bytes(b"")
    monkeypatch.setattr(cm, "_SCRIPT_DIR", tmp_path / "nowhere")
    monkeypatch.setattr(cm.shutil, "which", lambda n: None)
    assert cm._tool_path("fpcalc") == "fpcalc" and not cm.fpcalc_ready()
    monkeypatch.setattr(sys, "_MEIPASS", str(inside), raising=False)
    assert cm._tool_path("fpcalc") == str(inside / exe) and cm.fpcalc_ready()
    monkeypatch.setattr(cm, "_SCRIPT_DIR", beside)
    assert cm._tool_path("fpcalc") == str(beside / exe)


def test_files_are_looked_up_ahead_several_at_once(cm, tmp_path, monkeypatch):
    import threading
    import time
    lock, now, peak = threading.Lock(), [0], [0]

    def slow(artist, title):
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
        time.sleep(0.1)
        with lock:
            now[0] -= 1
        return None
    monkeypatch.setattr(cm, "deezer_search", slow)
    monkeypatch.setattr(cm, "musicbrainz_search", lambda *a: None)
    for i in range(9):
        make_mp3(tmp_path / "in" / f"Artist {i} - Song {i}.mp3")
    cm.process_folder(tmp_path / "in", tmp_path / "lib")
    assert len(list((tmp_path / "lib").glob("*.mp3"))) == 9 and peak[0] == 3
