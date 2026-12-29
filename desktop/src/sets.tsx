// The set builder: an order to play from a crate, with how each song mixes into the next.
// It can be rearranged by hand before it is saved as a Serato crate.
import { useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowUp, Disc3, ListMusic, Loader2, X } from "lucide-react";
import { Crate, useOutcome } from "./cratedialogs";
import { Cover } from "./cover";
import { startDrag } from "./drag";
import { usePersisted } from "./pages";
import { many, runTask, useStore } from "./store";
import { ask, Field, Modal, shortTitle } from "./tracks";
import { Callout } from "./ui";

interface SetSong {
  path: string;
  name: string;
  artist: string;
  title: string;
  versions?: string[];
  has_art?: number;
  bpm: number | null;
  camelot: string;
  energy: number | null;
  why: string[];
  rough: boolean;
}
interface Built {
  tracks: SetSong[];
  minutes: number;
  rough: number;
  notes?: string[];
}
const SHAPES: [string, string][] = [
  ["rise", "Build up slowly"],
  ["peak", "Up, peak, and wind down"],
  ["waves", "Two waves"],
  ["steady", "Keep it steady"],
];
const LENGTHS = [30, 60, 90, 120, 180, 240, 300, 360];
const time = (m: number) => (m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`);

export function SetBuilder({ crates, crate, onClose, onSaved }: { crates: Crate[]; crate: Crate | null; onClose: () => void; onSaved: (name: string) => void }) {
  const task = useStore((s) => s.task);
  const [file, setFile] = useState(crate?.file ?? "");
  const [minutes, setMinutes] = usePersisted("cm.set.minutes", 120);
  const [perSong, setPerSong] = usePersisted("cm.set.song", 3);
  const [shape, setShape] = usePersisted("cm.set.shape", "rise");
  const [got, setGot] = useState<Built | null>(null);
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const seq = useRef(0);
  const list = useRef<HTMLOListElement>(null);
  const { done, error } = useOutcome("crate_create", "crates_changed");
  const from = crates.find((c) => c.file === file);
  useEffect(() => {
    if (done) onSaved(name.trim());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [done]);

  const build = async () => {
    const n = ++seq.current;
    setBusy(true);
    const r = await ask<Built>("build_set", { crate: file, minutes, per_song: perSong, shape });
    if (n !== seq.current) return;
    setBusy(false);
    if (!r) return;
    setGot(r);
    setName((was) => was || `Sets / ${(from?.name ?? "Set").split(" › ").pop()} ${time(minutes)} ${new Date().toLocaleDateString("sv")}`);
  };
  /** The new order shows at once; how the songs mix now follows. */
  const change = async (tracks: SetSong[]) => {
    if (!got) return;
    const n = ++seq.current;
    setGot({ ...got, tracks });
    const r = await ask<Built>("set_links", { paths: tracks.map((t) => t.path), per_song: perSong });
    if (r && n === seq.current) setGot({ ...r, notes: got.notes });
  };
  const move = (i: number, to: number) => {
    if (!got || to < 0 || to >= got.tracks.length || to === i) return;
    const next = [...got.tracks];
    next.splice(to, 0, ...next.splice(i, 1));
    change(next);
  };
  const drag = (e: React.PointerEvent, i: number) => {
    if ((e.target as HTMLElement).closest("button")) return;
    startDrag(e, got!.tracks[i].title || got!.tracks[i].name, (el, _x, y) => {
      const row = el.closest<HTMLElement>(".set-row");
      if (!row || !list.current?.contains(row)) return null;
      const at = Number(row.dataset.index);
      const r = row.getBoundingClientRect();
      const low = y > r.top + r.height / 2;
      const to = at + (low ? 1 : 0);
      return { el: row, how: low ? "after" : "before", drop: () => move(i, to > i ? to - 1 : to) };
    });
  };

  return (
    <Modal
      wide
      title="Build a set"
      sub="An order that mixes in key and tempo. Nothing is saved until you say so."
      onClose={onClose}
      foot={
        <>
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <button className={`btn ${got ? "" : "primary"}`} disabled={!file || busy} onClick={build} data-testid="set-build">
            {busy ? <Loader2 size={15} className="spin" /> : <ListMusic size={15} />} {got ? "Build again" : "Build the set"}
          </button>
          {got && (
            <button className="btn primary" disabled={!!task || !name.trim() || !got.tracks.length} onClick={() => runTask("crate_create", { name: name.trim(), paths: got.tracks.map((t) => t.path) })} data-testid="set-save">
              <Disc3 size={15} /> Save as a crate
            </button>
          )}
        </>
      }
    >
      <div className="row wrap" style={{ alignItems: "end" }}>
        <Field label="From crate" width={240}>
          <select className="input" value={file} onChange={(e) => (setFile(e.target.value), setGot(null), setName(""))} data-testid="set-crate">
            <option value="">Choose…</option>
            {crates.map((c) => (
              <option key={c.file} value={c.file}>
                {c.name} ({c.tracks})
              </option>
            ))}
          </select>
        </Field>
        <Field label="Length" width={110}>
          <select className="input" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} data-testid="set-minutes">
            {LENGTHS.map((m) => (
              <option key={m} value={m}>
                {time(m)}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Play each song for" width={140}>
          <select className="input" value={perSong} onChange={(e) => setPerSong(Number(e.target.value))}>
            {[1.5, 2, 3, 4, 5].map((m) => (
              <option key={m} value={m}>
                about {m} min
              </option>
            ))}
            <option value={0}>the whole song</option>
          </select>
        </Field>
        <Field label="Energy" width={200}>
          <select className="input" value={shape} onChange={(e) => setShape(e.target.value)} data-testid="set-shape">
            {SHAPES.map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </Field>
      </div>
      {error && <Callout tone="error">{error}</Callout>}
      {got && (
        <>
          <div className="row wrap" style={{ margin: "14px 0 8px" }}>
            <strong data-testid="set-total">
              {many(got.tracks.length, "song")}, about {time(got.minutes)}
            </strong>
            <span className={`badge ${got.rough ? "amber" : "green"}`}>{got.rough ? many(got.rough, "rough change") : "Every mix fits"}</span>
            <span className="spacer" />
            <span className="small muted">Drag songs to change the order</span>
          </div>
          {got.notes?.map((n) => (
            <p key={n} className="small muted" style={{ margin: "0 0 4px" }}>
              {n}
            </p>
          ))}
          <ol className="set-list" data-scroll ref={list} data-testid="set-list" aria-label="The set, in order" tabIndex={0}>
            {got.tracks.map((t, i) => (
              <li key={t.path} className={`set-row ${t.rough ? "rough" : ""}`} data-index={i} data-testid="set-row" onPointerDown={(e) => drag(e, i)}>
                <span className="muted num">{i + 1}</span>
                <Cover path={t.path} has={!!t.has_art} />
                <span className="ellipsis" title={t.path}>
                  <strong>{shortTitle(t)}</strong> <span className="muted">{t.artist}</span>
                </span>
                <span className="small ellipsis set-why" title={t.why.join(", ")}>
                  {i ? t.why.join(", ") : "Opens the set"}
                </span>
                <span className="muted num small">
                  {t.bpm ? Math.round(t.bpm) : "–"} · {t.camelot || "–"}
                </span>
                {t.energy ? (
                  <span className="badge energy" style={{ "--e": t.energy } as React.CSSProperties}>
                    E{t.energy}
                  </span>
                ) : (
                  <span />
                )}
                <span className="row" style={{ gap: 0 }}>
                  <button className="btn ghost sm icon" disabled={!i} aria-label={`Move ${t.title || t.name} up`} onClick={() => move(i, i - 1)}>
                    <ArrowUp size={13} />
                  </button>
                  <button className="btn ghost sm icon" disabled={i === got.tracks.length - 1} aria-label={`Move ${t.title || t.name} down`} onClick={() => move(i, i + 1)}>
                    <ArrowDown size={13} />
                  </button>
                  <button className="btn ghost sm icon" aria-label={`Take ${t.title || t.name} out of the set`} onClick={() => change(got.tracks.filter((x) => x !== t))}>
                    <X size={13} />
                  </button>
                </span>
              </li>
            ))}
          </ol>
          <Field label="Name of the new crate">
            <input className="input" value={name} onChange={(e) => setName(e.target.value)} data-testid="set-name" />
          </Field>
        </>
      )}
    </Modal>
  );
}
