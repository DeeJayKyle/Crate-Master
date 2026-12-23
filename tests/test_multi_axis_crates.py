"""Crates by country and genre, decade and year, energy, BPM and mood; smart crates by
several rules; all with Serato's library and undo. On made-up drives, offline."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cratemate as cm  # noqa: E402
from test_crate_studio import Drives, mp3, snapshot, two  # noqa: E402,F401

SONGS = (  # artist, title, genre, year, bpm, key, energy, vocal, intro
    ("Azawi", "Majje", "Ugandan Reggae", 2021, 92, "Am", 3, "Vocal", 8),
    ("Bobi Wine", "Kiwani", "Ugandan Reggae", 2007, 98, "Em", 6, "Vocal", 8),
    ("Sauti Sol", "Suzanna", "Kenyan Pop", 2020, 104, "C", 7, "Vocal", 8),
    ("Tems", "Free Mind", "Naija Afrosoul", 2020, 90, "Dm", 2, "Vocal", 4),
    ("Meddy", "Slowly", "Rwanda Afrobeats", 2017, 100, "G", 5, "Vocal", 8),
    ("Kabza De Small", "Sponono", "Amapiano", 2020, 113, "Fm", 5, "Vocal", 32),
    ("Fally Ipupa", "Eloko Oyo", "Soukous", 2017, 120, "F", 8, "Vocal", 4),
    ("Buju Banton", "Champion", "Jamaican Dancehall", 1995, 96, "Gm", 7, "Vocal", 4),
    ("Bob Marley", "Exodus", "Jamaican Reggae", 1977, 134, "Am", 6, "Vocal", 4),
    ("Michael Jackson", "Billie Jean", "US Pop", 1983, 117, "F#m", 8, "Vocal", 16),
    ("Shy FX", "Original Nuttah", "UK Jungle", 1994, 160, "Bbm", 10, "Inst", 32),
    ("Unknown", "Dub Plate", "Reggae", None, 75, "Cm", 4, "Inst", 16),
)


@pytest.fixture
def world(two, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cm, "_ASSUME_YES", True)
    two.files = {}
    for a, t, g, y, bpm, k, e, v, i in SONGS:
        two.files[t] = mp3(two.lib / f"{a} - {t}.mp3", artist=a, title=t, genre=g, year=y, bpm=bpm,
                           initial_key=k, comments=f"[E{e}] [{v}] [{i}B Intro] x")
    cm.scan_library(quiet=True)
    return two


def crates(w):
    return {f.stem: {Path(r).stem.split(" - ")[1] for r in cm.parse_serato_crate(f.read_bytes())}
            for f in (w.sc / "Subcrates").glob("*.crate")}


@pytest.mark.parametrize("year, decade", [(1969, "1960s"), (1970, "70s"), (1988, "80s"), (1999, "90s"), (2000, "2000s"),
                                          (2019, "2010s"), (2026, "2020s"), (2031, "2030s"), (None, ""), (0, "")])
def test_decades(year, decade):
    assert cm.decade_of(year) == decade


@pytest.mark.parametrize("bpm, zone", [(70, "070-095"), (95.4, "070-095"), (95.6, "096-114"), (114, "096-114"), (115, "115-124"),
                                       (125, "125-135"), (135, "125-135"), (136, "136+"), (174, "136+")])
def test_bpm_zones(bpm, zone):
    assert cm.bpm_zone(bpm).startswith(zone)


def test_the_library_knows_country_decade_and_mood(world):
    by = {t["title"]: t for t in cm.library_query({}, limit=99)["tracks"]}
    assert (by["Majje"]["country"], by["Sponono"]["country"], by["Dub Plate"]["country"]) == ("Uganda", "South Africa", "")
    assert (by["Champion"]["decade"], by["Exodus"]["decade"], by["Dub Plate"]["decade"]) == ("90s", "70s", "")
    assert by["Free Mind"]["mood"] == "Chill & Afrosoul" and by["Original Nuttah"]["mood"] == "Peak & Anthem"
    assert by["Meddy" if "Meddy" in by else "Slowly"]["mood"] in cm.MOODS and all(t["mood"] for t in by.values())
    assert cm.library_query({"country": ["Jamaica", "Uganda"], "decade": "2020s"})["total"] == 1
    assert ["Uganda", 2] in cm.library_facets()["country"]
    assert next(i for i in cm.library_health()["issues"] if i["id"] == "no_country")["count"] == 1


def test_every_axis_and_no_empty_crates(world):
    before = snapshot(world.c, world.d)
    plan = cm.organize_library_crates(dry_run=True)
    assert snapshot(world.c, world.d) == before and plan["no_country"] == 1
    cm.organize_library_crates()
    c = crates(world)
    assert all(c.values()) and {f"{k}" for k in c} == {r["name"].replace(" › ", "%%") for r in plan["rows"]}
    assert c["Genres%%Uganda%%Ugandan Reggae"] == {"Majje", "Kiwani"}
    for name in ("Genres%%Kenya%%Kenyan Pop", "Genres%%Nigeria%%Naija Afrosoul", "Genres%%Rwanda%%Rwanda Afrobeats", "Genres%%South Africa%%Amapiano",
                 "Genres%%DR Congo%%Soukous", "Genres%%Jamaica%%Jamaican Dancehall", "Genres%%United States%%US Pop",
                 "Genres%%United Kingdom%%UK Jungle", "Genres%%Unknown Country%%Reggae"):
        assert len(c[name]) == 1, name
    assert c["Decades%%2020s"] == {"Majje", "Suzanna", "Free Mind", "Sponono"} and c["Decades%%2020s%%2021"] == {"Majje"}
    assert c["Decades%%70s%%1977"] == {"Exodus"} and c["Decades%%Unknown Year"] == {"Dub Plate"}
    assert {k for k in c if k.startswith("Decades") and k.count("%%") == 1} == {
        f"Decades%%{x}" for x in ("70s", "80s", "90s", "2000s", "2010s", "2020s", "Unknown Year")}
    assert c["Energy%%09-10 Banger"] == {"Original Nuttah"} and c["Energy%%01-03 Warmup"] == {"Majje", "Free Mind"}
    assert c["BPM%%136+ Fast & DnB"] == {"Original Nuttah"} and "Suzanna" in c["BPM%%096-114 Afro & Dancehall"]
    assert "Free Mind" in c["Mood%%Chill & Afrosoul"] and c["Mood%%Peak & Anthem"] == {"Original Nuttah"}
    known = {cm._path_key(x) for x in cm.serato_library_index(world.sc)} if callable(getattr(cm, "serato_library_index", None)) else set()
    assert (world.sc / "database V2").exists()
    assert not known or len(known) == len(SONGS)
    cm.undo_last_operation()
    assert snapshot(world.c, world.d) == before


def test_a_changed_track_moves_and_your_crates_stay(world):
    mine = world.crate("Energy%%My Peak", world.files["Majje"])
    cm.organize_library_crates()
    cm.edit_tags({str(world.files["Champion"]): {"genre": "Jamaican Reggae", "year": 2001}})
    cm.organize_library_crates()
    c = crates(world)
    assert "Genres%%Jamaica%%Jamaican Dancehall" not in c and c["Genres%%Jamaica%%Jamaican Reggae"] == {"Champion", "Exodus"}
    assert "Champion" not in c.get("Decades%%90s", ()) and "Decades%%90s%%1995" not in c and "Champion" in c["Decades%%2000s%%2001"]
    assert mine.exists() and c["Energy%%My Peak"] == {"Majje"}


def test_axes_and_grouping_can_be_chosen(world):
    cm.set_crate_axes(decades=False, mood=False, bpm=False, mix_ready=False)
    cm.set_genre_world(grouping="flat_genre")
    cm.organize_library_crates()
    c = crates(world)
    assert c["Genres%%Ugandan Reggae"] and not [k for k in c if k.split("%%")[0] in ("Decades", "Mood", "BPM", "CrateMate")]
    cm.set_genre_world(grouping="both")
    cm.organize_library_crates()
    c = crates(world)
    assert c["Genres%%All Reggae & Dancehall"] == {"Majje", "Kiwani", "Champion", "Exodus", "Dub Plate"}
    assert c["Genres%%Uganda%%Ugandan Reggae"] and "Genres%%Ugandan Reggae" not in c
    cm.set_crate_axes(genres=False, energy=False)
    with pytest.raises(ValueError):
        cm.organize_library_crates()


@pytest.mark.parametrize("text, rules", [
    ("90s & 2000s Ugandan Reggae + Jamaican Dancehall, 95–112 BPM, Energy E6–9", [
        ("bpm", "between", [95, 112]), ("energy", "between", [6, 9]), ("decade", "is", ["90s", "2000s"]),
        ("genre", "is", ["Ugandan Reggae", "Jamaican Dancehall"])]),
    ("Uganda, Kenya, over 100 bpm, 8A 9A, no vocals", [
        ("bpm", "at_least", 100), ("camelot", "is", ["8A", "9A"]), ("vocal", "is", "Inst"), ("country", "is", ["Uganda", "Kenya"])]),
    ("Ugandan Dancehall 2010s 90-110 bpm high energy", [
        ("bpm", "between", [90, 110]), ("energy", "at_least", 7), ("decade", "is", ["2010s"]),
        ("genre", "is", ["Ugandan Dancehall"])]),
    ("Dark & Club, 2015 - 2020", [("year", "between", [2015, 2020]), ("mood", "is", ["Dark & Club"])]),
    ("country=uganda, jamaica; energy=6-9; genre=ug reggae; vocal=yes", [
        ("country", "is", ["Uganda", "Jamaica"]), ("energy", "between", [6, 9]), ("genre", "is", ["Ugandan Reggae"]),
        ("vocal", "is", ["Vocal"])]),
])
def test_rules_from_words(text, rules):
    assert [(r["field"], r["op"], r["value"]) for r in cm.read_smart_rules(text)] == rules


def test_words_that_mean_nothing_are_refused():
    with pytest.raises(ValueError, match="flurb"):
        cm.read_smart_rules("90s, flurb")


def test_smart_crate_by_many_rules(world):
    before = snapshot(world.c, world.d)
    got = cm.create_smart_rule_crate("Island Mix", "90s & 2000s Ugandan Reggae + Jamaican Dancehall, 95-112 BPM, energy 6-9", dry_run=True)
    assert {t["title"] for t in got} == {"Kiwani", "Champion"} and snapshot(world.c, world.d) == before
    cm.create_smart_rule_crate("Island Mix", "90s & 2000s Ugandan Reggae + Jamaican Dancehall, 95-112 BPM, energy 6-9")
    f = world.sc / "Subcrates" / "CrateMate%%Smart%%Island Mix.crate"
    assert [Path(r).stem.split(" - ")[1] for r in cm.parse_serato_crate(f.read_bytes())] == ["Kiwani", "Champion"]   # E6, then E7
    assert len(cm.parse_serato_database((world.sc / "database V2").read_bytes())[1]) >= 2 if \
        isinstance(cm.parse_serato_database((world.sc / "database V2").read_bytes()), tuple) else True
    assert cm.get_smart_crates()[0]["order"] == "flow"
    cm.undo_last_operation()
    assert not f.exists()


def test_smart_crates_are_in_set_order(world):
    tracks = cm.create_smart_rule_crate("All", "energy=1-9", dry_run=True)
    energy = [t["energy"] for t in tracks]
    assert len(tracks) == 11 and sum(a > b + 2 for a, b in zip(energy, energy[1:])) == 0


@pytest.mark.parametrize("facts, mood", [
    (dict(energy=2, bpm=88, vocal=.5, camelot="8A", genre="Naija Afrosoul"), "Chill & Afrosoul"),
    (dict(energy=5, bpm=118, vocal=.1, camelot="8A", sound={"percussive": .7, "bright": .5, "sub": .4}, genre="US Deep House"), "Groovy & Warmup"),
    (dict(energy=7, bpm=104, vocal=.6, camelot="8B", sound={"percussive": .4, "bright": .7, "sub": .3}, genre="Kenyan Pop"), "Uplifting & Party"),
    (dict(energy=8, bpm=132, vocal=.02, camelot="5A", sound={"percussive": .8, "bright": .3, "sub": .6}, genre="German Techno"), "Dark & Club"),
    (dict(energy=9, bpm=128, vocal=.2, camelot="5A", lift=5), "Peak & Anthem"),
    (dict(energy=None, hint="Afrosoul / Romantic"), "Chill & Afrosoul"), (dict(energy=None), ""),
])
def test_moods(facts, mood):
    assert cm.classify_mood(**facts) == mood == cm.classify_mood(**facts)


def test_a_mood_of_your_own_counts_more(world):
    p = str(world.files["Majje"])
    cm.set_track_info([p], mood="Dark & Club")
    assert next(t for t in cm.library_query({"mood": "Dark & Club"})["tracks"] if t["path"] == p)
    cm.organize_library_crates()
    assert "Majje" in crates(world)["Mood%%Dark & Club"]


def test_measured_tempo_lands_in_the_range():
    assert cm.get_bpm_range() == [75, 155]
    assert cm.fold_bpm(62) == 124 and cm.fold_bpm(200) == 100 and cm.fold_bpm(128) == 128
    assert cm.fold_bpm(174, "UK Drum & Bass") == 174
    assert cm.set_bpm_range(90, 180) == [90, 180] and cm.fold_bpm(80) == 160
    with pytest.raises(ValueError):
        cm.set_bpm_range(100, 120)
