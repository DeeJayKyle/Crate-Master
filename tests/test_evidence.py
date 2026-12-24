"""Tags that sources must agree on, the list of doubtful ones, and what corrections teach."""

import sys
from pathlib import Path

import mediafile
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cratemate as cm  # noqa: E402
from test_cratemate import make_mp3  # noqa: E402

NAMES = {"google_search": "Google Search", "youtube_search": "YouTube", "ytmusic_search": "YouTube Music"}


def said(source, **k):
    return {"source": source, "confidence": 1.0, "canonical_artist": "", "canonical_title": "", "art_url": None,
            "genre": "", "year": "", "album_name": "", **k}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(cm, "CONFIG_FILE", tmp_path / "cfg" / "config.json")
    monkeypatch.setattr(cm, "UNDO_FILE", tmp_path / "cfg" / "undo_log.json")
    monkeypatch.setattr(cm, "LIBRARY_DB", tmp_path / "cfg" / "library.db")
    monkeypatch.setattr(cm, "GEMINI_API_KEY", "key")
    monkeypatch.setattr(cm, "tag_source_ready", lambda name: True)
    monkeypatch.setattr(cm, "google_search_deep", lambda a, t: None)
    monkeypatch.setattr(cm, "prefetch_google", lambda pairs: None)        # nothing goes online
    (tmp_path / "lib").mkdir()
    cm.save_config({"library_dir": str(tmp_path / "lib")})
    yield
    cm.catalog().close()


@pytest.fixture
def sources(monkeypatch):
    """sources(google_search={...}, ..., decides={...}): what each says; returns what was asked."""
    def teach(decides=None, **answers):
        asked = []
        for fn, name in NAMES.items():
            a = answers.get(fn)
            monkeypatch.setattr(cm, fn, lambda x, t, r=a and said(name, **a), n=name: asked.append((n, x, t)) or r)
        monkeypatch.setattr(cm, "google_settle", lambda a, t, disputes, length=0: asked.append(("settle", t, disputes))
                            or (decides and said("Google Search", **decides)))
        return asked
    return teach


def song(tmp_path, name="A - Song.mp3", **tags) -> Path:
    path = tmp_path / "lib" / name
    make_mp3(path)
    mf = mediafile.MediaFile(str(path))
    for k, v in {"artist": "A", "title": "Song", **tags}.items():
        setattr(mf, k, v)
    mf.save()
    return path


def tags(path):
    mf = mediafile.MediaFile(str(path))
    return mf.genre, mf.year


@pytest.mark.parametrize("a, b, same", [
    ("Ugandan Reggae", "Reggae", 2), ("Hip-Hop", "US Hip Hop", 2), ("Afrobeats", "Naija Afrobeat", 2),
    ("Tech House", "House", 1), ("House", "Techno", 0), ("Tech House", "Deep House", 0), ("", "House", 0)])
def test_which_genres_are_the_same(a, b, same):
    assert cm.same_genre(a, b) == cm.same_genre(b, a) == same


def test_a_dispute_is_settled_by_searching_again(sources):
    asked = sources(google_search={"genre": "Techno", "year": "1997"}, youtube_search={"genre": "House", "year": "2015"},
                    ytmusic_search={"year": "2015"}, decides={"genre": "House", "year": "1997"})
    m = cm.lookup_tags("Someone", "Classic")
    # Two uploads of the new edition say 2015; the song is from 1997.
    assert (m["genre"], m["year"]) == ("House", "1997") and not m.get("doubts")
    disputes = asked[-1][2]
    assert {o["value"] for o in disputes["year"]} == {"1997", "2015"} and {o["from"] for o in disputes["genre"]} == {
        "Google Search", "YouTube"}


def test_agreement_costs_no_extra_search(sources):
    asked = sources(google_search={"genre": "House", "year": "2015"}, youtube_search={"genre": "Deep House", "year": "2016"})
    m = cm.lookup_tags("Someone", "Song")
    assert (m["genre"], m["year"]) == ("Deep House", "2015") and "settle" not in [a[0] for a in asked]


def test_a_remix_is_searched_as_the_remix(sources):
    asked = sources(google_search={"genre": "House", "year": "2021"})
    cm.lookup_tags("Someone", "Song", mix="Other Guy Remix")
    assert {a[2] for a in asked} == {"Song (Other Guy Remix)"}
    asked = sources(google_search={"genre": "House", "year": "2021"})
    cm.lookup_tags("Someone", "Song", mix="Extended Mix")
    assert {a[2] for a in asked} == {"Song"}


def test_the_right_recording_is_picked():
    rows = [{"trackName": "Song (Live)", "artistName": "A", "releaseDate": "1990", "length": 300},
            {"trackName": "Song", "artistName": "A", "releaseDate": "1995", "length": 200, "collectionName": "Song (Remastered)"},
            {"trackName": "Song", "artistName": "A", "releaseDate": "1998", "length": 201, "collectionName": "First Album"},
            {"trackName": "Song (Other Remix)", "artistName": "A", "releaseDate": "2005", "length": 330}]
    pick = lambda title: cm._catalog_lookup("x", lambda a, t: rows, "A", title)  # noqa: E731
    assert pick("Song")["year"] == "1998"                              # neither the live one nor the new edition
    assert pick("Song (Other Remix)")["year"] == "2005"
    rows[1:] = [{"trackName": "Song", "artistName": "A", "releaseDate": "2001", "length": 90},
                {"trackName": "Song", "artistName": "A", "releaseDate": "2010", "length": 202}]
    cm._asked_for.length = 203
    try:
        assert pick("Song")["year"] == "2010"                          # as long as the file
    finally:
        cm._asked_for.length = 0


def test_the_first_release_gives_the_year(monkeypatch):
    years = {"best-of": "2012", "single": "1999"}
    monkeypatch.setattr(cm, "_ytmusic_album_year", lambda a: years.get(a, ""))

    class Client:
        def search(self, q, filter, limit):
            return [{"title": "Song", "artists": [{"name": "A"}], "album": {"name": n, "id": i}, "duration_seconds": 200}
                    for n, i in (("Album", "best-of"), ("Song", "single"))]
    monkeypatch.setattr(cm, "_ytmusic_client", Client)
    assert cm.ytmusic_search("A", "Song")["year"] == "1999"


def test_doubtful_tags_fill_gaps_but_replace_nothing(tmp_path, sources):
    sources(google_search={"genre": "Techno", "year": "1997"}, youtube_search={"genre": "House", "year": "2015"})
    empty, full, right = song(tmp_path, "A - One.mp3"), song(tmp_path, "A - Two.mp3", genre="Disco", year=1980), \
        song(tmp_path, "A - Three.mp3", genre="House", year=2015)
    before = full.read_bytes()
    cm.fix_tags(tmp_path / "lib", dry_run=True)
    assert full.read_bytes() == before and cm.doubts() == []            # Preview
    cm.fix_tags(tmp_path / "lib")
    assert tags(empty) == ("Techno", 1997) and tags(full) == ("Disco", 1980) and tags(right) == ("House", 2015)
    rows = {(Path(d["path"]).name, d["field"]): d for d in cm.doubts()}
    assert set(rows) == {(f.name, x) for f in (empty, full) for x in ("genre", "year")}   # "right" was one of the answers
    assert [o["value"] for o in rows["A - Two.mp3", "genre"]["options"]] == ["Techno", "House"]
    assert [o["value"] for o in rows["A - One.mp3", "genre"]["options"]] == ["House"]     # without the one it has


def test_a_choice_stays_and_can_be_undone(tmp_path, sources):
    sources(google_search={"genre": "Techno", "year": "1997"}, youtube_search={"genre": "House", "year": "1997"})
    path = song(tmp_path, genre="Disco")
    cm.fix_tags(tmp_path / "lib")
    pick = [{"path": str(path), "field": "genre", "value": "House"}]
    assert cm.settle_doubts(pick, dry_run=True) == 1 and tags(path)[0] == "Disco"
    assert cm.settle_doubts(pick) == 1 and tags(path)[0] == "House" and cm.doubts() == []
    sources(google_search={"genre": "Techno", "year": "1997"}, youtube_search={"genre": "Techno", "year": "1997"})
    cm.fix_tags(tmp_path / "lib")
    assert tags(path)[0] == "House"                                     # the sources don't change it back
    cm.undo_last_operation(yes=True)
    assert tags(path)[0] == "Disco"
    sources(google_search={"genre": "Techno", "year": "1997"}, youtube_search={"genre": "House", "year": "1997"})
    cm.fix_tags(tmp_path / "lib")
    assert [d["field"] for d in cm.doubts()] == ["genre"]               # a choice taken back is open again
    # Keeping what it says is a choice too.
    other = song(tmp_path, "B - Song.mp3", artist="B", genre="Disco")
    sources(google_search={"genre": "Techno", "year": "1997"}, youtube_search={"genre": "House", "year": "1997"})
    cm.fix_tags(tmp_path / "lib", files=[other])
    cm.settle_doubts([{"path": str(other), "field": "genre", "value": "Disco"}])
    cm.fix_tags(tmp_path / "lib", files=[other])
    assert tags(other)[0] == "Disco" and str(other) not in [d["path"] for d in cm.doubts()]


def test_a_correction_is_used_for_the_artist(tmp_path, sources):
    sources(google_search={"genre": "Techno", "year": "2020"}, youtube_search={"genre": "Techno", "year": "2020"})
    one, two = song(tmp_path, "A - One.mp3", genre="Techno"), song(tmp_path, "A - Two.mp3", genre="Techno")
    cm.scan_library()
    cm.edit_tags({str(one): {"genre": "Amapiano"}}, learn=True)
    assert [(d["path"], d["options"][0]["value"]) for d in cm.doubts()] == [(str(two), "Amapiano")]
    m = cm.lookup_tags("A", "New Song")
    assert (m["genre"], m["from"]["genre"]) == ("Amapiano", "your corrections")
    sources(google_search={"genre": "Gospel", "year": "2020"}, youtube_search={"genre": "Gospel", "year": "2020"})
    assert cm.lookup_tags("A", "Hymn")["genre"] == "Gospel"             # sure, and not the old mistake
    cm.undo_last_operation(yes=True)
    sources(google_search={"genre": "Techno", "year": "2020"}, youtube_search={"genre": "Techno", "year": "2020"})
    assert cm.lookup_tags("A", "New Song")["genre"] == "Techno" and tags(one)[0] == "Techno"


@pytest.mark.parametrize("genre, bpm, wrong", [
    ("House", 174, True), ("House", 124, False), ("Drum & Bass", 87, False), ("Drum & Bass", 174, False),
    ("Drum & Bass", 124, True), ("South African Amapiano", 112, False), ("Hip Hop", 174, False), ("House", None, False)])
def test_genres_have_a_tempo(genre, bpm, wrong):
    assert cm.off_tempo(genre, bpm) is wrong


def test_the_sound_raises_and_settles_doubts(tmp_path):
    path = song(tmp_path, genre="House")
    cm.check_by_sound(path, {"bpm": 174, "steady": False})              # an unsure tempo proves nothing
    assert cm.doubts() == []
    cm.check_by_sound(path, {"bpm": 174, "steady": True, "heard_genre": "Drum & Bass"})
    row, = cm.doubts()
    assert row["options"][0]["value"] == "Drum & Bass" and "174" in row["why"]
    cm.check_by_sound(path, {"bpm": 124, "steady": True, "heard_genre": "Deep House"})
    assert cm.doubts() == []


def test_doubts_drop_out_when_the_file_changes(tmp_path):
    a, b = song(tmp_path, "A - One.mp3", genre="House"), song(tmp_path, "A - Two.mp3", genre="House")
    for f in (a, b):
        cm.note_doubts(f, {"doubts": {"genre": {"why": "x", "options": [{"value": "Techno", "from": "YouTube"}]}}})
    assert len(cm.doubts()) == 2
    a.unlink()
    cm.edit_tags({str(b): {"genre": "Trance"}})
    assert cm.doubts() == []
