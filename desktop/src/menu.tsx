import { ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowLeft, ChevronRight, LucideIcon } from "lucide-react";

export interface MenuItem {
  label: string;
  icon?: LucideIcon;
  hint?: ReactNode;
  danger?: boolean;
  disabled?: boolean;
  go?: () => void;
  items?: Entry[];
}
/** An item, a line, or something of its own such as the stars. */
export type Entry = MenuItem | "-" | { node: ReactNode } | false | null | undefined;
interface Menu {
  x: number;
  y: number;
  title?: string;
  items: Entry[];
}

let show: (m: Menu | null) => void = () => undefined;

/** Opens at the mouse, or under an element when the keyboard asked for it. */
export function openMenu(at: { clientX: number; clientY: number } | HTMLElement, items: Entry[], title?: string) {
  if (at instanceof HTMLElement) {
    const r = at.getBoundingClientRect();
    show({ x: r.left, y: r.bottom + 4, items, title });
  } else show({ x: at.clientX, y: at.clientY, items, title });
}
export const closeMenu = () => show(null);

export function MenuHost() {
  const [menu, setMenu] = useState<Menu | null>(null);
  const [path, setPath] = useState<MenuItem[]>([]);
  const [at, setAt] = useState({ left: 0, top: 0 });
  const box = useRef<HTMLDivElement>(null);
  const back = useRef<HTMLElement | null>(null);

  useEffect(() => {
    show = (m) => {
      if (m && !document.querySelector(".menu")) back.current = document.activeElement as HTMLElement;
      setPath([]);
      setMenu(m);
      if (!m) back.current?.focus?.({ preventScroll: true });
    };
  }, []);
  useLayoutEffect(() => {
    if (!menu || !box.current) return;
    const r = box.current.getBoundingClientRect();
    setAt({ left: Math.max(8, Math.min(menu.x, innerWidth - r.width - 8)), top: Math.max(8, Math.min(menu.y, innerHeight - r.height - 8)) });
    box.current.querySelector<HTMLElement>("button:not(:disabled)")?.focus({ preventScroll: true });
  }, [menu, path]);
  useEffect(() => {
    if (!menu) return;
    const out = (e: Event) => !box.current?.contains(e.target as Node) && closeMenu();
    const gone = () => closeMenu();
    window.addEventListener("mousedown", out, true);
    window.addEventListener("wheel", out, true);
    window.addEventListener("blur", gone);
    window.addEventListener("resize", gone);
    window.addEventListener("hashchange", gone);
    return () => {
      window.removeEventListener("mousedown", out, true);
      window.removeEventListener("wheel", out, true);
      window.removeEventListener("blur", gone);
      window.removeEventListener("resize", gone);
      window.removeEventListener("hashchange", gone);
    };
  }, [menu]);

  if (!menu) return null;
  const inside = path[path.length - 1];
  const items = (inside?.items ?? menu.items).filter(Boolean) as Exclude<Entry, false | null | undefined>[];
  const up = () => setPath(path.slice(0, -1));
  const keys = (e: React.KeyboardEvent) => {
    e.stopPropagation(); // the page below hears nothing while a menu is open
    const all = [...box.current!.querySelectorAll<HTMLButtonElement>("button:not(:disabled)")];
    const now = all.indexOf(document.activeElement as HTMLButtonElement);
    const to = (i: number) => all[(i + all.length) % all.length]?.focus();
    const opens = (document.activeElement as HTMLElement)?.dataset.opens;
    if (e.key === "ArrowDown") to(now + 1);
    else if (e.key === "ArrowUp") to(now - 1);
    else if (e.key === "Home") to(0);
    else if (e.key === "End") to(-1);
    else if (e.key === "ArrowRight" && opens) all[now].click();
    else if (e.key === "ArrowLeft" && inside) up();
    else if (e.key === "Escape") inside ? up() : closeMenu();
    else if (e.key === "Tab") closeMenu();
    else if (e.key.length === 1 && e.key !== " " && !e.ctrlKey && !e.altKey) {
      const k = e.key.toLowerCase();
      const next = [...all.slice(now + 1), ...all.slice(0, now + 1)].find((b) => b.textContent?.trim().toLowerCase().startsWith(k));
      next?.focus();
    } else return;
    e.preventDefault();
  };
  return (
    <div className="menu" role="menu" aria-label={inside?.label ?? menu.title ?? "Actions"} ref={box} style={at} onKeyDown={keys} onContextMenu={(e) => e.preventDefault()} data-testid="menu">
      {inside ? (
        <button role="menuitem" className="menu-back" onClick={up}>
          <ArrowLeft size={14} /> {inside.label}
        </button>
      ) : (
        menu.title && <div className="menu-title ellipsis">{menu.title}</div>
      )}
      {items.map((x, i) =>
        x === "-" ? (
          <div key={i} className="menu-line" role="separator" />
        ) : "node" in x ? (
          <div key={i} className="menu-node">
            {x.node}
          </div>
        ) : (
          <button
            key={i}
            role="menuitem"
            className={x.danger ? "danger" : ""}
            disabled={x.disabled}
            aria-haspopup={x.items ? "menu" : undefined}
            data-opens={x.items ? "1" : undefined}
            onMouseEnter={(e) => e.currentTarget.focus({ preventScroll: true })}
            onClick={() => {
              if (x.items) return setPath([...path, x]);
              closeMenu();
              x.go?.();
            }}
          >
            {x.icon ? <x.icon size={15} /> : <i />}
            <span className="ellipsis">{x.label}</span>
            {x.hint && <span className="kbd">{x.hint}</span>}
            {x.items && <ChevronRight size={14} className="more" />}
          </button>
        ),
      )}
    </div>
  );
}
