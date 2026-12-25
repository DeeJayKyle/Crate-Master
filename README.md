# CrateMate

<p align="center">
  <img src="logo.png" alt="CrateMate" width="500">
</p>

[![Windows app](https://github.com/deejaykyle/crate-master/actions/workflows/release-windows.yml/badge.svg)](https://github.com/deejaykyle/crate-master/actions/workflows/release-windows.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB.svg)](https://python.org)

A Windows desktop app (and command-line tool) that cleans up downloaded music files and organizes them into a DJ-ready library. Drop music on it and Autopilot cleans the names, finds genre and year, checks the sound quality, removes duplicates, sets Serato cue points and fills your Serato crates, all in one run you can undo with one click. Windows users get a full desktop app with an installer; the command-line version runs on Windows, macOS and Linux.

<p align="center">
  <img src="docs/screenshot-dashboard.png" alt="CrateMate desktop app" width="860">
</p>

**Your originals are never touched.** CrateMate copies songs into your library; the files you drop stay where they are. Songs already in your library are improved in place, and every change can be undone.

## Why this exists

I built this because I needed something specifically for electronic music and DJing. General-purpose taggers like beets and MusicBrainz Picard are great tools, but my workflow needed something more opinionated: for electronic music the correct metadata is almost always already in the filename, so I wanted a tool that trusts the filename first, fetches art and genre automatically, and gets out of the way.

CrateMate takes a messy downloads folder and turns it into a clean, tagged library ready for Rekordbox, Traktor, or Serato with zero manual matching.

## Quick start

### Windows desktop app (recommended)

1. From the [latest release](https://github.com/deejaykyle/crate-master/releases/latest), download **`CrateMate-<version>-Setup.exe`** (or the `.msi` for managed/IT installs).
2. Run it. It installs for your user only — no admin rights needed — and adds CrateMate to the Start menu.

Everything is included: FFmpeg, the listening models that find song sections, and the tool that finds duplicates by sound. Nothing else needs installing, and all listening happens on your PC. Every tool has a **Preview** button that shows exactly what would change, destructive steps show the exact files in a confirmation dialog, progress is live with a Cancel button, and **History & trash** undoes any operation. Drop music anywhere on the window to start Autopilot. Light and dark themes follow Windows.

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

Drop files, folders, playlists (`.m3u`, `.m3u8`, `.pls`) or Serato crates on the window, or run `cratemate <folder>`. **Autopilot** starts at once and does three things:

1. **Clean names:** artist, title and mix from the file name, its tags or Gemini. New songs are copied into the library; songs already there are renamed in place.
2. **Tagging:** looks up genre, mood and year online. A song it has tagged carries a mark inside the file and is skipped the next time. "Other" doesn't count as a genre: such songs are looked up again.
3. **Auto-cue:** finds the song's sections, energy and vocals on your PC, and sets up to 8 Serato hot cues and a comment such as `[E8] [Vocal] [16B Intro] Intro→Drop→Outro`.

Tagging and auto-cue run side by side, and each file is written once. Everything else, such as duplicates, sound quality, loudness, crates and exports, only runs when you start it, each from a page of its own.

<p align="center">
  <img src="docs/screenshot-autopilot.png" alt="Autopilot at work" width="860">
</p>

The window shows each stage live with its speed. **Pause** holds it, Cancel stops safely, and after closing the app, a crash or a power cut it goes on where it stopped. **Undo** takes back the whole run, or only its names, tags or cues. Turn on **Preview** to see everything first without changing a file.

**Upkeep:** when nothing else runs and Serato DJ is closed, CrateMate looks after the library by itself. It repairs damaged files where the sound can be saved, fills empty tags, and finds songs your Serato crates have lost. It never changes tags you entered, everything is one step in History, and what you undo isn't done again. The switch and a preview are in Settings → General.

Files with exactly the same content count as one song, whatever their names are.

Lookup results are cached on disk (`catalog.db`, 60 days), so re-runs and later *Fix tags* passes don't repeat them.

## Features

Autopilot does names, tags and cues, on what you drop, on your watch folders, or on the whole library with **Run Autopilot**. The desktop app has the other jobs under **Tools**, **Library** and **Cues & crates**, and the command line has each on its own.

### Import pipeline
Import on its own copies songs into the library with clean names and full tags (`--import-only`). These tag sources work together, here and in Autopilot:

| Tier | Key | What it does |
|------|-----|--------------|
| **Cache** | none | What was found in the last 60 days, and what is known about the artist: country and usual genre. |
| **1. YouTube** | none | YouTube Music and YouTube, many songs at once: the album's release year, and genre words in the video tags. |
| **2. Gemini** | Gemini | 30 songs in one request, answered from what the model knows. It gets YouTube's hints, the artist's profile, the BPM and key your file already has, and your genre rules that fit. |
| **3. Google Search (AI)** | Gemini | Gemini runs a live Google search for one song. Only for songs the first two leave open. |

**When Google is searched:** Gemini is less sure than the threshold, says the song needs a search, doesn't know the year, or names a year more than one off YouTube's. The threshold is under **Settings → Online services → Search AI trigger mode**: Ultra-Fast (0.65), Balanced (0.80) or Strict (0.92). `CRATEMATE_SEARCH_THRESHOLD` in `.env` overrides it, and `CRATEMATE_GOOGLE_PARALLEL` (default 4) sets how many searches run at once.

**Google's limits never hold up a run.** Songs that couldn't be asked about get the best answer there is and go on a list; Upkeep asks again later, and then may replace that first guess.

After each run a **Tag sources** summary shows which share of the songs each tier settled.

**What is doubtful** fills an empty tag but never replaces one. Where the sources contradict each other, the song waits under **Library health → Check these tags** for you to pick. Your pick stays, and a corrected genre is used for the artist's other songs. The year is that of the first release; a remix has its own. Words that record pools add, such as (Intro), (Clean) or (Extended), are left out of the search; named remixes and VIPs stay in.

**Genres** (Settings → Genres & countries): tracks are only tagged with a genre from your list, and other spellings are mapped onto it (dnb → Drum & Bass, Afro-Pop → Afrobeats).

**Genre rules** (same page, and in the command line's Settings) say what tells a genre: its country, keywords, and artists who stand for it. Electronic, Caribbean and African styles come with rules, for example Kidandali, Ugandan Dancehall, Soukous, Ndombolo, Lingala, Amapiano and Naija Afrobeat. Change them or add your own; they are kept as `genre_rules` in `config.json`:

```json
{"genre_rules": {"Zed Beats": {"country": "Zambia", "keywords": ["zambian music"], "seed_artists": ["Yo Maps"]}}}
```

**Only genre, mood and year** come from the internet. Artist, title and mix come from the file name, and a cover already in the file stays as it is. An answer from YouTube or Google counts only when both artist and title agree with the file name.

**BPM and key are Serato's.** CrateMate doesn't measure them and never changes them; it reads the tags Serato, rekordbox or Traktor wrote. So analyse new songs in Serato to have them in crates, playing orders and smart rules that use BPM or key.

### Fix tags
Updates **genre, mood and year** for existing library files. What can't be found is kept in a list you can retry (`--retry-tags`). Empty artist and title tags are filled in from the file name. Everything else in the file stays as it is. `--dry-run` shows every change first. Changes are undoable.

### Which files can be tagged
Import, Autopilot, Fix tags, AI genres and the tag editor work on all of these:

| Files | Where the tags go |
|-------|-------------------|
| MP3, M4A, FLAC, WAV, AIFF, OGG, Opus, WMA, WavPack, APE, MP2, Musepack, DSF, and the videos MP4, M4V, MOV, 3GP, WMV | Into the file |
| MKV, MKA, WebM, AVI | Into the file, through FFmpeg, without re-encoding. The new file takes the old one's place only when its sound and picture are exactly the same. AVI has no room for covers, BPM and key; CrateMate keeps those |
| MPG, MPEG, VOB, TS, M2TS, FLV, OGV, raw AAC and AC3 | These can't hold tags reliably, so the file isn't changed. CrateMate keeps the tags (`media_tags.db` in the settings folder) and passes them on to Serato. They stay with the file when it's renamed or moved. Other programs only see the clean file name |

Words like (Official Video) and 1080p leave the name. A song and its video are never treated as duplicates. Cue points, comments and quality checks are for audio files. The numbered parts of a DVD (`VTS_01_1.VOB`) are skipped, because a DVD stops playing when they are renamed.

### Remove duplicates
Compares names and how songs sound, and keeps the copy with the best **real** quality, so a true 320 kbps MP3 beats a FLAC made from a 128 kbps file. By name it works like this:

Finds duplicate tracks using a two-pass matcher: an exact canonical-key pass (strips generic version labels like Original/Extended/Radio/Club and feat. credits, normalizes collaboration separators) followed by a fuzzy pass (≥92% similarity) to catch typos and subtle variations. **Named remixes, VIPs, dubs, acapellas and instrumentals are treated as different tracks**, and titles that differ only by a number ("Part 1" / "Part 2") are never fuzzy-matched. Shows every group first, then asks you to type `YES`. Removed duplicates go to the [CrateMate trash](#trash), so they can be restored with undo. Keeps the highest-quality version (FLAC > AIFF/WAV > M4A > MP3 > OGG, then largest file). Empty folders left behind after deletion are automatically removed.

### Clean up source folder
Finds files in a source folder that already have a matching copy (same artist, title **and** version) in the library and offers to delete them. Requires explicit typed confirmation, and removed files go to a `.cratemate-trash` folder inside the source folder (undoable). Files inside the library itself are never considered, even if the library lives inside the source folder.

### FLAC to MP3 conversion
Convert FLAC files to 320kbps CBR MP3 using FFmpeg. Available during import (`--mp3` flag) or as a batch operation on existing library files (`--convert-flac`, add `--keep-flac` to keep the originals). Preserves all tags and cover art. FLACs with Serato cue points are left alone, because the MP3 would lose them (`--convert-cued` converts them too). Replaced FLACs go to the trash, so the whole conversion can be undone.

### Batch rename (Gemini AI)
Re-parses existing library filenames using Gemini AI and renames files with cleaner names. Updates artist/title tags to match. Undoable.

### AI genre tagging (Gemini AI)
Sets the genre of every track, through the tiers above. Optionally reorganizes the library into genre subfolders. Undoable. Set `GEMINI_MODEL` in `.env` to use another Gemini model (default `gemini-3.8-flash`; `gemini-3.5-flash-lite` is quicker and cheaper, and steps in when the default isn't available to your key).

### Auto-Cue & Energy Crates
Finds each track's bars and sections, scores its energy 1–10, and writes Serato hot cues (MP3, FLAC, M4A, MP4, M4V, MOV, MKV and WebM), an energy comment like `[E8] [Vocal] [16B Intro] Intro→Drop→Outro`, and Serato crates sorted by energy, intro length and vocals.

<p align="center">
  <img src="docs/screenshot-track.png" alt="Track view with waveform, sections and cues" width="860">
</p>

- **Cues you already have are kept** unless you turn on overwriting. Loops, track colour and existing beatgrids are always kept.
- **Your own style:** after five songs with cues you set yourself, the automatic cues go to the same pads and places.
- **Presets:** `automatic`, `mix_points` (with warnings 16 and 8 bars before mixing out), `vocal_sections`, or one learned from tracks you cued yourself.
- **How it listens:** only on your PC; no sound is sent anywhere. [Beat This!](https://github.com/CPJKU/beat_this) finds the bars, helped by the BPM Serato wrote into the file. Sections come from where the music changes and from how loud, deep and sung each part is.
- **Exact listening** (Auto-Cue page, or `--exact-cues on`) uses larger models: [Demucs](https://github.com/facebookresearch/demucs) separates vocals, drums, bass and the rest, once. From those, [Beat This!](https://github.com/CPJKU/beat_this) finds the bars and [All-In-One](https://github.com/mir-aidj/all-in-one) the sections. Every section and cue then starts on beat 1 of a real bar, and energy and vocals are measured from the separated sounds. BPM tags and Serato's beatgrids are not touched.
- **Speed:** 2 to 3 seconds a song on a 4-core processor. Exact listening takes a minute or more a song there; it is meant for PCs with a good graphics card. A graphics card is used when there is one: DirectML on Windows (NVIDIA, AMD, Intel), otherwise CUDA. Each song is listened to once and then remembered. `OMP_NUM_THREADS` sets the threads (default: the real cores), `CRATEMATE_CPU=1` leaves the graphics card alone.
- **Without the models** (they come with the installer) the bars are found from the BPM tag alone, which is less accurate.
- **Sections:** Intro, Verse, Pre-Chorus, Chorus, Post-Chorus, Bridge, Instrumental, Breakdown, Buildup, Drop, Groove, Break and Outro, with the silence around them as Trim. The models also tell apart Main Drop, Solo, Vocal Break and Fade Out. Each starts on a downbeat and has its length in bars, the energy of its drums, bass, vocals and other sounds, and a vocal flag.
- **Track view:** play a song, see its waveform, sections and vocals, watch the section meter count the bars to the next change, jump to any section or cue, and correct names or cues before saving. Corrected sections are remembered, even when the file is renamed, moved or analysed again.
- Section names are an estimate made by listening. The desktop app shows them on a timeline where you can correct them before anything is written.
- Files under 30 seconds or over 20 minutes are skipped.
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

A list of every track, kept in `library.db` in the settings folder and updated with **Scan library**. Songs that were analysed show their **structure** as a coloured bar: click a part to play from there, or click the heading to sort by intro, first drop or outro. Search, filter by genre, country, decade, key (including keys that mix), BPM, energy, year, stars, mood or label, and edit tags for one or many tracks. BPM, key, colours and cue points come from Serato. **Library health** counts missing files, unreadable files, gaps in tags, low bitrates and crates with missing tracks, lists doubtful tags for you to check, and **Fix all now** runs Autopilot on the whole library. More music folders can be added in Settings; tracks on a drive that isn't connected stay listed. Music videos are listed too.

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

### djay Pro link
Copies the cues and loops djay Pro set into your files as Serato hot cues, with their names and colours, and makes crates of its playlists and history (**Cues & crates → djay Pro link**, or `--djay`).

1. In djay, right-click a playlist in My Collection and choose **Save Magic Cue Points**. Magic Cues that aren't saved are gone when the song leaves the deck.
2. In CrateMate, choose **Preview**, then **Copy cues**.
3. Load the song in Serato again to see them.

- djay's library (`Music\djay\djay Media Library`) is read from a copy and never changed.
- Up to 8 cues and 8 loops for each file, and a BPM and key where it has none.
- Crates come under `djay` once Serato is closed. Smart playlists and djay's sections aren't copied.
- Cues you set in Serato stay unless you choose to replace them. **Copy new cues by itself** follows djay's changes while Serato is closed.
- djay's file format isn't documented. When a new version of djay changes it, CrateMate says so and writes nothing. Made with djay Pro 6 for Windows.

### Videos to MP4
Serato can't open MKV and WebM. **Tools → Videos to MP4** (`--convert-videos`) makes an MP4 of each one in your library, with its tags, cover and cues. H.264 pictures and AAC sound are copied as they are; anything else is converted, which takes a while for long videos. The originals go to CrateMate's trash unless you keep them (`--keep-videos`).

### Watch folders and Autopilot
While the app is open, folders such as Downloads are checked every 20 seconds, and new songs go through Autopilot by themselves. Your downloads stay where they are. Watching switches itself off if a run fails.

### Mood, sound-alikes and the assistant
<p align="center">
  <img src="docs/screenshot-assistant.png" alt="Assistant" width="860">
</p>

- **Mood:** each track gets one of five DJ moods. It is looked up with the genre and written to the file; for songs nobody knows, it comes from the energy, key, drums and vocals.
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
| Tags (genre, mood, year) | Artist, title, mix, file name and length, the file's BPM and key, what YouTube says, and what is known about the artist |
| Filename fixing | File name |
| Unclear song matches | The song names and the closest file names |
| Assistant | Your question, library totals, crate names, and names and tags of the tracks it looks up |

Sound and file locations are never sent.

### Fake bitrate detection (experimental)
Spectral analysis to identify files that claim to be high-quality but were transcoded from lower bitrate sources. Uses FFT-based frequency cutoff detection with confidence scoring. Requires FFmpeg and numpy.

### Undo
Every operation that changes files can be undone: import, fix tags (tags **and** filenames), tag edits, cue points, crate changes, remove duplicates, clean up source folder, FLAC conversion, batch rename and AI genre tagging/organizing. The last 20 operations are kept, and **each can be undone on its own**, also one from the middle, and also a single stage of an Autopilot run. What you did afterwards stays: a tag you changed again later keeps its newer value. In the app each row in History has its own Undo; on the command line `--history` lists them and `--undo 3 --stage Auto-cue` picks one. Undo never overwrites a file that has since reappeared at the original location. History is stored in the config folder (`undo_log.json`).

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
  3  Fix tags: genre and year
  4  Remove duplicates
  5  Convert FLACs to MP3
  6  Batch rename files (Gemini)

  AI & Analysis
  7  AI genre tagging (Gemini)
  8  Detect fake bitrates (experimental)
  9  Auto-detect song parts, energy tags & Serato crates
  10 Library health
  11 Serato Crate Studio

  o  Open library   u  Undo   t  Empty trash   s  Settings   q  Quit
```

## CLI reference

```bash
# Autopilot and import
cratemate ~/Downloads/music                    # Autopilot: names, tags and cues, one undo
cratemate set.m3u8 --dry-run                   # preview without changing anything
cratemate ~/Downloads/music --import-only      # only copy, clean the names and tag
cratemate ~/Downloads/music --gemini           # import, with Gemini reading the names
cratemate ~/Downloads/music --mp3              # import and convert FLACs to MP3
cratemate ~/Downloads/music --library ~/Music/MyLibrary   # custom library path

# Library maintenance
cratemate --clean-names                        # "Artist - Title (Mix)" for every file
cratemate --fix-tags                           # tag songs that aren't tagged yet (--everything: all of them)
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
cratemate --djay                               # cues from djay Pro into your files, for Serato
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
cratemate --moods                              # looks up the mood of songs that have none
cratemate --similar "Artist - Title.mp3"

# Undo & trash
cratemate --undo                               # reverse the most recent operation
cratemate --history                            # what can be undone
cratemate --undo 3 --stage Tagging             # only the 3rd newest, and only its tags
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

All config lives in one folder — `~/.config/cratemate/` on macOS/Linux, `%APPDATA%\CrateMate\` on Windows (an existing `~/.config/cratemate` is still used if present). Set `CRATEMATE_CONFIG_DIR` to override; **Settings → 6** opens it.

| File | Purpose |
|------|---------|
| `config.json` | Library path and preferences |
| `.env` | API key and settings such as `GEMINI_MODEL` |
| `undo_log.json` | Undo history |
| `library.db` | Track list, ratings, labels and moods |
| `catalog.db` | Online lookups and song analyses, so nothing is done twice |
| Serato backup ZIPs | Your crates and Serato's library, saved before each change |

On first run, a setup wizard walks through everything. Change settings anytime via the `s` menu option.

### API keys

There is one key, and it's optional: YouTube Music and YouTube need none. Without a Gemini key, Google Search (AI) and the AI tools are skipped. In the desktop app, add it under **Settings → Online services**.

| Key | Purpose | Get it |
|-----|---------|--------|
| `GEMINI_API_KEY` | Genre, mood and year from Gemini and Google Search, AI filename parsing, batch rename, unclear song matches, assistant | [Google AI Studio](https://aistudio.google.com/apikey) |

> **Google Search (AI) has limits and can cost money.** Grounding with Google Search is a Gemini API feature with a free allowance and then a per-search price ([pricing](https://ai.google.dev/gemini-api/docs/pricing)); only songs that need it are searched, and answers are cached. When the key's quota runs out, CrateMate says so once, carries on, and searches the rest later. Scraping google.com or AI Mode directly isn't supported by Google and would be blocked, so CrateMate doesn't do it.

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
packaging/export_onnx.py     # Makes the listening models (packaging/models/*.onnx)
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

The listening models aren't in the repository. Make them once, in an environment of its own (it needs PyTorch and downloads the original weights):

```powershell
pip install -r packaging/requirements-models.txt
python packaging/export_onnx.py        # → packaging\models\*.onnx
```

They are then added to the zip and the installer by themselves, next to the program: inside a single-file program they would be unpacked at every start. The Windows build needs `onnxruntime-directml`, which `requirements.txt` installs there; with the plain `onnxruntime` it stops.

Add `--ffmpeg-dir <unzipped LGPL FFmpeg build>` to the `package` step to also produce the `-with-ffmpeg` zip.

Releases are published automatically: when a new `VERSION` in `cratemate/core.py` reaches `main` (the desktop app's version files must match it), or a tag like `v2.0.0` for it is pushed, GitHub runs the tests, builds the .exe on a Windows runner, bundles a verified LGPL FFmpeg build, runs end-to-end tests of the real .exe (import, duplicates, trash, undo, FLAC→MP3), builds the desktop installer (which is then installed silently and smoke-tested on the runner), and publishes a GitHub release. Creating a release on github.com for that tag does the same. If a test or build fails, nothing is published, and pushes to `main` that keep the version publish nothing new. Every branch push runs the same build and uploads the zips as a workflow artifact.

**Automatic updates:** add the repository secret `TAURI_SIGNING_PRIVATE_KEY` (the private key whose public half is `plugins.updater.pubkey` in `desktop/src-tauri/tauri.conf.json`), plus `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` if the key has one. Each release then also publishes the installer's `.sig` and a `latest.json`, which installed apps read from `releases/latest/download/latest.json`. Without the secret the installers are still built, just without update files. Keep a backup of the private key: if it's lost, installed copies can't verify future updates and users must reinstall by hand. To use your own key, run `npx tauri signer generate -w cratemate-updater.key` in `desktop/`, then replace the pubkey in `tauri.conf.json` with the contents of the `.pub` file.

**Code signing (optional):** add repository secrets `WINDOWS_CERT_PFX_BASE64` (your code-signing certificate's `.pfx`, base64-encoded) and `WINDOWS_CERT_PASSWORD`; the workflow then signs `CrateMate.exe` and the desktop installers, which removes the SmartScreen warning (immediately with an EV certificate, or once a standard certificate builds reputation).

## License

MIT

---

*Built with [Claude Code](https://claude.ai/code)*
