import { ReactNode, useCallback, useEffect, useRef, useState } from "react";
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
            <tr key={t.path + i} className={selected?.has(t.path) ? "picked" : ""} onDoubleClick={() => props.onOpen?.(t)}>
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
