"""Each step of the history, and each stage of an Autopilot run, can be undone on its own;
songs CrateMate has tagged carry a mark; "Other" is no genre."""

import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cratemate as cm  # noqa: E402
from test_autopilot import downloads, offline, rel, tree  # noqa: E402,F401
from test_tracksense import club_ts, config, crate_dir, lib, songs  # noqa: E402,F401

HOUSE = {"genre": "House", "year": "2020"}


def undo(n: int = 0, stage: str = ""):
    """The n-th newest step."""
    cm.undo_last_operation(yes=True, step=cm._load_history()[::-1][n]["id"], stage=stage)


def edit(f, **values):
    cm.edit_tags({str(f): values}, operation=f"Edit {'-'.join(values)}")


def says(f):
    mf = cm.open_media(f)
    return mf.artist, mf.genre, mf.year


@pytest.fixture
def ran(downloads, lib, offline):  # noqa: F811
    offline.known[("DJ Someone", "Big Tune")] = HOUSE
    cm.run_autopilot([str(downloads)])
    return next(lib.glob("*.mp3"))


# ── one stage of an Autopilot run ──

def test_tagging_alone(ran):
    cues, comment = cm.read_serato_cues(ran), cm.open_media(ran).comments
    undo(stage="Tagging")
    mf = cm.open_media(ran)
    assert not mf.genre and not mf.year and not mf.cratemate
    assert cm.read_serato_cues(ran) == cues and mf.comments == comment
    assert [p["stage"] for p in cm._load_history()[0]["checkpoints"]] == ["Clean names", "Auto-cue"]
    undo()
    assert not ran.exists() and not cm._load_history()


def test_auto_cue_alone(ran):
    undo(stage="Auto-cue")
    mf = cm.open_media(ran)
    assert not cm.read_serato_cues(ran) and not mf.comments and (mf.genre, mf.year) == ("House", 2020)


def test_clean_names_alone_keeps_the_new_song(ran, lib, downloads):  # noqa: F811
    source = next(downloads.glob("*.mp3"))
    undo(stage="Clean names")
    f = lib / source.name                                  # its old name, in the library
    assert f.is_file() and not ran.exists() and source.is_file()
    assert cm.open_media(f).genre == "House" and cm.read_serato_cues(f)
    undo(stage="Auto-cue")                                 # later stages know where it is
    assert not cm.read_serato_cues(f)
    undo()
    assert not f.exists() and source.is_file() and not cm._load_history()


def test_clean_names_alone_of_songs_already_there(lib, offline, songs, tmp_path):  # noqa: F811
    messy = lib / "some_one - tune.mp3"
    shutil.copy(songs[".mp3"], messy)
    offline.known[("Some One", "Tune")] = HOUSE
    cm.run_autopilot([str(messy)])
    clean = lib / "Some One - Tune.mp3"
    assert clean.is_file()
    undo(stage="Clean names")
    assert messy.is_file() and not clean.exists() and cm.open_media(messy).genre == "House"
    undo(stage="Tagging")
    assert not cm.open_media(messy).genre and cm.read_serato_cues(messy)


def test_serato_crates_follow_one_stage(lib, songs, tmp_path):  # noqa: F811
    messy = tmp_path / "USB" / "some_one - tune.mp3"
    messy.parent.mkdir()
    shutil.copy(songs[".mp3"], messy)
    crate = crate_dir() / "Set.crate"
    crate.write_bytes(cm.new_serato_crate([rel(messy)]))
    cm.run_autopilot([str(crate)])
    assert cm.parse_serato_crate(crate.read_bytes()) == [rel(messy.with_name("Some One - Tune.mp3"))]
    undo(stage="Auto-cue")
    undo(stage="Clean names")
    assert messy.is_file() and cm.parse_serato_crate(crate.read_bytes()) == [rel(messy)]


def test_a_stage_below_later_work(ran):
    edit(ran, genre="Techno")
    undo(1, "Auto-cue")
    assert not cm.read_serato_cues(ran) and cm.open_media(ran).genre == "Techno"
    assert [e["operation"][:4] for e in cm._load_history()] == ["Auto", "Edit"]


def test_a_stage_that_is_not_there(ran):
    with pytest.raises(ValueError, match="isn't part of"):
        undo(stage="Remove duplicates")
    with pytest.raises(ValueError, match="any more"):
        cm.undo_last_operation(yes=True, step="gone")


# ── any step of the history ──

def test_an_older_tag_edit_leaves_the_newer_one(lib):  # noqa: F811
    f = lib / "DJ - Song.mp3"
    edit(f, genre="House", year="2001")
    edit(f, genre="Techno")
    undo(1)
    assert says(f)[1:] == ("Techno", None)                 # the year goes, the newer genre stays
    undo()
    assert not cm.open_media(f).genre                      # back to before both, not to House
    assert not cm._load_history()


def test_an_older_tag_edit_of_a_song_that_moved(lib):  # noqa: F811
    f = lib / "DJ - Song.mp3"
    edit(f, genre="House")
    cm.edit_tags({str(f): {"artist": "New Name"}}, rename=True, operation="Rename")
    now = lib / "New Name - Song.mp3"
    assert now.is_file()
    undo(1)
    assert not cm.open_media(now).genre and cm.open_media(now).artist == "New Name"
    undo()
    assert f.is_file() and not now.exists() and not cm.open_media(f).genre


def test_an_older_rename_below_newer_tags(lib):  # noqa: F811
    f = lib / "DJ - Song.mp3"
    old = cm.open_media(f).artist
    cm.edit_tags({str(f): {"artist": "New Name"}}, rename=True, operation="Rename")
    now = lib / "New Name - Song.mp3"
    edit(now, genre="House")
    undo(1)
    assert f.is_file() and not now.exists() and says(f)[:2] == (old, "House")
    undo()                                                 # the newer edit found its file
    assert not cm.open_media(f).genre


def test_two_renames(lib):  # noqa: F811
    f = lib / "DJ - Song.mp3"
    for a in ("One", "Two"):
        cm.edit_tags({str(next(lib.glob("*Song.mp3"))): {"artist": a}}, rename=True, operation=a)
    undo(1)
    assert [x.name for x in lib.glob("*Song.mp3")] == ["Two - Song.mp3"]
    undo()
    assert f.is_file()


def test_import_below_later_work_removes_the_songs(ran, lib, downloads):  # noqa: F811
    edit(ran, genre="Techno")
    edit(lib / "Nothing.mp3", genre="Techno")
    undo(1)
    assert not list(lib.glob("*.mp3")) and list(downloads.glob("*.mp3"))
    assert not cm._load_history()                          # nothing left that could be undone


def test_a_song_that_replaced_a_duplicate_is_not_removed(lib, songs, tmp_path):  # noqa: F811
    new = lib / "A - New.mp3"
    old = lib / "A - Old.mp3"
    for f in (new, old):
        shutil.copy(songs[".mp3"], f)
    cm._save_undo("Import", [{"type": "copy", "src": str(tmp_path / "x.mp3"), "dest": str(new)}])
    gone = cm.move_to_trash(old, lib, cm._new_trash_session(lib))
    cm._save_undo("Remove duplicates", [{"type": "move", "src": str(old), "dest": str(gone), "keeper": str(new)}])
    undo(1)
    assert new.is_file() and len(cm._load_history()) == 2  # the only copy there is outside the trash
    undo()
    assert old.is_file()
    undo()
    assert not new.exists() and old.is_file()


def test_duplicates_below_later_work_come_back(lib, songs):  # noqa: F811
    keep, twin = lib / "A - Keep.mp3", lib / "A - Twin.mp3"
    for f in (keep, twin):
        shutil.copy(songs[".mp3"], f)
    gone = cm.move_to_trash(twin, lib, cm._new_trash_session(lib))
    cm._save_undo("Remove duplicates", [{"type": "move", "src": str(twin), "dest": str(gone), "keeper": str(keep)}])
    edit(keep, genre="House")
    undo(1)
    assert twin.is_file() and cm.open_media(keep).genre == "House"
    assert [e["operation"] for e in cm._load_history()] == ["Edit genre"]


def test_an_older_auto_cue_below_an_edited_comment(lib):  # noqa: F811
    f = lib / "DJ - Song.mp3"
    before = cm.open_media(f).comments
    cm.auto_cue(lib, False, [f])
    edit(f, comment="my own words")
    undo(1)
    assert not cm.read_serato_cues(f) and cm.open_media(f).comments == "my own words"
    undo()
    assert (cm.open_media(f).comments or "") == (before or "")


def test_an_older_crate_below_newer_ones(lib):  # noqa: F811
    f = lib / "DJ - Song.mp3"
    for name in ("One", "Two"):
        cm.manage_crate("create", name=name, paths=[str(f)])
    undo(1)
    assert [c.stem for c in crate_dir().glob("*.crate")] == ["Two"]
    undo()
    assert not list(crate_dir().glob("*.crate"))


def test_steps_of_older_versions_have_a_name_too(lib):  # noqa: F811
    f = lib / "DJ - Song.mp3"
    edit(f, genre="House")
    edit(f, year="1999")
    history = cm._load_history()
    for e in history:
        del e["id"]
    cm._write_history(history)
    undo(1)
    assert says(f)[1:] == (None, 1999)


def test_undo_from_the_command_line(ran, lib, capsys):  # noqa: F811
    edit(ran, year="1999")
    cm.main(["--history"])
    out = capsys.readouterr().out
    assert "stages: Clean names, Tagging, Auto-cue" in out and out.index("Edit year") < out.index("Autopilot")
    cm.main(["--undo", "2", "--stage", "auto-cue", "--yes"])
    assert not cm.read_serato_cues(ran) and says(ran)[1:] == ("House", 1999)
    cm.main(["--undo", "--yes"])
    assert says(ran)[1:] == ("House", 2020)
    with pytest.raises(SystemExit):
        cm.main(["--undo", "9", "--yes"])


# ── songs that are tagged already ──

def test_a_tagged_song_is_not_looked_up_again(ran, lib, offline):  # noqa: F811
    assert cm.open_media(ran).cratemate and len(offline.asked) == 1
    moved = ran.with_name("DJ Someone - Another Name.mp3")
    ran.rename(moved)                                      # the mark is in the file
    before = tree(lib)
    made = cm.run_autopilot([str(moved)])
    assert len(offline.asked) == 1 and made["done"] == 1 and tree(lib) == before
    cm.fix_all_tags(lib)
    assert len(offline.asked) == 1
    cm.fix_all_tags(lib, everything=True)
    assert len(offline.asked) == 2


def test_undoing_the_tags_takes_the_mark_out(ran, offline):  # noqa: F811
    undo(stage="Tagging")
    cm.run_autopilot([str(ran)])
    assert len(offline.asked) == 2 and cm.open_media(ran).genre == "House"


def test_a_marked_song_without_genre_is_looked_up(ran, offline):  # noqa: F811
    edit(ran, genre="Other")
    cm.run_autopilot([str(ran)])
    assert len(offline.asked) == 2 and cm.open_media(ran).genre == "House"


def test_unfinished_songs_get_no_mark(lib, offline):  # noqa: F811
    f = lib / "DJ - Song.mp3"
    offline.known[("DJ", "Song")] = {"genre": "House", "year": ""}
    cm.heal_tags(lib, [f])
    assert cm.open_media(f).genre == "House" and not cm.open_media(f).cratemate
    offline.known[("DJ", "Song")] = {**HOUSE, "unsure": ["genre"], "later": cm.waterfall.QUOTA}
    cm.heal_tags(lib, [f])
    assert cm.open_media(f).year == 2020 and not cm.open_media(f).cratemate


def test_the_library_knows_what_is_tagged(ran, lib, offline):  # noqa: F811
    cm.scan_library(quiet=True)
    assert cm.library_query({"issue": "not_tagged"})["total"] == 0
    undo(stage="Tagging")
    assert [t["path"] for t in cm.library_query({"issue": "not_tagged"})["tracks"]] == [str(ran)]


# ── "Other" is no genre ──

@pytest.mark.parametrize("name", ["Other", "other", " OTHER ", "Unknown", "Unsorted", "", None])
def test_no_genre(name):
    assert cm.no_genre(name) and cm.normalize_country_genre(name or "")["genre"] == ""


def test_other_is_never_offered():
    assert "Other" not in cm.get_genre_list() and "Other" not in cm.genre_names().split(", ")
    assert cm.waterfall._record({"genre": "Other", "confidence": 1}, "Gemini")["genre"] == ""
    cm.set_genre_list(["House", "Other"])
    assert cm.get_genre_list() == ["House"]


def test_files_that_say_other_are_tagged(lib, offline):  # noqa: F811
    f = lib / "DJ - Song.mp3"
    edit(f, genre="Other", year="1990")
    cm.scan_library(quiet=True)
    assert str(f) in [t["path"] for t in cm.library_query({"issue": "no_genre"})["tracks"]]
    assert f in cm.problems()["tags"]                      # Upkeep takes care of it too
    offline.known[("DJ", "Song")] = {"genre": "House", "year": "1990"}
    cm.heal_tags(lib, [f], fill=True)
    assert says(f)[1:] == ("House", 1990)


# ── the quick way to find sections ──

def test_the_slow_models_are_a_choice(monkeypatch, capsys):
    monkeypatch.setattr(cm.tracksense.neural, "neural_ready", lambda: True)
    assert cm.tracksense_status()["using"] == "offline" and cm.tracksense_status()["quick"]
    cm.main(["--exact-cues", "on"])
    assert cm.tracksense_status()["using"] == "models"
    cm.main(["--exact-cues", "off"])
    assert cm.tracksense_status()["using"] == "offline"


def beats_at(times, frames=12000):
    import numpy as np
    odds = np.full(frames, -9.0, np.float32)
    odds[np.round(np.asarray(times) * 50).astype(int)] = 5
    return odds


def test_the_tempo_serato_wrote_settles_half_beats():
    import numpy as np
    x = cm.structure
    half = np.arange(0.5, 230, 0.3)                        # counted at 200, it is 100
    beat, down = beats_at(half), beats_at(half[1::8])
    kept = x._peaks(x.at_tempo(beat, down, 100.0), 50)
    assert np.allclose(np.diff(kept), 0.6, atol=0.03) and abs(kept[0] - half[1]) < 0.03   # with the bars
    assert (x.at_tempo(beat, down, 0) == beat).all()       # no tempo in the file
    assert (x.at_tempo(beat, down, 87.0) == beat).all()    # or one the music doesn't follow


def test_a_few_places_settle_the_bars_only_when_they_agree():
    import numpy as np
    x, rate = cm.structure, 22050
    beats = np.arange(1.0, 230, 0.5)
    spans = [(a, a + 460) for a in range(1500, 11000, 1800)]
    mix = np.zeros(230 * rate, np.float32)
    mix[(beats * rate).astype(int)] = 1
    beat, ones = beats_at(beats), beats[2::4]

    def some(odds):
        out = np.full_like(odds, -1000)
        for a, b in spans:
            out[a:b] = odds[a:b]
        return out
    found = x.quick_grid(some(beat), some(beats_at(ones)), spans, mix, 230.0, rate)
    assert all(np.abs(ones - t).min() < 0.05 for t in found[0][found[2]][2:-2])
    moved = beats_at(np.where(ones > 120, ones + 0.5, ones))   # half a bar was cut out on the way
    assert x.quick_grid(some(beat), some(moved), spans, mix, 230.0, rate) is None


def test_pieces_at_once_follow_the_memory(monkeypatch):
    n = cm.tracksense.neural
    monkeypatch.setattr(n, "_mode", {"name": ""})
    monkeypatch.setattr(n, "_threads", lambda: 6)
    for gb, want in ((0, 1), (4, 1), (8, 2), (15, 5), (64, 6)):
        monkeypatch.setattr(n, "free_memory", lambda gb=gb: gb * 10 ** 9)
        assert n._pieces_at_once() == want
    n._mode["tight"] = True                                # it ran out once: no more than one
    assert n._pieces_at_once() == 1


def test_clean_names_as_a_job_of_its_own(lib, songs):  # noqa: F811
    messy = lib / "01_zoe_example-side_street_(club_mix)_320.mp3"
    shutil.copy(songs[".mp3"], messy)
    before = tree(lib)
    cm.clean_names(lib, dry_run=True)
    assert tree(lib) == before
    cm.main(["--clean-names", "--library", str(lib)])
    clean = lib / "Zoe Example - Side Street (Club Mix).mp3"
    assert clean.is_file() and not cm.open_media(clean).genre and not cm.read_serato_cues(clean)
    undo()
    assert tree(lib) == before
