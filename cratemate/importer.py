"""Importing, fixing, renaming, converting and removing duplicates."""

import dataclasses
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from .core import (
    _many,
    C_DIM, C_GREEN, C_RED, C_RESET, C_YELLOW, FORMAT_RANK,
    GEMINI_API_KEY, TRASH_DIRNAME, UNSORTED_GENRE, _DEDUP_FEAT, _DEDUP_MIX, _DEDUP_NORM,
    _DEDUP_SEP, _SUBPROCESS_FLAGS, _confirm, _end_progress, _hold, _is_within, _library_filename, _path_key, _report,
    _safe_rename, _same_name, _start_progress, check_ffmpeg, ffmpeg_install_hint,
    find_audio_files, no_genre, parse_library_filename,
)
from .media import MUSIC_EXTENSIONS, VIDEO_EXTENSIONS, _probe, _run, open_media
from .names import parse_filename, smart_title
from .evidence import keep_what_fits, note_doubts
from .undo import _fmt_size, _new_trash_session, UndoLog, _save_undo, move_to_trash, tag_snapshot
from .db import _music_files, save_catalog_cache
from .audio_quality import _check_numpy
from .loudness import (
    OTHER_SOUND, SAME_SOUND, audio_fingerprint, quality_rank, quality_text, sound_groups, sound_similarity,
    version_words,
)
from .moods import MOODS
from .taggers import gemini_fix_names
from .waterfall import LookupAhead, named_mix, report_source_stats, reset_source_stats

# ── IMPORT STATISTICS ──────────────────────────────────────────────────────

@dataclasses.dataclass
class ImportStats:
    """Tracks statistics during an import operation."""
    total_files: int = 0
    imported: int = 0
    skipped_existing: int = 0
    skipped_parse_fail: int = 0
    skipped_other: int = 0
    genres: dict = dataclasses.field(default_factory=dict)
    errors: int = 0
    total_bytes_copied: int = 0
    start_time: float = 0.0


def print_import_summary(stats: ImportStats) -> None:
    """Print a formatted summary of the import operation."""
    elapsed = time.time() - stats.start_time
    mins, secs = divmod(int(elapsed), 60)

    print("\n── Import Summary ─────────────────────────────────")
    print(f"  Files scanned:      {stats.total_files}")
    print(f"  Imported:           {stats.imported}")
    if stats.skipped_existing:
        print(f"  Skipped (exists):   {stats.skipped_existing}")
    if stats.skipped_parse_fail:
        print(f"  Skipped (no parse): {stats.skipped_parse_fail}")
    if stats.skipped_other:
        print(f"  Skipped (other):    {stats.skipped_other}")
    if stats.errors:
        print(f"  Errors:             {stats.errors}")

    print()
    if stats.genres:
        top = sorted(stats.genres.items(), key=lambda x: -x[1])[:5]
        genre_str = ", ".join(f"{g} ({c})" for g, c in top)
        print(f"  Top genres: {genre_str}")

    if stats.total_bytes_copied > 0:
        size_mb = stats.total_bytes_copied / (1024 * 1024)
        if size_mb >= 1024:
            print(f"  Total copied:       {size_mb / 1024:.1f} GB")
        else:
            print(f"  Total copied:       {size_mb:.0f} MB")

    print(f"  Duration:           {mins}m {secs:02d}s")
    print("───────────────────────────────────────────────────")


# ── MAIN PROCESSING ────────────────────────────────────────────────────────

def process_file(filepath: str | Path, library_dir: Path, dry_run: bool = False,
                  gemini_names: dict | None = None, source_folder: Path | None = None,
                  stats: ImportStats | None = None,
                  convert_flac: bool = False, ahead: LookupAhead | None = None) -> Path | None:
    """Process a single music file: parse, tag, copy.

    Returns the path of the new library file, or None if nothing was copied."""
    filepath = Path(filepath)
    ext = filepath.suffix.lower()

    if ext not in MUSIC_EXTENSIONS:
        return None

    print(f"\n  {filepath.name}")

    # ── 1. Parse filename (Gemini or regex) ─────────────────────────────────
    existing_artist = ""
    try:
        mf_read = open_media(filepath)
        existing_artist = (mf_read.artist or "").strip()
    except Exception:
        pass

    if gemini_names and str(filepath) in gemini_names:
        artist, title, mix = gemini_names[str(filepath)]
        print(f"    Online:  {artist} — {title}" + (f" ({mix})" if mix else ""))
    else:
        artist, title, mix = parse_filename(filepath)

    if not artist and existing_artist:
        artist = existing_artist
        print(f"    Artist from tags: {artist}")

    print(f"    Parsed:  {artist} — {title}" + (f" ({mix})" if mix else ""))

    if not title:
        print("    Skipping: couldn't parse title")
        if stats:
            stats.skipped_parse_fail += 1
        _report("import_file", file=filepath.name, status="unparsed")
        return None

    # Quick check before any online lookups: if the file is already in the
    # library under its parsed name, skip it without spending API calls.
    # (Names corrected by the catalog are still caught by the check after lookup.)
    early_dir = (library_dir / filepath.parent.relative_to(source_folder)
                 if source_folder else library_dir)
    early_name = _library_filename(artist, title, mix, ext)
    candidates = [early_dir / early_name]
    if convert_flac and ext == ".flac":
        candidates.append((early_dir / early_name).with_suffix(".mp3"))
    if any(c.exists() for c in candidates):
        print("    Already exists — skipping")
        if stats:
            stats.skipped_existing += 1
        _report("import_file", file=filepath.name, status="exists",
                artist=artist, title=title, mix=mix)
        return None

    # ── 2. Tags: genre, year and mood come from the sources, and nothing else.
    genre = UNSORTED_GENRE
    year = None
    mood = ""

    def _log_source(name, found):
        if found:
            names = (f"{found['canonical_artist']} — {found['canonical_title']}"
                     if found.get("canonical_title") else "match (from an upload: genre only)")
            got = ", ".join(x for x in (found.get("genre"), found.get("year")) if x)
            print(f"    {name}:  {names}" + (f"  [{got}]" if got else "")
                  + f"  {C_DIM}(conf {found['confidence']:.0%}){C_RESET}")
        else:
            print(f"    {name}:  no match")

    match = (ahead.get(filepath, artist, title, mix, _log_source) if ahead
             else LookupAhead._look(filepath, artist, title, mix, _log_source))
    sources = dict(match["from"]) if match else {}
    if match:
        got = match["from"]
        print(f"    Tagged by {got['names']}")
        year = match.get("year") or None
        if year:
            print(f"    Year:    {year}  {C_DIM}({got['year']}){C_RESET}")
        if match.get("genre"):
            genre = match["genre"]
            print(f"    Genre:   {genre}  {C_DIM}({got['genre']}){C_RESET}")
        mood = match["mood"] if match.get("mood") in MOODS else ""

    # ── 5. Build destination path ────────────────────────────────────────────
    if source_folder:
        rel_parent = filepath.parent.relative_to(source_folder)
        dest_dir = library_dir / rel_parent
    else:
        dest_dir = library_dir
    dest_name = _library_filename(artist, title, mix, ext, dest_dir)

    dest_path = dest_dir / dest_name

    if dest_dir != library_dir:
        print(f"    -> {rel_parent / dest_name}")
    else:
        print(f"    -> {dest_name}")

    # When converting, the file that ends up in the library is the .mp3 —
    # check for it too, or every re-import would copy the FLAC again.
    final_path = (dest_path.with_suffix(".mp3")
                  if convert_flac and ext == ".flac" else dest_path)

    if dry_run:
        print("    (dry run — not copying)")
        if stats:
            stats.imported += 1
            stats.genres[genre] = stats.genres.get(genre, 0) + 1
        _report("import_file", file=filepath.name, status="preview",
                artist=artist, title=title, mix=mix, genre=genre,
                dest=str(final_path), sources=sources, year=year or "")
        return None

    # ── 6. Copy file (never touch original) ─────────────────────────────────
    if dest_path.exists() or final_path.exists():
        print("    Already exists — skipping")
        if stats:
            stats.skipped_existing += 1
        _report("import_file", file=filepath.name, status="exists",
                artist=artist, title=title, mix=mix)
        return None
    dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(filepath, dest_path)
    if stats:
        stats.imported += 1
        stats.total_bytes_copied += filepath.stat().st_size
        stats.genres[genre] = stats.genres.get(genre, 0) + 1

    # 6b. Convert FLAC to MP3 in-place if requested
    if convert_flac and ext == ".flac":
        mp3_dest = final_path
        print(f"    Converting to 320kbps MP3...", end="", flush=True)
        flac_size = dest_path.stat().st_size
        if convert_flac_to_mp3(dest_path, mp3_dest):
            mp3_size = mp3_dest.stat().st_size
            print(f"  {C_DIM}[{flac_size//(1024*1024)}MB → {mp3_size//(1024*1024)}MB]{C_RESET}")
            dest_path.unlink()
            dest_path = mp3_dest
        else:
            print(f"  {C_RED}failed — keeping FLAC{C_RESET}")

    # ── 7. Write all tags to the copy ───────────────────────────────────────
    # Artist, title and mix come from the file name.
    try:
        mf = open_media(dest_path)
        if artist:
            mf.artist = artist
        mf.title = title + (f" ({mix})" if mix else "")
        mf.genre = genre
        if mood:
            mf.mood = mood
        if year:
            try:
                mf.year = int(year)
            except (ValueError, TypeError):
                pass
        if match and mf.year and not no_genre(genre) and not match.get("later") and not match.get("unsure"):
            mf.cratemate = time.strftime("Tagged %Y-%m-%d")
        mf.save()
    except Exception as e:
        print(f"    Warning: couldn't write tags: {e}")
        if stats:
            stats.errors += 1
    note_doubts(dest_path, match)
    note_unfinished(dest_path, match)
    _report("import_file", file=filepath.name, status="imported",
            artist=artist, title=title, mix=mix, genre=genre,
            dest=str(dest_path), sources=sources, year=year or "")
    return dest_path


def process_folder(folder: str | Path, library_dir: Path, dry_run: bool = False,
                    use_gemini: bool = False, convert_flac: bool = False,
                    files: list[Path] | None = None) -> None:
    """Process all music files in a folder (recursive), or only ``files`` of it."""
    folder = Path(folder).resolve()
    library_dir = Path(library_dir).resolve()
    files = _music_files(folder) if files is None else [Path(f).resolve() for f in files]

    # Never re-import the library into itself (e.g. importing ~/Music when
    # the library is ~/Music/DJ_Library).
    if _is_within(library_dir, folder):
        before = len(files)
        files = [f for f in files if not _is_within(f, library_dir)]
        if before != len(files):
            print(f"Skipping {_many(before - len(files), 'file')} already in the library")

    if not files:
        print(f"No music files found in {folder}")
        return

    print(f"Found {_many(len(files), 'music file')} in {folder}")
    if dry_run:
        print("DRY RUN — no files will be copied or modified\n")

    # Run Gemini AI name fixing before processing (better names = better matches online)
    gemini_names = {}
    if use_gemini:
        print("\n── Fixing names online ──")
        gemini_names = gemini_fix_names([str(f) for f in files])
        print(f"  Fixed {len(gemini_names)}/{len(files)} filenames\n")

    stats = ImportStats(total_files=len(files), start_time=time.time())
    reset_source_stats()
    progress = _start_progress(len(files), "Importing")

    def _upcoming(f: Path):
        """The names process_file will search for, or None if f is already
        in the library (no lookup is spent on it)."""
        if gemini_names and str(f) in gemini_names:
            a, t, m = gemini_names[str(f)]
        else:
            a, t, m = parse_filename(f)
        if not t:
            return None
        dest_dir = library_dir / f.parent.relative_to(folder)
        name = _library_filename(a, t, m, f.suffix.lower())
        if (dest_dir / name).exists() or (dest_dir / name).with_suffix(".mp3").exists():
            return None
        return a, t, m

    undo_actions: list[dict] = UndoLog("Import")
    ahead = LookupAhead(files, _upcoming)
    try:
        for i, f in enumerate(files, 1):
            progress.update(i - 1, f"Importing {f.name[:40]}")
            try:
                dest = process_file(f, library_dir, dry_run, gemini_names,
                                    source_folder=folder, stats=stats,
                                    convert_flac=convert_flac, ahead=ahead)
                if dest:
                    undo_actions.append({"type": "copy", "src": str(f), "dest": str(dest), "library": str(library_dir)})
            except OSError as e:
                # One bad file (permissions, path too long, disk full...) must
                # not abort the whole import.
                print(f"    {C_RED}Error: {e}{C_RESET}")
                stats.errors += 1
                _report("import_file", file=f.name, status="error", error=str(e))
            progress.update(i)
    finally:
        ahead.close()
        _end_progress(progress)
        if not dry_run:
            _save_undo("Import", undo_actions)
    print_import_summary(stats)
    report_source_stats()
    _report("import_summary", total=stats.total_files, imported=stats.imported,
            existing=stats.skipped_existing, unparsed=stats.skipped_parse_fail,
            errors=stats.errors, bytes=stats.total_bytes_copied,
            genres=dict(stats.genres), dry_run=dry_run)
    if undo_actions:
        print(f"  {C_DIM}Undo with 'u' in the menu or --undo (removes the imported copies){C_RESET}")
    print(f"Library: {library_dir}")


def library_names(filepath: str | Path) -> tuple[str, str, str]:
    """Artist, title and mix of a library file; "" for an unknown artist."""
    f = Path(filepath)  # the number of a second copy, "Song (2).mp3", is no mix
    artist, title, mix = parse_library_filename(f.with_name(_COPY_NUMBER.sub("", f.stem) + f.suffix))
    return "" if artist.lower() == "unknown artist" else artist, title, mix


def _plan_match(filepath: Path, names: tuple[str, str, str], match: dict, dry_run: bool,
                sync: bool = False, fill: bool = False, ours: dict | None = None, done: bool = False) -> tuple[str, dict]:
    """What to write into one file: genre, year and mood as found, and empty artist and title
    tags from its name. ``sync``: those must follow ``names`` in any case; ``fill``: what the
    file says already stays, except ``ours``, a guess CrateMate made before; ``done``: it was tagged
    earlier. Returns (status, {field: value}); the status is "update", "good", "none", "done" or "failed".
    A song that has all its tags now gets CrateMate's mark with them."""
    artist, title, mix = names
    try:
        mf = open_media(filepath)
    except Exception as e:  # noqa: BLE001
        print(f"    Error reading file: {e}")
        return "failed", {}
    genre_now = "" if no_genre(mf.genre) else mf.genre.strip()
    sure = bool(match) and not match.get("later") and not match.get("unsure")
    if fill and match:
        if genre_now not in ("", (ours or {}).get("genre")):
            match["genre"] = ""
        if mf.year and str(mf.year) != (ours or {}).get("year"):
            match["year"] = ""
    keep_what_fits(filepath, mf, match, ours)
    full_title = title + (f" ({mix})" if mix else "")
    if match.get("from"):
        print(f"    Tagged by {match['from']['names']}  "
              f"{C_DIM}(conf {match['confidence']:.0%}){C_RESET}")
    changes: dict = {}
    if artist and (sync or not (mf.artist or "").strip()):
        changes["artist"] = artist
    if title and artist and (sync or not (mf.title or "").strip()):
        changes["title"] = full_title
    if str(match.get("year") or "").isdigit():
        changes["year"] = int(match["year"])
    if match.get("genre"):
        changes["genre"] = match["genre"]
    if match.get("mood") in MOODS and (mf.mood or "") in ("", *MOODS):  # not one another program wrote
        changes["mood"] = match["mood"]
    mark = {}
    if sure and not mf.cratemate and (changes.get("genre") or genre_now) and (changes.get("year") or mf.year):
        mark = {"cratemate": time.strftime("Tagged %Y-%m-%d")}
    if not changes and not mark:
        print("    Tagged by CrateMate before" if done else "    No match found — skipping")
        return "done" if done else "none", {}
    old = {f: getattr(mf, f, None) for f in changes}
    changes = {f: v for f, v in changes.items() if (old[f] or "") != v}
    if not changes:
        print("    Tagged by CrateMate before" if done else "    Tags already good")
        return "done" if done else "good", mark
    got = match.get("from") or {}
    for f, v in changes.items():
        print(f"    {f}: {old[f] or '(empty)'} → {v}")
    _report("tag_change", file=filepath.name, path=str(filepath), dry_run=dry_run,
            changes=[{"field": f, "old": "" if old[f] is None else str(old[f]), "new": str(v), "source": got.get(f, "")}
                     for f, v in changes.items()])
    return "update", {**changes, **mark}


TAG_STAGE, CUE_STAGE = "Tagging", "Auto-cue"  # Autopilot's names for the two things one save holds


def fix_tags(library_dir: str | Path, dry_run: bool = False, files: list[Path] | None = None,
             names: dict | None = None, sync=(), fill: bool = False, cues=None, ours: dict | None = None, done=()) -> dict:
    """Update genre, year and mood from the tag sources, and nothing else.

    The sources are asked in the background for all files at once (see waterfall.py). Empty
    artist and title tags are filled in from the file name.

    ``files``: only these; ``names`` ({path: (artist, title, mix)}) when they
    are known better than by file name; ``sync``: paths whose artist and title
    tags must follow the name; ``fill``: only what is empty; ``ours``: {path: {field: value}},
    guesses of an earlier run that may be replaced; ``cues``: a CueWriter, which listens to each
    file meanwhile: then its tags, cues and comment are written together, in one save, and can
    be undone apart; ``done``: paths that were tagged before and aren't looked up again.
    Returns {path: match}.
    """
    reset_source_stats()
    library_dir = Path(library_dir)
    files = _music_files(library_dir) if files is None else list(files)
    names = names or {}

    if not files:
        print(f"No music files found in {library_dir}")
        return {}

    print(f"Found {_many(len(files), 'file')} in {library_dir}")
    if dry_run:
        print("DRY RUN — no files will be modified\n")

    def who(f: Path) -> tuple[str, str, str]:
        artist, title, mix = names.get(str(f)) or library_names(f)
        # Normalize an all-lower/all-upper mix to title case (matches the import
        # parser); mixed-case mixes like "TMU Extended Mix" are left untouched.
        if mix and (mix == mix.lower() or mix == mix.upper()):
            mix = smart_title(mix)
        return artist, title, mix

    counts = {"updated": 0, "good": 0, "none": 0, "failed": 0, "done": 0}
    undo_actions: list[dict] = UndoLog("Fix tags", TAG_STAGE if cues else "")
    cue_actions: list[dict] = UndoLog("Auto-cue & energy", CUE_STAGE if cues else "")
    found: dict[str, dict | None] = {}

    progress = _start_progress(len(files), "Tagging and auto-cue" if cues else "Fixing tags")
    ahead = LookupAhead([f for f in files if str(f) not in done], who)
    try:
        for i, filepath in enumerate(files, 1):
            progress.set_message(f"{'Listening to' if cues else 'Fixing'} {filepath.name[:40]}")
            print(f"\n  {filepath.name}")
            heard = cues.hear(files, i - 1, lambda stage: progress.set_message(stage)) if cues else None  # noqa: B023, PLW0108
            before = str(filepath) in done
            match = {} if before else dict(ahead.get(filepath, *who(filepath)) or {})
            if match.get("doubts"):
                match["doubts"] = dict(match["doubts"])
            found[str(filepath)] = match or None
            status, changes = _plan_match(filepath, who(filepath), match, dry_run, str(filepath) in sync, fill,
                                          (ours or {}).get(str(filepath)), before)
            if heard and cues.write(filepath, heard, cue_actions, changes, undo_actions):
                pass  # tags, cues and comment, in one save
            elif changes and not dry_run:  # nothing heard, or its cues can't be written: the tags still can
                try:
                    action = save_track(filepath, changes)[1]
                    if action:
                        undo_actions.append(action)
                except Exception as e:  # noqa: BLE001 — e.g. the file is open in Serato
                    print(f"    Warning: couldn't write tags: {e}")
                    status = "failed"
            if not dry_run and status != "failed" and not before:
                note_doubts(filepath, match)
            counts["updated" if status == "update" else status] += 1
            progress.update(i)
            if i % 25 == 0:
                save_catalog_cache()  # hours of work: never lose it to a crash
    finally:
        ahead.close()
        _end_progress(progress)
        save_catalog_cache()
        if not dry_run:
            _save_undo("Fix tags", undo_actions)
            _save_undo("Auto-cue & energy", cue_actions)
    report_source_stats()
    print(f"\nDone! {'Would update' if dry_run else 'Updated'} {_many(counts['updated'], 'file')}, "
          f"skipped {counts['none'] + counts['failed']}"
          f"{', ' + str(counts['done']) + ' tagged before' if counts['done'] else ''}. Library: {library_dir}")
    return found


def _dedup_remix_key(mix: str) -> str:
    """Normalised identity of a named remix/edit, or "" for generic versions.

    'Original Mix', 'Extended', 'Radio Edit', 'Club Mix' → '' (same track);
    'Skrillex Remix', 'Bob Sinclar Edit' → 'skrillex remix' / 'bob sinclar edit'.
    """
    if not mix:
        return ""
    rest = re.sub(r"\b(original|extended|club|radio|edit|mix|version|cut|"
                  r"short|long|remaster(ed)?|\d+)\b", "", mix, flags=re.IGNORECASE)
    rest = re.sub(r"\s+", " ", _DEDUP_NORM.sub("", rest.lower())).strip()
    if not rest:
        return ""
    return re.sub(r"\s+", " ", _DEDUP_NORM.sub("", mix.lower())).strip()


_COPY_NUMBER = re.compile(r" \((\d)\)$")


def _show_path(f: Path, library_dir: Path) -> str:
    try:
        return str(Path(f).relative_to(library_dir))
    except ValueError:
        return str(f)  # tracks of a crate can live anywhere


EDIT_SECONDS = 15  # a radio edit and an extended mix differ by more, two rips of one by less


def _length(f: Path) -> float:
    try:
        return open_media(f).length or 0
    except Exception:  # noqa: BLE001 — unreadable: not known
        return 0


def same_length(a: Path, b: Path) -> bool:
    """Not clearly a shorter or longer edit of the same song."""
    x, y = _length(a), _length(b)
    return not x or not y or abs(x - y) <= EDIT_SECONDS


def _worth_hearing(files: list[Path], only: set[Path]) -> list[Path]:
    """``only``, and the files about as long as one of them: nothing else can
    be the same recording."""
    from .db import _db
    with _db() as con:
        length = dict(con.execute("SELECT path, duration FROM tracks WHERE duration>0").fetchall())
    mine = []
    for f in only:
        try:
            mine.append(open_media(f).length or 0)
        except Exception:  # noqa: BLE001 — unreadable: compared by name only
            pass
    near = {round(x) + d for x in mine for d in range(-5, 6)}
    return [f for f in files if f in only or str(f) not in length or round(length[str(f)]) in near]


def remove_duplicates(library_dir: str | Path, dry_run: bool = False, only: list[Path] | None = None,
                      sound: bool = True, keep=(), stay=()) -> dict[str, str]:
    """Find and remove duplicate tracks, keeping the highest-quality version.

    Duplicates are found in two passes:
    1. Canonical key match — strips mix/feat annotations, normalises collab
       separators, then groups files with identical (artist, title) keys.
    2. Fuzzy second pass — clusters remaining files with SequenceMatcher
       similarity ≥ 0.92 on their canonical (artist + title) string.

    3. By sound (a fingerprint of the spectrum) — the same recording under
       other names is found too, and files that only share a name but hold
       another recording are left alone.

    The file that really sounds best is kept: a true 320 kbps MP3 beats a FLAC
    made from a 128 kbps one. Then FLAC > AIFF/WAV > M4A > MP3 > OGG, files in
    genre folders over loose ones, and the largest.

    ``only``: look just for duplicates of these files (anywhere in the library). ``sound``:
    False skips the third pass, which listens to every file once. ``keep``: files that are kept
    whatever their quality; ``stay``: files that aren't removed even if they are copies.
    Returns {removed path: kept path}.
    """
    import difflib

    library_dir = Path(library_dir)
    files = find_audio_files(library_dir)
    # A song's video is no copy of the song: videos are never compared.
    mine = set(files if only is None else
               (Path(f) for f in only if Path(f).suffix.lower() not in VIDEO_EXTENSIONS))
    files += sorted(mine - set(files))

    if not files:
        print(f"No music files found in {library_dir}")
        return {}

    def _norm(s: str) -> str:
        s = _DEDUP_NORM.sub("", s.lower())
        return re.sub(r"\s+", " ", s).strip()

    def canonical_key(filepath: Path) -> tuple[str, str]:
        artist, title, mix = parse_library_filename(
            _COPY_NUMBER.sub("", filepath.stem) + filepath.suffix)  # "Song (2).mp3"
        title = _DEDUP_MIX.sub("", title)
        title = _DEDUP_FEAT.sub("", title)
        artist_parts = sorted(_DEDUP_SEP.split(artist))
        # Generic versions (Original/Extended/Radio...) collapse together, but
        # a named remix/edit ("Skrillex Remix") is a different track for a DJ.
        remix = _dedup_remix_key(mix)
        if remix:
            title = f"{title} [{remix}]"
        return (_norm(" ".join(artist_parts)), _norm(title))

    def quality_score(filepath: Path):
        """Lower = better. Genre-subfolder files beat root-level files."""
        fmt = FORMAT_RANK.get(filepath.suffix.lower(), 99)
        size = filepath.stat().st_size
        # Files directly in library_dir get a slight penalty vs. organised ones
        depth_penalty = 0 if filepath.parent != library_dir else 1
        true = quality_rank(filepath)[:2] if can_hear else ()
        return (str(filepath) not in chosen, *true, fmt, depth_penalty, -size)

    chosen, stays = {str(p) for p in keep}, {str(p) for p in stay}
    can_hear = check_ffmpeg() and _check_numpy() is not None

    # ── Pass 1: canonical key grouping ──────────────────────────────────────
    groups: dict[tuple[str, str], list[Path]] = {}
    for f in files:
        key = canonical_key(f)
        groups.setdefault(key, []).append(f)

    dupes: dict[tuple[str, str], list[Path]] = {k: v for k, v in groups.items()
                                                if len(v) > 1 and not mine.isdisjoint(v)}

    # ── Pass 2: fuzzy clustering on unmatched files ──────────────────────────
    unmatched = [f for f, key in ((f, canonical_key(f)) for f in files)
                 if key not in dupes or len(groups[key]) == 1]
    # Build (canonical_string, filepath) pairs bucketed by first char
    buckets: dict[str, list[tuple[str, Path]]] = {}
    for f in unmatched:
        a, t = canonical_key(f)
        cs = f"{a} {t}"
        bucket_key = cs[0] if cs else "#"
        buckets.setdefault(bucket_key, []).append((cs, f))

    fuzzy_groups: list[list[Path]] = []
    for bucket in buckets.values():
        used = set()
        for i, (cs_i, f_i) in enumerate(bucket):
            if i in used:
                continue
            cluster = [f_i]
            for j, (cs_j, f_j) in enumerate(bucket[i + 1:], i + 1):
                if j in used or (f_i not in mine and f_j not in mine):
                    continue
                # "Part 1" vs "Part 2", "Vol. 3" vs "Vol. 4" are different tracks
                if re.findall(r"\d+", cs_i) != re.findall(r"\d+", cs_j):
                    continue
                ratio = difflib.SequenceMatcher(None, cs_i, cs_j).ratio()
                if ratio >= 0.92:
                    cluster.append(f_j)
                    used.add(j)
            if len(cluster) > 1:
                used.add(i)
                fuzzy_groups.append(cluster)

    # ── Pass 3: by sound ─────────────────────────────────────────────────────
    def by_length(group: list[Path]) -> list[list[Path]]:
        """Split where the lengths differ: a radio edit is no copy of the extended mix."""
        out: list[list[Path]] = []
        for f in sorted(group, key=quality_score):
            home = next((g for g in out if same_length(g[0], f)), None)
            home.append(f) if home else out.append([f])
        return [g for g in out if len(g) > 1]

    dupes = {(*k, n): g for k, v in dupes.items() for n, g in enumerate(by_length(v))}
    fuzzy_groups = [g for v in fuzzy_groups for g in by_length(v)]

    sound_only: list[list[Path]] = []
    if sound and can_compare_sound():
        heard = files if only is None else _worth_hearing(files, mine)
        progress = _start_progress(len(heard), "Comparing sound")
        try:
            same, prints = sound_groups(
                heard, lambda i, f: progress.update(i, f"Listening to {f.name[:40]}"))
        finally:
            _end_progress(progress)
            save_catalog_cache()

        def really_same(group: list[Path]) -> list[Path]:
            """The best file, and those that aren't clearly another recording."""
            group = sorted(group, key=quality_score)
            first = prints.get(group[0])
            return [group[0]] + [
                f for f in group[1:] if not first or f not in prints
                or sound_similarity(first["raw"], prints[f]["raw"], 400) >= OTHER_SOUND]

        dupes = {k: g for k, v in dupes.items() if len(g := really_same(v)) > 1}
        fuzzy_groups = [g for v in fuzzy_groups if len(g := really_same(v)) > 1]
        taken = {f for g in [*dupes.values(), *fuzzy_groups] for f in g}
        for g in same:
            if mine.isdisjoint(g):
                continue
            rest = [f for f in g if f not in taken]
            if len(rest) > 1:
                sound_only.append(rest)

    if stays or chosen:
        def without(group: list[Path]) -> list[Path]:
            group = sorted(group, key=quality_score)
            return [group[0], *(f for f in group[1:] if str(f) not in stays and str(f) not in chosen)]
        dupes = {k: g for k, v in dupes.items() if len(g := without(v)) > 1}
        fuzzy_groups = [g for v in fuzzy_groups if len(g := without(v)) > 1]
        sound_only = [g for v in sound_only if len(g := without(v)) > 1]

    if not dupes and not fuzzy_groups and not sound_only:
        print(f"No duplicates found in {library_dir} ({len(files)} tracks scanned)")
        return {}

    total_exact = sum(len(v) - 1 for v in dupes.values())
    total_fuzzy = sum(len(g) - 1 for g in fuzzy_groups)
    total_sound = sum(len(g) - 1 for g in sound_only)
    total_dupes = total_exact + total_fuzzy + total_sound
    print(f"Found {_many(len(dupes) + len(fuzzy_groups) + len(sound_only), 'duplicate group')} — "
          f"{_many(total_dupes, 'file')} to remove"
          + (f"  {C_DIM}({total_fuzzy} fuzzy){C_RESET}" if total_fuzzy else "")
          + (f"  {C_DIM}({total_sound} found by sound){C_RESET}" if total_sound else "")
          + "\n")
    if dry_run:
        print("DRY RUN — no files will be deleted\n")

    removed = 0
    freed = 0
    deleted_dirs: set[Path] = set()

    def _show_group(group: list[Path], match_type: str = "") -> None:
        keeper = group[0]
        to_delete = group[1:]
        keeper_rel = _show_path(keeper, library_dir)
        label = f"  {C_DIM}{match_type}{C_RESET}" if match_type else ""
        print(f"{label}")
        print(f"    {C_GREEN}keep{C_RESET}   {keeper_rel}  "
              f"{C_DIM}({keeper.suffix[1:].upper()}, {keeper.stat().st_size // 1024}KB"
              f"{', ' + quality_text(keeper) if can_hear else ''}){C_RESET}")
        for f in to_delete:
            rel = _show_path(f, library_dir)
            size_kb = f.stat().st_size // 1024
            print(f"    {C_RED}delete{C_RESET} {rel}  "
                  f"{C_DIM}({f.suffix[1:].upper()}, {size_kb}KB"
                  f"{', ' + quality_text(f) if can_hear else ''}){C_RESET}")

    all_groups: list[tuple[list[Path], str]] = []
    for (artist, title, _), group in sorted(dupes.items()):
        group.sort(key=quality_score)
        label = f"{artist.title() if artist else 'Unknown'} — {title.title()}"
        all_groups.append((group, label))
    for group in fuzzy_groups:
        group.sort(key=quality_score)
        a, t = canonical_key(group[0])
        label = f"{a.title() if a else 'Unknown'} — {t.title()}  (fuzzy match)"
        all_groups.append((group, label))
    for group in sound_only:
        group.sort(key=quality_score)
        all_groups.append((group, f"{group[0].stem}  (same sound)"))

    # Show the full plan first, then ask — deletion is permanent.
    for group, label in all_groups:
        _show_group(group, label)
        freed += sum(f.stat().st_size for f in group[1:])
        print()
    _report("dedup_plan", dry_run=dry_run, bytes=freed, groups=[
        {"label": label,
         "keep": _show_path(g[0], library_dir), "keep_path": str(g[0]), "keep_size": g[0].stat().st_size,
         "keep_quality": quality_text(g[0]) if can_hear else "",
         "remove": [{"path": _show_path(f, library_dir), "full": str(f),
                     "quality": quality_text(f) if can_hear else "",
                     "size": f.stat().st_size} for f in g[1:]]}
        for g, label in all_groups])

    if not dry_run:
        if not _confirm(f"  {C_YELLOW}Type YES to move {_many(total_dupes, 'duplicate')} "
                        f"to the CrateMate trash: {C_RESET}"):
            print(f"  {C_DIM}Cancelled — nothing removed.{C_RESET}")
            return {}

    undo_actions: list[dict] = UndoLog("Remove duplicates")
    if not dry_run:
        freed = 0
        session = _new_trash_session(library_dir)
        homes: dict[Path, Path] = {}
        progress = _start_progress(len(all_groups), "Removing duplicates")
        try:
            for i, (group, label) in enumerate(all_groups, 1):
                progress.update(i - 1)
                for f in group[1:]:
                    try:
                        size = f.stat().st_size
                        if not _is_within(f, library_dir):  # stay on the file's own drive
                            if f.parent not in homes:
                                homes[f.parent] = _new_trash_session(f.parent)
                            trashed = move_to_trash(f, f.parent, homes[f.parent])
                        else:
                            trashed = move_to_trash(f, library_dir, session)
                        undo_actions.append({"type": "move", "src": str(f),
                                             "dest": str(trashed), "keeper": str(group[0])})
                        freed += size
                        deleted_dirs.add(f.parent)
                        removed += 1
                    except OSError as e:
                        print(f"    {C_RED}Couldn't remove {f.name}: {e}{C_RESET}")
                progress.update(i)
            # "Song (2).mp3" becomes "Song.mp3" once the copy that had the name is gone.
            for f in {g[0] for g, _ in all_groups}:
                m = _COPY_NUMBER.search(f.stem)
                if m and f.is_file() and not f.with_name(f.stem[:m.start()] + f.suffix).exists():
                    now = _safe_rename(f, f.stem[:m.start()] + f.suffix)
                    if now:
                        undo_actions.append({"type": "rename", "src": str(f), "dest": str(now)})
        finally:
            _end_progress(progress)
            _save_undo("Remove duplicates", undo_actions)

    # Clean up empty directories left behind by deletions
    if not dry_run and deleted_dirs:
        for d in sorted(deleted_dirs, key=lambda p: len(p.parts), reverse=True):
            if d == library_dir or not _is_within(d, library_dir):
                continue
            try:
                if d.exists() and not any(d.iterdir()):
                    d.rmdir()
            except Exception:
                pass

    freed_mb = freed / (1024 * 1024)
    if dry_run:
        print(f"Would remove {_many(total_dupes, 'file')}, freeing ~{freed_mb:.1f}MB")
    else:
        print(f"Moved {_many(removed, 'file')} ({freed_mb:.1f}MB) to the CrateMate trash. "
              f"Library: {library_dir}")
        print(f"  {C_DIM}Undo with 'u' / --undo. To free the space for good: "
              f"'t' (Empty trash) / --empty-trash{C_RESET}")
    names = {a["src"]: a["dest"] for a in undo_actions if a["type"] == "rename"}
    return {a["src"]: names.get(a["keeper"], a["keeper"]) for a in undo_actions if a["type"] == "move"}


# ── CLEAN SOURCE FOLDER ─────────────────────────────────────────────────────

def _same_song(a: Path, b: Path) -> bool:
    """Whether ``b`` can stand in for ``a``: the very same sound, or the same version with
    the same length that sounds alike (another format of it)."""
    from .pipeline import _audio_fingerprint
    try:
        if _audio_fingerprint(a) == _audio_fingerprint(b):
            return True
    except OSError:
        return False
    if version_words(a.stem) != version_words(b.stem):
        return False
    x, y = _length(a), _length(b)
    if not x or not y or abs(x - y) > 5:
        return False
    p, q = (audio_fingerprint(f) for f in (a, b)) if can_compare_sound() else (None, None)
    return bool(p and q) and sound_similarity(p["raw"], q["raw"]) >= SAME_SOUND


def clean_source_folder(source_dir: str | Path, library_dir: str | Path,
                         dry_run: bool = False, skip=()) -> None:
    """Find source files already in the library and offer to delete them.

    ``skip``: files to leave where they are.
    Matches are identified by normalised artist + title (same algorithm as
    remove_duplicates). Requires explicit 'YES' confirmation before deleting.
    """
    source_dir = Path(source_dir).resolve()
    library_dir = Path(library_dir).resolve()

    # Safety: refuse if source folder is the library or inside it
    if _is_within(source_dir, library_dir):
        print(f"{C_RED}Error: source folder is inside the library — refusing to delete.{C_RESET}")
        return

    source_files = find_audio_files(source_dir)
    # Safety: if the library lives inside the source folder (e.g. source
    # ~/Music, library ~/Music/DJ_Library), every library file would "match
    # itself" and be deleted. Never consider files inside the library.
    stay = {_path_key(str(s)) for s in skip}
    source_files = [f for f in source_files if not _is_within(f, library_dir) and _path_key(str(f)) not in stay]
    if not source_files:
        print(f"  No audio files found in {source_dir}")
        return

    library_files = find_audio_files(library_dir)

    def norm(s: str) -> str:
        s = s.lower()
        s = re.sub(r"[^\w\s]", "", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s

    # Build library lookup: normalised (artist, title, version) keys and stems.
    # The version matters: a source "Track (Skrillex Remix)" is NOT safely
    # deletable just because "Track (Original Mix)" is in the library.
    lib_keys: dict[tuple[str, str, str], list[Path]] = {}
    lib_stems: dict[str, list[Path]] = {}
    for lf in library_files:
        artist, title, mix = parse_library_filename(lf)
        title = _DEDUP_MIX.sub("", title)
        lib_keys.setdefault((norm(artist), norm(title), _dedup_remix_key(named_mix(mix))), []).append(lf)
        lib_stems.setdefault(norm(lf.stem), []).append(lf)

    # Find source files matching something in the library
    matches: list[tuple[Path, str]] = []  # (source_file, match_description)
    for sf in source_files:
        artist, title, mix = parse_filename(sf)
        if not title:
            continue  # skip unparseable files

        key = (norm(artist), norm(title), _dedup_remix_key(named_mix(mix)))
        named = lib_keys.get(key) or lib_stems.get(norm(sf.stem)) or []
        # The name alone isn't enough: it must be the same version, as long, and sound the same.
        if not any(_same_song(sf, lf) for lf in named):
            continue
        if key in lib_keys:
            match_desc = f"{artist} — {title}" if artist else title
            if mix:
                match_desc += f" ({mix})"
            matches.append((sf, match_desc))
        else:
            matches.append((sf, sf.stem))

    if not matches:
        print(f"  No source files found in library (scanned {len(source_files)} files)")
        return

    total_bytes = sum(sf.stat().st_size for sf, _ in matches)
    total_mb = total_bytes / (1024 * 1024)
    size_str = f"{total_mb / 1024:.2f} GB" if total_mb >= 1024 else f"{total_mb:.1f} MB"

    print(f"\n  Scanning {source_dir}...")
    print(f"  Found {len(matches)} files already in library ({size_str})\n")
    for sf, match_desc in matches:
        size_kb = sf.stat().st_size // 1024
        print(f"    {C_DIM}{sf.name}{C_RESET}  →  matches: {match_desc}  {C_DIM}({size_kb} KB){C_RESET}")
    print()
    _report("clean_plan", dry_run=dry_run, bytes=total_bytes, matches=[
        {"path": str(sf.relative_to(source_dir)), "full": str(sf), "match": desc,
         "size": sf.stat().st_size} for sf, desc in matches])

    if dry_run:
        print(f"  {C_DIM}DRY RUN — would move {len(matches)} files ({size_str}) to the trash{C_RESET}")
        return

    if not _confirm(f"  {C_YELLOW}Type YES to move {len(matches)} source files "
                    f"to the CrateMate trash: {C_RESET}"):
        print(f"  {C_DIM}Cancelled.{C_RESET}")
        return

    deleted = 0
    freed = 0
    undo_actions: list[dict] = UndoLog("Clean up downloads")
    session = _new_trash_session(source_dir)
    progress = _start_progress(len(matches), "Removing source files")
    try:
        for i, (sf, _) in enumerate(matches, 1):
            progress.set_message(f"Removing {sf.name[:40]}")
            try:
                size = sf.stat().st_size
                trashed = move_to_trash(sf, source_dir, session)
                undo_actions.append({"type": "move", "src": str(sf), "dest": str(trashed)})
                freed += size
                deleted += 1
            except Exception as e:
                print(f"  {C_RED}Error removing {sf.name}: {e}{C_RESET}")
            progress.update(i)
    finally:
        _end_progress(progress)
        _save_undo("Clean up downloads", undo_actions)

    print(f"  {C_GREEN}Moved {deleted} files ({_fmt_size(freed)}) to "
          f"{source_dir / TRASH_DIRNAME}{C_RESET}")
    print(f"  {C_DIM}Undo with 'u' / --undo. To free the space for good: "
          f"'t' (Empty trash) / --empty-trash{C_RESET}")


def convert_flac_to_mp3(src: Path, dest: Path) -> bool:
    """Convert a FLAC file to 320kbps CBR MP3 using FFmpeg.

    Preserves all metadata tags and cover art via -map_metadata 0.
    Returns True on success. Never touches the source file.
    """
    try:
        result = subprocess.run(
            [
                "ffmpeg", "-i", str(src),
                "-codec:a", "libmp3lame", "-b:a", "320k",
                "-map_metadata", "0", "-id3v2_version", "3",
                "-y",
                str(dest),
            ],
            capture_output=True, **_SUBPROCESS_FLAGS, timeout=300,
        )
        if result.returncode != 0:
            return False
        if not dest.exists() or dest.stat().st_size == 0:
            return False
        # Quick sanity check: mediafile can open the output
        try:
            open_media(dest)
        except Exception:
            dest.unlink(missing_ok=True)
            return False
        return True
    except (subprocess.TimeoutExpired, OSError):
        return False


def batch_convert_flac(library_dir: str | Path, dry_run: bool = False,
                        keep_original: bool = False, convert_cued: bool = False) -> None:
    """Convert all FLAC files in the library to 320kbps MP3.

    FLACs with Serato hot cues are left alone unless ``convert_cued``: an MP3
    can't take the cues along.

    Skips files where an MP3 copy already exists. After a verified successful
    conversion the FLAC is moved to the CrateMate trash (unless
    keep_original=True), so the whole conversion can be undone.
    """
    library_dir = Path(library_dir)

    if not check_ffmpeg():
        print(f"{C_RED}FFmpeg not found. {ffmpeg_install_hint()}{C_RESET}")
        return

    flac_files = [f for f in find_audio_files(library_dir) if f.suffix.lower() == ".flac"]
    if not flac_files:
        print(f"  No FLAC files found in {library_dir}")
        return

    total = len(flac_files)
    print(f"  Converting FLACs to 320kbps MP3...")
    if dry_run:
        print(f"  DRY RUN — no files will be converted\n")

    converted = 0
    skipped = 0
    total_saved = 0
    undo_actions: list[dict] = UndoLog("Convert FLACs to MP3")
    session = _new_trash_session(library_dir) if not (dry_run or keep_original) else None

    progress = _start_progress(total, "Converting FLACs")
    try:
        for i, flac_path in enumerate(flac_files, 1):
            progress.update(i - 1, f"Converting {flac_path.name[:40]}")
            mp3_path = flac_path.with_suffix(".mp3")
            flac_size = flac_path.stat().st_size
            flac_mb = flac_size / (1024 * 1024)

            if mp3_path.exists():
                print(f"  {i}/{total}  {C_DIM}{flac_path.name} → MP3 already exists, skipping{C_RESET}")
                _report("convert", file=flac_path.name, status="exists", before=flac_size)
                skipped += 1
                progress.update(i)
                continue

            try:
                cues = 0 if convert_cued else len(read_serato_cues(flac_path))
            except Exception:  # noqa: BLE001 — unreadable tags hold no cues to lose
                cues = 0
            if cues:
                print(f"  {i}/{total}  {C_YELLOW}{flac_path.name} has {_many(cues, 'Serato cue')}, "
                      f"left as FLAC{C_RESET}")
                _report("convert", file=flac_path.name, status="cued", before=flac_size, cues=cues)
                skipped += 1
                progress.update(i)
                continue

            if dry_run:
                est_mp3_mb = flac_mb * 0.28
                print(f"  {i}/{total}  {flac_path.name} → .mp3  {C_DIM}[{flac_mb:.1f} MB → ~{est_mp3_mb:.1f} MB]{C_RESET}")
                converted += 1
                total_saved += int(flac_size * 0.72)
                _report("convert", file=flac_path.name, status="preview",
                        before=flac_size, after=int(flac_size * 0.28))
                progress.update(i)
                continue

            if convert_flac_to_mp3(flac_path, mp3_path):
                undo_actions.append({"type": "copy", "src": str(flac_path),
                                     "dest": str(mp3_path)})
                mp3_size = mp3_path.stat().st_size
                print(f"  {i}/{total}  {flac_path.name} → .mp3  "
                      f"{C_DIM}[{flac_mb:.1f} MB → {mp3_size / (1024*1024):.1f} MB]{C_RESET}  {C_GREEN}✓{C_RESET}")
                _report("convert", file=flac_path.name, status="converted",
                        before=flac_size, after=mp3_size)
                if session is not None:
                    try:
                        trashed = move_to_trash(flac_path, library_dir, session)
                        undo_actions.append({"type": "move", "src": str(flac_path),
                                             "dest": str(trashed), "keeper": str(mp3_path)})
                    except OSError as e:  # e.g. file open in a DJ app on Windows
                        print(f"    {C_YELLOW}kept {flac_path.name}: {e}{C_RESET}")
                total_saved += flac_size - mp3_size
                converted += 1
            else:
                print(f"  {i}/{total}  {flac_path.name} → .mp3  {C_RED}✗ failed{C_RESET}")
                _report("convert", file=flac_path.name, status="failed", before=flac_size)
                mp3_path.unlink(missing_ok=True)
                skipped += 1
            progress.update(i)
    finally:
        _end_progress(progress)
        _save_undo("Convert FLACs to MP3", undo_actions)

    saved_mb = total_saved / (1024 * 1024)
    saved_str = f"{saved_mb / 1024:.2f} GB" if saved_mb >= 1024 else f"{saved_mb:.1f} MB"
    if dry_run:
        print(f"\n  Would convert {_many(converted, 'file')}, estimated savings: {saved_str}")
    else:
        print(f"\n  Converted {_many(converted, 'file')}, saving {saved_str}. Skipped {skipped}.")
        if session is not None and converted:
            print(f"  {C_DIM}Original FLACs are in the CrateMate trash — undo with 'u' / --undo, "
                  f"or free the space with 't' (Empty trash) / --empty-trash{C_RESET}")


# ── VIDEOS SERATO CAN'T OPEN ─────────────────────────────────────────────────

def _streams(path: Path) -> tuple[dict | None, dict | None, float]:
    """A file's picture, its sound and its length in seconds."""
    info = _probe(path) or {"streams": []}
    def first(kind):
        return next((s for s in info["streams"] if s.get("codec_type") == kind
                     and not s.get("disposition", {}).get("attached_pic")), None)
    return first("video"), first("audio"), float(info.get("format", {}).get("duration") or 0)


def video_to_mp4(src: Path) -> tuple[Path, bool]:
    """An MP4 beside an MKV or WebM (an M4A when there is only sound), with its tags, cover and
    cues. Sound and picture are copied as they are where an MP4 and Serato take them, and
    converted otherwise. Returns (the new file, whether the picture was converted)."""
    picture, sound, secs = _streams(src)
    if not sound:
        raise ValueError("it has no sound")
    dest = src.with_suffix(".mp4" if picture else ".m4a")
    if dest.exists():
        raise FileExistsError(f"{dest.name} is there already")
    if shutil.disk_usage(src.parent).free < src.stat().st_size * 3 + 50_000_000:
        raise OSError("not enough free space")
    args, convert = ["-map", "0:a:0"], False
    if picture:
        convert = picture.get("codec_name") != "h264" or picture.get("pix_fmt") not in ("yuv420p", "yuvj420p")
        args += ["-map", "0:V:0", *(["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                                     "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"] if convert else ["-c:v", "copy"])]
    args += ["-c:a", "copy"] if sound.get("codec_name") == "aac" else ["-c:a", "aac", "-b:a", "320k"]
    tmp = src.with_name(f".__cmtmp__{os.getpid()}{dest.suffix}")
    try:
        r = _run("ffmpeg", "-y", "-i", src, *args, "-map_metadata", "-1", "-movflags", "+faststart", tmp, timeout=4 * 3600)
        if r.returncode or not tmp.exists():
            why = r.stderr.decode("utf-8", "replace").strip().splitlines()
            raise ValueError(why[-1][:200] if why else "FFmpeg couldn't convert it")
        made = _streams(tmp)
        if not made[1] or bool(made[0]) != bool(picture) or abs(made[2] - secs) > 1:
            raise ValueError("the MP4 didn't come out whole")
        old, new = open_media(src), open_media(tmp)
        for field in ("artist", "title", "album", "albumartist", "genre", "year", "comments", "bpm", "initial_key",
                      "mood", "rg_track_gain", "rg_track_peak", "cratemate", "art"):
            if (value := getattr(old, field)) is not None:
                setattr(new, field, round(value) if field == "bpm" else value)
        copy_serato_cues(src, tmp, new)
        new.save()
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest, convert


def batch_convert_videos(library_dir: str | Path, dry_run: bool = False, keep_original: bool = False) -> dict:
    """Turn every MKV and WebM of the library into an MP4, which Serato can open. The old file
    goes to CrateMate's trash unless ``keep_original``, and one undo takes everything back."""
    library_dir = Path(library_dir)
    if not check_ffmpeg():
        raise ValueError(f"FFmpeg not found. {ffmpeg_install_hint()}")
    files = [f for f in _music_files(library_dir) if f.suffix.lower() in NOT_IN_SERATO]
    count = {"converted": 0, "exists": 0, "failed": 0}
    if not files:
        print(f"  No MKV or WebM files found in {library_dir}")
        return count
    undo: list[dict] = UndoLog("Convert videos to MP4")
    session = None if dry_run or keep_original else _new_trash_session(library_dir)
    progress = _start_progress(len(files), "Converting videos")
    try:
        for i, f in enumerate(files, 1):
            _hold()
            progress.update(i - 1, f"Converting {f.name[:40]}")
            size, after, error = f.stat().st_size, None, ""
            if any(f.with_suffix(x).exists() for x in (".mp4", ".m4a")):
                status = "exists"
            elif dry_run:
                status = "preview"
            else:
                try:
                    dest, again = video_to_mp4(f)
                    status, after = "converted", dest.stat().st_size
                    undo.append({"type": "copy", "src": str(f), "dest": str(dest)})
                    print(f"  {f.name} → {dest.suffix}  {C_DIM}{'picture converted' if again else 'same picture'}{C_RESET}")
                    if session is not None:
                        try:
                            undo.append({"type": "move", "src": str(f), "keeper": str(dest),
                                         "dest": str(move_to_trash(f, library_dir, session))})
                        except OSError as e:  # e.g. open in another program
                            print(f"    {C_YELLOW}kept {f.name}: {e}{C_RESET}")
                except Exception as e:  # noqa: BLE001 — the next one may work
                    status, error = "failed", str(e) or e.__class__.__name__
                    print(f"  {f.name}  {C_RED}not converted: {error}{C_RESET}")
            count["converted" if status == "preview" else status] += 1
            _report("convert", file=f.name, status=status, before=size, after=after, error=error)
            progress.update(i)
    finally:
        _end_progress(progress)
        _save_undo("Convert videos to MP4", undo)
    print(f"\n  {'Would convert' if dry_run else 'Converted'} {_many(count['converted'], 'video')}, "
          f"{count['exists']} have an MP4 already, {count['failed']} failed")
    return count


# ── BATCH RENAME LIBRARY FILES VIA GEMINI ────────────────────────────────────

def batch_rename_library(library_dir: str | Path, dry_run: bool = False) -> None:
    """Re-parse library filenames with Gemini and rename files with cleaner names."""
    library_dir = Path(library_dir)

    if not GEMINI_API_KEY:
        print(f"  {C_RED}This needs a Google key. Add it in Settings (s){C_RESET}")
        return

    files = _music_files(library_dir)
    if not files:
        print(f"  No music files found in {library_dir}")
        return

    print("\n  Fix messy file names")
    print(f"  Sending {len(files)} file names to Google...\n")

    # Send filenames through Gemini
    filepaths_str = [str(f) for f in files]
    gemini_names = gemini_fix_names(filepaths_str)

    if not gemini_names:
        print(f"  {C_DIM}Google had no answer.{C_RESET}")
        return

    # Build rename plan
    renames: list[tuple[Path, Path]] = []  # (old_path, new_path)
    skipped_same = 0
    skipped_conflict = 0

    for filepath in files:
        key = str(filepath)
        if key not in gemini_names:
            continue

        artist, title, mix = gemini_names[key]
        if not title:
            continue
        if not artist:
            # Never rename a file to "Unknown Artist" when its current
            # name already carries an artist.
            artist = parse_library_filename(filepath)[0]
            gemini_names[key] = (artist, title, mix)

        ext = filepath.suffix  # keep the original extension case
        new_name = _library_filename(artist, title, mix, ext, filepath.parent)

        new_path = filepath.parent / new_name

        # Skip if name is unchanged (case-sensitive: case fixes are renames)
        if _same_name(new_path, filepath):
            skipped_same += 1
            continue

        # Skip if destination already exists (different file)
        if new_path.exists() and not new_path.samefile(filepath):
            print(f"    {C_YELLOW}skip{C_RESET} {filepath.name} — {new_name} already exists")
            skipped_conflict += 1
            continue

        renames.append((filepath, new_path))

    if not renames:
        print(f"  No renames needed ({skipped_same} already clean"
              + (f", {skipped_conflict} conflicts" if skipped_conflict else "") + ")")
        return

    # Show plan
    print(f"  {_many(len(renames), 'file')} to rename:\n")
    for old, new in renames[:20]:
        print(f"    {C_DIM}{old.name}{C_RESET}")
        print(f"      → {C_GREEN}{new.name}{C_RESET}")
    if len(renames) > 20:
        print(f"    {C_DIM}... and {len(renames) - 20} more{C_RESET}")
    print()
    _report("rename_plan", dry_run=dry_run, conflicts=skipped_conflict,
            unchanged=skipped_same,
            renames=[{"old": str(o.relative_to(library_dir)), "new": n.name}
                     for o, n in renames])

    if dry_run:
        print(f"  {C_DIM}DRY RUN — no files will be renamed{C_RESET}")
        return

    if not _confirm(f"  {C_YELLOW}Type YES to rename {len(renames)} files: {C_RESET}"):
        print(f"  {C_DIM}Cancelled.{C_RESET}")
        return

    # Execute renames and build undo log
    undo_actions: list[dict] = UndoLog("Fix file names")
    renamed = 0
    progress = _start_progress(len(renames), "Renaming")
    try:
        for i, (old_path, new_path) in enumerate(renames, 1):
            progress.update(i - 1, f"Renaming {old_path.name[:40]}")
            try:
                # Also update tags to match new filename
                artist, title, mix = gemini_names[str(old_path)]
                if _safe_rename(old_path, new_path.name) is None:
                    print(f"    {C_YELLOW}skip{C_RESET} {old_path.name} — {new_path.name} already exists")
                    progress.update(i)
                    continue
                undo_actions.append({"type": "rename", "src": str(old_path), "dest": str(new_path)})
                renamed += 1

                # Update tags on the renamed file — title tag includes mix so it
                # matches what's encoded in the filename: "Title (Mix)"
                try:
                    mf = open_media(new_path)
                    snapshot = tag_snapshot(mf, fields=("artist", "title"))
                    if artist:
                        mf.artist = artist
                    if title:
                        mf.title = title + (f" ({mix})" if mix else "")
                    mf.save()
                    # recorded with the *new* path: undo (newest-first) restores
                    # these tags, then renames the file back
                    undo_actions.append({"type": "tags", "path": str(new_path), **snapshot})
                except Exception:
                    pass  # tag update is best-effort

            except Exception as e:
                print(f"    {C_RED}Error renaming {old_path.name}: {e}{C_RESET}")
            progress.update(i)
    finally:
        _end_progress(progress)
        _save_undo("Fix file names", undo_actions)
    print(f"\n  {C_GREEN}Renamed {_many(renamed, 'file')}{C_RESET}")
    if skipped_same:
        print(f"  {C_DIM}{skipped_same} already had clean names{C_RESET}")


def _link() -> None:
    """Names from modules that use this one too. The package calls this once
    every module is loaded."""
    global NOT_IN_SERATO, can_compare_sound, copy_serato_cues, note_unfinished, read_serato_cues, save_track
    from .dj_export import NOT_IN_SERATO, copy_serato_cues, read_serato_cues, save_track
    from .healing import note_unfinished
    from .loudness import can_compare_sound
