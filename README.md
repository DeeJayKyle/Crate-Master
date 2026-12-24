# CrateMate

<p align="center">
  <img src="logo.png" alt="CrateMate" width="500">
</p>

[![Windows app](https://github.com/deejaykyle/crate-master/actions/workflows/release-windows.yml/badge.svg)](https://github.com/deejaykyle/crate-master/actions/workflows/release-windows.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB.svg)](https://python.org)

A Windows desktop app (and command-line tool) that cleans up downloaded music files and organizes them into a DJ-ready library. Drop music on it and Autopilot cleans the names, finds the tags and covers, checks the sound quality, removes duplicates, sets Serato cue points and fills your Serato crates, all in one run you can undo with one click. Windows users get a full desktop app with an installer; the command-line version runs on Windows, macOS and Linux.

<p align="center">
  <img src="docs/screenshot-dashboard.png" alt="CrateMate desktop app" width="860">
</p>

**Your originals are never touched.** CrateMate copies songs into your library; the files you drop stay where they are. Songs already in your library are improved in place, and every change can be undone.

## Why this exists

I built this because I needed something specifically for electronic music and DJing. General-purpose taggers like beets and MusicBrainz Picard are great tools, but my workflow needed something more opinionated: for electronic music the correct metadata is almost always already in the filename, so I wanted a tool that trusts the filename first, fetches art and genre automatically, and gets out of the way.

CrateMate takes a messy downloads folder and turns it into a clean, tagged, cover-art-embedded library ready for Rekordbox, Traktor, or Serato with zero manual matching.

## Quick start

### Windows desktop app (recommended)

1. From the [latest release](https://github.com/deejaykyle/crate-master/releases/latest), download **`CrateMate-<version>-Setup.exe`** (or the `.msi` for managed/IT installs).
2. Run it. It installs for your user only — no admin rights needed — and adds CrateMate to the Start menu.

Everything is included: FFmpeg, the listening models that find song sections, and the tool that finds duplicates by sound. Nothing else needs installing, and without a Gemini key all listening happens on your PC. Every tool has a **Preview** button that shows exactly what would change, destructive steps show the exact files in a confirmation dialog, progress is live with a Cancel button, and **History & trash** undoes any operation. Drop music anywhere on the window to start Autopilot. Light and dark themes follow Windows.

**Automatic updates:** CrateMate checks for a new version shortly after it starts and every few hours. When one is ready, a banner shows what's new; click **Install & restart** and it updates in place, keeping your library and settings. Each update is verified with a signature built into the app before it's installed. You can turn off automatic checks, or check now, in **Settings → Updates**.

### Windows command-line version (no install)

1. From the [latest release](https://github.com/deejaykyle/crate-master/releases/latest), download one of:
   - `CrateMate-<version>-windows-x64-with-ffmpeg.zip` — **recommended**, everything included (bundles an LGPL FFmpeg build for FLAC→MP3 conversion and fake-bitrate detection)
   - `CrateMate-<version>-windows-x64.zip` — smaller; install FFmpeg yourself if you need those features (`winget install Gyan.FFmpeg`)
2. Unzip it anywhere and double-click **CrateMate.exe**. The setup wizard runs on first launch.

Unless the release was code-signed (see [Building the Windows app yourself](#building-the-windows-app-yourself)), SmartScreen may show "Windows protected your PC" the first time — click **More info → Run anyway**. Each release includes `SHA256SUMS.txt` to verify the download.

Very long folder + file names: CrateMate shortens names to stay under Windows' 260-character path limit. To lift the limit entirely, enable *long paths* in Windows (Settings → System → For developers → "Enable long paths", or the `LongPathsEnabled` registry value) — the .exe supports them.

### Python package

**Requirements:** Python 3.10+ and optionally [FFmpeg](https://ffmpeg.org/) (for FLAC conversion and bitrate analysis).

```bash
pip install "git+https://github.com/deejaykyle/crate-master.git"
cratemate              # opens interactive menu with first-run setup wizard
```

Or from a clone:

```bash
git clone https://github.com/deejaykyle/crate-master.git
cd crate-master
pip install .
cratemate
```

(The `cratemate` package on PyPI is published separately and may not include the changes in this repository.)

On first run, a setup wizard walks you through configuring your library path and API keys. Everything is stored in the config folder (see [Configuration](#configuration)).

## What it does

Drop files, folders, playlists (`.m3u`, `.m3u8`, `.pls`) or Serato crates on the window, or run `cratemate <folder>`. **Autopilot** starts at once and works through seven stages:

1. **Clean names:** artist, title and mix from the file name, its tags or Gemini. New songs are copied into the library; songs already there are renamed in place.
2. **Find tags:** genre, year, album and cover from all tag sources, searching harder until the gaps are filled.
3. **Check sound quality:** finds upscaled files and measures loudness (LUFS and ReplayGain tags).
4. **Remove duplicates:** compares by name and by sound, and keeps the copy with the best real quality.
5. **Set cue points:** sections, energy and vocals, with up to 8 Serato hot cues.
6. **Write comments:** for example `[E8] [Vocal] [16B Intro] Intro→Drop→Outro`.
7. **Fill Serato crates** by country and genre, decade, energy, BPM and mood.

<p align="center">
  <img src="docs/screenshot-autopilot.png" alt="Autopilot at work" width="860">
</p>

The window shows each stage live with its speed. **Pause** holds it, Cancel stops safely, and after closing the app, a crash or a power cut it goes on where it stopped. **Undo** takes back the whole run, or only the last stages. Turn on **Preview** to see everything first without changing a file.

**Upkeep:** when nothing else runs and Serato DJ is closed, CrateMate looks after the library by itself. It repairs damaged files where the sound can be saved, fills empty tags, and finds songs your Serato crates have lost. It never changes tags you entered, everything is one step in History, and what you undo isn't done again. The switch and a preview are in Settings → General.

Files with exactly the same content count as one song, whatever their names are.

Lookup results are cached on disk (`catalog.db`, 60 days), so re-runs and later *Fix tags* / *Fix covers* passes don't repeat them.

## Features

In the desktop app, Autopilot does all of this by itself, on what you drop, on your watch folders, or on the whole library with **Fix all now**. The command line also has each step on its own.

### Import pipeline
Import on its own copies songs into the library with clean names and full tags (`--import-only`). These tag sources work together, here and in Autopilot:

| Source | Key | What it gives |
|--------|-----|---------------|
| **Google Search (AI)** | Gemini (built in) | Gemini runs a live Google search for the track (the engine behind Google's AI Mode) and reads genre, release year, artist and title from the results. Answers that didn't come from a search are ignored. |
| **YouTube Music** | none | Official artist and title, the album's release year, cover art |
| **YouTube** | none | Genre from the words in video tags ("tech house", "afrobeats"…); names and year from official videos only |

**Two sources must agree** on genre and year. As soon as they do, the file is tagged and the rest aren't waited for. Where they contradict each other, Google searches again, is told what each one says, and decides from the pages it finds. The year is that of the first release; a remix has its own. Live and other takes of a song don't count, and the length of the file helps to tell. What is still doubtful fills an empty tag but never replaces one, and waits under **Library health → Check these tags** for you to pick. Your pick stays, and a corrected genre is used for the artist's other songs. A genre that doesn't fit the tempo is put on that list too. Google is also searched a few tracks **ahead**, several at once (`CRATEMATE_GOOGLE_PARALLEL`, default 4), so its answer is often ready before the file comes up; files already in the library are never searched. Every answer is cached. After each run a **Tag sources** summary shows how often each source tagged a file first and how fast it answered.

A track still missing genre or year gets a second, deeper Google search, and Google's "too many requests" and server errors are retried.

**Genres** (Settings → Genres & countries): tracks are only tagged with a genre from your list. Every source and AI genre tagging pick from it, and other spellings are mapped onto it (dnb → Drum & Bass, Afro-Pop → Afrobeats). Google answers in a strict format (found, artist, title, genre, year), and a future year is never written.

**Artist and title** change only on a sure match: the source must agree with the filename (≥ 80%), the change must be a close variant (casing, punctuation, full collaboration credits), and it may never drop a co-artist or a subtitle. Names from someone else's YouTube upload are never used. The **mix** (Extended Mix, a remixer's name…) always comes from the filename. A match counts only when both artist and title agree with the filename, so a same-titled track by someone else never tags your file.

**Not taken from the internet:** BPM, key, cues and beatgrids — Serato, Rekordbox or Traktor analyse those from the audio.

### Fix missing covers
Re-scans the library and fetches album art for any files missing cover images, from YouTube Music and YouTube art tracks.

### Fix tags
Updates **genre and year** (and adds cover art where it's missing) for existing library files. Tracks that stay incomplete are searched again with other spellings and deeper Google searches; what still can't be found is kept in a list you can retry (`--retry-tags`). **Artist and title** change only on a sure match (see above), and the file is then renamed to match. Duration, BPM and key are never changed. `--dry-run` shows every change first. Changes are undoable.

### Which files can be tagged
Import, Autopilot, Fix tags, Fix covers, AI genres and the tag editor work on all of these:

| Files | Where the tags go |
|-------|-------------------|
| MP3, M4A, FLAC, WAV, AIFF, OGG, Opus, WMA, WavPack, APE, MP2, Musepack, DSF, and the videos MP4, M4V, MOV, 3GP, WMV | Into the file |
| MKV, MKA, WebM, AVI | Into the file, through FFmpeg, without re-encoding. The new file takes the old one's place only when its sound and picture are exactly the same. AVI has no room for covers, BPM and key; CrateMate keeps those |
| MPG, MPEG, VOB, TS, M2TS, FLV, OGV, raw AAC and AC3 | These can't hold tags reliably, so the file isn't changed. CrateMate keeps the tags (`media_tags.db` in the settings folder) and passes them on to Serato. They stay with the file when it's renamed or moved. Other programs only see the clean file name |

Words like (Official Video) and 1080p leave the name. A song and its video are never treated as duplicates. Cue points, comments and quality checks are for audio files. The numbered parts of a DVD (`VTS_01_1.VOB`) are skipped, because a DVD stops playing when they are renamed.

### Remove duplicates
Autopilot also compares how songs sound, and keeps the copy with the best **real** quality, so a true 320 kbps MP3 beats a FLAC made from a 128 kbps file. The Remove duplicates tool works by name:

Finds duplicate tracks using a two-pass matcher: an exact canonical-key pass (strips generic version labels like Original/Extended/Radio/Club and feat. credits, normalizes collaboration separators) followed by a fuzzy pass (≥92% similarity) to catch typos and subtle variations. **Named remixes, VIPs, dubs, acapellas and instrumentals are treated as different tracks**, and titles that differ only by a number ("Part 1" / "Part 2") are never fuzzy-matched. Shows every group first, then asks you to type `YES`. Removed duplicates go to the [CrateMate trash](#trash), so they can be restored with undo. Keeps the highest-quality version (FLAC > AIFF/WAV > M4A > MP3 > OGG, then largest file). Empty folders left behind after deletion are automatically removed.

### Clean up source folder
Finds files in a source folder that already have a matching copy (same artist, title **and** version) in the library and offers to delete them. Requires explicit typed confirmation, and removed files go to a `.cratemate-trash` folder inside the source folder (undoable). Files inside the library itself are never considered, even if the library lives inside the source folder.

### FLAC to MP3 conversion
Convert FLAC files to 320kbps CBR MP3 using FFmpeg. Available during import (`--mp3` flag) or as a batch operation on existing library files (`--convert-flac`, add `--keep-flac` to keep the originals). Preserves all tags and cover art. FLACs with Serato cue points are left alone, because the MP3 would lose them (`--convert-cued` converts them too). Replaced FLACs go to the trash, so the whole conversion can be undone.

### Batch rename (Gemini AI)
Re-parses existing library filenames using Gemini AI and renames files with cleaner names. Updates artist/title tags to match. Undoable.

### AI genre tagging (Gemini AI)
Classifies tracks into ~30 curated electronic music genres using Gemini. Optionally reorganizes the library into genre subfolders. Processes in batches of 30; tracks in a batch that fails are left untouched. Undoable. Set `GEMINI_MODEL` in `.env` to use a different Gemini model.

### Auto-Cue & Energy Crates
Finds each track's tempo, bars and sections, scores its energy 1–10, and writes Serato hot cues (MP3 and FLAC), an energy comment like `[E8] [Vocal] [16B Intro] Intro→Drop→Outro`, and Serato crates sorted by energy, intro length and vocals.

<p align="center">
  <img src="docs/screenshot-track.png" alt="Track view with waveform, sections and cues" width="860">
</p>

- **Cues you already have are kept** unless you turn on overwriting. Loops, track colour and existing beatgrids are always kept.
- **Your own style:** after five songs with cues you set yourself, the automatic cues go to the same pads and places.
- **Presets:** `automatic`, `mix_points` (with warnings 16 and 8 bars before mixing out), `vocal_sections`, or one learned from tracks you cued yourself.
- **How it listens:** Gemini hears the whole track and names its sections, vocals, energy and mood, while your PC finds the beats, from three short parts when the tempo is steady and from the whole song when it isn't. Every section and cue then starts on beat 1 of a real bar. Songs that were cut or edited get an exact grid for each part. Where Gemini's answer doesn't fit what your PC measures, it hears a few bars around that change again. A small mono copy of each track (about 1 MB for 4 minutes) is sent to Google, once, and a few seconds of it a second time where that is needed. `GEMINI_MODEL` chooses the model. Without a key, the models below do it on your PC; when Gemini can't be reached, a quick and less accurate analysis steps in and those tracks are listened to again next time.
- **The models on your PC:** [Demucs](https://github.com/facebookresearch/demucs) separates drums, bass, vocals and the rest, [Beat This!](https://github.com/CPJKU/beat_this) finds beats and bars, and [All-In-One](https://github.com/mir-aidj/all-in-one) names the sections.
- **Sections:** Intro, Verse, Pre-Chorus, Chorus, Post-Chorus, Bridge, Instrumental, Breakdown, Buildup, Drop, Groove, Break and Outro, with the silence around them as Trim. The offline models also tell apart Main Drop, Solo, Vocal Break and Fade Out. Each starts on a downbeat and has its length in bars, the energy of its drums, bass, vocals and other sounds, and a vocal flag.
- **Track view:** play a song, see its waveform, sections and vocals, watch the section meter count the bars to the next change, jump to any section or cue, and correct names or cues before saving. Corrected sections are remembered, even when the file is renamed, moved or analysed again.
- Section names are an estimate made by listening. The desktop app shows them on a timeline where you can correct them before anything is written.
- Slow songs can be read at double tempo (75 BPM as 150). Files under 30 seconds or over 20 minutes are skipped.
- Crates are only written while Serato DJ is closed, after a ZIP backup in the settings folder.

### Loudness, Rekordbox and Traktor
- **Loudness** writes LUFS and ReplayGain tags. The sound itself isn't changed.
- **Rekordbox and Traktor:** cues, beatgrids and playlists as `rekordbox.xml` or a Traktor `.nml` file you import there.

### Serato follows your files
When CrateMate renames, moves, converts, retags or removes a file, your crates and Serato's library are updated too. This happens only while Serato DJ is closed; otherwise the changes wait. Before every write, the crates and Serato's library are saved as a ZIP in the settings folder (the newest 20 are kept, and every Gig Snapshot), and **Serato backups** restores any of them. The switch to turn this off is on the same page.

### Browse library and Library health
<p align="center">
  <img src="docs/screenshot-library.png" alt="Browse library" width="860">
</p>

A list of every track, kept in `library.db` in the settings folder and updated with **Scan library**. Songs that were analysed show their **structure** as a coloured bar: click a part to play from there, or click the heading to sort by intro, first drop or outro. Search, filter by genre, country, decade, key (including keys that mix), BPM, energy, year, stars, mood or label, and edit tags for one or many tracks. BPM, key, colours and cue points come from Serato. **Library health** counts missing files, unreadable files, gaps in tags, missing covers, low bitrates and crates with missing tracks, lists doubtful tags for you to check, and **Fix all now** runs Autopilot on the whole library. More music folders can be added in Settings; tracks on a drive that isn't connected stay listed. Music videos are listed too.

### Crate Studio
<p align="center">
  <img src="docs/screenshot-crates.png" alt="Crate Studio" width="860">
</p>

All your Serato crates, on every drive, in one tree. Every change is previewed or backed up first and can be undone.

- **Build and arrange:** create, rename, merge, sort and delete crates. Drag a crate into another one or between its neighbours; drag songs to reorder them or onto another crate (with Shift they move).
- **Scan & fix missing songs** looks for lost songs in your music folders and on your drives, and copies them back to where Serato expects them. Or it leaves them where they are and points Serato there. The report lists what was copied, relinked and is still missing.
- **Serato's own library** (`database V2`) is kept in step: songs in crates are listed there, and wrong "missing" marks are cleared.
- **Folder → crates** makes a crate for every folder; **Crate → folder** copies a crate's songs to a stick.
- **Organize library** puts each track into crates by country and genre, decade and year, energy, BPM zone and mood, and keeps them up to date.
- **Smart crates** fill themselves from rules: country, genre, decade, BPM, energy, key, mood, vocals, stars, label and more. Type "90s Ugandan Reggae, 95-112 BPM" and the rules are filled in.
- **Say what to do:** "Organize my Friday crate by country and then by energy" shows the new tree before anything is written. Usual wording works without the internet; with a Gemini key, freer wording does too.
- **Gig Snapshot** (Backups page) saves all crates, Serato's library and CrateMate's database in one ZIP, on this PC or a USB stick.

### Genres and countries
<p align="center">
  <img src="docs/screenshot-genres.png" alt="Global genres and countries" width="860">
</p>

Genres say where the artist is from: Ugandan Dancehall, Naija Afrobeats, UK Drill. Styles that belong to one country keep their name there, such as Amapiano or Kidandali. Settings → **Genres & countries** lists every country with its genres, where you can add your own, set other names for them, and choose the country of artists nobody could place.

### Compare a song list and Playlist links
Paste a chart or open a CSV to see which songs you have, which are unclear, and store links for the rest. A **playlist link** becomes a Serato crate of the songs you own, and new imports are added to it later. Only the song list is read; no music is downloaded.

- **YouTube and YouTube Music:** public playlists and albums, and DJ mixes whose description has a timed tracklist. No account needed.
- **Spotify:** create an app on [Spotify's developer page](https://developer.spotify.com/dashboard) (Spotify asks for a Premium account) with the redirect address `http://127.0.0.1:8898/callback`, paste its Client ID in **Playlist links** and sign in. CrateMate asks only for permission to read playlists. Without this, export the playlist as CSV and use **Compare a song list**.

### Watch folders and Autopilot
While the app is open, folders such as Downloads are checked every 20 seconds, and new songs go through all seven stages of Autopilot by themselves. Your downloads stay where they are. Watching switches itself off if a run fails.

### Mood, sound-alikes and the assistant
<p align="center">
  <img src="docs/screenshot-assistant.png" alt="Assistant" width="860">
</p>

- **Mood:** each track gets one of five DJ moods from its energy, key, drums and vocals. It comes with the cues; there is nothing to start.
- **Compatible next tracks**, under the track view, lists what mixes well after the current song, and why: key, tempo, energy, genre, and how this song's outro goes over the other's intro, without two voices at once.
- **Sound-alikes** compares tracks by sound, key, tempo and energy on your own PC.
- **The assistant** (Gemini) answers questions about your library and suggests crates, searches and tools. It can't change anything itself.

### Getting around
Five sections in the sidebar hold related pages as tabs. Click a section to open it where you left it, or its arrow to see its pages. Right-click a track or crate for everything you can do with it. **F1** shows all shortcuts; the most useful:

| Keys | What they do |
|------|--------------|
| `Ctrl+K` or `/` | Find a track, a page or something to do |
| `Ctrl+1` … `Ctrl+5`, `Ctrl+Tab` | Go to a section, or its next tab |
| `Alt+←` `Alt+→`, mouse side buttons | Back and forward |
| `Ctrl+Enter`, `Ctrl+Shift+Enter` | Preview, or run the tool |
| `Ctrl+Z` | Undo the last change (asks first) |
| `F11` | Full screen, without the taskbar |
| `Space`, `1` … `8`, `←` `→` | Play, jump to a cue, skip 5 seconds |

### What is sent to Google Gemini
| Feature | Sent |
|---------|------|
| Tags, filename fixing, AI genres | Artist, title and file name |
| Unclear song matches | The song names and the closest file names |
| Auto-Cue, for tracks not listened to yet | The whole track as a small mono copy, without its name or tags |
| `--moods` on the command line | A 25-second clip, without the track's name or tags |
| Assistant | Your question, library totals, crate names, and names and tags of the tracks it looks up. No audio or file locations |

### Fake bitrate detection (experimental)
Spectral analysis to identify files that claim to be high-quality but were transcoded from lower bitrate sources. Uses FFT-based frequency cutoff detection with confidence scoring. Requires FFmpeg and numpy.

### Undo
Every operation that changes files can be undone: import, fix tags (tags **and** filenames), tag edits, cue points, crate changes, remove duplicates, clean up source folder, FLAC conversion, batch rename and AI genre tagging/organizing. Undo keeps a history of the last 20 operations — press `u` (or run `--undo`) repeatedly to step further back; each step shows what it will reverse and asks for `YES`. Undo never overwrites a file that has since reappeared at the original location. History is stored in the config folder (`undo_log.json`).

### Trash
CrateMate never deletes your music outright. Duplicates, cleaned-up source files and converted FLACs are moved to a hidden `.cratemate-trash` folder on the same drive (instant, no copying), where undo can restore them. They don't count as library tracks. When you're happy, **`t` Empty trash** (or `--empty-trash`) frees the space for good — undo steps that relied on those files are removed from the history at the same time.

### Live progress
Long-running operations show a single-line progress indicator with counter, ETA, and a static waveform — `♪ Analyzing  47/200 · ~12s left  ▁▂▃▄▅▆▇  ♪`. The bar overwrites itself in place and steps out of the way before per-file output and confirmation prompts, so output and YES/N input are always cleanly visible.

## Interactive menu

```
  Import
  1  Import folder
  2  Clean up source folder

  Library
  3  Fix missing covers
  4  Fix tags (YouTube Music, YouTube, Google)
  5  Remove duplicates
  6  Convert FLACs to MP3
  7  Batch rename files (Gemini)

  AI & Analysis
  8  AI genre tagging (Gemini)
  9  Detect fake bitrates (experimental)
  10 Auto-Cue & Energy Crates
  11 Library health

  o  Open library   u  Undo last   t  Empty trash   s  Settings   q  Quit
```

## CLI reference

```bash
# Autopilot and import
cratemate ~/Downloads/music                    # Autopilot: all seven stages, one undo
cratemate set.m3u8 --dry-run                   # preview without changing anything
cratemate ~/Downloads/music --import-only      # only copy, clean the names and tag
cratemate ~/Downloads/music --gemini           # import, with Gemini reading the names
cratemate ~/Downloads/music --mp3              # import and convert FLACs to MP3
cratemate ~/Downloads/music --library ~/Music/MyLibrary   # custom library path

# Library maintenance
cratemate --fix-covers                         # fetch missing cover art
cratemate --fix-tags                           # update tags from all sources
cratemate --retry-tags                         # search again for what couldn't be found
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
cratemate --loudness                           # write LUFS and ReplayGain tags

# Cue points, energy and Serato crates
cratemate --tracksense                         # whole library: cues + energy comments
cratemate --tracksense all-crates              # every track in your Serato crates
cratemate --tracksense "House/Deep" --cue-preset mix_points --serato-crates
cratemate --tracksense /path/to/folder --overwrite-cues
cratemate --rekordbox                          # cues, grids and playlists for Rekordbox
cratemate --traktor                            # the same for Traktor
cratemate --learn-cues "My cued crate"         # learn a preset, then --cue-preset custom

# Library, Serato and crates
cratemate --scan                               # update the track list
cratemate --health                             # what is missing or broken
cratemate --sort-crate "House/Deep"            # harmonic mix order (or --by bpm, energy, artist…)
cratemate --smart-crates                       # refresh your smart crates in Serato
cratemate --crate-template genre,decade,energy
cratemate --organize-crates                    # crates by country, genre, decade, energy, BPM and mood
cratemate --smart-crate "Island" "90s & 2000s Ugandan Reggae, 95-112 BPM"
cratemate --crate-list                         # every crate on every drive; also --crate-create, --crate-rename, --crate-delete
cratemate --crate-repair                       # find missing songs (--relink-only: don't copy them)
cratemate --folders-to-crates "D:\Music\Sets"
cratemate --crates-to-folders "House/Deep" --out /media/usb --numbered
cratemate --crate-command "Organize my Friday crate by genre and then by energy"
cratemate --crate-sync                         # bring Serato's library in step with the crates
cratemate --serato-sync                        # write waiting changes (close Serato DJ first)
cratemate --serato-backups                     # list backups; --restore-serato NAME puts one back

# New music
cratemate --compare wishlist.csv               # which songs you have
cratemate --playlist "https://music.youtube.com/playlist?list=..."
cratemate --import-new                         # Autopilot on what's new in the watch folders

# Mood and sound-alikes
cratemate --moods                              # Gemini listens to 25 seconds of each track
cratemate --similar "Artist - Title.mp3"

# Undo & trash
cratemate --undo                               # reverse the most recent operation (repeat to go back further)
cratemate --empty-trash                        # permanently delete trashed duplicates / sources / FLACs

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
| `undo_log.json` | Undo history |
| `library.db` | Track list, ratings, labels and moods |
| `catalog.db` | Online lookups and song analyses, so nothing is done twice |
| Serato backup ZIPs | Your crates and Serato's library, saved before each change |

On first run, a setup wizard walks through everything. Change settings anytime via the `s` menu option.

### API keys

There is one key, and it's optional: YouTube Music and YouTube need none. Without a Gemini key, Google Search (AI) and the AI tools are skipped. In the desktop app, add it under **Settings → Online services**.

| Key | Purpose | Get it |
|-----|---------|--------|
| `GEMINI_API_KEY` | Google Search (AI) tags, AI filename parsing, batch rename, genre tagging, mood, unclear song matches, assistant | [Google AI Studio](https://aistudio.google.com/apikey) |

> **Google Search (AI) has limits and can cost money.** Grounding with Google Search is a Gemini API feature with a free allowance and then a per-search price ([pricing](https://ai.google.dev/gemini-api/docs/pricing)); every track is one search, cached afterwards. When the key's quota runs out, CrateMate says so once and carries on with YouTube for the rest of the run. Scraping google.com or AI Mode directly isn't supported by Google and would be blocked, so CrateMate doesn't do it.

Copy `.env.example` to `.env` in the config folder and fill in your keys, or use the built-in setup wizard / Settings menu (enter `-` to clear a key). For a portable Windows install, a `.env` next to `CrateMate.exe` also works.

#### Keys built into a release

So that the app works right after installing, a release can come with keys already included. Add `GEMINI_API_KEY` as a **repository secret** (GitHub → Settings → Secrets and variables → Actions). Release builds (tags and `main`) put them inside the app. They are never committed to the repository or included in branch or pull-request builds. Settings shows them as **Built in**. A key the user saves replaces the built-in one, and removing it switches back.

> **Built-in keys can be extracted.** Anyone who downloads a public release can pull them out of the program, so treat them as shared. Every user's Google searches count against it: set a spending cap in Google Cloud (or use a free-tier key), watch its usage, and rotate them if they're abused: update the secret and publish a new release.

## Dependencies

| Package | Purpose |
|---------|---------|
| [mediafile](https://pypi.org/project/mediafile/) | Read/write audio metadata (ID3, FLAC, Vorbis tags) |
| [requests](https://pypi.org/project/requests/) | HTTP client for Gemini (Google Search grounding) and artwork |
| [ytmusicapi](https://pypi.org/project/ytmusicapi/) | YouTube Music and YouTube search, video tags (no account needed) |
| [Pillow](https://pypi.org/project/pillow/) | Resize album art before embedding |
| [python-dotenv](https://pypi.org/project/python-dotenv/) | Load API keys from `.env` files |

**Optional system dependencies:**

| Dependency | Purpose | Install |
|------------|---------|---------|
| FFmpeg | FLAC-to-MP3 conversion, bitrate detection | `brew install ffmpeg` / `apt install ffmpeg` / `winget install Gyan.FFmpeg` |
| numpy, scipy, onnxruntime | Song sections, energy and fake bitrate detection | Installed automatically |

## Project structure

```
cratemate/                   # All music logic, one file per area (tags, cues, crates...)
cratemate.py                 # Starts the command line version
cratemate_engine.py          # JSON-lines bridge the desktop app talks to
desktop/                     # Windows desktop app: Tauri 2 (Rust) + React + TypeScript
tests/                       # Offline test suite (pytest), incl. the engine protocol
packaging/build_windows.py   # Builds CrateMate.exe / cratemate-engine.exe with PyInstaller
packaging/make_icon.py       # Generates the app icon
.github/workflows/           # CI: tests on Windows + Linux, builds and publishes the .exe on tags
CHANGELOG.md                 # Release notes
pyproject.toml               # Package metadata and dependencies
requirements.txt             # Dependency list for pip install -r
.env.example                 # Template for API keys
LICENSE                      # MIT license
```

### How the desktop app is built

The desktop app is a thin, fast native shell around the same tested core the command line uses:

- **Tauri 2 (Rust)** for the window and installer. It uses the WebView2 runtime built into Windows instead of shipping its own browser like Electron, so the app shell itself is only a few MB. Most of the installer is the listening models, FFmpeg and the audio engine.
- **React + TypeScript** (Vite) for the interface.
- **The Python core** (`cratemate/`) runs as a hidden background engine (`cratemate-engine.exe`, built with PyInstaller). It talks to the UI with one JSON message per line: progress, results, confirmation requests and cancel. So every feature works exactly as tested, with no rewrite risk.

See [desktop/README.md](desktop/README.md) to run it in development.

### Building the Windows app yourself

```powershell
pip install -r requirements.txt pyinstaller
python packaging/build_windows.py      # → dist\CrateMate.exe and a release zip
```

Add `--ffmpeg-dir <unzipped LGPL FFmpeg build>` to the `package` step to also produce the `-with-ffmpeg` zip.

Releases are built automatically: pushing a tag like `v2.0.0` (matching `VERSION` in `cratemate/core.py`) runs the tests, builds the .exe on a Windows runner, bundles a verified LGPL FFmpeg build, runs end-to-end tests of the real .exe (import, duplicates, trash, undo, FLAC→MP3), builds the desktop installer (which is then installed silently and smoke-tested on the runner), and publishes a GitHub release. Creating a release on github.com for that tag does the same. Every branch push runs the same build and uploads the zips as a workflow artifact.

**Automatic updates:** add the repository secret `TAURI_SIGNING_PRIVATE_KEY` (the private key whose public half is `plugins.updater.pubkey` in `desktop/src-tauri/tauri.conf.json`), plus `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` if the key has one. Each release then also publishes the installer's `.sig` and a `latest.json`, which installed apps read from `releases/latest/download/latest.json`. Without the secret the installers are still built, just without update files. Keep a backup of the private key: if it's lost, installed copies can't verify future updates and users must reinstall by hand. To use your own key, run `npx tauri signer generate -w cratemate-updater.key` in `desktop/`, then replace the pubkey in `tauri.conf.json` with the contents of the `.pub` file.

**Code signing (optional):** add repository secrets `WINDOWS_CERT_PFX_BASE64` (your code-signing certificate's `.pfx`, base64-encoded) and `WINDOWS_CERT_PASSWORD`; the workflow then signs `CrateMate.exe` and the desktop installers, which removes the SmartScreen warning (immediately with an EV certificate, or once a standard certificate builds reputation).

## License

MIT

---

*Built with [Claude Code](https://claude.ai/code)*
