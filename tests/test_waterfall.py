"""Genre, mood and year through the tiers: YouTube, Gemini for 30 songs at a time, and a
Google search only where it is needed. Nothing here goes online."""

import json
import re
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_cratemate import _src, cm, make_mp3  # noqa: E402,F401


class Resp:
    def __init__(self, body, status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}

    def json(self):
        return self.body

    def raise_for_status(self):
        import requests
        if self.status_code >= 400:
            err = requests.exceptions.HTTPError(str(self.status_code))
            err.response = self
            raise err


def said(data, grounded=False):
    c = {"content": {"parts": [{"text": json.dumps(data)}]}}
    if grounded:
        c["groundingMetadata"] = {"webSearchQueries": ["x"]}
    return Resp({"candidates": [c]})


@pytest.fixture
def net(cm, monkeypatch):  # noqa: F811
    """Gemini and Google as the test wants them: ``n.gemini(song)``, ``n.google(prompt)``."""
    class Net:
        batches, searches, prompts, lock = [], [], [], threading.Lock()

        @staticmethod
        def gemini(song):
            return {}

        @staticmethod
        def google(prompt):
            return {"found": False}

    n = Net()
    n.batches, n.searches, n.prompts = [], [], []

    def post(url, headers=None, json=None, timeout=None):
        prompt = json["contents"][0]["parts"][0]["text"]
        n.prompts.append(prompt)
        assert headers["x-goog-api-key"] == "key" and "key=" not in url
        assert not any("inline_data" in p or "inlineData" in p for p in json["contents"][0]["parts"])
        if "tools" in json:
            assert json["tools"] == [{"google_search": {}}]
            n.searches.append(re.search(r"^Title: (.*)$", prompt, re.M)[1])
            got = n.google(prompt)
            return got if isinstance(got, Resp) else said(got, True)
        songs = [_loads(x) for x in prompt.split("Songs:\n")[1].splitlines()]
        with n.lock:
            n.batches.append(songs)
        schema = json["generationConfig"]["responseSchema"]["items"]
        assert set(schema["required"]) == {"id", "artist_country", "genre", "mood", "release_year", "confidence",
                                           "needs_search"}
        rows = []
        for s in songs:
            got = n.gemini(s)
            if isinstance(got, Resp):
                return got
            if got is not None:
                rows.append({"id": s["id"], "artist_country": "Germany", "genre": "Techno", "mood": "Dark & Club",
                             "release_year": 2020, "confidence": 0.95, "needs_search": False, **got})
        return said(rows)
    _loads = json.loads
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    monkeypatch.setattr(cm.requests, "post", post)
    cm.reset_source_stats()
    return n


FOUND = {"found": True, "artist": "A", "title": "Song", "artist_country": "Uganda", "genre": "Kidandali",
         "mood": "Peak Hour", "release_year": 2015, "confidence": 0.9}


# ── tier 2 ──

def test_songs_go_to_gemini_thirty_at_a_time(cm, net, tmp_path):  # noqa: F811
    files = [make_mp3(tmp_path / f"A - Song {i:02}.mp3") for i in range(65)]
    ahead = cm.LookupAhead(files, cm.library_names)
    got = [ahead.get(f, *cm.library_names(f)) for f in files]
    ahead.close()
    assert sorted(map(len, net.batches)) == [5, 30, 30] and not net.searches
    assert len({s["title"] for b in net.batches for s in b}) == 65             # each song once
    assert {(m["genre"], m["year"], m["mood"]) for m in got} == {("German Techno", "2020", "Dark & Club")}
    row = next(s for s in cm.source_stats() if s["source"] == "Gemini")
    assert (row["percent"], row["won"], row["requests"]) == (100.0, 65, 3)


def test_what_gemini_is_told(cm, net, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cm, "youtube_search", lambda a, t: _src("YouTube", genre="Afrobeats", year="2020", tags=["kidandali"]))
    cm.lookup_tags("David Lutalo", "Song (Intro) [Dirty]", mix="Extended Mix", bpm=104, key="8A")
    song = net.batches[0][0]
    assert (song["artist"], song["title"], song["bpm"], song["key"]) == ("David Lutalo", "Song", 104, "8A")
    assert "mix" not in song and song["youtube"]["YouTube"]["tags"] == ["kidandali"]
    assert song["artist_profile"]["primary_genre"] == "Kidandali"
    rule = next(json.loads(x) for x in net.prompts[0].splitlines() if x.startswith('{"genre": "Kidandali"'))
    assert rule["country"] == "Uganda" and rule["keywords"] and rule["seed_artists"]
    assert "min_bpm" not in net.prompts[0] and "Dembow\"," not in net.prompts[0]      # only the rules that fit


def test_a_song_gemini_left_out_is_searched(cm, net):  # noqa: F811
    net.gemini = lambda s: None
    net.google = lambda p: FOUND
    m = cm.lookup_tags("A", "Song")
    assert (m["genre"], m["year"], m["source"]) == ("Kidandali", "2015", "Google Search")


# ── tier 3: when it is asked ──

@pytest.mark.parametrize("answer, youtube, searched", [
    ({}, "", False),
    ({"confidence": 0.79}, "", True),
    ({"confidence": 0.80}, "", False),
    ({"needs_search": True}, "", True),
    ({"release_year": None}, "", True),
    ({"release_year": 2020}, "2021", False),
    ({"release_year": 2020}, "2022", True),
])
def test_google_is_searched_only_when_needed(cm, net, monkeypatch, answer, youtube, searched):  # noqa: F811
    if youtube:
        monkeypatch.setattr(cm, "youtube_search", lambda a, t: _src("YouTube", genre="Techno", year=youtube))
    net.gemini = lambda s: answer
    net.google = lambda p: FOUND
    m = cm.lookup_tags("A", "Song")
    assert bool(net.searches) == searched
    assert m["source"] == ("Google Search" if searched else "Gemini")


@pytest.mark.parametrize("mode, limit", [("ultra_fast", 0.65), ("balanced", 0.80), ("strict", 0.92)])
def test_the_trigger_mode_moves_the_limit(cm, net, mode, limit):  # noqa: F811
    assert cm.set_search_settings(mode)["threshold"] == limit
    assert cm.load_config()["search_confidence_threshold"] == limit
    net.gemini = lambda s: {"confidence": limit - 0.01 if s["title"] == "Under" else limit}
    cm.lookup_tags("A", "Under")
    cm.lookup_tags("A", "At")
    assert net.searches == ["Under"]


def test_the_environment_decides_the_limit(cm, monkeypatch):  # noqa: F811
    assert cm.get_search_settings()["threshold"] == 0.8
    monkeypatch.setenv("CRATEMATE_SEARCH_THRESHOLD", "0.65")
    cm.set_search_settings("strict")
    s = cm.get_search_settings()
    assert (s["threshold"], s["mode"], s["locked"]) == (0.65, "ultra_fast", True)
    monkeypatch.setenv("CRATEMATE_SEARCH_THRESHOLD", "lots")
    assert cm.get_search_settings()["mode"] == "strict"                       # nonsense is ignored


def test_an_answer_without_a_search_or_about_another_song_is_not_used(cm, net):  # noqa: F811
    net.gemini = lambda s: {"confidence": 0.3}
    net.google = lambda p: said(FOUND, grounded=False)
    assert cm.lookup_tags("A", "Song")["source"] == "Gemini"
    net.google = lambda p: {**FOUND, "title": "Quite Another Thing"}
    m = cm.lookup_tags("A", "Song Two")
    assert m["source"] == "Gemini" and m["unsure"] == ["genre", "year"]


# ── limits, cache, statistics ──

def test_a_limit_queues_the_songs_and_stalls_nothing(cm, net, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(cm, "youtube_search", lambda a, t: _src("YouTube", genre="Techno", year="2020"))
    net.gemini = lambda s: Resp({}, 429, {"Retry-After": "30"})
    files = [make_mp3(tmp_path / f"A - Song {i:02}.mp3") for i in range(40)]
    t0 = cm.time.monotonic()
    got = cm.heal_tags(tmp_path, files)
    assert cm.time.monotonic() - t0 < 20
    assert got["tagged"] == 40 and got["failed"] == 40 and len(net.batches) <= 2
    assert cm.open_media(files[0]).year == 2020                               # YouTube's, for now
    rows = cm.failed_tags()
    assert len(rows) == 40 and {r["reason"] for r in rows} == {cm.waterfall.QUOTA}
    net.gemini = lambda s: {"release_year": 2019}
    cm.retry_failed()
    assert not cm.failed_tags() and cm.open_media(files[0]).year == 2019


def test_the_limit_of_the_day_is_remembered(cm, net):  # noqa: F811
    net.gemini = lambda s: {"confidence": 0.1}
    net.google = lambda p: Resp({"error": {"details": [{"violations": [{"quotaId": "RequestsPerDay"}]}]}}, 429)
    assert cm.lookup_tags("A", "Song")["later"] == cm.waterfall.QUOTA
    assert cm.google_rests()
    cm.reset_source_stats()
    assert cm.lookup_tags("A", "Other")["later"] and net.searches == ["Song"]


def test_answers_are_kept_for_sixty_days(cm, net, monkeypatch):  # noqa: F811
    one = cm.lookup_tags("A", "Song", mix="Clean")
    assert cm.lookup_tags("A", "Song", mix="Extended Mix") == one and len(net.batches) == 1      # the same recording
    cm.lookup_tags("A", "Song", mix="B Remix")
    assert len(net.batches) == 2 and net.batches[1][0]["mix"] == "B Remix"
    now = cm.time.time()
    monkeypatch.setattr(cm.time, "time", lambda: now + 59 * 86400)
    cm.lookup_tags("A", "Song")
    assert len(net.batches) == 2
    monkeypatch.setattr(cm.time, "time", lambda: now + 61 * 86400)
    cm.lookup_tags("A", "Song")
    assert len(net.batches) == 3


def test_the_artist_is_remembered(cm, net):  # noqa: F811
    cm.lookup_tags("Some New Act", "Song")
    assert cm.artist_profile("Some New Act feat. X") == {"artist_country": "Germany", "primary_genre": "German Techno"}
    cm.lookup_tags("Some New Act", "Other")
    assert net.batches[1][0]["artist_profile"]["artist_country"] == "Germany"


def test_shares_of_the_tiers(cm, net):  # noqa: F811
    net.gemini = lambda s: {"confidence": 0.1 if s["title"] == "Song" else 0.95}
    net.google = lambda p: FOUND
    for t in ("Song", "Two", "Three", "Three"):
        cm.lookup_tags("A", t)
    assert {s["source"]: s["percent"] for s in cm.source_stats() if s["won"]} == {
        "Cache": 25.0, "Gemini": 50.0, "Google Search": 25.0}


@pytest.mark.parametrize("mix, want", [
    ("Intro - Clean", ""), ("Dirty", ""), ("Extended Mix", ""), ("Skrillex Remix (Dirty)", "Skrillex Remix"),
    ("VIP Mix", "VIP"), ("DJ Snake Remix - Clean", "DJ Snake Remix"), ("", "")])
def test_pool_words_go_and_remixes_stay(cm, mix, want):  # noqa: F811
    assert cm.named_mix(mix) == want


def test_without_a_key_youtube_does_it(cm, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cm.requests, "post", lambda *a, **k: pytest.fail("asked Gemini"))
    monkeypatch.setattr(cm, "youtube_search", lambda a, t: _src("YouTube", genre="Techno", year="2020"))
    m = cm.lookup_tags("A", "Song")
    assert (m["genre"], m["year"], m["source"]) == ("Techno", "2020", "YouTube")
