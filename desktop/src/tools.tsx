import {
  AudioWaveform,
  Copy,
  FileAudio,
  FolderInput,
  FolderX,
  Image,
  ListStart,
  LucideIcon,
  PencilLine,
  Sparkles,
  Tags,
} from "lucide-react";

export type Need = "ffmpeg" | "gemini" | "numpy" | "library";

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
  group: "Add music" | "Library" | "AI & analysis";
  needs?: Need[];
  folder?: { label: string; help: string; placeholder: string; optional?: boolean; option: "folder" | "paths" };
  options?: ToolOption[];
  preview: boolean;
  action: string;
  steps: string[];
  safety?: string;
}

export const TOOLS: ToolDef[] = [
  {
    id: "import",
    task: "import",
    title: "Import music",
    short: "Clean names, tags, cover art and genres — copied into your library.",
    description:
      "Point CrateMate at a folder of downloads. Each track gets a clean “Artist - Title (Mix)” name, full tags, the best cover art and a genre, then is copied into your library. Your originals are never touched.",
    icon: FolderInput,
    group: "Add music",
    folder: { label: "Folder to import", help: "Subfolders are kept as they are.", placeholder: "C:\\Users\\you\\Downloads\\New tracks", option: "folder" },
    options: [
      { key: "gemini", title: "Fix messy filenames with AI", help: "Gemini reads names like “01_artist-track_(ext.mix)_320” and works out the artist, title and mix.", needs: ["gemini"] },
      { key: "mp3", title: "Convert FLAC to 320 kbps MP3", help: "Saves around 70% of the space. The original FLAC in the source folder is kept.", needs: ["ffmpeg"] },
    ],
    preview: true,
    action: "Import to library",
    steps: [
      "Reads the artist, title and mix from each filename (and existing tags).",
      "Asks Google Search (AI), YouTube Music and YouTube at once; the first to answer tags the file with genre and year, and fixes artist and title when it's sure.",
      "Copies it into the library with a clean name — files already there are skipped.",
    ],
    safety: "Originals stay untouched. The whole import can be undone from History.",
  },
  {
    id: "clean-source",
    task: "clean_source",
    title: "Clean up source folder",
    short: "Free space by trashing downloads that are already in your library.",
    description:
      "Finds tracks in a downloads folder that are already in your library — same artist, title and version — and moves them to the CrateMate trash. Different remixes are never matched.",
    icon: FolderX,
    group: "Add music",
    needs: ["library"],
    folder: { label: "Source folder", help: "Usually the folder you imported from.", placeholder: "C:\\Users\\you\\Downloads", option: "folder" },
    preview: true,
    action: "Find & clean up",
    steps: ["Compares every file in the folder with your library.", "Shows you each match before anything moves.", "Moves the matches to a trash folder you can restore from."],
    safety: "You confirm before anything moves, and it can be undone.",
  },
  {
    id: "fix-tags",
    task: "fix_tags",
    title: "Fix tags",
    short: "Fill in genre, year, artist and title.",
    description:
      "Updates genre, year, artist and title (and adds missing artwork) from Google Search (AI), YouTube Music and YouTube — all asked at once, the first to answer tags the track. Preview first to tick exactly the changes you want. Album, BPM, key and cue data are never touched.",
    icon: Tags,
    group: "Library",
    needs: ["library"],
    preview: true,
    action: "Fix tags",
    steps: ["Asks all sources at once for every library track.", "The first to answer supplies genre and year; artist and title only on a sure match.", "Writes only fields that actually change."],
    safety: "Every change is recorded — undo restores the old tags and names.",
  },
  {
    id: "fix-covers",
    task: "fix_covers",
    title: "Find missing covers",
    short: "Find artwork on YouTube Music for tracks with none.",
    description: "Scans the library for tracks without embedded artwork and searches YouTube Music and YouTube for the release cover.",
    icon: Image,
    group: "Library",
    needs: ["library"],
    preview: true,
    action: "Find covers",
    steps: ["Finds tracks with no embedded artwork.", "Asks the sources at once.", "Embeds the first cover found."],
  },
  {
    id: "duplicates",
    task: "dedup",
    title: "Remove duplicates",
    short: "Keep the best copy of each track; move the rest to the trash.",
    description:
      "Groups copies of the same track (including near-identical spellings) and keeps the best one: FLAC over MP3, organized folders over loose files, then the largest file. Named remixes and “Part 1 / Part 2” are treated as different tracks.",
    icon: Copy,
    group: "Library",
    needs: ["library"],
    preview: true,
    action: "Find duplicates",
    steps: ["Matches tracks by artist and title, then by fuzzy spelling.", "Shows which copy is kept and which are removed.", "Moves the extras to the CrateMate trash after you confirm."],
    safety: "Nothing is deleted — duplicates go to the trash and can be restored.",
  },
  {
    id: "convert",
    task: "convert_flac",
    title: "Convert FLAC to MP3",
    short: "Turn lossless files into 320 kbps MP3s with tags and art preserved.",
    description: "Converts every FLAC in your library to a 320 kbps MP3 with all tags and artwork, verifying each result. The FLACs go to the trash so the conversion can be undone.",
    icon: FileAudio,
    group: "Library",
    needs: ["library", "ffmpeg"],
    options: [{ key: "keep", title: "Keep the original FLAC files", help: "Leave each FLAC next to its new MP3 instead of moving it to the trash." },
      { key: "cued", title: "Also convert FLACs that have Serato cues", help: "Off: they stay FLAC, because an MP3 can't take the cue points along." }],
    preview: true,
    action: "Convert FLACs",
    steps: ["Finds FLAC files that don't have an MP3 yet.", "Encodes 320 kbps CBR with FFmpeg and checks the output.", "Moves the FLAC to the trash (unless you keep it)."],
  },
  {
    id: "auto-cue",
    task: "tracksense_analyze",
    title: "Auto-Cue & Energy Crates",
    short: "Find intros, drops and breakdowns, then set Serato hot cues, energy tags and crates.",
    description:
      "Listens to each track, finds its sections and the exact beat they start on, then sets colour-coded Serato hot cues, an [E1–10] energy comment and energy crates. Check and adjust everything before it's written.",
    icon: ListStart,
    group: "AI & analysis",
    needs: ["ffmpeg"],
    folder: { label: "Folder or track", help: "", placeholder: "C:\\Users\\you\\Music\\New tracks", optional: true, option: "paths" },
    preview: true,
    action: "Write cues & tags",
    steps: [],
  },
  {
    id: "rename",
    task: "batch_rename",
    title: "Batch rename",
    short: "Let AI clean up every filename in the library at once.",
    description: "Sends your library's filenames to Gemini to get clean “Artist - Title (Mix)” names, shows the plan, and renames after you confirm. Title and artist tags are updated to match.",
    icon: PencilLine,
    group: "AI & analysis",
    needs: ["library", "gemini"],
    preview: true,
    action: "Rename files",
    steps: ["Gemini proposes a clean name for every file.", "Unchanged names and conflicts are skipped.", "You review the list, then confirm."],
    safety: "Undo renames everything back.",
  },
  {
    id: "genres",
    task: "ai_genres",
    title: "AI genre tagging",
    short: "Classify every track into a DJ-friendly electronic genre.",
    description:
      "Collects genre words from YouTube video tags, then Gemini picks one genre per track from a DJ-focused list (Tech House, Deep House, Liquid DnB…). Optionally sorts the files into genre folders.",
    icon: Sparkles,
    group: "AI & analysis",
    needs: ["library", "gemini"],
    options: [{ key: "organize", title: "Organize into genre folders", help: "Move each track into a folder named after its genre, e.g. Library\\Tech House\\." }],
    preview: true,
    action: "Tag genres",
    steps: ["Gathers genre words from YouTube video tags.", "Gemini classifies tracks in batches.", "Writes the genre tag (and moves files if you chose to)."],
    safety: "Tracks Gemini can't classify are left alone. Undo restores genres and folders.",
  },
  {
    id: "fakes",
    task: "detect_fakes",
    title: "Detect fake bitrates",
    short: "Spot “320 kbps” files that were really upscaled from low quality.",
    description:
      "Analyzes the audio spectrum of each file. A real 320 kbps MP3 has content up to ~20 kHz; one transcoded from 128 kbps stops near 16 kHz. Results are rated OK, Suspect or Likely fake, with the estimated true quality.",
    icon: AudioWaveform,
    group: "AI & analysis",
    needs: ["ffmpeg", "numpy"],
    folder: { label: "Scan a specific folder (optional)", help: "Leave empty to scan the whole library.", placeholder: "Whole library", optional: true, option: "paths" },
    options: [{ key: "lossless", title: "Also check lossless files", help: "Include FLAC, WAV and AIFF — catches “lossless” files made from MP3s." }],
    preview: false,
    action: "Analyze quality",
    steps: ["Decodes three short samples of each track.", "Finds where the high frequencies cut off.", "Compares that with the claimed bitrate."],
    safety: "Read-only — nothing is changed. A report is saved in the library folder.",
  },
];

export const toolById = (id: string) => TOOLS.find((t) => t.id === id);
export const toolByTask = (task: string) => TOOLS.find((t) => t.task === task);
