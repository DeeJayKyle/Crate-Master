# CrateMate desktop app

Windows desktop app for CrateMate: **Tauri 2** (Rust shell) + **React 19 / TypeScript** (Vite).
All music work is done by the tested Python core in `../cratemate.py`, which runs as a hidden
background process (`cratemate_engine.py --serve`, shipped as `cratemate-engine.exe`).

```
src/              React UI — App.tsx (shell, dock, dialogs), pages.tsx, results.tsx, tools.tsx
src/library.tsx, crates.tsx, newmusic.tsx, ai.tsx   The pages that are not simple tools (list: nav.ts)
src/tracks.tsx    Track table and the useEngine hook they share
src/engine.ts     Connection to the engine (Tauri events in the app, HTTP bridge in a browser)
src/store.ts      App state: engine status, running task, progress, results, toasts
src-tauri/        Rust shell: starts the engine sidecar and passes messages through
scripts/dev-bridge.mjs   Runs the engine for browser development and UI tests
tests/            Playwright UI tests (drive the real engine against a temp library)
```

## Develop in a browser (quickest)

```bash
pip install -r ../requirements.txt
npm install
npm run bridge      # terminal 1: engine on :1421
npm run dev         # terminal 2: UI on http://localhost:1420
```

Set `CRATEMATE_CONFIG_DIR` before `npm run bridge` to use a separate settings folder.
In a browser there is no native folder picker, so type or paste paths.

## Run the real app

Needs Rust and the [Tauri prerequisites](https://tauri.app/start/prerequisites/). Put the
sidecars in `src-tauri/binaries/` with the target triple in their names, for example on Windows:

```powershell
python ..\packaging\build_windows.py engine
copy ..\dist\cratemate-engine.exe src-tauri\binaries\cratemate-engine-x86_64-pc-windows-msvc.exe
copy <ffmpeg>\bin\ffmpeg.exe      src-tauri\binaries\ffmpeg-x86_64-pc-windows-msvc.exe
copy <ffmpeg>\bin\ffprobe.exe     src-tauri\binaries\ffprobe-x86_64-pc-windows-msvc.exe
npx tauri dev       # or: npx tauri build  → installers in src-tauri/target/release/bundle
```

## Tests

```bash
npm run build                      # type-check + bundle
npx playwright test --trace off    # UI tests against the real engine
```
