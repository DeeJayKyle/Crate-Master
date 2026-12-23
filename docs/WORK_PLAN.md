# Work plan: CrateMate 3.0

Status: **planned, nothing built yet.** Written 23 December 2026.

Everything below ships together as one release, **v3.0.0**. Work happens in stages on the development branch. A stage is finished when its tests pass and its boxes are ticked here. No version is published before stage 7.

## Rules for every stage

- Preview (`--dry-run`) and undo (`undo_log.json`) for everything that changes a file or a crate.
- Serato's files change only while Serato DJ is closed, after a ZIP backup. If Serato is open, the change waits in a queue.
- Core logic stays in `cratemate.py`, the app talks to it through `cratemate_engine.py`, and the screens live in `desktop/`.
- Each stage adds Python tests, engine protocol tests and UI tests. All existing tests keep passing.
- The Windows installer stays at about 120 MB (v2.1.1 is 114 MB).

## Open decision: audio libraries and installer size

The spec asks for `librosa` and `scipy` **and** for an installer of about 120 MB. They don't fit together. Measured by building the engine with PyInstaller on Linux (Windows will differ somewhat):

| Engine built with | Engine size | Added | Installer, estimated |
|---|---|---|---|
| Today (`numpy`) | 35 MB | – | 114 MB |
| `numpy` + `scipy` | 63 MB | +28 MB | about 142 MB |
| `numpy` + `scipy` + `librosa` | 140 MB | +104 MB | about 218 MB |

**Recommended: `numpy` only.** The methods in the spec (beat tracking, chroma, MFCC, self-similarity, checkerboard novelty, peak picking) are written directly in `cratemate.py`. `librosa` is used on the development machine only, to check the results against.

## Stage 1: Auto-Cue & Energy Crates

- [ ] Analyzer: BPM, beats, downbeats, sections snapped to 8 or 16 bars, 12 section labels, energy 1–10 per section, peak and average energy, intro length, vocal or instrumental
- [ ] Results kept in `catalog_cache.json`, keyed by the audio itself, so writing tags doesn't cause a new analysis
- [ ] Comment tags such as `[E8] [Vocal] [16B Intro] Intro→Drop→Outro`; the DJ's own notes stay
- [ ] Optional file name badge `[E8 - 16B]`, ignored by duplicate matching and by every file name reader
- [ ] Serato hot cues 1–8 and beatgrid for MP3 and FLAC; existing cues are kept unless overwriting is on
- [ ] Serato crates by energy and mix use, merged into existing crates without duplicates
- [ ] Serato base used by all later stages: find `_Serato_`, check that Serato is closed, back up, read and write crates
- [ ] Undo for cues, beatgrid, comments, file names and crates
- [ ] Command-line flags, menu item 10, engine task, and the app page with the section bar and editing
- [ ] `tests/test_structure_cues.py` with generated WAV, MP3 and FLAC audio

## Stage 2: Serato safety

- [ ] Serato follows files: crates and library are updated after rename, move, convert, remove duplicates and undo
- [ ] Serato sees new tags: genre and year are written into Serato's library after Fix tags and AI genres
- [ ] Serato backups page: list and restore

## Stage 3: Library

- [ ] Track database (SQLite, part of Python, so no extra size)
- [ ] Library browser: search, sort, filter, edit tags with undo
- [ ] Several music folders, with offline drives
- [ ] Library health page
- [ ] Ratings and own labels
- [ ] Serato BPM and key; Serato cues and colours shown, with a warning before converting a FLAC that has cues
- [ ] Music videos
- [ ] Quick search (Ctrl+K) and shortcuts

## Stage 4: Crates

- [ ] Serato crate manager: rename, move, merge, sort, delete, remove missing tracks
- [ ] Harmonic crate order (Camelot key, then BPM)
- [ ] Smart crates from rules, and crate templates such as Genre → Decade → Energy

## Stage 5: New music

- [ ] Compare a song list (pasted text or CSV), with store links for missing songs
- [ ] Playlist links to crates (Spotify, YouTube, YouTube DJ mixes)
- [ ] Smarter song matching with Gemini for unclear matches
- [ ] Watch folder
- [ ] Review changes first: tick or reject each change in Fix tags

## Stage 6: AI

- [ ] Mood from a 25-second clip (Gemini)
- [ ] Sound-alikes, and tracks that fit a crate
- [ ] Assistant chat that only suggests actions
- [ ] Autopilot: import and tag new songs from the watch folder

## Stage 7: Final release, v3.0.0

- [ ] Full test run on Windows and Linux, and an installer size check
- [ ] Hand test on a real Windows PC with real music and Serato, on a **copy** of the library
- [ ] README, changelog, screenshots, and version 3.0.0 in every version file
- [ ] Merge to `main`, after the owner's OK
- [ ] Push the tag `v3.0.0`, after the owner's OK. This builds the installer, publishes the release and offers it to every installed copy through auto-update.

## Choices made in this plan

- **Section labels:** the first version of the spec said 14 labels but listed 12. The 12 listed are used.
- **Energy** is measured from the sound in stage 1, so Gemini adds mood only.
- **Cue point ideas** from Gemini are replaced by stage 1, which hears the whole track and writes real cues.
- **Beatgrids** already in a file are never replaced, even when overwriting cues is on, because they may have been corrected by hand.
- **Progress messages** keep the engine's current form (`"event": "progress"`) with `file` added. The spec's `"type": "progress"` would break every existing page.
- **Section labels are estimates.** Beats, bars and energy can be measured; telling a verse from a bridge is a guess. That is why the preview allows editing before Apply.

## Risks

- Hot cue and beatgrid writing follows community notes about Serato's format, not official documentation. It needs the hand test in stage 7, and an early check with one track after stage 1.
- Spotify limits what new apps may read. Playlist links are checked against its current rules in stage 5; pasting a song list works either way.
- YouTube Music has no official API and can change without notice.
