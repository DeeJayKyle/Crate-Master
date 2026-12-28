import { AudioLines, Bot, Cloud, DatabaseBackup, Disc3, Eye, Globe, HeartPulse, History, House, Info, Library, Link, ListChecks, LucideIcon, Settings, SwatchBook, WandSparkles, Wrench } from "lucide-react";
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
  { id: "autopilot", title: "Autopilot", short: "Drop music and it comes out named, tagged and cued.", icon: WandSparkles, tasks: ["autopilot", "retry_failed"] },
  { id: "assistant", title: "Assistant", short: "Ask about your music. It only suggests; you decide.", icon: Bot },
  { id: "watch", title: "Watch folders", short: "New downloads go through Autopilot by themselves.", icon: Eye, tasks: ["watch_import"] },
  { id: "songs", title: "Compare a song list", short: "Which songs of a list you have, and where to get the rest.", icon: ListChecks, tasks: ["compare_songs"] },
  { id: "playlists", title: "Playlist links", short: "Spotify and YouTube playlists as Serato crates.", icon: Link, tasks: ["playlist", "playlists_refresh", "spotify_login"] },
  { id: "library", title: "Browse library", short: "Search, sort, rate, label and edit your tracks.", icon: Library, tasks: ["scan", "edit_tags"] },
  { id: "health", title: "Library health", short: "What is missing or broken, with the tool that fixes it.", icon: HeartPulse, tasks: ["settle_tags"] },
  {
    id: "crates",
    title: "Crate Studio",
    short: "Serato crates and smart crates: build, fill, rearrange, and find missing songs.",
    icon: Disc3,
    tasks: ["crate_create", "crate_rename", "crate_delete", "crate_update_tracks", "crate_place", "crate_repair_missing", "folders_to_crates", "crates_to_folders", "crate_reorganize_command", "crates_sync", "crates_catch_up", "organize_crates", "smart_rule_crate", "smart_crates", "crate_template"],
  },
  { id: "backups", title: "Backups", short: "Your tags and cues in one file, Gig Snapshot, and every backup of your Serato crates.", icon: DatabaseBackup, tasks: ["serato_backup", "serato_restore", "gig_backup", "library_backup", "library_restore"] },
  { id: "similar", title: "Sound-alikes", short: "Tracks that sound like one you pick, or fit a crate.", icon: AudioLines, tasks: ["sound"] },
  { id: "history", title: "History & trash", short: "Undo any change, restore or empty the trash.", icon: History, tasks: ["undo", "empty_trash", "look_after"] },
  { id: "settings/general", title: "General", short: "Where your music lives, upkeep and the look.", icon: Settings },
  { id: "settings/online", title: "Online services", short: "The Gemini key, and when Google is searched for tags.", icon: Cloud },
  { id: "settings/genres", title: "Genres & countries", short: "Every genre with its country, the rules that tell it, and how genre crates are grouped.", icon: Globe, tasks: ["link_countries"] },
  { id: "settings/cues", title: "Section colours", short: "The colour of each kind of section, and of its cues.", icon: SwatchBook },
  { id: "settings/about", title: "About & updates", short: "Version, updates and audio tools.", icon: Info },
];

/** One place in the sidebar. More than one page: they are its tabs. */
export interface Hub {
  id: string;
  title: string;
  icon: LucideIcon;
  pages: string[];
  /** Pages opened from others: no tab or sidebar entry until one is open. */
  inside?: string[];
}

export const HUBS: Hub[] = [
  { id: "dashboard", title: "Home", icon: House, pages: ["dashboard"] },
  { id: "add", title: "Add music", icon: WandSparkles, pages: ["autopilot", "watch", "playlists"], inside: ["songs"] },
  { id: "library", title: "Library", icon: Library, pages: ["library", "health"], inside: ["similar", "convert", "clean-source"] },
  { id: "serato", title: "Cues & crates", icon: Disc3, pages: ["auto-cue", "crates", "djay", "backups"] },
  { id: "tools", title: "Tools", icon: Wrench, pages: ["rename", "fix-tags", "duplicates", "quality", "videos", "exports"] },
  { id: "assistant", title: "Assistant", icon: Bot, pages: ["assistant"] },
];
export const FOOT: Hub[] = [
  { id: "history", title: "History & trash", icon: History, pages: ["history"] },
  { id: "settings", title: "Settings", icon: Settings, pages: ["settings/general", "settings/online", "settings/genres", "settings/cues", "settings/about"] },
];
const idsOf = (h: Hub) => [...h.pages, ...(h.inside ?? [])];
/** The tabs to show: a page from inside is one while it is open. */
export const tabsOf = (page: string) => {
  const h = hubOf(page);
  return h.pages.includes(page) ? h.pages : [...h.pages, page];
};
/** Pages that are part of another one now. */
const MOVED: Record<string, string> = {
  import: "autopilot", genres: "health", fakes: "quality", mood: "auto-cue",
  smart: "crates", settings: "settings/general", "settings/library": "settings/general", "settings/tags": "settings/online", "settings/look": "settings/general",
};
export const pageAt = (id: string) => MOVED[id] ?? (pageById(id) ? id : "dashboard");
const ALL_HUBS = [...HUBS, ...FOOT];
export const hubOf = (page: string) => ALL_HUBS.find((h) => idsOf(h).includes(page)) ?? HUBS[0];

/** Every page there is, simple tools included. */
export const EVERY_PAGE: PageDef[] = ALL_HUBS.flatMap(idsOf).map((id) => {
  const t = toolById(id);
  return t ? { id, title: t.title, short: t.short, icon: t.icon, tasks: [t.task] } : PAGES.find((p) => p.id === id)!;
});
EVERY_PAGE.find((p) => p.id === "auto-cue")!.tasks = ["tracksense_analyze", "tracksense_apply", "tracksense_learn_preset"];
export const pageById = (id: string) => EVERY_PAGE.find((p) => p.id === id);
export const pageOfTask = (task: string) => EVERY_PAGE.find((p) => p.tasks?.includes(task))?.id ?? TOOLS.find((t) => t.task === task)?.id;

const SHORT: Record<string, string> = { library: "Tracks", health: "Health", "settings/genres": "Genres & countries", backups: "Backups", "auto-cue": "Auto-Cue", convert: "FLAC to MP3", videos: "Videos to MP4", "clean-source": "Clean up downloads", songs: "Compare a list", quality: "Sound quality" };
export const tabName = (id: string) => SHORT[id] ?? pageById(id)?.title ?? id;

/** Links at the end of a page: what people often do next. */
export const RELATED: Record<string, string[]> = {
  autopilot: ["history", "library"],
  playlists: ["songs", "crates"],
  songs: ["playlists", "autopilot"],
  health: ["fix-tags", "duplicates", "convert", "videos", "clean-source"],
  rename: ["fix-tags", "history"],
  "fix-tags": ["settings/genres", "history"],
  duplicates: ["clean-source", "history"],
  quality: ["duplicates", "history"],
  exports: ["auto-cue"],
  similar: ["library", "crates"],
  convert: ["health", "history"],
  videos: ["auto-cue", "history"],
  djay: ["videos", "crates"],
  "clean-source": ["health", "history"],
  "auto-cue": ["crates", "settings/cues"],
  crates: ["settings/genres"],
  "settings/genres": ["crates"],
  "settings/cues": ["auto-cue"],
};
