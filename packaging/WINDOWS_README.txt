CrateMate for Windows
=====================

CrateMate cleans up downloaded music and organises it into a tagged,
cover-art-embedded, DJ-ready library. Your original files are never touched
during import.

GETTING STARTED
  1. Unzip this folder anywhere (e.g. C:\Program Files\CrateMate or your Desktop).
  2. Double-click CrateMate.exe. A setup wizard asks for your library folder
     (default: Music\DJ_Library in your user folder) and optional API keys.
  3. Choose 1 "Import folder" and pick your downloads folder.

  Windows SmartScreen may warn about an unrecognised app the first time,
  because the .exe is not code-signed. Click "More info" -> "Run anyway".

OPTIONAL: FFMPEG (FLAC -> MP3 conversion and fake-bitrate detection)
  Install it with:   winget install Gyan.FFmpeg
  or copy ffmpeg.exe and ffprobe.exe into the same folder as CrateMate.exe.

OPTIONAL: API KEYS
  iTunes needs no key and is used by default. Spotify (more specific genres),
  Discogs (fallback cover art) and Gemini (AI filename parsing, genre tagging)
  are optional — add them in Settings (s) inside the app.

  Keys and settings are stored in %APPDATA%\CrateMate\. For a portable setup
  you can instead put a .env file (see .env.example) next to CrateMate.exe.

COMMAND LINE
  CrateMate.exe also works from PowerShell / Command Prompt:
    CrateMate.exe --help
    CrateMate.exe "C:\Users\you\Downloads\New Music" --dry-run
    CrateMate.exe --fix-tags
    CrateMate.exe --undo

  Tip: use Windows Terminal for the best colours and progress bar.

LICENSE
  MIT — see LICENSE.txt.
