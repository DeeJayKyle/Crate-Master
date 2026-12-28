// Automatic updates (Windows app only). Releases on GitHub publish a signed
// latest.json; the app checks it, downloads the new installer, verifies its
// signature against the public key built into the app, and installs it.
import { useSyncExternalStore } from "react";
import { engine, isTauri } from "./engine";
import { getState, leaveEngine, toast } from "./store";

export interface UpdateState {
  status: "idle" | "checking" | "available" | "downloading" | "installing" | "uptodate" | "error";
  version?: string;
  notes?: string;
  date?: string;
  downloaded?: number;
  total?: number;
  error?: string;
  dismissed?: boolean;
  lastChecked?: number;
}

const AUTO_KEY = "cm.autoUpdate";
const SIX_HOURS = 6 * 60 * 60 * 1000;

let state: UpdateState = { status: "idle" };
const subs = new Set<() => void>();
function set(p: Partial<UpdateState>) {
  state = { ...state, ...p };
  subs.forEach((f) => f());
}
export function useUpdate() {
  return useSyncExternalStore(
    (f) => {
      subs.add(f);
      return () => subs.delete(f);
    },
    () => state,
  );
}

export const updatesSupported = isTauri;

// Browser development and tests: show an update without a real release.
if (import.meta.env.DEV && !isTauri) {
  (window as any).__cratemateUpdate = (p: Partial<UpdateState>) => set(p);
}
export const getAutoUpdate = () => localStorage.getItem(AUTO_KEY) !== "off";
export const setAutoUpdate = (on: boolean) => localStorage.setItem(AUTO_KEY, on ? "on" : "off");

// The Update object from the plugin; kept outside React state.
let pending: import("@tauri-apps/plugin-updater").Update | null = null;

export async function checkForUpdates(manual = false) {
  if (!isTauri || state.status === "checking" || state.status === "downloading" || state.status === "installing") return;
  set({ status: "checking", error: undefined });
  try {
    const { check } = await import("@tauri-apps/plugin-updater");
    const update = await check({ timeout: 30000 });
    pending = update;
    if (update) {
      set({ status: "available", version: update.version, notes: update.body ?? "", date: update.date ?? "", dismissed: false, lastChecked: Date.now() });
    } else {
      set({ status: "uptodate", lastChecked: Date.now() });
      if (manual) toast({ tone: "success", title: "You're up to date", body: "This is the latest version of CrateMate." });
    }
  } catch (e) {
    set({ status: "error", error: String((e as Error)?.message ?? e), lastChecked: Date.now() });
    if (manual) toast({ tone: "error", title: "Couldn't check for updates", body: "Check your internet connection and try again." });
  }
}

export function dismissUpdate() {
  set({ dismissed: true });
}

export async function installUpdate() {
  if (!pending) return;
  if (getState().task) {
    toast({ tone: "warning", title: "Finish the current operation first", body: "The update will install once nothing is running." });
    return;
  }
  const update = pending;
  try {
    set({ status: "downloading", downloaded: 0, total: 0 });
    await update.download((e) => {
      if (e.event === "Started") set({ total: e.data.contentLength ?? 0 });
      else if (e.event === "Progress") set({ downloaded: (state.downloaded ?? 0) + e.data.chunkLength });
    });
    set({ status: "installing" });
    const { invoke } = await import("@tauri-apps/api/core");
    leaveEngine();
    await invoke("engine_stop"); // its files are about to be replaced
    await update.install(); // on Windows the installer takes over from here
    const { relaunch } = await import("@tauri-apps/plugin-process");
    await relaunch();
  } catch (e) {
    set({ status: "error", error: String((e as Error)?.message ?? e) });
    toast({ tone: "error", title: "Update failed", body: "Nothing was changed. You can try again from Settings." });
    // Bring the engine back if it was stopped.
    leaveEngine(false);
    engine.restart().catch(() => undefined);
  }
}

if (isTauri) {
  const auto = () => {
    if (getAutoUpdate()) checkForUpdates(false);
  };
  setTimeout(auto, 8000); // let the app settle first
  setInterval(auto, SIX_HOURS);
}
