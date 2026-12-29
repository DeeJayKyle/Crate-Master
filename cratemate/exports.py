"""Cues, beatgrids and playlists for rekordbox (XML) and Traktor (NML)."""

import re
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

from .core import C_DIM, C_GREEN, C_RESET, VERSION, _many, _report, get_library_dir
from .db import _TRACK_SELECT, _db, _track_dict
from .dj_export import _write_atomic, read_serato_cues
from .tracksense import _tracksense_cached, generate_magic_cues, build_sections

EXPORT_KINDS = {"rekordbox": "rekordbox.xml", "traktor": "traktor.nml"}
_KIND_NAMES = {".mp3": "MP3 File", ".flac": "FLAC File", ".wav": "WAV File", ".aiff": "AIFF File",
               ".aif": "AIFF File", ".m4a": "M4A File", ".ogg": "OGG File"}


def _ready(t: dict) -> dict | None:
    """A database row with its cues and grid; None when it was never analysed."""
    path = Path(t["path"])
    if not path.is_file():
        return None
    try:
        ts = _tracksense_cached(path)[1]
        cues = read_serato_cues(path)   # as they are now, with the user's changes
    except Exception:  # noqa: BLE001 — odd tags: leave the track out, not the export
        return None
    if ts:
        track = build_sections(ts)
        cues = cues or generate_magic_cues(track)
        # The tempo is Serato's; the first downbeat says where its grid starts.
        grid = (track["downbeats"][0], float(t["bpm"])) if ts["steady"] and t.get("bpm") else None
        energy = track["peak_energy"]
    elif cues:
        grid, energy = None, t.get("energy")
    else:
        return None
    return {**t, "file": path, "cues": cues, "grid": grid, "energy": energy, "camelot": t.get("camelot") or ""}


def _clean(text) -> str:
    """Characters XML 1.0 can't hold break the whole file: drop them."""
    return re.sub(r"[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]", "", str(text or ""))


def rekordbox_xml(tracks: list[dict], playlists: dict[str, list[dict]]) -> bytes:
    root = ET.Element("DJ_PLAYLISTS", Version="1.0.0")
    ET.SubElement(root, "PRODUCT", Name="CrateMate", Version=VERSION.lstrip("v"), Company="CrateMate")
    coll = ET.SubElement(root, "COLLECTION", Entries=str(len(tracks)))
    ids = {}
    for i, t in enumerate(tracks, 1):
        ids[t["path"]] = str(i)
        where = "file://localhost/" + urllib.parse.quote(t["file"].as_posix().lstrip("/"),
                                                         safe="/:()!$&'*+,;=@~")
        e = ET.SubElement(
            coll, "TRACK", TrackID=str(i), Name=_clean(t["title"] or t["file"].stem),
            Artist=_clean(t["artist"]), Album=_clean(t["album"]), Genre=_clean(t["genre"]),
            Kind=_KIND_NAMES.get(t["file"].suffix.lower(), "Unknown"), Size=str(t["size"] or 0),
            TotalTime=str(round(t["duration"] or 0)), Year=str(t["year"] or 0),
            AverageBpm=f"{t['bpm'] or 0:.2f}", BitRate=str(t["bitrate"] or 0),
            Tonality=t["camelot"], Comments=_clean(t["comment"]), Location=where)
        if t["grid"]:
            ET.SubElement(e, "TEMPO", Inizio=f"{t['grid'][0]:.3f}", Bpm=f"{t['grid'][1]:.2f}",
                          Metro="4/4", Battito="1")
        for c in t["cues"]:
            rgb = [str(int(c["color"][k:k + 2], 16)) for k in (1, 3, 5)]
            ET.SubElement(e, "POSITION_MARK", Name=_clean(c["name"]), Type="0",
                          Start=f"{c['sec']:.3f}", Num=str(c["slot"] - 1), Red=rgb[0],
                          Green=rgb[1], Blue=rgb[2])
    lists = ET.SubElement(root, "PLAYLISTS")
    top = ET.SubElement(lists, "NODE", Type="0", Name="ROOT", Count="1")
    folder = ET.SubElement(top, "NODE", Type="0", Name="CrateMate", Count=str(len(playlists)))
    for name, members in playlists.items():
        node = ET.SubElement(folder, "NODE", Name=_clean(name), Type="1", KeyType="0",
                             Entries=str(len(members)))
        for t in members:
            ET.SubElement(node, "TRACK", Key=ids[t["path"]])
    ET.indent(root)
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)


def _traktor_place(f: Path) -> tuple[str, str, str]:
    """(volume, dir, file) in Traktor's spelling: "C:", "/:Music/:House/:"."""
    parts = [p.replace(":", "//") for p in f.parts[1:-1]]
    return f.drive or "", "/:" + "".join(f"{p}/:" for p in parts), f.name.replace(":", "//")


def traktor_nml(tracks: list[dict], playlists: dict[str, list[dict]]) -> bytes:
    root = ET.Element("NML", VERSION="19")
    ET.SubElement(root, "HEAD", COMPANY="www.native-instruments.com", PROGRAM="Traktor")
    coll = ET.SubElement(root, "COLLECTION", ENTRIES=str(len(tracks)))
    for t in tracks:
        e = ET.SubElement(coll, "ENTRY", TITLE=_clean(t["title"] or t["file"].stem),
                          ARTIST=_clean(t["artist"]))
        volume, folder, name = _traktor_place(t["file"])
        ET.SubElement(e, "LOCATION", DIR=folder, FILE=name, VOLUME=volume, VOLUMEID=volume)
        if t["album"]:
            ET.SubElement(e, "ALBUM", TITLE=_clean(t["album"]))
        info = {"BITRATE": str((t["bitrate"] or 0) * 1000), "GENRE": _clean(t["genre"]),
                "COMMENT": _clean(t["comment"]), "KEY": t["camelot"],
                "PLAYTIME": str(round(t["duration"] or 0))}
        if t["year"]:
            info["RELEASE_DATE"] = f"{t['year']}/1/1"
        ET.SubElement(e, "INFO", info)
        if t["bpm"]:
            ET.SubElement(e, "TEMPO", BPM=f"{t['bpm']:.6f}", BPM_QUALITY="100.000000")

        def cue(name, kind, sec, pad, e=e):
            ET.SubElement(e, "CUE_V2", NAME=_clean(name), DISPL_ORDER="0", TYPE=str(kind),
                          START=f"{sec * 1000:.6f}", LEN="0.000000", REPEATS="-1",
                          HOTCUE=str(pad))
        if t["grid"]:
            cue("AutoGrid", 4, t["grid"][0], -1)
        for c in t["cues"]:
            cue(c["name"], 0, c["sec"], c["slot"] - 1)
    ET.SubElement(root, "SETS", ENTRIES="0")
    lists = ET.SubElement(root, "PLAYLISTS")
    top = ET.SubElement(lists, "NODE", TYPE="FOLDER", NAME="$ROOT")
    subs = ET.SubElement(top, "SUBNODES", COUNT=str(len(playlists)))
    for i, (name, members) in enumerate(playlists.items()):
        node = ET.SubElement(subs, "NODE", TYPE="PLAYLIST", NAME=_clean(f"CrateMate {name}"))
        pl = ET.SubElement(node, "PLAYLIST", ENTRIES=str(len(members)), TYPE="LIST",
                           UUID=f"{i:032x}")
        for t in members:
            volume, folder, file = _traktor_place(t["file"])
            entry = ET.SubElement(pl, "ENTRY")
            ET.SubElement(entry, "PRIMARYKEY", TYPE="TRACK", KEY=volume + folder + file)
    ET.indent(root)
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)


def export_dj_software(kinds: list[str], out_dir: str | Path | None = None,
                       dry_run: bool = False) -> list[dict]:
    """Write rekordbox and/or Traktor files with every analysed track of the
    library: cues, beatgrid, tags, and playlists by energy in playing order."""
    from .crates import _energy_tier, set_flow
    if not kinds:
        raise ValueError("Choose rekordbox or Traktor first.")
    unknown = set(kinds) - EXPORT_KINDS.keys()
    if unknown:
        raise ValueError(f"Can't export for {', '.join(sorted(unknown))}")
    with _db() as con:
        rows = [_track_dict(r) for r in con.execute(
            f"SELECT * FROM ({_TRACK_SELECT}) WHERE missing=0 ORDER BY artist, title")]
    tracks = [t for r in rows if (t := _ready(r))]
    playlists: dict[str, list[dict]] = {}
    for t in tracks:
        if t["energy"]:
            playlists.setdefault(f"Energy {_energy_tier(t['energy'])}", []).append(t)
    playlists = {k: set_flow(playlists[k]) for k in sorted(playlists)}
    folder = Path(out_dir) if out_dir else get_library_dir() / "_CrateMate"
    done = []
    for kind in kinds:
        path = folder / EXPORT_KINDS[kind]
        data = (rekordbox_xml if kind == "rekordbox" else traktor_nml)(tracks, playlists)
        if not dry_run:
            folder.mkdir(parents=True, exist_ok=True)
            _write_atomic(path, data)
        done.append({"kind": kind, "path": str(path), "tracks": len(tracks)})
        print(f"  {C_GREEN}{path.name}{C_RESET}: {_many(len(tracks), 'song')}  {C_DIM}{path}{C_RESET}")
    _report("dj_exports", dry_run=dry_run, files=done)
    return done
