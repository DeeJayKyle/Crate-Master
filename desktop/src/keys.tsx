import { useEffect, useState } from "react";
import { FOOT, HUBS, hubOf } from "./nav";
import { getState, reloadAll, runTask, toast } from "./store";
import { Modal } from "./tracks";
import { isFullScreen, setFullScreen, toggleFullScreen } from "./window";

/** What F1 lists. The handlers are below, in the track list, the player and the menus. */
const SHORTCUTS: [string, [string, string][]][] = [
  ["Go to", [
    ["Ctrl K  or  /", "Find a track, page or action"],
    ["Ctrl 1 … 8", "The sections, from Home to Assistant"],
    ["Ctrl Tab", "Next tab (with Shift: the one before)"],
    ["Alt ←  Alt →", "Back and forward (also the mouse's side buttons)"],
    ["Ctrl L", "Browse library"],
    ["Ctrl F", "Search on this page"],
    ["Ctrl H", "History & trash"],
    ["Ctrl ,", "Settings"],
  ]],
  ["Do", [
    ["Ctrl O", "Choose music for Autopilot"],
    ["Ctrl Enter", "Preview on a tool page"],
    ["Ctrl Shift Enter", "Run the tool"],
    ["Ctrl Z", "Undo the last change (asks first)"],
    ["F5", "Read everything again"],
    ["Ctrl J", "Activity log"],
    ["Ctrl B", "Small or wide sidebar"],
    ["F11", "Full screen, without the taskbar (Esc leaves it)"],
  ]],
  ["Track list", [
    ["↑ ↓  Home End  Page", "Move and open tracks"],
    ["Ctrl click, Shift click", "Select tracks"],
    ["Ctrl A", "Select all"],
    ["X", "Select this track"],
    ["Enter or F2", "Edit tags (also double-click)"],
    ["Alt ↑  Alt ↓  or drag", "Move a song within its crate"],
    ["Drag onto a crate", "Copy songs there (with Shift: move)"],
    ["Del", "Take songs out of a crate"],
    ["Right-click or Shift F10", "Everything you can do with it"],
  ]],
  ["Player", [
    ["Space", "Play or pause"],
    ["1 … 8", "Jump to a cue"],
    ["← →", "5 seconds back or on"],
    ["Esc", "Close the player"],
  ]],
];

export const isTyping = (t: EventTarget | null) => {
  const el = t as HTMLElement | null;
  return !!el && (/^(TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable || (el.tagName === "INPUT" && !/^(checkbox|radio|range)$/.test((el as HTMLInputElement).type)));
};
export const say = (name: string) => window.dispatchEvent(new Event(name));
/** Small messages between parts of the window ("cm:log", "cm:sidebar", "cm:keys"). */
export function useSaid(name: string, fn: () => void) {
  useEffect(() => {
    window.addEventListener(name, fn);
    return () => window.removeEventListener(name, fn);
  });
}

export function undoLast() {
  const { task, app } = getState();
  if (task) toast({ tone: "info", title: `“${task.title}” is still running` });
  else if (!app?.history.length) toast({ tone: "info", title: "Nothing to undo" });
  else runTask("undo");
}

const press = (id: string) => {
  const b = document.querySelector<HTMLButtonElement>(`.content [data-testid="${id}"]`);
  if (b && !b.disabled) b.click();
  return !!b;
};

export function useShortcuts(page: string, nav: (p: string) => void, open: (hub: string) => void) {
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();
      // Reloading would throw away the results on screen.
      if (e.key === "F5" || (mod && k === "r")) {
        e.preventDefault();
        reloadAll();
        return;
      }
      if (e.key === "F11") {
        e.preventDefault();
        toggleFullScreen();
        return;
      }
      if (e.key === "Tab" && e.ctrlKey) e.preventDefault();
      if (document.querySelector(".overlay, .menu")) return;
      const typing = isTyping(e.target);
      if (e.key === "Escape" && isFullScreen() && !typing && !document.querySelector(".inspector")) setFullScreen(false);
      if (e.altKey && !mod && (e.key === "ArrowLeft" || e.key === "ArrowRight")) e.key === "ArrowLeft" ? history.back() : history.forward();
      else if (e.key === "F1" || (e.key === "?" && !typing)) say("cm:keys");
      else if (!mod || e.altKey) return;
      else if (e.key === "Tab") {
        const tabs = hubOf(page).pages;
        if (tabs.length > 1) nav(tabs[(tabs.indexOf(page) + (e.shiftKey ? tabs.length - 1 : 1)) % tabs.length]);
      } else if (/^[1-8]$/.test(e.key) && !e.shiftKey) open(HUBS[Number(e.key) - 1].id);
      else if (k === "l") nav("library");
      else if (k === "h") nav("history");
      else if (e.key === ",") open(FOOT[1].id);
      else if (k === "f") {
        const box = document.querySelector<HTMLInputElement>(".content [data-search], .content .search input");
        box ? (box.focus(), box.select()) : say("cm:palette");
      } else if (k === "o") {
        nav("autopilot");
        setTimeout(() => document.querySelector<HTMLElement>("[data-pick]")?.focus(), 80);
      } else if (k === "j") say("cm:log");
      else if (k === "b") say("cm:sidebar");
      else if (k === "z" && !typing && !e.shiftKey) undoLast();
      else if (e.key === "Enter") {
        if (!press(e.shiftKey ? "run" : "preview")) return;
      } else return;
      e.preventDefault();
    };
    const mouse = (e: MouseEvent) => {
      if (e.button !== 3 && e.button !== 4) return;
      e.preventDefault();
      if (e.type === "mouseup" && !document.querySelector(".overlay")) e.button === 3 ? history.back() : history.forward();
    };
    // The browser's own menu ("Reload", "Print") has no place here, except for text.
    const menu = (e: MouseEvent) => {
      if (!isTyping(e.target) && !String(window.getSelection())) e.preventDefault();
    };
    window.addEventListener("keydown", on);
    window.addEventListener("mousedown", mouse);
    window.addEventListener("mouseup", mouse);
    window.addEventListener("contextmenu", menu);
    return () => {
      window.removeEventListener("keydown", on);
      window.removeEventListener("mousedown", mouse);
      window.removeEventListener("mouseup", mouse);
      window.removeEventListener("contextmenu", menu);
    };
  }, [page, nav, open]);
}

export function ShortcutsDialog() {
  const [open, setOpen] = useState(false);
  useSaid("cm:keys", () => setOpen(true));
  if (!open) return null;
  return (
    <Modal title="Keyboard and mouse" onClose={() => setOpen(false)} foot={<button className="btn primary" autoFocus onClick={() => setOpen(false)}>Close</button>}>
      <div className="keys" data-testid="shortcuts">
        {SHORTCUTS.map(([title, rows]) => (
          <section key={title}>
            <h3>{title}</h3>
            {rows.map(([k, what]) => (
              <div key={k}>
                <span className="kbd">{k}</span>
                <span>{what}</span>
              </div>
            ))}
          </section>
        ))}
      </div>
    </Modal>
  );
}
