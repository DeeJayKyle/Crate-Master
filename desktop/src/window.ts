// Full screen (no title bar, no taskbar) and the window buttons it needs then.
// Otherwise Windows' own minimise, maximise and close buttons are used.
import { useSyncExternalStore } from "react";
import { isTauri } from "./engine";

let full = false;
const subs = new Set<() => void>();
function set(v: boolean) {
  if (v === full) return;
  full = v;
  document.documentElement.toggleAttribute("data-full", v);
  subs.forEach((f) => f());
}
export const useFullScreen = () =>
  useSyncExternalStore(
    (f) => (subs.add(f), () => subs.delete(f)),
    () => full,
  );
export const isFullScreen = () => full;

const win = async () => (await import("@tauri-apps/api/window")).getCurrentWindow();

export async function setFullScreen(on: boolean) {
  try {
    if (isTauri) await (await win()).setFullscreen(on);
    else if (on) await document.documentElement.requestFullscreen();
    else if (document.fullscreenElement) await document.exitFullscreen();
    set(on);
  } catch (e) {
    console.warn(e);
  }
}
export const toggleFullScreen = () => setFullScreen(!full);
export const minimise = async () => isTauri && (await win()).minimize();
/** The same as × in the title bar: asks first when something is running. */
export const closeWindow = async () => isTauri && (await win()).close();

// Left another way (Win+Down, Alt+Tab tricks): the buttons follow.
if (isTauri) win().then((w) => w.onResized(async () => set(await w.isFullscreen())));
else document.addEventListener("fullscreenchange", () => set(!!document.fullscreenElement));
