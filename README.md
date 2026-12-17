# CrateMate

<p align="center">
  <img src="logo.png" alt="CrateMate" width="500">
</p>

[![PyPI version](https://img.shields.io/pypi/v/cratemate)](https://pypi.org/project/cratemate/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB.svg)](https://python.org)

A command-line tool that cleans up downloaded music files and organizes them into a DJ-ready library. Parses filenames, fetches cover art and metadata from iTunes (no key needed), with optional Spotify and Discogs lookups, optionally uses Gemini AI for intelligent tagging, and copies everything to your library with clean names and embedded tags. Runs on Windows, macOS and Linux — Windows users can download a standalone `.exe`.

**Your originals are never touched.** CrateMate only copies, never moves or deletes source files during import.

## Why this exists

I built this because I needed something specifically for electronic music and DJing. General-purpose taggers like beets and MusicBrainz Picard are great tools, but my workflow needed something more opinionated: for electronic music the correct metadata is almost always already in the filename, so I wanted a tool that trusts the filename first, fetches art and genre automatically, and gets out of the way.

CrateMate takes a messy downloads folder and turns it into a clean, tagged, cover-art-embedded library ready for Rekordbox, Traktor, or Serato with zero manual matching.

## Quick start

### Windows app (no Python needed)

1. Download `CrateMate-<version>-windows-x64.zip` from the [latest release](https://github.com/deejaykyle/crate-master/releases/latest).
2. Unzip it anywhere and double-click **CrateMate.exe**. The setup wizard runs on first launch.
3. Optional: `winget install Gyan.FFmpeg` (or drop `ffmpeg.exe` + `ffprobe.exe` next to `CrateMate.exe`) for FLAC→MP3 conversion and fake-bitrate detection.

The .exe isn't code-signed, so SmartScreen may show "Windows protected your PC" the first time — click **More info → Run anyway**. Each release includes `SHA256SUMS.txt` to verify the download.

### Python package

**Requirements:** Python 3.10+ and optionally [FFmpeg](https://ffmpeg.org/) (for FLAC conversion and bitrate analysis).

```bash
pip install cratemate
cratemate              # opens interactive menu with first-run setup wizard
```

Or install from source:

```bash
git clone https://github.com/zarrebarre/CrateMate.git
cd CrateMate
pip install .
cratemate
```

On first run, a setup wizard walks you through configuring your library path and API keys. Everything is stored in `~/.config/cratemate/`.

## What it does

For each music file in a source folder:

1. **Parses the filename** to extract artist, title, and mix info (Extended Mix, Remix, etc.)
2. **(Optional) Gemini AI fixing** - sends filenames to Gemini to handle names that regex can't parse
3. **Falls back to existing ID3/FLAC tags** if the filename is missing info
4. **Searches iTunes** for cover art, album, year, genre and canonical artist/title
5. **Searches Spotify** (if configured) for a more specific genre, and as an art fallback
6. **Falls back to Discogs** (if configured) for cover art
7. **Replaces junk album art** (tiny promo/placeholder images); real artwork is kept if no better art is found
8. **Copies** the file to `~/Music/DJ_Library/Artist - Title (Mix).ext`
9. **Writes clean tags** (artist, title, genre, album, year) and embeds high-quality cover art
10. **Shows import statistics** - files processed, art sources, genre breakdown, total size, duration

Imports are undoable (`u` in the menu / `--undo` removes the copies). Files already inside the library and macOS `._` junk files are skipped automatically.

## Features

### Import pipeline
The core import flow: parse filenames, fetch metadata, copy to library with clean names and full tags. Lookup order: **iTunes** (primary, no auth) → **Spotify** (genre override) → **Discogs** (art fallback). Works with regex or Gemini AI for filename parsing.

On a confident iTunes match (≥80% confidence), the canonical **artist and title** from Apple's catalog are used for both the filename and tags — fixing casing, punctuation, and garbled scene-release names that come from messy downloads. The **mix/version** (Extended Mix, Original Mix, a remixer's name, etc.) is always parsed from the filename and re-appended, so it is never lost even though iTunes usually lists only the original cut. Album, year, and album artist are written from the best available source. When there's no confident match (e.g. underground tracks), the filename parser's title is kept as-is.

### Fix missing covers
Re-scans the library and fetches album art for any files missing cover images. Uses the same iTunes → Spotify → Discogs lookup.

### Fix tags
Updates album, year, genre, and cover art for existing library files using iTunes (primary, no API key required) then Spotify (genre fallback when iTunes returns a broad label). On a confident iTunes match it also corrects the **artist and title** (tags *and* filename) — fixing casing, punctuation, and garbled names, and expanding collaboration credits — while preserving the filename's mix/version. Never changes duration. File renames are undoable.

### Remove duplicates
Finds duplicate tracks using a two-pass matcher: an exact canonical-key pass (strips generic version labels like Original/Extended/Radio/Club and feat. credits, normalizes collaboration separators) followed by a fuzzy pass (≥92% similarity) to catch typos and subtle variations. **Named remixes, VIPs, dubs, acapellas and instrumentals are treated as different tracks**, and titles that differ only by a number ("Part 1" / "Part 2") are never fuzzy-matched. Shows every group first, then asks you to type `YES` before deleting. Keeps the highest-quality version (FLAC > AIFF/WAV > M4A > MP3 > OGG, then largest file). Empty folders left behind after deletion are automatically removed.

### Clean up source folder
Finds files in a source folder that already have a matching copy (same artist, title **and** version) in the library and offers to delete them. Requires explicit typed confirmation. Files inside the library itself are never considered, even if the library lives inside the source folder.

### FLAC to MP3 conversion
Convert FLAC files to 320kbps CBR MP3 using FFmpeg. Available during import (`--mp3` flag) or as a batch operation on existing library files (`--convert-flac`, add `--keep-flac` to keep the originals). Preserves all tags and cover art.

### Batch rename (Gemini AI)
Re-parses existing library filenames using Gemini AI and renames files with cleaner names. Updates artist/title tags to match. Undoable.

### AI genre tagging (Gemini AI)
Classifies tracks into ~30 curated electronic music genres using Gemini. Optionally reorganizes the library into genre subfolders. Processes in batches of 30; tracks in a batch that fails are left untouched. Undoable. Set `GEMINI_MODEL` in `.env` to use a different Gemini model.

### Fake bitrate detection (experimental)
Spectral analysis to identify files that claim to be high-quality but were transcoded from lower bitrate sources. Uses FFT-based frequency cutoff detection with confidence scoring. Requires FFmpeg and numpy.

### Undo
Reverses the last undoable operation (import, batch rename, fix-tags renames, genre organize). Never overwrites a file that has since reappeared at the original location. Undo log stored in the config folder (`undo_log.json`).

### Live progress
Long-running operations show a single-line progress indicator with counter, ETA, and a static waveform — `♪ Analyzing  47/200 · ~12s left  ▁▂▃▄▅▆▇  ♪`. The bar overwrites itself in place and steps out of the way before per-file output and confirmation prompts, so output and YES/N input are always cleanly visible.

## Interactive menu

```
  Import
  1  Import folder
  2  Clean up source folder

  Library
  3  Fix missing covers
  4  Fix tags (iTunes + Spotify)
  5  Remove duplicates
  6  Convert FLACs to MP3
  7  Batch rename files (Gemini)

  AI & Analysis
  8  AI genre tagging (Gemini)
  9  Detect fake bitrates (experimental)

  o  Open library   u  Undo last   s  Settings   q  Quit
```

## CLI reference

```bash
# Import
cratemate ~/Downloads/music                    # import with regex parser
cratemate ~/Downloads/music --gemini           # import with Gemini AI
cratemate ~/Downloads/music --dry-run          # preview without copying
cratemate ~/Downloads/music --mp3              # convert FLACs to MP3 during import
cratemate ~/Downloads/music --library ~/Music/MyLibrary   # custom library path

# Library maintenance
cratemate --fix-covers                         # fetch missing cover art
cratemate --fix-tags                           # update tags from iTunes + Spotify
cratemate --remove-dupes                       # remove duplicate tracks
cratemate --clean-source ~/Downloads/music     # delete already-imported source files
cratemate --convert-flac                       # batch convert library FLACs to MP3
cratemate --convert-flac --keep-flac           # ...and keep the original FLACs
cratemate --batch-rename                       # re-parse and rename files via Gemini

# AI features
cratemate --ai-genres                          # tag genres via Gemini
cratemate --ai-genres --organize               # tag + move to genre folders

# Quality analysis
cratemate --detect-fakes                       # scan lossy files for fake bitrates
cratemate --detect-fakes --lossless            # also scan FLAC/WAV/AIFF

# Undo
cratemate --undo                               # reverse last operation

# All operations support --dry-run for preview.
# Add --yes to skip the typed YES confirmations (for scripts / scheduled tasks).
cratemate --version
```

On Windows use `CrateMate.exe` in place of `cratemate`, e.g. `CrateMate.exe "D:\Downloads\New Music" --dry-run`.

## Output format

Files are copied to the library with normalized names:

```
~/Music/DJ_Library/
    Mall Grab - You Thought (Original Mix).flac
    Peggy Gou - 1+1=11 (Spray Remix).mp3
    Sam Alfred - Suzuka (Extended).flac
```

Pattern: `Artist - Title (Mix Info).ext`

## Configuration

All config lives in one folder — `~/.config/cratemate/` on macOS/Linux, `%APPDATA%\CrateMate\` on Windows (an existing `~/.config/cratemate` is still used if present). Set `CRATEMATE_CONFIG_DIR` to override; **Settings → 7** opens it.

| File | Purpose |
|------|---------|
| `config.json` | Library path and preferences |
| `.env` | API keys |
| `undo_log.json` | Last operation undo data |

On first run, a setup wizard walks through everything. Change settings anytime via the `s` menu option.

### API keys

All keys are optional - CrateMate degrades gracefully if any are missing.

| Key | Purpose | Get it |
|-----|---------|--------|
| `SPOTIFY_CLIENT_ID` / `SPOTIFY_CLIENT_SECRET` | More specific genres, fallback cover art | [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) |
| `DISCOGS_USER_TOKEN` | Fallback cover art | [Discogs Developer Settings](https://www.discogs.com/settings/developers) |
| `GEMINI_API_KEY` | AI filename parsing, genre tagging | [Google AI Studio](https://aistudio.google.com/apikey) |

Copy `.env.example` to `.env` in the config folder and fill in your keys, or use the built-in setup wizard / Settings menu (enter `-` to clear a key). For a portable Windows install, a `.env` next to `CrateMate.exe` also works.

## Dependencies

| Package | Purpose |
|---------|---------|
| [mediafile](https://pypi.org/project/mediafile/) | Read/write audio metadata (ID3, FLAC, Vorbis tags) |
| [requests](https://pypi.org/project/requests/) | HTTP client for Spotify, Discogs, and Gemini APIs |
| [Pillow](https://pypi.org/project/pillow/) | Resize album art before embedding |
| [python-dotenv](https://pypi.org/project/python-dotenv/) | Load API keys from `.env` files |

**Optional system dependencies:**

| Dependency | Purpose | Install |
|------------|---------|---------|
| FFmpeg | FLAC-to-MP3 conversion, bitrate detection | `brew install ffmpeg` / `apt install ffmpeg` / `winget install Gyan.FFmpeg` |
| numpy | Spectral analysis for fake bitrate detection | `pip install numpy` (bundled in the Windows .exe) |

## Project structure

```
cratemate.py                 # All application logic (single file)
tests/                       # Offline test suite (pytest)
packaging/build_windows.py   # Builds CrateMate.exe with PyInstaller
packaging/make_icon.py       # Generates the app icon
.github/workflows/           # CI: tests on Windows + Linux, builds and publishes the .exe on tags
CHANGELOG.md                 # Release notes
pyproject.toml               # Package metadata and dependencies
requirements.txt             # Dependency list for pip install -r
.env.example                 # Template for API keys
LICENSE                      # MIT license
```

### Building the Windows app yourself

```powershell
pip install -r requirements.txt numpy pyinstaller
python packaging/build_windows.py      # → dist\CrateMate.exe and a release zip
```

Releases are built automatically: pushing a tag like `v1.5.0` (matching `VERSION` in `cratemate.py`) runs the tests, builds the .exe on a Windows runner, smoke-tests it, and publishes a GitHub release.

## License

MIT

---

*Built with [Claude Code](https://claude.ai/code)*
