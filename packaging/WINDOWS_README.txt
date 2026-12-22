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

  If the .exe is not code-signed, Windows SmartScreen may warn about an
  unrecognised app the first time. Click "More info" -> "Run anyway".

FFMPEG (FLAC -> MP3 conversion and fake-bitrate detection)
  The "-with-ffmpeg" download already includes ffmpeg.exe and ffprobe.exe
  (see FFMPEG_NOTICE.txt). With the smaller download, install it with:
      winget install Gyan.FFmpeg
  or copy ffmpeg.exe and ffprobe.exe into the same folder as CrateMate.exe.

NOTHING IS DELETED OUTRIGHT
  Duplicates, cleaned-up source files and converted FLACs go to a hidden
  ".cratemate-trash" folder. Press u to undo (repeat to go further back),
  or t to empty the trash and free the space for good.

OPTIONAL: API KEYS
  Genre, year, artist and title come from Google Search (AI), YouTube Music
  and YouTube, all asked at once: the first to answer tags the file. BPM and
  key are left to Serato / Rekordbox. YouTube Music and YouTube need no key.
  Google Search (AI) runs through Gemini: it uses the built-in key, or your
  own Gemini key from Settings (s), which also powers the AI tools.

  Keys and settings are stored in %APPDATA%\CrateMate\. For a portable setup
  you can instead put a .env file (see .env.example) next to CrateMate.exe.

COMMAND LINE
  CrateMate.exe also works from PowerShell / Command Prompt:
    CrateMate.exe --help
    CrateMate.exe "C:\Users\you\Downloads\New Music" --dry-run
    CrateMate.exe --fix-tags
    CrateMate.exe --undo
    CrateMate.exe --empty-trash

  Tip: use Windows Terminal for the best colours and progress bar.

LONG PATHS
  CrateMate shortens names to stay under Windows' 260-character path limit.
  To lift the limit, turn on Settings -> System -> For developers ->
  "Enable long paths"; CrateMate.exe supports long paths once it's on.

LICENSE
  MIT — see LICENSE.txt.
