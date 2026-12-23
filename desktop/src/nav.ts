import { AudioLines, Bot, DatabaseBackup, Disc3, Eye, FolderInput, Gauge, Globe, HeartPulse, History, House, Info, KeyRound, Library, Link, ListChecks, LucideIcon, Palette, Settings, Smile, SwatchBook, Tags, WandSparkles } from "lucide-react";
import { toolById, TOOLS } from "./tools";

/** Pages that aren't simple tools. */
export interface PageDef {
  id: string;
  title: string;
  short: string;
  icon: LucideIcon;
  tasks?: string[];
}

export const PAGES: PageDef[] = [
  { id: "dashboard", title: "Home", short: "Your library at a glance.", icon: House },
  { id: "autopilot", title: "Autopilot", short: "Drop music and it comes out named, tagged, cued and in crates.", icon: WandSparkles, tasks: ["autopilot", "retry_failed"] },
  { id: "assistant", title: "Assistant", short: "Ask about your music. It only suggests; you decide.", icon: Bot },
  { id: "watch", title: "Watch folders", short: "New downloads are offered, or imported by themselves.", icon: Eye, tasks: ["watch_import"] },
  { id: "songs", title: "Compare a song list", short: "Which songs of a list you have, and where to get the rest.", icon: ListChecks, tasks: ["compare_songs"] },
  { id: "playlists", title: "Playlist links", short: "Spotify and YouTube playlists as Serato crates.", icon: Link, tasks: ["playlist", "playlists_refresh", "spotify_login"] },
  { id: "library", title: "Browse library", short: "Search, sort, rate, label and edit your tracks.", icon: Library, tasks: ["scan", "edit_tags"] },
  { id: "health", title: "Library health", short: "What is missing or broken, with the tool that fixes it.", icon: HeartPulse },
  {
    id: "crates",
    title: "Crate Studio",
    short: "Serato crates and smart crates: build, fill, rearrange, and find missing songs.",
    icon: Disc3,
    tasks: ["crate_create", "crate_rename", "crate_delete", "crate_update_tracks", "crate_place", "crate_repair_missing", "folders_to_crates", "crates_to_folders", "crate_reorganize_command", "crates_sync", "crates_catch_up", "organize_crates", "smart_rule_crate", "smart_crates", "crate_template"],
  },
  { id: "backups", title: "Serato backups", short: "Gig Snapshot, and every backup of your crates with one click to restore.", icon: DatabaseBackup, tasks: ["serato_backup", "serato_restore", "gig_backup"] },
  { id: "similar", title: "Sound-alikes", short: "Tracks that sound like one you pick, or fit a crate.", icon: AudioLines, tasks: ["sound"] },
  { id: "mood", title: "Mood", short: "Five DJ moods, from how a track sounds.", icon: Smile, tasks: ["moods"] },
  { id: "history", title: "History & trash", short: "Undo any change, restore or empty the trash.", icon: History, tasks: ["undo", "empty_trash"] },
  { id: "settings/library", title: "Library folders", short: "Where your music lives.", icon: Library },
  { id: "settings/tags", title: "Tags & AI", short: "Gemini key and tag sources.", icon: KeyRound },
  { id: "settings/genres", title: "Global genres & countries", short: "Every genre with its country, other names, and how genre crates are grouped.", icon: Globe, tasks: ["link_countries"] },
  { id: "settings/cues", title: "TrackSense", short: "How tracks are listened to, the tempo range and section colours.", icon: SwatchBook },
  { id: "settings/look", title: "Appearance", short: "Light, dark or like Windows.", icon: Palette },
  { id: "settings/about", title: "About & updates", short: "Version, updates and audio tools.", icon: Info },
];

/** One place in the sidebar. More than one page: they are its tabs. */
export interface Hub {
  id: string;
  title: string;
  icon: LucideIcon;
  pages: string[];
}

export const HUBS: Hub[] = [
  { id: "dashboard", title: "Home", icon: House, pages: ["dashboard"] },
  { id: "autopilot", title: "Autopilot", icon: WandSparkles, pages: ["autopilot"] },
  { id: "add", title: "Add music", icon: FolderInput, pages: ["import", "watch", "playlists", "songs"] },
  { id: "library", title: "Library", icon: Library, pages: ["library", "health", "similar", "mood"] },
  { id: "tags", title: "Tags & names", icon: Tags, pages: ["fix-tags", "fix-covers", "genres", "rename"] },
  { id: "files", title: "Quality & space", icon: Gauge, pages: ["duplicates", "fakes", "convert", "clean-source"] },
  { id: "serato", title: "Cues & crates", icon: Disc3, pages: ["auto-cue", "crates", "backups"] },
  { id: "assistant", title: "Assistant", icon: Bot, pages: ["assistant"] },
];
export const FOOT: Hub[] = [
  { id: "history", title: "History & trash", icon: History, pages: ["history"] },
  { id: "settings", title: "Settings", icon: Settings, pages: ["settings/library", "settings/tags", "settings/genres", "settings/cues", "settings/look", "settings/about"] },
];
const ALL_HUBS = [...HUBS, ...FOOT];
export const hubOf = (page: string) => ALL_HUBS.find((h) => h.pages.includes(page)) ?? HUBS[0];

/** Every page there is, simple tools included. */
export const EVERY_PAGE: PageDef[] = ALL_HUBS.flatMap((h) => h.pages).map((id) => {
  const t = toolById(id);
  return t ? { id, title: t.title, short: t.short, icon: t.icon, tasks: [t.task] } : PAGES.find((p) => p.id === id)!;
});
EVERY_PAGE.find((p) => p.id === "auto-cue")!.tasks = ["tracksense_analyze", "tracksense_apply", "tracksense_learn_preset"];
export const pageById = (id: string) => EVERY_PAGE.find((p) => p.id === id);
export const pageOfTask = (task: string) => EVERY_PAGE.find((p) => p.tasks?.includes(task))?.id ?? TOOLS.find((t) => t.task === task)?.id;

const SHORT: Record<string, string> = { library: "Tracks", health: "Health", crates: "Crate Studio", "settings/genres": "Genres & countries", backups: "Backups", "auto-cue": "Auto-Cue", import: "Import", duplicates: "Duplicates", fakes: "Fake bitrates", convert: "FLAC to MP3", "clean-source": "Clean up downloads", genres: "AI genres", "fix-covers": "Covers", songs: "Compare a list" };
export const tabName = (id: string) => SHORT[id] ?? pageById(id)?.title ?? id;

/** Links at the end of a page: what people often do next. */
export const RELATED: Record<string, string[]> = {
  autopilot: ["history", "watch", "library"],
  import: ["auto-cue", "clean-source", "watch"],
  watch: ["autopilot", "import"],
  playlists: ["songs", "crates"],
  songs: ["playlists", "import"],
  library: ["auto-cue", "fix-tags", "crates"],
  health: ["fix-tags", "duplicates", "crates"],
  similar: ["crates", "mood"],
  mood: ["crates", "similar"],
  "fix-tags": ["genres", "health", "settings/genres"],
  "fix-covers": ["fix-tags", "health"],
  genres: ["settings/genres", "crates"],
  rename: ["fix-tags", "duplicates"],
  duplicates: ["fakes", "clean-source", "history"],
  fakes: ["duplicates", "convert"],
  convert: ["fakes", "history"],
  "clean-source": ["duplicates", "history"],
  "auto-cue": ["crates", "settings/cues"],
  crates: ["backups", "settings/genres", "similar"],
  backups: ["crates", "history"],
  history: ["backups"],
  "settings/library": ["health", "watch"],
  "settings/tags": ["settings/genres", "fix-tags"],
  "settings/genres": ["crates", "fix-tags", "health"],
  "settings/cues": ["auto-cue"],
};
