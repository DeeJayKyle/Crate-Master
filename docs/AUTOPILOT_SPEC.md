# Master Execution Prompt: Full Autopilot Drop-to-Done Pipeline & Self-Healing Fix Engine in Crate-Master

> **Changed in v3.5:** Autopilot only does stage 1 (clean names), tagging and auto-cue. Sound quality, duplicates, crates and exports are features of their own, and each stage can be undone alone.
>
> **Changed in v3.4:** five stages instead of seven. Tags, cues and comments (stages 2, 5 and 6 below) are now one stage that writes each file once; it runs after the quality check and the duplicate check. Listening is offline only, BPM and key come from Serato, and tags come through the tiers described in the [README](../README.md#import-pipeline).

Implement the complete, ultra-fast, zero-friction **Autopilot Drop-to-Done Pipeline** across `Crate-Master` (`cratemate/`, `cratemate.py`, `cratemate_engine.py`, `desktop/`, `packaging/build_windows.py`, `.github/workflows/`, and `tests/`).

When the user drops **any** folder, playlist (`.m3u`, `.m3u8`, `.pls`, `.xspf`, `.csv`), Serato `.crate` file, or individual audio file(s) onto the app (or runs `cratemate <target>`), CrateMate must **immediately and automatically execute every stage in strict sequence without pausing for confirmation**, automatically retrying and self-healing unresolved tracks until every fixable track is tagged, analyzed, cued, and sorted—while keeping the entire run reversible via one-click **Undo** (`undo_log.json` + `.cratemate-trash`).

---

## 1. Full Autopilot Execution & Smart Path-Safety Rule (CRITICAL)
1. **Immediate Execution on Drop (No Confirmation Gate):**
   - Dropping any folder, playlist, `.crate`, or audio file immediately launches the **7-Stage Autopilot Pipeline** end-to-end and applies all improvements automatically, logging every file copy, rename, tag edit, cue write, trash move, and `.crate` update as a single atomic batch in `undo_log.json` (plus per-stage undo checkpoints).
   - Provide an optional `--dry-run` / **Preview** toggle in the UI for users who explicitly want to inspect beforehand, but **Full Autopilot Apply** is the default behavior on drop.
2. **Smart Copy vs. In-Place Rename Protection (Prevent Broken Serato Links):**
   - **External Source Drop** (e.g., `Downloads` or any folder outside the configured DJ Library): Stage 1 copies and batch-renames files cleanly into `DJ_Library/Artist - Title (Mix).ext` (originals untouched).
   - **Existing Library / Serato `.crate` / Playlist Drop** (files already inside `DJ_Library` or referenced by an active `.crate`/`.m3u`): Stage 1 renames files **in-place** AND automatically updates all matching `ptrk` paths inside `_Serato_/Subcrates/*.crate`, `_Serato_/database V2`, and the dropped playlist so Serato never shows missing/orange tracks.

---

## 2. The 7-Stage Sequential Autopilot Pipeline (`cratemate/pipeline.py`)
Execute these exact stages in order on every drop:

1. **Stage 1 — Batch Rename & Query Sanitization (ALWAYS FIRST):**
   - Parse filenames with regex + Gemini AI fallback for messy names; strip DJ pool URLs, `[Clean]`, `[Dirty]`, `[Intro]`, `[Extended]`, and BPM/key prefixes (`124 - 8A -`), normalize `Artist - Title (Mix).ext`, and execute safe copy or Serato-synced in-place rename.
2. **Stage 2 — Self-Healing 6-Source Metadata & Fingerprint Loop ("Run Until Fixed"):**
   - **Pass A (Fast Parallel Race):** Race **YouTube Music + YouTube + Deezer + MusicBrainz + Discogs + Google Search (Gemini)** concurrently (`8–12` workers via pooled HTTP sessions).
   - **Pass B (Chromaprint `fpcalc` Audio Fingerprint Rescue):** Automatically run `fpcalc` (`pyacoustid` → AcoustID → MusicBrainz + Cover Art Archive) on every track still missing `artist`, `title`, `genre`, or `year`.
   - **Pass C (Deep Grounded Gemini Recovery Loop):** Automatically collect every remaining incomplete track and run multi-query grounded Gemini search passes (with exponential backoff on rate limits, alternate spelling expansion, remixer/original-year inheritance, and regional/club genre mapping) until resolved or confirmed unidentifiable.
   - Embed verified `artist`, `title`, `genre`, `album`, `year`, and high-res cover art (`>= 500x500`), and log only genuinely unresolvable files in SQLite `failed_tags` for one-click retry later.
3. **Stage 3 — Spectral Fake-Bitrate & LUFS Loudness Analysis:**
   - Run FFT fake-bitrate verification (`ffmpeg` + `numpy`), integrated LUFS loudness measurement (`ebur128`), and leading/trailing silence detection (`Trim`), writing `REPLAYGAIN_TRACK_GAIN` / `LUFS` tags.
4. **Stage 4 — Hybrid Text + Acoustic Fingerprint Deduplication:**
   - Group duplicates by **both canonical/fuzzy text AND Chromaprint acoustic fingerprint**; rank candidates using **verified true audio quality** (so a true 320 kbps MP3 beats an upscaled fake FLAC) and move losers safely into `.cratemate-trash`.
5. **Stage 5 — 4-Stem Neural TrackSense™ & Magic Cue Points (`Demucs` + `Beat This!` + `allin1`):**
   - Separate `vocals`, `drums`, `bass`, and `other` stems via `htdemucs` (FP16 CUDA/DirectML GPU acceleration with ring-buffer FFmpeg pre-fetching, falling back cleanly to multi-threaded CPU).
   - Lock BPM and downbeats (`Beat 1`) onto isolated `drums` + `bass` stems; extract `vocal_segments` exclusively from the `vocals` stem.
   - Classify all **14 djay Pro 6 sections** (`Intro`, `Verse`, `Pre-Chorus`, `Chorus`, `Post-Chorus`, `Bridge`, `Instrumental`, `Breakdown`, `Buildup`, `Drop`, `Groove`, `Break`, `Outro`, `Trim`) with exact RGB colors, `E1–10` energy scores, `intro_bars`, and optimal **16-bar Mix-In / Mix-Out** points.
   - Write color-coded Hot Cues (`1–8` with bar-offset names like `Buildup + 8`, `Groove - 2`) and BeatGrid into **Serato (`Markers2` + `BeatGrid`)**, plus optional **Rekordbox XML** and **Traktor NML** export.
6. **Stage 6 — Non-Destructive Smart Comment Enrichment:**
   - Write `[E{peak_energy}] [{Vocal|Inst}] [{intro_bars}B Intro] [{LUFS} LUFS] {Section→Flow}` into the `COMMENT` tag while preserving existing user notes outside CrateMate's brackets.
7. **Stage 7 — Harmonic & Energy Set-Flow Serato `.crate` Sync:**
   - Automatically generate/update UTF-16BE `.crate` files in `_Serato_/Subcrates/` (`CrateMate%%Energy%%01-03 Warmup` through `09-10 Banger`, `CrateMate%%Mix Ready%%16+ Bar Intro`, `Quick Drop (8B Intro)`, `Vocal Tracks`, `Instrumental`, and Genre crates) sorted by **Camelot Key adjacency (`8A -> 8A/9A/7A/8B`) + ascending `E1–10` energy + BPM**.

---

## 3. Ultra-Fast Architecture & Modular Codebase (`cratemate/` + `desktop/`)
1. **Modular Package Refactor:**
   - Split `cratemate.py` into `cratemate/cli.py`, `cratemate/db.py`, `cratemate/pipeline.py`, `cratemate/taggers.py`, `cratemate/tracksense.py`, `cratemate/audio_quality.py`, and `cratemate/dj_export.py`, keeping root `cratemate.py` as a backward-compatible entrypoint.
2. **High-Speed SQLite WAL Engine (`catalog.db`):**
   - Migrate `catalog_cache.json` automatically to `catalog.db` (`PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA mmap_size=268435456;`), bypassing re-analysis in `< 1 ms` when `(file_size, mtime_ns)` is unchanged.
3. **60fps Desktop UI (`desktop/` — Tauri 2 + React + TypeScript):**
   - **Global Drop-to-Autopilot Overlay:** Dropping any folder, playlist, `.crate`, or audio file anywhere on the window immediately opens a sleek live pipeline stepper (`Stage 1/7 Batch Rename` → `Stage 7/7 Serato Crates`) with real-time throughput (`tracks/sec`), self-healing retry counter, Cancel button, and instant **Undo Last Autopilot Run** button.
   - **Virtualized Track & TrackSense Inspector (`@tanstack/react-virtual`):** Smooth 60fps scrolling for 20,000+ tracks with built-in WebAudio player, 14-section color waveform bar, top vocal strip, clickable Hot Cues (`1–8`), and inline manual overrides.
4. **Packaging, CI & Offline Verification:**
   - Update `packaging/build_windows.py` and `.github/workflows/release-windows.yml` to bundle `ffmpeg.exe`, `fpcalc.exe`, and pre-cached neural checkpoints.
   - Add offline `pytest` suites verifying the 7-stage drop order (Batch Rename first), Serato `.crate` path rewriting on in-place renames, self-healing metadata retry passes, 4-stem TrackSense accuracy, acoustic deduplication vs. fake FLACs, and full `undo_log.json` rollback.
