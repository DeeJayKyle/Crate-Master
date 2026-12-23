import {
  FileAudio,
  FolderX,
  ListStart,
  LucideIcon,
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
  steps: string[];
  safety?: string;
}

/** Autopilot does names, tags, covers, quality and duplicates; these are the jobs it can't decide by itself. */
export const TOOLS: ToolDef[] = [
  {
    id: "clean-source",
    task: "clean_source",
    title: "Clean up source folder",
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
    needs: ["ffmpeg"],
    folder: { label: "Folder or track", help: "", placeholder: "C:\\Users\\you\\Music\\New tracks", optional: true, option: "paths" },
    preview: true,
    action: "Write cues & tags",
    steps: [],
  },
];

export const toolById = (id: string) => TOOLS.find((t) => t.id === id);
export const toolByTask = (task: string) => TOOLS.find((t) => t.task === task);
