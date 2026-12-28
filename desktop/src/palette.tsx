import { useEffect, useRef, useState } from "react";
import { FolderOpen, HeartPulse, Keyboard, Layers, ListFilter, LucideIcon, Maximize2, Moon, Music2, Package, RefreshCw, Search, Sun, Terminal, Undo2 } from "lucide-react";
import { useTrap } from "./dialogs";
import { isTyping, say, undoLast, useSaid } from "./keys";
import { EVERY_PAGE, hubOf } from "./nav";
import { browse, getState, openPath, runTask } from "./store";
import { setTheme } from "./theme";
import { Track, useEngine } from "./tracks";
import { toggleFullScreen } from "./window";

/** Things to do, by any word one might type. */
const ACTIONS: { id: string; title: string; words: string; icon: LucideIcon; go: (nav: (p: string) => void) => void }[] = [
  { id: "do-undo", title: "Undo the last change", words: "revert back", icon: Undo2, go: undoLast },
  { id: "do-scan", title: "Look for new and changed files", words: "scan rescan refresh library", icon: RefreshCw, go: () => runTask("scan") },
  { id: "do-open", title: "Open the library in Explorer", words: "folder files", icon: FolderOpen, go: () => openPath(getState().app?.library_dir, true) },
  { id: "do-gig", title: "Take a Gig Snapshot", words: "backup save crates serato", icon: Package, go: () => runTask("gig_backup") },
  { id: "do-missing", title: "Scan & fix missing songs", words: "find lost relink serato crates repair", icon: HeartPulse, go: (nav) => (browse({ open: "fix" }), nav("crates")) },
  { id: "do-smart", title: "New smart crate", words: "rules builder serato", icon: ListFilter, go: (nav) => (browse({ open: "smart" }), nav("crates")) },
  { id: "do-organize", title: "Organize library into crates", words: "genre country decade energy bpm mood serato", icon: Layers, go: (nav) => (browse({ open: "organize" }), nav("crates")) },
  { id: "do-full", title: "Full screen", words: "taskbar window f11 maximise", icon: Maximize2, go: toggleFullScreen },
  { id: "do-dark", title: "Dark theme", words: "appearance colour mode", icon: Moon, go: () => setTheme("dark") },
  { id: "do-light", title: "Light theme", words: "appearance colour mode", icon: Sun, go: () => setTheme("light") },
  { id: "do-log", title: "Activity log", words: "output messages", icon: Terminal, go: () => say("cm:log") },
  { id: "do-keys", title: "Keyboard and mouse", words: "shortcuts help keys", icon: Keyboard, go: () => say("cm:keys") },
];

/** Ctrl+K: jump to any page, find any track, or do something. */
export function Palette({ nav }: { nav: (p: string) => void }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [at, setAt] = useState(0);
  const box = useRef<HTMLInputElement>(null);
  const hits = useEngine<{ tracks: Track[] }>("library", open && q.trim().length > 1 ? { filters: { q }, limit: 8 } : null);

  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      if (document.querySelector(".overlay:not(.palette), .menu")) return;
      if (mod && e.key.toLowerCase() === "k") setOpen((o) => !o);
      else if (e.key === "/" && !isTyping(e.target)) setOpen(true);
      else if (e.key === "Escape") return setOpen(false);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);
  useSaid("cm:palette", () => setOpen(true));
  useEffect(() => {
    if (open) box.current?.focus();
    else setQ("");
  }, [open]);
  useEffect(() => setAt(0), [q]);

  const trap = useTrap<HTMLDivElement>(open);
  if (!open) return null;
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const has = (text: string) => words.every((w) => text.toLowerCase().includes(w));
  const where = (id: string) => (hubOf(id).pages.length > 1 ? hubOf(id).title : "");
  // A page's own name counts more than its section or description.
  const pages = [...EVERY_PAGE.filter((p) => has(p.title)), ...(q ? EVERY_PAGE.filter((p) => !has(p.title) && has(`${p.title} ${where(p.id)} ${p.short}`)) : [])].slice(0, q ? 6 : 40);
  const actions = ACTIONS.filter((a) => has(`${a.title} ${a.words}`));
  const tracks = q.trim().length > 1 ? (hits.data?.tracks ?? []) : [];
  const items = [
    ...pages.map((p) => ({ key: p.id, icon: p.icon, text: p.title, sub: where(p.id), go: () => nav(p.id) })),
    ...actions.map((a) => ({ key: a.id, icon: a.icon, text: a.title, sub: "", go: () => a.go(nav) })),
    ...tracks.map((t) => ({
      key: t.path,
      icon: Music2,
      text: t.title || t.name,
      sub: [t.artist, t.bpm && Math.round(t.bpm) + " BPM", t.camelot].filter(Boolean).join(" · "),
      go: () => {
        browse({ filters: { q: t.name.replace(/\.[^.]+$/, "").replace(/[-()]/g, " ") } });
        nav("library");
      },
    })),
  ];
  const go = (i: number) => {
    setOpen(false);
    items[i]?.go();
  };
  return (
    <div className="overlay palette" role="dialog" aria-modal aria-label="Quick search" ref={trap} onMouseDown={(e) => e.target === e.currentTarget && setOpen(false)}>
      <div className="modal">
        <div className="palette-box">
          <Search size={17} />
          <input
            ref={box}
            value={q}
            placeholder="Find a track, a page or something to do…"
            aria-label="Quick search"
            data-testid="palette-input"
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") setAt(Math.min(items.length - 1, at + 1));
              else if (e.key === "ArrowUp") setAt(Math.max(0, at - 1));
              else if (e.key === "Enter") go(at);
              else return;
              e.preventDefault();
            }}
          />
        </div>
        <div className="palette-list" data-testid="palette-list">
          {items.map((x, i) => (
            <button key={x.key} className={i === at ? "on" : ""} ref={(el) => {
                if (i === at) el?.scrollIntoView({ block: "nearest" });
              }} onMouseEnter={() => setAt(i)} onClick={() => go(i)}>
              <x.icon size={15} />
              <span className="ellipsis">{x.text}</span>
              <span className="muted small ellipsis">{x.sub}</span>
            </button>
          ))}
          {!items.length && <div className="muted small" style={{ padding: 14 }}>Nothing found</div>}
        </div>
        <div className="palette-foot small muted">
          <span className="kbd">↑</span> <span className="kbd">↓</span> choose <span className="kbd">Enter</span> open <span className="kbd">Esc</span> close <span className="kbd">F1</span> all shortcuts
        </div>
      </div>
    </div>
  );
}
