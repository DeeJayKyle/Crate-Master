import { useEffect, useRef, useState } from "react";
import { History, LayoutDashboard, Music2, Search, Settings } from "lucide-react";
import { PAGES } from "./nav";
import { browse } from "./store";
import { TOOLS } from "./tools";
import { Track, useEngine } from "./tracks";

const ALL = [
  { id: "dashboard", title: "Dashboard", icon: LayoutDashboard },
  ...PAGES,
  ...TOOLS,
  { id: "history", title: "History & trash", icon: History },
  { id: "settings", title: "Settings", icon: Settings },
];

/** Ctrl+K: jump to any page or find any track. */
export function Palette({ nav }: { nav: (p: string) => void }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [at, setAt] = useState(0);
  const box = useRef<HTMLInputElement>(null);
  const hits = useEngine<{ tracks: Track[] }>("library", open && q.trim().length > 1 ? { filters: { q }, limit: 8 } : null);

  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target as HTMLElement)?.tagName);
      if (document.querySelector(".overlay:not(.palette)")) return;
      if (mod && e.key.toLowerCase() === "k") setOpen((o) => !o);
      else if (mod && e.key.toLowerCase() === "l") nav("library");
      else if (mod && e.key === ",") nav("settings");
      else if (e.key === "/" && !typing) setOpen(true);
      else if (e.key === "Escape") return setOpen(false);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [nav]);
  useEffect(() => {
    if (open) box.current?.focus();
    else setQ("");
  }, [open]);
  useEffect(() => setAt(0), [q]);

  if (!open) return null;
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const pages = ALL.filter((p) => words.every((w) => p.title.toLowerCase().includes(w))).slice(0, q ? 6 : 30);
  const tracks = q.trim().length > 1 ? (hits.data?.tracks ?? []) : [];
  const items = [
    ...pages.map((p) => ({ key: p.id, icon: p.icon, text: p.title, sub: "", go: () => nav(p.id) })),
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
    items[i]?.go();
    setOpen(false);
  };
  return (
    <div className="overlay palette" role="dialog" aria-modal aria-label="Quick search" onMouseDown={(e) => e.target === e.currentTarget && setOpen(false)}>
      <div className="modal">
        <div className="palette-box">
          <Search size={17} />
          <input
            ref={box}
            value={q}
            placeholder="Find a track or go to a page…"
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
          <span className="kbd">↑</span> <span className="kbd">↓</span> choose <span className="kbd">Enter</span> open <span className="kbd">Ctrl K</span> or <span className="kbd">/</span> search <span className="kbd">Ctrl L</span> library <span className="kbd">Ctrl ,</span> settings
        </div>
      </div>
    </div>
  );
}
