"""CrateMate: smart music file organizer for DJs.

The work is split over modules, but `import cratemate` still offers every name in
one place. Setting a name here (`cratemate.X = value`) sets it in each module that
uses it, so settings such as an API key change everywhere at once."""

import importlib
import sys
import types

_MODULES = ("safety", "core", "media", "names", "jobs", "undo", "undo_alone", "db", "genres", "moods", "evidence", "taggers", "waterfall", "audio_quality", "loudness", "importer", "dj_export",
            "serato_db", "crates", "crate_manager", "crate_command", "tracksense", "exports", "djay", "playlists", "assistant",
            "checks", "drops", "healing", "pipeline", "caretaker", "player", "sets", "support", "cli")


class _Package(types.ModuleType):
    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        if not name.startswith("__") and name not in _MODULES:
            for m in self.__dict__.get("_loaded", ()):
                if name in vars(m):
                    setattr(m, name, value)


# Used as cratemate.dsp.x and cratemate.structure.x; their names aren't shared.
_PLAIN = ("dsp", "neural", "structure")

for _m in (*_PLAIN, *_MODULES):  # importlib.reload(cratemate) starts every module afresh
    sys.modules.pop(f"{__name__}.{_m}", None)
_loaded = [importlib.import_module(f"{__name__}.{_m}") for _m in _MODULES]
for _m in _loaded:
    if hasattr(_m, "_link"):
        _m._link()
for _m in reversed(_loaded):
    globals().update({k: v for k, v in vars(_m).items()
                      if not k.startswith("__") and k not in (*_MODULES, *_PLAIN) and k != "_link"})
sys.modules[__name__].__class__ = _Package
