# Work plan: CrateMate 3.0

Status: **stages 1 to 6 built; stage 7 waits for the owner's hand test and OK.** Written 23 December 2026.

Everything below ships together as one release, **v3.0.0**. Work happens in stages on the development branch. A stage is finished when its tests pass and its boxes are ticked here. No version is published before stage 7.

## Rules for every stage

- Preview (`--dry-run`) and undo (`undo_log.json`) for everything that changes a file or a crate.
- Serato's files change only while Serato DJ is closed, after a ZIP backup. If Serato is open, the change waits in a queue.
- Core logic lives in `cratemate/`, the app talks to it through `cratemate_engine.py`, and the screens live in `desktop/`.
- Each stage adds Python tests, engine protocol tests and UI tests. All existing tests keep passing.
- Installer size is not a limit (owner's decision), so `librosa` and `scipy` are used.

## Stage 1: Auto-Cue & Energy Crates

- [x] Analyzer: tempo, beats, bars, 14 section types, vocal activity, energy 1–10 per section, intro length
- [x] Results kept in `catalog_cache.json`, keyed by the audio itself, so writing tags doesn't cause a new analysis
- [x] Cue presets (automatic, mix points, vocal sections, custom) and learning a preset from cued tracks
- [x] Comment tags such as `[E8] [Vocal] [16B Intro] Intro→Drop→Outro`; the DJ's own notes stay
- [x] Serato hot cues 1–8 and beatgrid for MP3 and FLAC; existing cues are kept unless overwriting is on
- [x] Works on the library, all Serato crates, one crate, or a folder or track
- [x] Serato crates by energy and mix use, merged into existing crates without duplicates
- [x] Serato base used by all later stages: find `_Serato_`, check that Serato is closed, back up, read and write crates
- [x] Undo for cues, beatgrid, comments and crates
- [x] Command-line flags, menu item 10, engine tasks, the app page with an editable timeline, and section colours in Settings
- [x] `tests/test_tracksense.py` with generated WAV, MP3 and FLAC audio
- [ ] Hand check by the owner: cue a **copy** of one MP3 and one FLAC, and look at them in Serato

## Stage 2: Serato safety

- [x] Serato follows files: crates and library are updated after rename, move, convert, remove duplicates and undo
- [x] Serato sees new tags: genre and year are written into Serato's library after Fix tags and AI genres
- [x] Serato backups page: list and restore

## Stage 3: Library

- [x] Track database (SQLite, part of Python, so no extra size)
- [x] Library browser: search, sort, filter, edit tags with undo
- [x] Several music folders, with offline drives
- [x] Library health page
- [x] Ratings and own labels
- [x] Serato BPM and key; Serato cues and colours shown, with a warning before converting a FLAC that has cues
- [x] Music videos
- [x] Quick search (Ctrl+K) and shortcuts

## Stage 4: Crates

- [x] Serato crate manager: rename, move, merge, sort, delete, remove missing tracks
- [x] Harmonic crate order (Camelot key, then BPM)
- [x] Smart crates from rules, and crate templates such as Genre → Decade → Energy

## Stage 5: New music

- [x] Compare a song list (pasted text or CSV), with store links for missing songs
- [x] Playlist links to crates (Spotify, YouTube, YouTube DJ mixes)
- [x] Smarter song matching with Gemini for unclear matches
- [x] Watch folder
- [x] Review changes first: tick or reject each change in Fix tags

## Stage 6: AI

- [x] Mood from a 25-second clip (Gemini)
- [x] Sound-alikes, and tracks that fit a crate
- [x] Assistant chat that only suggests actions
- [x] Autopilot: import and tag new songs from the watch folder

## Autopilot and accuracy (added later, see [AUTOPILOT_SPEC.md](AUTOPILOT_SPEC.md))

- [x] Seven stages on whatever is dropped, one undo with checkpoints
- [x] Searching Google and YouTube until tags are found (Deezer, MusicBrainz, Discogs and AcoustID were tried and removed at the owner's request)
- [x] Tags for music videos and every other common format (MKV, AVI, MPG, VOB...)
- [x] Listening models for sections, beats and vocals, measured on hand-labelled songs
- [x] Loudness, duplicates by sound, Rekordbox and Traktor export
- [x] Drop overlay with live stages, track view with player, tidier sidebar and home page

## Crate Studio, genres by country, last upgrades (added later)

- [x] Crate Studio: all drives, missing songs, Serato's library file, folders and crates, commands, drag and drop
- [x] Genres linked to countries, five moods, crates by country, decade, energy, BPM and mood, smart crate builder
- [x] Gig Snapshot, tempo range, several watch folders, next tracks, Fix all now
- [x] Window fits every screen; full screen without the taskbar
- [ ] Hand check of full screen and of Serato's library file on a real Windows PC

## Stage 7: Final release, v3.0.0

- [ ] Full test run on Windows and Linux
- [ ] Hand test on a real Windows PC with real music and Serato, on a **copy** of the library
- [x] README, changelog, screenshots, and version 3.0.0 in every version file
- [ ] Merge to `main`, after the owner's OK
- [ ] Push the tag `v3.0.0`, after the owner's OK. This builds the installer, publishes the release and offers it to every installed copy through auto-update.

## Choices made in this plan

- **Section labels:** the 14 types from the latest spec, including Trim for silence. The app calls the feature Auto-Cue; TrackSense and Magic Cue Points are Algoriddim's names.
- **File name badges** (`[E8 - 16B]`) were in an earlier spec and are left out of the latest one, so they are not built.
- **Energy** is measured from the sound in stage 1, so Gemini adds mood only.
- **Cue point ideas** from Gemini are replaced by stage 1, which hears the whole track and writes real cues.
- **Beatgrids** already in a file are never replaced, even when overwriting cues is on, because they may have been corrected by hand.
- **Progress messages** keep the engine's current form (`"event": "progress"`) with `file` added. The spec's `"type": "progress"` would break every existing page.
- **Section labels are estimates.** Beats, bars and energy can be measured; telling a verse from a bridge is a guess. That is why the preview allows editing before Apply.

## Risks

- Hot cue and beatgrid writing follows community notes about Serato's format, not official documentation. It needs the hand test in stage 7, and an early check with one track after stage 1.
- Spotify limits what new apps may read. Playlist links are checked against its current rules in stage 5; pasting a song list works either way.
- YouTube Music has no official API and can change without notice.
