import { ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown, ArrowUp, Star } from "lucide-react";
import { engine } from "./engine";
import { toast, useStore } from "./store";

export interface Track {
  path: string;
  name: string;
  artist: string;
  title: string;
  album: string;
  genre: string;
  year: number | null;
  bpm: number | null;
  key: string;
  camelot: string;
  comment: string;
  duration: number | null;
  energy: number | null;
  rating: number;
  labels: string[];
  mood: string;
  color: string;
  cues: { slot: number; sec: number; color: string; name: string }[];
  kind: string;
  error: string;
  missing: number;
  exists?: boolean;
}
export type Filters = Record<string, string | number | string[] | undefined>;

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
                  {t.color && <span className="track-color" style={{ background: t.color }} title="Serato colour" />}
                  <span className="ellipsis">
                    <strong>{t.title || t.name}</strong>
                  </span>
                </div>
                <div className="track-tags">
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

const GRID: [string, string, string][] = [
  ["title", "Title", "minmax(200px, 3fr)"],
  ["artist", "Artist", "minmax(120px, 1.6fr)"],
  ["genre", "Genre", "minmax(80px, 1fr)"],
  ["year", "Year", "56px"],
  ["bpm", "BPM", "58px"],
  ["camelot", "Key", "50px"],
  ["energy", "Energy", "66px"],
  ["rating", "Rating", "92px"],
];
const ROW = 46;

/** The whole library in one smoothly scrolling list: only rows on screen exist. */
export function TrackList(props: {
  list: ReturnType<typeof useTrackPages>;
  selected: Set<string>;
  onSelect: (s: Set<string>) => void;
  selectAll: () => void;
  current?: string;
  sort: string;
  desc: boolean;
  onSort: (col: string) => void;
  onRate: (t: Track, n: number) => void;
  onOpen: (t: Track) => void;
  onEdit: (t: Track) => void;
  onMenu: (at: { clientX: number; clientY: number } | HTMLElement, t: Track) => void;
}) {
  const { list, selected, onSelect } = props;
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
    else if (e.key === "Enter" || e.key === "F2") props.onEdit(t);
    else if (e.key.toLowerCase() === "x") pick(now, e.shiftKey);
    else return;
    e.preventDefault();
    e.stopPropagation();
  };
  const all = total > 0 && selected.size >= total;
  return (
    <div className="vt" ref={box} role="table" aria-rowcount={total} aria-label="Tracks" tabIndex={0} onKeyDown={go} data-testid="track-list" onContextMenu={(e) => {
        // The menu key: no mouse says which track, so it's the open one.
        const t = e.target === box.current ? list.row(at.current) : undefined;
        if (!t) return;
        e.preventDefault();
        props.onMenu(box.current!.querySelector<HTMLElement>(".vt-row.current .vt-title") ?? box.current!, t);
      }}>
      <div className="vt-row vt-head" role="row">
        <span role="columnheader">
          <input type="checkbox" aria-label="Select all" checked={all} onChange={() => (all ? onSelect(new Set()) : props.selectAll())} />
        </span>
        {GRID.map(([k, label]) => (
          <span key={k} role="columnheader" aria-sort={props.sort === k ? (props.desc ? "descending" : "ascending") : undefined}>
            <button className="th-sort" onClick={() => props.onSort(k)}>
              {label} {props.sort === k && (props.desc ? <ArrowDown size={11} /> : <ArrowUp size={11} />)}
            </button>
          </span>
        ))}
      </div>
      <div role="rowgroup" style={{ height: v.getTotalSize(), position: "relative" }} data-testid="tracks">
        {items.map((it) => {
          const t = list.row(it.index);
          const place = { transform: `translateY(${it.start}px)`, height: ROW };
          if (!t) return <div key={it.key} className="vt-row vt-wait" role="row" style={place} />;
          return (
            <div
              key={it.key}
              className={`vt-row ${selected.has(t.path) ? "picked" : ""} ${props.current === t.path ? "current" : ""}`}
              role="row"
              aria-rowindex={it.index + 1}
              style={place}
              onClick={(e) => (e.ctrlKey || e.metaKey || e.shiftKey ? pick(it.index, e.shiftKey) : props.onOpen(t))}
              onMouseDown={(e) => e.shiftKey && e.preventDefault()}
              onContextMenu={(e) => {
                e.preventDefault();
                e.stopPropagation();
                props.onMenu(e, t);
              }}
              onDoubleClick={() => props.onEdit(t)}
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
              <span role="cell" className="vt-title" title={t.path}>
                {t.color && <span className="track-color" style={{ background: t.color }} title="Serato colour" />}
                <strong className="ellipsis">{t.title || t.name}</strong>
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
              </span>
              <span role="cell" className="ellipsis" title={t.artist}>
                {t.artist}
              </span>
              <span role="cell" className="ellipsis muted">
                {t.genre}
              </span>
              <span role="cell" className="muted">
                {t.year ?? ""}
              </span>
              <span role="cell">{t.bpm ? Math.round(t.bpm * 10) / 10 : ""}</span>
              <span role="cell" title={t.key}>
                {t.camelot}
              </span>
              <span role="cell">
                {t.energy ? (
                  <span className="badge energy" style={{ "--e": t.energy } as React.CSSProperties}>
                    E{t.energy}
                  </span>
                ) : (
                  ""
                )}
              </span>
              <span role="cell">
                <Stars value={t.rating} label={`Rating of ${t.title}`} onChange={(n) => props.onRate(t, n)} />
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function Modal({ title, sub, onClose, children, foot }: { title: string; sub?: string; onClose: () => void; children: ReactNode; foot: ReactNode }) {
  useEffect(() => {
    const on = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [onClose]);
  return (
    <div className="overlay" role="dialog" aria-modal aria-label={title} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal">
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
