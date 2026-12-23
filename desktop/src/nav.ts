import { AudioLines, Bot, DatabaseBackup, Disc3, Eye, HeartPulse, Library, Link, ListChecks, ListFilter, LucideIcon, Smile, WandSparkles } from "lucide-react";

/** Pages that aren't simple tools: id, title, icon and sidebar group. */
export interface PageDef {
  id: string;
  title: string;
  short: string;
  icon: LucideIcon;
  tasks?: string[];
}

export const PAGES: PageDef[] = [
  { id: "autopilot", title: "Autopilot", short: "Drop music and it comes out named, tagged, cued and in crates.", icon: WandSparkles, tasks: ["autopilot", "retry_failed"] },
  { id: "assistant", title: "Assistant", short: "Ask about your music. It only suggests; you decide.", icon: Bot },
  { id: "watch", title: "Watch folder", short: "New downloads are offered, or imported by themselves.", icon: Eye, tasks: ["watch_import"] },
  { id: "songs", title: "Compare a song list", short: "Which songs of a list you have, and where to get the rest.", icon: ListChecks, tasks: ["compare_songs"] },
  { id: "playlists", title: "Playlist links", short: "Spotify and YouTube playlists as Serato crates.", icon: Link, tasks: ["playlist", "playlists_refresh", "spotify_login"] },
  { id: "library", title: "Browse library", short: "Search, sort, rate, label and edit your tracks.", icon: Library, tasks: ["scan", "edit_tags"] },
  { id: "health", title: "Library health", short: "What is missing or broken, with the tool that fixes it.", icon: HeartPulse },
  { id: "crates", title: "Serato crates", short: "Rename, merge, sort and clean crates.", icon: Disc3, tasks: ["crate"] },
  { id: "smart", title: "Smart crates", short: "Crates that fill themselves from rules or templates.", icon: ListFilter, tasks: ["smart_crates", "crate_template"] },
  { id: "backups", title: "Serato backups", short: "Every backup of your crates, one click to restore.", icon: DatabaseBackup, tasks: ["serato_backup", "serato_restore"] },
  { id: "similar", title: "Sound-alikes", short: "Tracks that sound like one you pick, or fit a crate.", icon: AudioLines, tasks: ["sound"] },
  { id: "mood", title: "Mood", short: "Gemini listens to 25 seconds and names the mood.", icon: Smile, tasks: ["moods"] },
];

/** The sidebar: what is used every day on top, single jobs in groups below. */
export const MAIN = ["autopilot", "library", "auto-cue", "crates", "assistant"];
export const GROUPS: { title: string; items: string[] }[] = [
  { title: "Add music", items: ["import", "watch", "playlists", "songs", "clean-source"] },
  { title: "Clean up", items: ["health", "fix-tags", "fix-covers", "duplicates", "rename", "genres", "fakes", "convert"] },
  { title: "Discover", items: ["similar", "mood", "smart"] },
];
export const FOOT = ["backups", "history", "settings"];
