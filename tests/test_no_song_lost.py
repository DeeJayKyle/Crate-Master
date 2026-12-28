"""Undo, clean-up and duplicates must never cost a song, or mix up its versions."""

import json
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cratemate as cm  # noqa: E402
from test_autopilot import offline  # noqa: E402,F401
from test_loudness import names  # noqa: E402
from test_tracksense import club_ts, config, lib, songs  # noqa: E402,F401


@pytest.fixture
def pool(tmp_path, songs):  # noqa: F811
    """What a record pool sends: three versions of one song."""
    d = tmp_path / "Downloads"
    d.mkdir()
    for v in ("Clean", "Dirty", "Intro Clean"):
        f = d / f"Kato - Night ({v}).mp3"
        shutil.copy(songs[".mp3"], f)
        with open(f, "ab") as h:  # another sound each time
            h.write(v.encode() * 400)
    return d


def ours(d):
    return {n for n in names(d) if n.startswith("Kato")}


VERSIONS = {f"Kato - Night ({v}).mp3" for v in ("Clean", "Dirty", "Intro Clean")}


def test_versions_keep_their_names(pool, lib, offline):  # noqa: F811
    cm.process_folder(pool, lib)
    assert ours(lib) == VERSIONS
    assert cm.open_media(lib / "Kato - Night (Dirty).mp3").title == "Night (Dirty)"
    cm.clean_names(lib)
    assert ours(lib) == VERSIONS


def test_versions_keep_their_names_in_autopilot(pool, lib, offline):  # noqa: F811
    cm.run_autopilot([str(pool)])
    assert ours(lib) == VERSIONS


@pytest.mark.parametrize("name, want", [
    ("Song", ""), ("Song (Intro) [Dirty]", "Intro Dirty"), ("Song (Intro - Clean)", "Intro Clean"),
    ("Song [Promo] (Official Video)", ""), ("Clean Bandit - Rather Be", ""), ("Song (Quick Hit)", "Quick Hit"),
])
def test_version_label(name, want):
    assert cm.names.version_label(name) == want


def test_the_same_version_is_searched_as_before():
    from cratemate.waterfall import named_mix
    assert named_mix("Extended Mix, Dirty") == named_mix("Intro Clean") == ""
    assert named_mix("Skrillex Remix, Dirty") == "Skrillex Remix"


@pytest.mark.parametrize("alone", [False, True])
def test_undo_never_deletes_the_only_copy(pool, lib, offline, alone):  # noqa: F811
    cm.process_folder(pool, lib)
    if alone:  # a later step, so that this one is undone by itself
        cm.edit_tags({str(lib / "Kato - Night (Clean).mp3"): {"genre": "House"}}, operation="Edit")
    sound = (pool / "Kato - Night (Dirty).mp3").stat().st_size
    (pool / "Kato - Night (Dirty).mp3").unlink()
    cm.undo_last_operation(yes=True, step=cm._load_history()[0]["id"])
    assert not ours(lib)
    left = [f for f in (lib / cm.TRASH_DIRNAME).rglob("*.mp3")]
    assert [f.name for f in left] == ["Kato - Night (Dirty).mp3"] and left[0].stat().st_size >= sound


def test_a_failed_undo_can_be_tried_again(lib, songs, tmp_path):  # noqa: F811
    a, b = lib / "A - One.mp3", lib / "B - Two.mp3"
    for f in (a, b):
        shutil.copy(songs[".mp3"], f)
    cm.edit_tags({str(a): {"genre": "House"}, str(b): {"genre": "House"}}, operation="Edit")
    away = tmp_path / "unplugged.mp3"
    b.rename(away)
    cm.undo_last_operation(yes=True)
    [left] = cm._load_history()
    assert left["failed"] == 1 and [Path(x["path"]).name for x in left["actions"]] == [b.name]
    assert cm.open_media(a).genre != "House"
    away.rename(b)
    cm.undo_last_operation(yes=True)
    assert cm._load_history() == [] and cm.open_media(b).genre != "House"


def test_a_step_that_cannot_be_undone_can_be_forgotten(lib, songs):  # noqa: F811
    f = lib / "A - One.mp3"
    shutil.copy(songs[".mp3"], f)
    cm.edit_tags({str(f): {"genre": "House"}}, operation="Edit")
    step = cm._load_history()[0]["id"]
    assert not cm.undo.forget_step(step)  # it still works
    f.unlink()
    cm.undo_last_operation(yes=True)
    assert cm.undo.forget_step(step) and not cm._load_history()


def test_history_is_long(lib):  # noqa: F811
    for i in range(60):
        cm._save_undo(f"Step {i}", [{"type": "tags", "path": "x", "tags": {}}])
    assert len(cm._load_history()) == 60
    for i in range(25):  # big steps push the old ones out, but 20 always stay
        cm._save_undo(f"Big {i}", [{"type": "tags", "path": "x", "tags": {}}] * 5000)
    assert len(json.loads(cm.undo.UNDO_FILE.read_text())["history"]) == cm.undo.UNDO_ALWAYS
