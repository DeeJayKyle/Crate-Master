import {
  ArrowRightLeft,
  Film,
  CopyMinus,
  FileAudio,
  FileOutput,
  FolderX,
  Gauge,
  ListStart,
  LucideIcon,
  Tags,
  TextCursorInput,
} from "lucide-react";

export type Need = "ffmpeg" | "library";

export interface ToolOption {
  key: string;
  title: string;
  help: string;
  needs?: Need[];
  default?: boolean;
}

export interface ToolDef {
  id: string;
  task: string;
  title: string;
  short: string;
  description: string;
  icon: LucideIcon;
  needs?: Need[];
  folder?: { label: string; help: string; placeholder: string; optional?: boolean; option: "folder" | "paths" };
  options?: ToolOption[];
  preview: boolean;
  action: string;
  /** Works on the whole library without asking anything itself: this is what the question says. */
  ask?: string;
  /** Writes new files next to the old ones: the page says how much room there is. */
  space?: boolean;
  steps: string[];
  safety?: string;
}

/** One job each. Autopilot does names, tags and cues together; everything else only runs from here. */
export const TOOLS: ToolDef[] = [
  {
    id: "rename",
    task: "clean_names",
    title: "Clean names",
    short: "Tidy file names: “Artist - Title (Mix)”.",
    description: "Renames the files of your library to “Artist - Title (Mix)”. Tags and cues stay as they are, and Serato's crates follow the new names.",
    icon: TextCursorInput,
    needs: ["library"],
    preview: true,
    action: "Clean names",
    ask: "Files whose name isn't “Artist - Title (Mix)” yet are renamed. Preview lists them first, and you can untick any.",
    steps: ["Reads each name and its tags.", "Takes out track numbers, website names and quality notes.", "Keeps remix and version names."],
  },
  {
    id: "fix-tags",
    task: "fix_tags",
    title: "Fix tags",
    short: "Look up genre, mood and year for songs that aren't tagged yet.",
    description: "Looks up genre, mood and year online. A song CrateMate has tagged carries a mark inside the file and is skipped the next time, unless something is missing or its genre says “Other”.",
    icon: Tags,
    needs: ["library"],
    options: [{ key: "everything", title: "Also songs already tagged", help: "Off: only songs without CrateMate's mark, or with something missing. On: all of them are looked up again." },
      { key: "no_genre", title: "Only songs without a genre", help: "Leaves the others out this time." },
      { key: "unsure", title: "Only songs that weren't settled", help: "Those listed under “Tags to look up again” on the Autopilot page." }],
    preview: true,
    action: "Fix tags",
    ask: "Genre, mood and year are looked up online and written into the files. Preview shows each change first.",
    steps: ["Skips the songs it tagged before.", "Asks YouTube, then Gemini, then Google Search, only as far as needed.", "Writes the tags and marks the song."],
  },
  {
    id: "duplicates",
    task: "dedup",
    title: "Remove duplicates",
    short: "Find copies by name and by sound, and keep the best one.",
    description: "Finds songs you have more than once, by name and by sound. The copy with the best real quality stays, the others go to the CrateMate trash.",
    icon: CopyMinus,
    needs: ["library"],
    preview: true,
    action: "Find & remove",
    options: [{ key: "sound", title: "Compare the sound too", help: "Finds the same recording under another name. The first time it listens to every song; after that only to new ones.", default: true }],
    steps: ["Compares names, then the sound itself.", "Clean, Dirty, Intro and Extended versions are never copies of each other.", "Shows you each group before anything moves.", "Puts the kept copy in the crates and playlists of the others."],
    safety: "You confirm before anything moves, and it can be undone.",
  },
  {
    id: "quality",
    task: "loudness",
    title: "Sound quality & loudness",
    short: "Find fake bitrates and measure loudness.",
    description: "Checks whether each file is as good as its bitrate says, and writes its loudness as ReplayGain so that players can level it. The sound itself is never changed.",
    icon: Gauge,
    needs: ["library", "ffmpeg"],
    preview: true,
    action: "Check & write",
    ask: "Every song is listened to once and its loudness is written as a ReplayGain tag. The sound and your cues stay as they are.",
    steps: ["Looks for the cut-off a low bitrate leaves behind.", "Measures how loud the song is.", "Writes the loudness tags. Music and cues stay as they are."],
  },
  {
    id: "exports",
    task: "dj_exports",
    title: "Rekordbox & Traktor",
    short: "Your library with its cues, for other DJ software.",
    description: "Writes one file for rekordbox or Traktor with your tracks, cues, beatgrids and energy playlists. It is saved in the “_CrateMate” folder of your library.",
    icon: FileOutput,
    needs: ["library"],
    options: [
      { key: "rekordbox", title: "rekordbox", help: "An XML to import in rekordbox." },
      { key: "traktor", title: "Traktor", help: "An NML collection for Traktor." },
    ],
    preview: false,
    action: "Make the files",
    steps: ["Takes every track that has been listed.", "Writes the files you ticked, over the ones of last time."],
    safety: "Your music and your tags aren't touched.",
  },
  {
    id: "djay",
    task: "djay_link",
    title: "djay Pro link",
    short: "Magic Cues and other cues from djay Pro, as Serato hot cues.",
    description: "Copies the cues and loops djay Pro set into your files, where Serato reads them, with their names and colours, and makes crates of its playlists and history. djay itself is never changed.",
    icon: ArrowRightLeft,
    options: [{ key: "replace", title: "Replace cues I set in Serato", help: "Off: a song with cues of your own keeps them. Cues CrateMate set are replaced either way." },
      { key: "crates", title: "Playlists and history as crates", help: "Under “djay” in Serato's crates. Close Serato first. Smart playlists aren't copied: they hold a search, not songs.", default: true }],
    preview: true,
    action: "Copy cues",
    steps: ["In djay, right-click a playlist and choose “Save Magic Cue Points”. Cues that aren't saved are gone when the song leaves the deck.", "CrateMate reads a copy of djay's library and finds the file of each song, also those you played from Serato's crates.", "Up to 8 cues and 8 loops go into each file (MP3, FLAC, M4A, MP4, MOV, MKV or WebM), and a BPM and key where it has none.", "Serato can't open MKV and WebM: “Videos to MP4” under Tools makes files of them that it can, with the cues."],
    safety: "Everything can be undone from History.",
  },
  {
    id: "clean-source",
    task: "clean_source",
    title: "Clean up downloads",
    short: "Free space by trashing downloads that are already in your library.",
    description:
      "Finds tracks in a downloads folder that are already in your library — same artist, title and version — and moves them to the CrateMate trash. Different remixes are never matched.",
    icon: FolderX,
    needs: ["library"],
    folder: { label: "Source folder", help: "Usually the folder you imported from.", placeholder: "C:\\Users\\you\\Downloads", option: "folder" },
    preview: true,
    action: "Find & clean up",
    steps: ["Compares every file in the folder with your library.", "Shows you each match before anything moves.", "Moves the matches to a trash folder you can restore from."],
    safety: "You confirm before anything moves, and it can be undone.",
  },
  {
    id: "convert",
    task: "convert_flac",
    title: "Convert FLAC to MP3",
    short: "Turn lossless files into 320 kbps MP3s with tags and art preserved.",
    description: "Converts every FLAC in your library to a 320 kbps MP3 with all tags and artwork, verifying each result. The FLACs go to the trash so the conversion can be undone.",
    icon: FileAudio,
    needs: ["library", "ffmpeg"],
    options: [{ key: "keep", title: "Keep the original FLAC files", help: "Leave each FLAC next to its new MP3 instead of moving it to the trash." },
      { key: "cued", title: "Also convert FLACs that have Serato cues", help: "Off: they stay FLAC, because an MP3 can't take the cue points along." }],
    preview: true,
    action: "Convert FLACs",
    ask: "Each FLAC becomes a 320 kbps MP3, and the FLAC goes to the trash unless you keep it.",
    space: true,
    steps: ["Finds FLAC files that don't have an MP3 yet.", "Encodes 320 kbps CBR with FFmpeg and checks the output.", "Moves the FLAC to the trash (unless you keep it)."],
  },
  {
    id: "videos",
    task: "convert_videos",
    title: "Videos to MP4",
    short: "Turn MKV and WebM videos into MP4s, which Serato can open.",
    description: "Serato can't open MKV and WebM. This makes an MP4 of each one in your library, with its tags, cover and cues.",
    icon: Film,
    needs: ["library", "ffmpeg"],
    options: [{ key: "keep", title: "Keep the original videos", help: "Leave each one next to its MP4 instead of moving it to the trash." }],
    preview: true,
    action: "Make MP4s",
    ask: "Each MKV and WebM becomes an MP4, and the original goes to the trash unless you keep it.",
    space: true,
    steps: ["Copies picture and sound as they are when an MP4 can hold them.", "Converts them otherwise (VP9, AV1, Opus…). That takes a while for long videos.", "Checks the MP4, then moves the original to the trash (unless you keep it)."],
    safety: "Everything can be undone from History.",
  },
  {
    id: "auto-cue",
    task: "tracksense_analyze",
    title: "Auto-Cue & Energy Crates",
    short: "Find intros, drops and breakdowns, then set Serato hot cues, energy tags and crates.",
    description:
      "Listens to each track, finds its sections and the exact beat they start on, then sets colour-coded Serato hot cues, an [E1–10] energy comment and energy crates. Check and adjust everything before it's written.",
    icon: ListStart,
    needs: ["ffmpeg"],
    folder: { label: "Folder or track", help: "", placeholder: "C:\\Users\\you\\Music\\New tracks", optional: true, option: "paths" },
    preview: true,
    action: "Write cues & tags",
    steps: [],
  },
];

export const toolById = (id: string) => TOOLS.find((t) => t.id === id);
export const toolByTask = (task: string) => TOOLS.find((t) => t.task === task);
