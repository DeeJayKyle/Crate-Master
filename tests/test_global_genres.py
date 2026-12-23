"""Genres of the whole world: names that say the country, artists' origins, and what
the tag sources say about both. Nothing here uses the internet."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cratemate as cm  # noqa: E402


@pytest.fixture(autouse=True)
def alone(tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "CONFIG_DIR", tmp_path / "config")
    monkeypatch.setattr(cm, "CONFIG_FILE", tmp_path / "config" / "config.json")
    monkeypatch.setattr(cm, "LIBRARY_DB", tmp_path / "config" / "library.db")
    cm._catalog_cache.clear()
    cm.reset_source_stats()


@pytest.mark.parametrize("country, base, genre", [
    ("Uganda", "Reggae", "Ugandan Reggae"), ("Uganda", "Kidandali", "Kidandali"), ("Uganda", "Hip Hop", "Ugandan Hip-Hop"),
    ("Kenya", "Pop", "Kenyan Pop"), ("Kenya", "Gengetone", "Gengetone"), ("Nigeria", "Afrobeats", "Naija Afrobeat"),
    ("Nigeria", "Afrosoul", "Naija Afrosoul"), ("Rwanda", "Afrobeats", "Rwanda Afrobeats"), ("Rwanda", "Afrosoul", "Rwanda Afrosoul"),
    ("Tanzania", "Bongo Flava", "Bongo Flava"), ("Tanzania", "Pop", "Tanzanian Pop"), ("DR Congo", "Soukous", "Soukous"),
    ("DR Congo", "Gospel", "Congolese Gospel"), ("South Africa", "Amapiano", "Amapiano"), ("Uganda", "Amapiano", "Ugandan Amapiano"),
    ("South Africa", "Hip-Hop", "South African Hip-Hop"), ("Ghana", "Afrobeats", "Ghana Afrobeats"), ("Jamaica", "Dancehall", "Jamaican Dancehall"),
    ("Trinidad & Tobago", "Dancehall", "Trinidadian Dancehall"), ("United States", "Hip-Hop", "US Hip-Hop"), ("US", "R&B", "US R&B"),
    ("United Kingdom", "UK Garage", "UK Garage"), ("GB", "Drum & Bass", "UK Drum & Bass"), ("France", "House", "French House"),
    ("Brazil", "Baile Funk", "Baile Funk"), ("Brazil", "House", "Brazilian House"), ("Colombia", "Reggaeton", "Colombian Reggaeton"),
    ("Puerto Rico", "Reggaeton", "Reggaeton"), ("South Korea", "Hip-Hop", "Korean Hip-Hop"), ("India", "Pop", "Indian Pop"),
    ("Germany", "Techno", "German Techno"), ("Australia", "Tech House", "Australian Tech House"), ("Fiji", "Reggae", "Fijian Reggae"),
    ("Zambia", "Afrobeats", "Zambian Afrobeats"), ("Ghana", "UK Drill", "Asakaa (Ghana Drill)"), ("Angola", "Kizomba", "Kizomba"),
])
def test_every_genre_says_its_country(country, base, genre):
    assert cm.format_country_genre(country, base) == genre
    assert cm.format_country_genre(country, genre) == genre            # never twice
    got = cm.normalize_country_genre(genre, country)
    assert got["genre"] == genre and got["country"] == cm.country_named(country)


def test_every_country_on_earth_has_a_word():
    assert len(cm.COUNTRIES) >= 220 and len(cm.ISO) == len(cm.COUNTRIES)
    for code, country in cm.ISO.items():
        word = cm.country_word(country)
        assert word and cm.country_named(code) == cm.country_named(country) == country, country
        full = cm.format_country_genre(country, "Reggae")
        assert full == f"{word} Reggae" and cm.region_of(country) != "Your own"
        if country not in ("American Samoa", "British Virgin Islands"):  # share theirs
            assert cm.split_country_genre(full) == (country, "Reggae"), full


@pytest.mark.parametrize("said, genre, country", [
    ("ug reggae", "Ugandan Reggae", "Uganda"), ("naija r&b", "Naija Afrosoul", "Nigeria"), ("genge", "Gengetone", "Kenya"),
    ("rwanda afro", "Rwanda Afrobeats", "Rwanda"), ("rhumba", "Congolese Rumba", "DR Congo"), ("dnb", "Drum & Bass", ""),
    ("Nigerian Afro-Fusion", "Naija Afro-Fusion", "Nigeria"), ("ghanaian afrobeats", "Ghana Afrobeats", "Ghana"),
    ("american hip hop/rap", "US Hip-Hop", "United States"), ("British R&B", "UK R&B", "United Kingdom"), ("3 step", "3-Step", "South Africa"),
    ("Coupe Decale", "Coupé-Décalé", "Côte d'Ivoire"), ("Highlife (Ghana)", "Ghana Highlife", "Ghana"), ("Congolese Soukous", "Soukous", "DR Congo"),
    ("Jamaican Dance Hall", "Jamaican Dancehall", "Jamaica"), ("polka", "", ""),
])
def test_other_spellings(said, genre, country):
    got = cm.normalize_country_genre(said)
    assert (got["genre"], got["country"]) == (genre, country)


@pytest.mark.parametrize("words, country", [
    (["Kampala nights", "new ugandan music 2024"], "Uganda"), (["Official video", "Nairobi", "KE"], "Kenya"), (["naija party mix"], "Nigeria"),
    (["Kigali", "RW music"], "Rwanda"), (["bongo 2023", "tanzania"], "Tanzania"), (["Kinshasa live"], "DR Congo"), (["mzansi hits"], "South Africa"),
    (["jamaican music"], "Jamaica"), (["naija", "ghana"], ""), (["cold turkey", "chad kroeger"], ""), (["uk garage"], ""), ([None, ""], ""),
])
def test_titles_tags_and_channels_say_where(words, country):
    assert cm.country_from_words(words) == country


def test_generic_tags_are_upgraded_by_regional_words():
    got = cm.country_genre_from_words(["reggae", "ugandan music 2024", "kampala", "Galaxy TV UG"])
    assert got == {"country": "Uganda", "base": "Reggae", "genre": "Ugandan Reggae"}
    assert cm.country_genre_from_words(["afrobeats", "lagos", "afrobeats mix"])["genre"] == "Naija Afrobeat"
    assert cm.country_genre_from_words(["amapiano", "log drum"])["country"] == "South Africa"
    assert cm.country_genre_from_words(["best tech house 2024", "tech house"])["genre"] == "Tech House"


@pytest.mark.parametrize("artist, country", [
    ("Azawi feat. Fik Fameica", "Uganda"), ("Sauti Sol", "Kenya"), ("BURNA BOY", "Nigeria"), ("Bruce Melodie, The Ben", "Rwanda"), ("Fally Ipupa", "DR Congo"),
    ("Kabza De Small & DJ Maphorisa", "South Africa"), ("Vybz Kartel", "Jamaica"), ("Kendrick Lamar", "United States"), ("Skepta", "United Kingdom"),
    ("Beyoncé", "United States"), ("Somebody Unheard Of", ""), ("", ""),
])
def test_well_known_artists(artist, country):
    assert cm.artist_country(artist) == country


def _src(**k):
    return {"source": "x", "confidence": 1.0, "canonical_artist": "", "canonical_title": "", "art_url": None, "genre": "",
            "year": "", "album_name": "", **k}


def sources(monkeypatch, **answers):
    for fn in ("google_search", "google_search_deep", "youtube_search", "ytmusic_search"):
        monkeypatch.setattr(cm, fn, lambda a, t, x=answers.get(fn): x)
    monkeypatch.setattr(cm, "tag_source_ready", lambda name: True)


def test_sources_together_link_genre_and_country(monkeypatch):
    sources(monkeypatch, google_search=_src(source="Google Search", genre="", country="Uganda", mood="Chill"),
            youtube_search=_src(source="YouTube", genre="Reggae", year="2021"))
    m = cm.lookup_tags("New Kid", "First Song")
    assert (m["genre"], m["country"], m["year"], m["mood"]) == ("Ugandan Reggae", "Uganda", "2021", "Chill")
    assert cm.artist_country("new kid ft. Someone") == "Uganda"         # known for the next song
    assert cm.mood_hint("New Kid", "First Song") == "Chill & Afrosoul"
    sources(monkeypatch, youtube_search=_src(source="YouTube", genre="Afrobeats", year="2022"))
    assert cm.lookup_tags("New Kid", "Second Song")["genre"] == "Ugandan Afrobeat"


def test_a_genre_without_a_country_is_not_guessed(monkeypatch):
    sources(monkeypatch, youtube_search=_src(source="YouTube", genre="Reggae", year="2021"))
    m = cm.lookup_tags("Who Knows", "Song")
    assert (m["genre"], m["country"]) == ("Reggae", "")


def test_google_is_asked_for_country_genre_and_mood(monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    sent = []

    class Answer:
        status_code, headers = 200, {}

        def raise_for_status(self):
            pass

        def json(self):
            said = {"found": True, "artist": "A", "title": "B", "country": "Rwanda", "base_genre": "Afrosoul",
                    "canonical_genre": "Rwandan Afrosoul", "year": "2023", "mood": "Afrosoul / Romantic"}
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(said)}]},
                                    "groundingMetadata": {"webSearchQueries": ["a b"]}}]}
    monkeypatch.setattr(cm.requests, "post", lambda url, json=None, **k: sent.append(json) or Answer())
    r = cm._google_query("A", "B")[0]
    assert (r["primaryGenreName"], r["country"], r["mood"]) == ("Rwanda Afrosoul", "Rwanda", "Afrosoul / Romantic")
    text, form = sent[0]["contents"][0]["parts"][0]["text"], sent[0]["generationConfig"]["responseSchema"]["properties"]
    assert "Ugandan Reggae" in text and "Kidandali" in text and "melodic and uptempo" in text and "Dark & Club" in text
    assert {"country", "base_genre", "canonical_genre", "mood", "year"} <= set(form)


def test_ai_genre_tagging_links_the_country(monkeypatch):
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")

    class Answer:
        def raise_for_status(self):
            pass

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(
                [{"genre": "Pop", "country": "Kenya"}, {"genre": "Gengetone"}, {"genre": "Hip Hop", "country": ""}])}]}}]}
    monkeypatch.setattr(cm.requests, "post", lambda *a, **k: Answer())
    assert cm.gemini_classify_genres([("X", "Y", ""), ("Z", "Y", ""), ("Skepta", "Q", "")]) == ["Kenyan Pop", "Gengetone", "UK Hip-Hop"]


def test_settings_change_everything():
    w = cm.get_genre_world()
    assert w["default"] and w["tree"]["Uganda"][0] == "Ugandan Reggae" and w["grouping"] == "country_genre"
    tree = {**w["tree"], "Zambia": ["Zed Beats", "Kalindula"]}
    w = cm.set_genre_world(tree=tree, aliases={"Zedbeats": "Zed Beats", "ug fire": "Ugandan Dancehall"}, exceptions=["House"])
    assert not w["default"] and w["regions"]["Zambia"] == "Central & Southern Africa"
    assert "Zed Beats" in cm.load_config()["allowed_genres"]
    assert cm.normalize_country_genre("zedbeats") == {"country": "Zambia", "base": "Zed Beats", "genre": "Zed Beats"}
    assert cm.normalize_country_genre("UG Fire")["genre"] == "Ugandan Dancehall"
    assert cm.format_country_genre("France", "House") == "House"         # my exception
    assert cm.format_country_genre("France", "Techno") == "French Techno"
    cm.set_genre_world(any_country=False)
    assert cm.format_country_genre("Malawi", "Pop") == "Pop" and cm.format_country_genre("Uganda", "Pop") == "Ugandan Pop"
    cm.set_genre_world(link_country=False)
    assert cm.format_country_genre("Uganda", "Pop") == "Pop"
    with pytest.raises(ValueError):
        cm.set_genre_world(grouping="by_planet")
    assert cm.set_genre_world(reset=True, link_country=True, any_country=True)["default"]


def test_a_genre_list_of_your_own_still_rules():
    cm.set_genre_list(["Reggae", "Techno"])
    assert cm.normalize_country_genre("roots reggae", "Jamaica")["genre"] == "Jamaican Reggae"
    assert cm.normalize_country_genre("tech house", "Germany")["genre"] == ""
