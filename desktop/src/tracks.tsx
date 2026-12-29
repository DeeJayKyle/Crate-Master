import { ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown, ArrowUp, Check, Columns3, Star } from "lucide-react";
import { useTrap } from "./dialogs";
import { engine } from "./engine";
import { openMenu } from "./menu";
import { toast, useStore } from "./store";
import { clock } from "./autocue";
import { Cover } from "./cover";

export interface Track {
  path: string;
  name: string;
  artist: string;
  title: string;
  album: string;
  genre: string;
  country?: string;
  decade?: string;
  year: number | null;
  bpm: number | null;
  key: string;
  camelot: string;
  comment: string;
  duration: number | null;
  energy: number | null;
  rating: number;
  labels: string[];
  /** Clean, Dirty, Intro… */
  versions?: string[];
  mood: string;
  color: string;
  cues: { slot: number; sec: number; color: string; name: string }[];
  kind: string;
  error: string;
  missing: number;
  exists?: boolean;
  has_art?: number;
  intro?: number | null;
  outro?: number | null;
  drop_sec?: number | null;
  /** The song's parts: name, start, end, bars. */
  shape?: { parts: [string, number, number, number][] } | null;
}
export type Filters = Record<string, string | number | string[] | undefined>;

const VERSION_WORDS = /\b(clean|dirty|explicit|intro|outro|extended|radio|edit|mix|version|instrumental|inst|a ?cap+el+a|quick ?hit|short|live)\b|[\s\-,/&+]/gi;
/** The title without what its badges say already: "Boda Boda (Clean)" → "Boda Boda". Who made
 * a remix or an edit stays. */
export function shortTitle(t: { title?: string; name?: string; versions?: string[] }): string {
  const full = t.title || t.name || "";
  if (!t.versions?.length) return full;
  const short = full.replace(/\s*(?:\(([^()]*)\)|\[([^[\]]*)\])/g, (all, a, b) => ((a ?? b).replace(VERSION_WORDS, "") ? all : "")).trim();
  return short || full;
}

/** Data from the engine, read again whenever `deps` or the library changes. */
export function useEngine<T>(method: string, params: Record<string, unknown> | null, deps: unknown[] = []) {
  const rev = useStore((s) => s.rev);
  const connected = useStore((s) => s.connected);
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const seq = useRef(0);
  const load = useCallback(() => {
    if (!connected || !params) return;
    const n = ++seq.current;
    setBusy(true);
    engine
      .call<T>(method, params)
      .then((d) => {
        if (n !== seq.current) return;
        setData(d);
        setError("");
      })
      .catch((e) => n === seq.current && setError((e as Error).message))
      .finally(() => n === seq.current && setBusy(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [method, JSON.stringify(params), connected]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(load, [load, rev, ...deps]);
  return { data, setData, error, busy, reload: load };
}

/** A quick engine call whose failure is shown as a message. */
export async function ask<T>(method: string, params: Record<string, unknown> = {}): Promise<T | null> {
  try {
    return await engine.call<T>(method, params);
  } catch (e) {
    toast({ tone: "error", title: "That didn't work", body: (e as Error).message });
    return null;
  }
}

export function Stars({ value, onChange, label }: { value: number; onChange: (n: number) => void; label: string }) {
  return (
    <span className="stars" role="radiogroup" aria-label={label}>
      {[1, 2, 3, 4, 5].map((n) => (
        <button
          key={n}
          role="radio"
          aria-checked={value === n}
          aria-label={`${n} star${n > 1 ? "s" : ""}`}
          className={n <= value ? "on" : ""}
          onClick={(e) => {
            e.stopPropagation();
            onChange(value === n ? 0 : n);
          }}
        >
          <Star size={13} fill={n <= value ? "currentColor" : "none"} />
        </button>
      ))}
    </span>
  );
}

const COLS: [string, string][] = [
  ["title", "Title"],
  ["artist", "Artist"],
  ["genre", "Genre"],
  ["year", "Year"],
  ["bpm", "BPM"],
  ["camelot", "Key"],
  ["energy", "Energy"],
  ["rating", "Rating"],
];

export function TrackTable(props: {
  tracks: Track[];
  selected?: Set<string>;
  onSelect?: (s: Set<string>) => void;
  sort?: string;
  desc?: boolean;
  onSort?: (col: string) => void;
  onRate?: (t: Track, n: number) => void;
  onOpen?: (t: Track) => void;
  onMenu?: (at: { clientX: number; clientY: number }, t: Track) => void;
  extra?: { head: string; cell: (t: Track) => ReactNode };
  numbered?: boolean;
  hide?: string[];
  height?: number;
}) {
  const { tracks, selected, onSelect } = props;
  const last = useRef(-1);
  const pick = (i: number, shift: boolean) => {
    if (!selected || !onSelect) return;
    const next = new Set(selected);
    const on = !next.has(tracks[i].path);
    const [a, b] = shift && last.current >= 0 ? [Math.min(last.current, i), Math.max(last.current, i)] : [i, i];
    for (let k = a; k <= b && k < tracks.length; k++) on ? next.add(tracks[k].path) : next.delete(tracks[k].path);
    last.current = i;
    onSelect(next);
  };
  const all = !!selected && tracks.length > 0 && tracks.every((t) => selected.has(t.path));
  return (
    <div className="table-wrap" style={{ maxHeight: props.height ?? 560 }}>
      <table className="tracks">
        <thead>
          <tr>
            {onSelect && (
              <th style={{ width: 34 }}>
                <input type="checkbox" aria-label="Select all" checked={all} onChange={() => onSelect(all ? new Set() : new Set(tracks.map((t) => t.path)))} />
              </th>
            )}
            {props.numbered && <th style={{ width: 34 }}>#</th>}
            {props.extra && <th>{props.extra.head}</th>}
            {COLS.filter((c) => !props.hide?.includes(c[0])).map(([k, label]) => (
              <th key={k} aria-sort={props.sort === k ? (props.desc ? "descending" : "ascending") : undefined}>
                {props.onSort ? (
                  <button className="th-sort" onClick={() => props.onSort!(k)}>
                    {label} {props.sort === k && (props.desc ? <ArrowDown size={11} /> : <ArrowUp size={11} />)}
                  </button>
                ) : (
                  label
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody data-testid="tracks">
          {tracks.map((t, i) => (
            <tr
              key={t.path + i}
              className={selected?.has(t.path) ? "picked" : ""}
              onDoubleClick={() => props.onOpen?.(t)}
              onClick={(e) => onSelect && (e.ctrlKey || e.metaKey || e.shiftKey) && !(e.target as HTMLElement).closest("input, button") && pick(i, e.shiftKey)}
              onMouseDown={(e) => onSelect && e.shiftKey && e.preventDefault()}
              onContextMenu={(e) => {
                if (!props.onMenu) return;
                e.preventDefault();
                props.onMenu(e, t);
              }}
            >
              {onSelect && (
                <td>
                  <input type="checkbox" aria-label={`Select ${t.name}`} checked={selected!.has(t.path)} onChange={() => undefined} onClick={(e) => pick(i, e.shiftKey)} />
                </td>
              )}
              {props.numbered && <td className="muted">{i + 1}</td>}
              {props.extra && <td>{props.extra.cell(t)}</td>}
              <td className="track-cell" title={t.path}>
                <div className="track-name">
                  <Cover path={t.path} has={!!t.has_art} />
                  {t.color && <span className="track-color" style={{ background: t.color }} title="Serato colour" />}
                  <span className="ellipsis">
                    <strong title={t.title || t.name}>{shortTitle(t)}</strong>
                  </span>
                </div>
                <div className="track-tags">
                  {t.versions?.map((v) => <span className="badge" key={v}>{v}</span>)}
                  {t.exists === false && <span className="badge red">File missing</span>}
                  {t.error && (
                    <span className="badge red" title={t.error}>
                      Can't be read
                    </span>
                  )}
                  {t.kind === "video" && <span className="badge">Video</span>}
                  {t.cues?.length > 0 && (
                    <span className="cue-dots" title={t.cues.map((c) => `${c.slot}: ${c.name || "Cue"}`).join("\n")}>
                      {t.cues.map((c) => (
                        <i key={c.slot} style={{ background: c.color }} />
                      ))}
                    </span>
                  )}
                  {t.mood && <span className="badge accent">{t.mood}</span>}
                  {t.labels?.map((l) => (
                    <span key={l} className="badge">
                      {l}
                    </span>
                  ))}
                </div>
              </td>
              <td className="artist-cell ellipsis" title={t.artist}>
                {t.artist}
              </td>
              {!props.hide?.includes("genre") && <td className="muted">{t.genre}</td>}
              {!props.hide?.includes("year") && <td className="muted">{t.year ?? ""}</td>}
              <td>{t.bpm ? Math.round(t.bpm * 10) / 10 : ""}</td>
              <td title={t.key}>{t.camelot}</td>
              <td>{t.energy ? <span className="badge energy">E{t.energy}</span> : ""}</td>
              <td>{props.onRate ? <Stars value={t.rating} label={`Rating of ${t.title}`} onChange={(n) => props.onRate!(t, n)} /> : t.rating ? "★".repeat(t.rating) : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const PAGE = 200;

/** Tracks read in pages as they scroll into view, however many there are. */
export function useTrackPages(params: { filters: Filters; sort: string; desc: boolean }) {
  const rev = useStore((s) => s.rev);
  const connected = useStore((s) => s.connected);
  const key = JSON.stringify(params);
  const pages = useRef(new Map<number, Track[]>());
  const asked = useRef(new Set<number>());
  const seq = useRef(0);
  const [total, setTotal] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [, redraw] = useState(0);
  const seen = useRef<[number, number]>([0, 0]);

  const load = useCallback(
    (page: number) => {
      if (asked.current.has(page)) return;
      asked.current.add(page);
      const n = seq.current;
      engine
        .call<{ total: number; tracks: Track[] }>("library", { ...JSON.parse(key), offset: page * PAGE, limit: PAGE })
        .then((d) => {
          if (n !== seq.current) return;
          pages.current.set(page, d.tracks);
          setTotal(d.total);
          setError("");
          redraw((x) => x + 1);
        })
        .catch((e) => n === seq.current && setError((e as Error).message));
    },
    [key],
  );
  const reload = useCallback(() => {
    seq.current++;
    asked.current = new Set(); // rows on screen stay until the new ones are here
    for (let p = seen.current[0]; p <= seen.current[1]; p++) load(p);
    for (const p of [...pages.current.keys()]) if (p < seen.current[0] || p > seen.current[1]) pages.current.delete(p);
  }, [load]);
  useEffect(() => {
    seen.current = [0, 0];
  }, [key]);
  useEffect(() => {
    if (connected) reload();
  }, [reload, rev, connected]);

  const show = useCallback(
    (from: number, to: number) => {
      seen.current = [Math.floor(from / PAGE), Math.floor(to / PAGE)];
      for (let p = seen.current[0]; p <= seen.current[1]; p++) load(p);
    },
    [load],
  );
  const row = useCallback((i: number): Track | undefined => pages.current.get(Math.floor(i / PAGE))?.[i % PAGE], []);
  const loaded = useCallback(() => [...pages.current.values()].flat(), []);
  return { total, error, row, show, reload, loaded, key };
}

/** Every column a track list can show: name, title, width. */
export const COLUMNS: [string, string, string][] = [
  ["artist", "Artist", "minmax(88px, 1.6fr)"],
  ["structure", "Structure", "minmax(84px, 1.6fr)"],
  ["bpm", "BPM", "54px"],
  ["camelot", "Key", "44px"],
  ["energy", "Energy", "62px"],
  ["genre", "Genre", "minmax(84px, 1.1fr)"],
  ["country", "Country", "minmax(96px, .7fr)"],
  ["decade", "Decade", "64px"],
  ["year", "Year", "52px"],
  ["mood", "Mood", "minmax(110px, .9fr)"],
  ["rating", "Rating", "92px"],
];
const TITLE = "minmax(230px, 4fr)";
const ROW = 46;

/** The columns on screen, the same in every list and remembered. */
let shownCols: string[] = (() => {
  try {
    const c = JSON.parse(localStorage.getItem("cm.columns") ?? "null");
    // Columns chosen before 3.3 don't know this one yet: it joins them once.
    const isNew = !localStorage.getItem("cm.structure");
    localStorage.setItem("cm.structure", "1");
    if (Array.isArray(c)) return isNew && !c.includes("structure") ? [...c, "structure"] : c;
  } catch {
    /* as new */
  }
  return ["artist", "structure", "bpm", "camelot", "energy", "genre", "year", "rating"]; // the genre names the country
})();
const colSubs = new Set<() => void>();
export function useColumns(): [string[], (key: string) => void] {
  const cols = useSyncExternalStore(
    (f) => (colSubs.add(f), () => colSubs.delete(f)),
    () => shownCols,
  );
  return [
    cols,
    (key) => {
      shownCols = cols.includes(key) ? cols.filter((c) => c !== key) : COLUMNS.map((c) => c[0]).filter((c) => c === key || cols.includes(c));
      localStorage.setItem("cm.columns", JSON.stringify(shownCols));
      colSubs.forEach((f) => f());
    },
  ];
}
export function ColumnsButton() {
  const [cols, toggle] = useColumns();
  const menu = (at: HTMLElement) => openMenu(at, COLUMNS.map(([key, label]) => ({ label, icon: cols.includes(key) ? Check : undefined, go: () => toggle(key) })), "Columns");
  return (
    <button className="btn ghost sm" aria-haspopup="menu" onClick={(e) => menu(e.currentTarget)} data-testid="columns">
      <Columns3 size={13} /> Columns
    </button>
  );
}

/** Where a list gets its rows from. */
export interface TrackSource {
  total: number | null;
  row: (i: number) => Track | undefined;
  show: (from: number, to: number) => void;
  /** Another key: another list, so it starts at the top. */
  key: string;
}

const STRUCTURE_SORTS: [string, string, boolean][] = [
  ["Longest intro first", "intro", true],
  ["Shortest intro first", "intro", false],
  ["Earliest drop first", "drop_sec", false],
  ["Latest drop first", "drop_sec", true],
  ["Longest outro first", "outro", true],
];

/** A song's parts in their colours; a click plays from the part under the mouse. */
function Structure({ t, onPart }: { t: Track; onPart: (sec: number) => void }) {
  const colors = useStore((s) => s.app?.section_colors);
  const parts = t.shape?.parts;
  if (!parts?.length) return null;
  return (
    <span className="shape" role="img" aria-label={`Structure: ${parts.map((p) => p[0]).join(", ")}`} onDoubleClick={(e) => e.stopPropagation()} data-testid="structure">
      {parts.map(([label, a, b, bars]) => (
        <i
          key={a}
          style={{ flexGrow: b - a, background: colors?.[label] }}
          title={`${label} · ${clock(a)} · ${bars} bar${bars === 1 ? "" : "s"}\nClick to play from here`}
          onClick={(e) => {
            if (e.ctrlKey || e.metaKey || e.shiftKey) return; // selects the row
            e.stopPropagation();
            onPart(a);
          }}
        />
      ))}
    </span>
  );
}

function Cell({ col, t, onRate, onPart }: { col: string; t: Track; onRate?: (t: Track, n: number) => void; onPart: (sec: number) => void }) {
  if (col === "structure") return <Structure t={t} onPart={onPart} />;
  if (col === "energy")
    return t.energy ? (
      <span className="badge energy" style={{ "--e": t.energy } as React.CSSProperties}>
        E{t.energy}
      </span>
    ) : null;
  if (col === "rating") return onRate ? <Stars value={t.rating} label={`Rating of ${t.title}`} onChange={(n) => onRate(t, n)} /> : <>{"★".repeat(t.rating || 0)}</>;
  if (col === "bpm") return <>{t.bpm ? Math.round(t.bpm * 10) / 10 : ""}</>;
  return <>{(t as unknown as Record<string, ReactNode>)[col] ?? ""}</>;
}

/** Thousands of tracks in one smoothly scrolling list: only rows on screen exist. */
export function TrackList(props: {
  list: TrackSource;
  selected: Set<string>;
  onSelect: (s: Set<string>) => void;
  selectAll: () => void;
  current?: string;
  sort?: string;
  desc?: boolean;
  onSort?: (col: string, desc?: boolean) => void;
  onRate?: (t: Track, n: number) => void;
  /** With a time: play from there. */
  onOpen: (t: Track, sec?: number) => void;
  onEdit?: (t: Track) => void;
  onMenu: (at: { clientX: number; clientY: number } | HTMLElement, t: Track) => void;
  onRemove?: (t: Track) => void;
  /** Alt+Up and Alt+Down: move the track one place. */
  onMove?: (t: Track, by: 1 | -1) => void;
  onDrag?: (e: React.PointerEvent, t: Track) => void;
  numbered?: boolean;
}) {
  const { list, selected, onSelect } = props;
  const [cols] = useColumns();
  const total = list.total ?? 0;
  const box = useRef<HTMLDivElement>(null);
  const last = useRef(-1);
  const v = useVirtualizer({ count: total, getScrollElement: () => box.current, estimateSize: () => ROW, overscan: 12 });
  const items = v.getVirtualItems();
  const [first, end] = items.length ? [items[0].index, items[items.length - 1].index] : [0, 0];
  const { show, key } = list;
  useEffect(() => show(first, end), [show, first, end]);
  useEffect(() => {
    box.current?.scrollTo({ top: 0 });
  }, [key]);
  const shown = COLUMNS.filter((c) => cols.includes(c[0]));
  const byStructure = STRUCTURE_SORTS.some((s) => s[1] === props.sort);
  const sorted = (k: string) => props.sort === k || (k === "structure" && byStructure);
  const sortBy = (k: string, at: HTMLElement) =>
    k === "structure"
      ? openMenu(at, STRUCTURE_SORTS.map(([label, col, desc]) => ({ label, icon: props.sort === col && !!props.desc === desc ? Check : undefined, go: () => props.onSort!(col, desc) })), "Sort by structure")
      : props.onSort!(k);
  const widths = ["22px", ...(props.numbered ? ["34px"] : []), TITLE, ...shown.map((c) => c[2])];
  const grid = { gridTemplateColumns: widths.join(" "), minWidth: 24 + widths.reduce((a, w) => a + 10 + Number(w.match(/(\d+)px/)?.[1] ?? 0), 0) };

  const pick = (i: number, shift: boolean) => {
    const t = list.row(i);
    if (!t) return;
    const next = new Set(selected);
    const on = !next.has(t.path);
    const [a, b] = shift && last.current >= 0 ? [Math.min(last.current, i), Math.max(last.current, i)] : [i, i];
    for (let k = a; k <= b; k++) {
      const p = list.row(k)?.path;
      if (p) on ? next.add(p) : next.delete(p);
    }
    last.current = i;
    onSelect(next);
  };
  // Where the open track is, also when it has scrolled out of sight.
  const at = useRef(-1);
  if (props.current && list.row(at.current)?.path !== props.current) for (let i = first; i <= end; i++) if (list.row(i)?.path === props.current) at.current = i;
  if (!props.current) at.current = -1;
  const go = (e: React.KeyboardEvent) => {
    if ((e.target as HTMLElement).closest("input, button")) return;
    const page = Math.max(1, Math.floor((box.current?.clientHeight ?? 0) / ROW) - 2);
    const now = at.current;
    const t = list.row(now);
    const to = { ArrowDown: now + 1, ArrowUp: now - 1, PageDown: now + page, PageUp: now - page, Home: 0, End: total - 1 }[e.key];
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a") props.selectAll();
    else if (e.altKey && t && props.onMove && (e.key === "ArrowUp" || e.key === "ArrowDown")) props.onMove(t, e.key === "ArrowUp" ? -1 : 1);
    else if (e.ctrlKey || e.metaKey || e.altKey) return;
    else if (to !== undefined) {
      const i = Math.max(0, Math.min(total - 1, to));
      v.scrollToIndex(i);
      const next = list.row(i);
      if (next) {
        at.current = i;
        props.onOpen(next);
      } else show(i, i); // not read yet: the same key opens it next time
    } else if (!t) return;
    else if ((e.key === "Enter" || e.key === "F2") && props.onEdit) props.onEdit(t);
    else if (e.key === "Delete" && props.onRemove) props.onRemove(t);
    else if (e.key.toLowerCase() === "x") pick(now, e.shiftKey);
    else return;
    e.preventDefault();
    e.stopPropagation();
  };
  const all = total > 0 && selected.size >= total;
  return (
    <div className="vt" ref={box} role="table" aria-rowcount={total} aria-label="Songs" tabIndex={0} onKeyDown={go} data-scroll data-testid="track-list" onContextMenu={(e) => {
        // The menu key: no mouse says which track, so it's the open one.
        const t = e.target === box.current ? list.row(at.current) : undefined;
        if (!t) return;
        e.preventDefault();
        props.onMenu(box.current!.querySelector<HTMLElement>(".vt-row.current .vt-title") ?? box.current!, t);
      }}>
      <div className="vt-row vt-head" role="row" style={grid}>
        <span role="columnheader">
          <input type="checkbox" aria-label="Select all" checked={all} onChange={() => (all ? onSelect(new Set()) : props.selectAll())} />
        </span>
        {props.numbered && <span role="columnheader">#</span>}
        {[["title", "Title"], ...shown].map(([k, label]) => (
          <span key={k} role="columnheader" aria-sort={sorted(k) ? (props.desc ? "descending" : "ascending") : undefined}>
            {props.onSort ? (
              <button className="th-sort" aria-haspopup={k === "structure" ? "menu" : undefined} onClick={(e) => sortBy(k, e.currentTarget)}>
                {label} {sorted(k) && (props.desc ? <ArrowDown size={11} /> : <ArrowUp size={11} />)}
              </button>
            ) : (
              label
            )}
          </span>
        ))}
      </div>
      <div role="rowgroup" style={{ height: v.getTotalSize(), minWidth: grid.minWidth, position: "relative" }} data-testid="tracks">
        {items.map((it) => {
          const t = list.row(it.index);
          const place = { ...grid, transform: `translateY(${it.start}px)`, height: ROW };
          if (!t) return <div key={it.key} className="vt-row vt-line vt-wait" role="row" style={place} />;
          return (
            <div
              key={it.key}
              className={`vt-row vt-line ${selected.has(t.path) ? "picked" : ""} ${props.current === t.path ? "current" : ""}`}
              role="row"
              aria-rowindex={it.index + 1}
              data-index={it.index}
              style={place}
              onClick={(e) => (e.ctrlKey || e.metaKey || e.shiftKey ? pick(it.index, e.shiftKey) : props.onOpen(t))}
              onMouseDown={(e) => e.shiftKey && e.preventDefault()}
              onPointerDown={(e) => props.onDrag && !(e.target as HTMLElement).closest("input, button") && props.onDrag(e, t)}
              onContextMenu={(e) => {
                e.preventDefault();
                e.stopPropagation();
                props.onMenu(e, t);
              }}
              onDoubleClick={() => props.onEdit?.(t)}
              data-testid="track-row"
            >
              <span role="cell">
                <input
                  type="checkbox"
                  aria-label={`Select ${t.name}`}
                  checked={selected.has(t.path)}
                  onChange={() => undefined}
                  onClick={(e) => {
                    e.stopPropagation();
                    pick(it.index, e.shiftKey);
                  }}
                />
              </span>
              {props.numbered && (
                <span role="cell" className="muted">
                  {it.index + 1}
                </span>
              )}
              <span role="cell" className="vt-title" title={t.path}>
                <Cover path={t.path} has={!!t.has_art} />
                {t.color && <span className="track-color" style={{ background: t.color }} title="Serato colour" />}
                <strong className="ellipsis">{shortTitle(t)}</strong>
                {t.versions?.map((v) => <span className="badge" key={v} data-testid="version">{v}</span>)}
                {t.exists === false && <span className="badge red">File missing</span>}
                {t.error && (
                  <span className="badge red" title={t.error}>
                    Can't be read
                  </span>
                )}
                {t.kind === "video" && <span className="badge">Video</span>}
                {t.cues?.length > 0 && (
                  <span className="cue-dots" title={t.cues.map((c) => `${c.slot}: ${c.name || "Cue"}`).join("\n")}>
                    {t.cues.map((c) => (
                      <i key={c.slot} style={{ background: c.color }} />
                    ))}
                  </span>
                )}
                {t.mood && !cols.includes("mood") && <span className="badge accent">{t.mood}</span>}
                {t.labels?.map((l) => (
                  <span key={l} className="badge">
                    {l}
                  </span>
                ))}
              </span>
              {shown.map(([k]) => (
                <span key={k} role="cell" className={`ellipsis ${["genre", "country", "decade", "year", "mood"].includes(k) ? "muted" : ""}`} title={k === "camelot" ? t.key : ["artist", "genre", "mood"].includes(k) ? String((t as unknown as Record<string, unknown>)[k] ?? "") : undefined}>
                  <Cell col={k} t={t} onRate={props.onRate} onPart={(sec) => props.onOpen(t, sec)} />
                </span>
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function Modal({ title, sub, onClose, children, foot, wide }: { title: string; sub?: string; onClose: () => void; children: ReactNode; foot: ReactNode; wide?: boolean }) {
  const box = useTrap<HTMLDivElement>();
  // Before the first paint: Escape works from the moment the window shows.
  useLayoutEffect(() => {
    const on = (e: KeyboardEvent) => e.key === "Escape" && !document.querySelector('[data-testid="confirm"], [data-testid="question"], .menu') && onClose();
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [onClose]);
  return (
    <div className="overlay" role="dialog" aria-modal aria-label={title} ref={box} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal ${wide ? "wide" : ""}`}>
        <div className="modal-head">
          <div>
            <div style={{ fontWeight: 700, fontSize: 17 }}>{title}</div>
            {sub && <div className="small muted">{sub}</div>}
          </div>
        </div>
        <div className="modal-body">{children}</div>
        <div className="modal-foot">{foot}</div>
      </div>
    </div>
  );
}

export function Field({ label, children, width }: { label: string; children: ReactNode; width?: number }) {
  return (
    <label className="field" style={width ? { width } : undefined}>
      <span>{label}</span>
      {children}
    </label>
  );
}
