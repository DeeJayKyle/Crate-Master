import { AudioLines, Bot, DatabaseBackup, Disc3, Eye, HeartPulse, Library, Link, ListChecks, ListFilter, LucideIcon, Smile } from "lucide-react";

/** Pages that aren't simple tools: id, title, icon and sidebar group. */
export interface PageDef {
  id: string;
  title: string;
  short: string;
  icon: LucideIcon;
  group: "" | "Add music" | "Library" | "Serato" | "AI & analysis";
  tasks?: string[];
}

export const PAGES: PageDef[] = [
  { id: "assistant", title: "Assistant", short: "Ask about your music. It only suggests; you decide.", icon: Bot, group: "" },
  { id: "watch", title: "Watch folder", short: "New downloads are offered, or imported by themselves.", icon: Eye, group: "Add music", tasks: ["watch_import"] },
  { id: "songs", title: "Compare a song list", short: "Which songs of a list you have, and where to get the rest.", icon: ListChecks, group: "Add music", tasks: ["compare_songs"] },
  { id: "playlists", title: "Playlist links", short: "Spotify and YouTube playlists as Serato crates.", icon: Link, group: "Add music", tasks: ["playlist", "playlists_refresh", "spotify_login"] },
  { id: "library", title: "Browse library", short: "Search, sort, rate, label and edit your tracks.", icon: Library, group: "Library", tasks: ["scan", "edit_tags"] },
  { id: "health", title: "Library health", short: "What is missing or broken, with the tool that fixes it.", icon: HeartPulse, group: "Library" },
  { id: "crates", title: "Serato crates", short: "Rename, merge, sort and clean crates.", icon: Disc3, group: "Serato", tasks: ["crate"] },
  { id: "smart", title: "Smart crates", short: "Crates that fill themselves from rules or templates.", icon: ListFilter, group: "Serato", tasks: ["smart_crates", "crate_template"] },
  { id: "backups", title: "Serato backups", short: "Every backup of your crates, one click to restore.", icon: DatabaseBackup, group: "Serato", tasks: ["serato_backup", "serato_restore"] },
  { id: "similar", title: "Sound-alikes", short: "Tracks that sound like one you pick, or fit a crate.", icon: AudioLines, group: "AI & analysis", tasks: ["sound"] },
  { id: "mood", title: "Mood", short: "Gemini listens to 25 seconds and names the mood.", icon: Smile, group: "AI & analysis", tasks: ["moods"] },
];
