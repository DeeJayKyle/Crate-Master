// The windows of Crate Studio: find missing songs, folders and crates, crate trees
// from the library, and the smart crate builder. Each shows what would happen first.
import { useEffect, useMemo, useRef, useState } from "react";
import { Check, Eye, FolderInput, FolderOutput, Loader2, Minus, Pencil, Plus, RefreshCw, Sparkles, X } from "lucide-react";
import { Nav } from "./pages";
import { formatBytes, Run, runKey, runTask, useStore } from "./store";
import { ask, Field, Modal, Track, TrackTable, useEngine } from "./tracks";
import { Callout, Option, PathField } from "./ui";

export interface Crate {
  name: string;
  file: string;
  tracks: number;
  missing: number;
  serato: string;
  order: number | null;
  /** Filled by CrateMate: "axis" from the library, "smart" from rules. */
  auto: "" | "axis" | "smart";
}
export interface Drive {
  serato: string;
  drive: string;
  tracks: number;
  missing: number;
  damaged: number;
  orderable: boolean;
  db: { exists: boolean; tracks: number; unlisted: number; stale: number };
}
export interface Axes {
  names: Record<string, string>;
  on: Record<string, boolean>;
  live: boolean;
  whole: boolean;
  own: number;
}
export interface Studio {
  drives: Drive[];
  crates: Crate[];
  scan_roots: { path: string; online: boolean; drive: boolean }[];
  running: boolean;
  axes: Axes;
  examples: string[];
  waiting: string[];
}

/** The newest preview or run of a task since this window opened. */
export function useOutcome(task: string, kind: string, match?: (r: Run) => boolean) {
  const since = useRef(Date.now()).current;
  const runs = useStore((s) => s.runs);
  const all = [runs[task], runs[runKey(task, { dry_run: true })]].filter((r): r is Run => !!r && r.startedAt >= since && (!match || match(r)));
  const run = all.sort((a, b) => b.startedAt - a.startedAt)[0];
  const data = run?.reports.filter((r) => r.kind === kind).pop()?.data;
  return { run, data, preview: !!run?.options.dry_run, done: run?.status === "done" && !run.options.dry_run, error: run?.status === "error" ? run.error : null };
}

function Busy({ task }: { task: string }) {
  const now = useStore((s) => s.task);
  const progress = useStore((s) => s.progress);
  if (now?.name !== task) return null;
  return (
    <div className="row small muted" style={{ marginTop: 12 }}>
      <Loader2 size={15} className="spin" /> {progress ? `${progress.message} · ${progress.current}/${progress.total}` : "Working…"}
    </div>
  );
}

// ── a crate tree with what changes ─────────────────────────────────────────

export interface PlanRow {
  name: string;
  state: string;
  before: number;
  after: number;
  drive?: string;
}
const STATE: Record<string, [string, React.ReactNode, string]> = {
  new: ["green", <Plus size={12} key="n" />, "New"],
  removed: ["red", <Minus size={12} key="r" />, "Goes"],
  changed: ["accent", <Pencil size={11} key="c" />, "Changes"],
  sorted: ["accent", <RefreshCw size={11} key="s" />, "Sorted"],
};

export function PlanTree({ rows, max = 340 }: { rows: PlanRow[]; max?: number }) {
  const [all, setAll] = useState(false);
  const list = useMemo(() => {
    const drives = new Set(rows.map((r) => r.drive ?? "")).size > 1;
    const seen = new Set<string>();
    const out: { key: string; label: string; depth: number; row?: PlanRow }[] = [];
    for (const r of all ? rows : rows.filter((x) => x.state !== "same")) {
      const parts = r.name.split(" › ");
      parts.forEach((p, i) => {
        const key = `${drives ? r.drive : ""}|${parts.slice(0, i + 1).join(" › ")}`;
        if (i < parts.length - 1 && seen.has(key)) return;
        seen.add(key);
        // A parent that changes too comes with its own line first.
        const at = out.find((x) => x.key === key);
        if (at) at.row = i === parts.length - 1 ? r : at.row;
        else out.push({ key, label: p + (drives && !i ? ` (${r.drive})` : ""), depth: i, row: i === parts.length - 1 ? r : undefined });
      });
    }
    return out;
  }, [rows, all]);
  const same = rows.filter((r) => r.state === "same").length;
  const count = (s: string) => rows.filter((r) => r.state === s).length;
  return (
    <div data-testid="plan-tree">
      <div className="row wrap small" style={{ margin: "12px 0 8px" }}>
        {Object.entries(STATE).map(([s, [tone, , label]]) => count(s) > 0 && <span key={s} className={`badge ${tone}`}>{label}: {count(s)}</span>)}
        {same > 0 && (
          <button className="link" onClick={() => setAll(!all)}>
            {all ? "Only what changes" : `Also show ${same} that stay the same`}
          </button>
        )}
        {!list.length && <span className="muted">Nothing would change.</span>}
      </div>
      {list.length > 0 && (
        <div className="plan-tree" style={{ maxHeight: max }}>
          {list.slice(0, 1500).map((x) => {
            const s = x.row && STATE[x.row.state];
            return (
              <div key={x.key} className={x.row?.state ?? "folder"} style={{ paddingLeft: 10 + x.depth * 18 }}>
                <i>{s?.[1]}</i>
                <span className="ellipsis">{x.label}</span>
                {x.row && <span className="num muted">{x.row.before === x.row.after ? x.row.after : `${x.row.before} → ${x.row.after}`}</span>}
              </div>
            );
          })}
          {list.length > 1500 && <div className="small muted">…and {list.length - 1500} more</div>}
        </div>
      )}
    </div>
  );
}

// ── find missing songs ──────────────────────────────────────────────────────

interface Fixed {
  name: string;
  path: string;
  how: string;
  found: string;
  maybe: string;
  state: "copied" | "relinked" | "missing" | "failed";
  crates: string[];
  error?: string;
}

export function FixMissing({ studio, crate, onClose }: { studio: Studio; crate: Crate | null; onClose: () => void }) {
  const task = useStore((s) => s.task);
  const [only, setOnly] = useState(false);
  const [relink, setRelink] = useState(false);
  const [folder, setFolder] = useState("");
  const { run, data, preview, error } = useOutcome("crate_repair_missing", "crate_repair");
  const [roots, setRoots] = useState(studio.scan_roots);
  const missing = studio.drives.reduce((a, d) => a + d.missing, 0);
  const change = async (p: Record<string, string[]>) => {
    const d = await ask<{ scan_roots: Studio["scan_roots"] }>("crates_discover_roots", p);
    if (d) {
      setRoots(d.scan_roots);
      setFolder("");
    }
  };
  const go = (dry_run: boolean) => runTask("crate_repair_missing", { relink, dry_run, ...(only && crate ? { crates: [crate.file] } : {}) });
  const rows = (data?.rows ?? []) as Fixed[];
  const word = { copied: preview ? "Can be copied back" : "Copied & restored", relinked: preview ? "Can be relinked" : "Relinked", missing: "Still missing", failed: "Failed" };
  const tone = { copied: "green", relinked: "accent", missing: "amber", failed: "red" };
  return (
    <Modal
      wide
      title="Scan & fix missing songs"
      sub={missing ? `${missing.toLocaleString()} song(s) in Serato can't be found where it looks for them.` : "Serato finds every song it lists."}
      onClose={onClose}
      foot={
        <>
          <span className="small muted" style={{ marginRight: "auto", alignSelf: "center" }}>
            Your crates keep their order. Undo from History.
          </span>
          <button className="btn" onClick={onClose}>
            Close
          </button>
          <button className="btn" disabled={!!task} onClick={() => go(true)} data-testid="fix-preview">
            <Eye size={15} /> Preview
          </button>
          <button className="btn primary" disabled={!!task} onClick={() => go(false)} data-testid="fix-run">
            Scan and fix
          </button>
        </>
      }
    >
      <div className="field-label">Where to look</div>
      <div className="chips" data-testid="scan-roots">
        {roots.map((r) => (
          <span key={r.path} className="chip" title={r.online ? "Connected" : "Not connected"}>
            <span className={`status-dot ${r.online ? "" : "off"}`} /> {r.path}
            {!r.drive && (
              <button aria-label={`Don't look in ${r.path}`} onClick={() => change({ remove: [r.path] })}>
                <X size={12} />
              </button>
            )}
          </span>
        ))}
      </div>
      <div className="row" style={{ marginTop: 8 }}>
        <div style={{ flex: 1 }}>
          <PathField value={folder} onChange={setFolder} placeholder="Another folder, for example E:\Old music" dialogTitle="Also look in this folder" testId="scan-root-add" />
        </div>
        <button className="btn" disabled={!folder.trim()} onClick={() => change({ add: [folder.trim()] })}>
          <Plus size={14} /> Add
        </button>
      </div>
      <div style={{ marginTop: 10 }}>
        <Option title="Leave the files where they are" help="Points Serato to where the song is now. Off: the song is copied back to where Serato expects it." on={relink} onChange={setRelink} />
        {crate && <Option title={`Only “${crate.name}”`} help="With the crates inside it. Off: every crate on every drive." on={only} onChange={setOnly} />}
      </div>
      <Busy task="crate_repair_missing" />
      {error && <Callout tone="error">{error}</Callout>}
      {data && run?.status !== "running" && (
        <div data-testid="fix-report">
          <div className="row wrap" style={{ margin: "14px 0 8px" }}>
            {(["copied", "relinked", "missing", "failed"] as const).map((k) => (k !== "failed" || data[k] > 0) && <span key={k} className={`badge ${tone[k]}`}>{word[k]}: {data[k]}</span>)}
            {data.stale > 0 && <span className="small muted">{data.stale} were there already{preview ? "" : " and are no longer marked as missing"}</span>}
          </div>
          {rows.length > 0 && (
            <div className="table-wrap" style={{ maxHeight: 300 }}>
              <table>
                <tbody>
                  {rows.slice(0, 1000).map((r) => (
                    <tr key={r.path}>
                      <td title={r.path}>
                        <strong>{r.name}</strong>
                        <div className="small muted">{r.crates.join(", ")}</div>
                      </td>
                      <td className="small" style={{ overflowWrap: "anywhere" }}>
                        {r.found || (r.maybe ? `Maybe ${r.maybe}` : "Nowhere to be found")}
                        {(r.how || r.error) && <div className="muted">{r.error || r.how}</div>}
                      </td>
                      <td style={{ textAlign: "right" }}>
                        <span className={`badge ${tone[r.state]}`}>{word[r.state]}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}

// ── folders and crates ──────────────────────────────────────────────────────

export function FolderToCrates({ crate, onClose }: { crate: Crate | null; onClose: () => void }) {
  const task = useStore((s) => s.task);
  const [folder, setFolder] = useState("");
  const [parent, setParent] = useState("");
  const [copy, setCopy] = useState(false);
  const { run, data, done, error } = useOutcome("folders_to_crates", "crate_tree_plan");
  const go = (dry_run: boolean) => runTask("folders_to_crates", { folder: folder.trim(), parent, copy, dry_run });
  return (
    <Modal
      wide
      title="Folder → crates"
      sub="Every folder becomes a crate, and the folders inside it become subcrates."
      onClose={onClose}
      foot={
        <>
          <button className="btn" onClick={onClose}>
            {done ? "Close" : "Cancel"}
          </button>
          <button className="btn" disabled={!!task || !folder.trim()} onClick={() => go(true)} data-testid="f2c-preview">
            <Eye size={15} /> Preview
          </button>
          <button className="btn primary" disabled={!!task || !folder.trim()} onClick={() => go(false)} data-testid="f2c-run">
            <FolderInput size={15} /> Make crates
          </button>
        </>
      }
    >
      <PathField value={folder} onChange={setFolder} placeholder="E:\Music\Weddings" dialogTitle="Folder to turn into crates" testId="f2c-folder" />
      <div className="row" style={{ margin: "12px 0", alignItems: "flex-end" }}>
        <Field label="Put them inside" width={300}>
          <input className="input" list="f2c-parents" placeholder="(top level)" value={parent} onChange={(e) => setParent(e.target.value)} />
        </Field>
        {crate && (
          <button className="btn sm" onClick={() => setParent(crate.name)}>
            Inside “{crate.name}”
          </button>
        )}
      </div>
      <Option title="Copy the music into my library first" help="The crates then point to the copies. Off: they point to the files where they are." on={copy} onChange={setCopy} />
      <div className="field-help">Crates that are there already only gain tracks.</div>
      <Busy task="folders_to_crates" />
      {error && <Callout tone="error">{error}</Callout>}
      {data && run?.status !== "running" && <PlanTree rows={data.rows} />}
    </Modal>
  );
}

export function CrateToFolder({ crates, crate, onClose }: { crates: Crate[]; crate: Crate | null; onClose: () => void }) {
  const task = useStore((s) => s.task);
  const [file, setFile] = useState(crate?.file ?? "");
  const [out, setOut] = useState("");
  const [subcrates, setSub] = useState(true);
  const [numbered, setNumbered] = useState(false);
  const { run, data, preview, done, error } = useOutcome("crates_to_folders", "crate_export");
  const go = (dry_run: boolean) => runTask("crates_to_folders", { crate: file, out: out.trim(), subcrates, numbered, dry_run });
  const off = !!task || !file || !out.trim();
  return (
    <Modal
      wide
      title="Crate → folder"
      sub="Copies a crate's songs into a folder, for a USB stick or a player without Serato."
      onClose={onClose}
      foot={
        <>
          <button className="btn" onClick={onClose}>
            {done ? "Close" : "Cancel"}
          </button>
          <button className="btn" disabled={off} onClick={() => go(true)} data-testid="c2f-preview">
            <Eye size={15} /> Preview
          </button>
          <button className="btn primary" disabled={off} onClick={() => go(false)} data-testid="c2f-run">
            <FolderOutput size={15} /> Copy
          </button>
        </>
      }
    >
      <Field label="Crate">
        <select className="input" value={file} onChange={(e) => setFile(e.target.value)}>
          <option value="">Choose…</option>
          {crates.map((c) => (
            <option key={c.file} value={c.file}>
              {c.name}
            </option>
          ))}
        </select>
      </Field>
      <div className="field-label" style={{ marginTop: 12 }}>
        Copy to
      </div>
      <PathField value={out} onChange={setOut} placeholder="F:\" dialogTitle="Copy the crate to" testId="c2f-out" />
      <div style={{ marginTop: 10 }}>
        <Option title="With the crates inside it" help="Each in a folder of its own." on={subcrates} onChange={setSub} />
        <Option title="Number the files" help="01 - Artist - Title: players that sort by name keep the crate's order." on={numbered} onChange={setNumbered} />
      </div>
      <Busy task="crates_to_folders" />
      {error && <Callout tone="error">{error}</Callout>}
      {data && run?.status !== "running" && (
        <div data-testid="c2f-plan" style={{ marginTop: 12 }}>
          <strong>
            {data.files} file(s), {formatBytes(data.bytes)} {preview ? "to copy" : "copied"}
          </strong>
          {data.already > 0 && <span className="muted"> · {data.already} there already</span>}
          {data.missing.length > 0 && <Callout>{data.missing.length} song(s) are missing and left out. “Scan & fix missing songs” can find them.</Callout>}
          {data.too_big.length > 0 && <Callout>Too big for this drive (FAT32 takes 4 GB a file): {data.too_big.join(", ")}</Callout>}
          <div className="plan-tree" style={{ marginTop: 8 }}>
            {data.folders.map((f: { path: string; tracks: number }) => (
              <div key={f.path}>
                <i />
                <span className="ellipsis">{f.path}</span>
                <span className="num muted">{f.tracks}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </Modal>
  );
}

// ── the library's own crate trees ───────────────────────────────────────────

const LOOKS: Record<string, string> = {
  genres: "Genres › Uganda › Ugandan Dancehall",
  decades: "Decades › 90s › 1994",
  energy: "Energy › 07-08 Peak",
  bpm: "BPM › 115-124 House & Amapiano",
  mood: "Mood › Peak & Anthem",
  mix_ready: "CrateMate › Mix Ready › 16+ Bar Intro",
};

export function Organize({ axes, onAxes, nav, onClose }: { axes: Axes; onAxes: (a: Axes) => void; nav: Nav; onClose: () => void }) {
  const task = useStore((s) => s.task);
  const { data: smart } = useEngine<{ levels: Record<string, string> }>("smart_crates", {});
  const trees = useOutcome("organize_crates", "crate_tree_plan");
  const own = useOutcome("crate_template", "template_plan");
  const [levels, setLevels] = useState<string[]>(["genre", "energy"]);
  const set = async (p: Record<string, boolean>) => {
    const a = await ask<Axes>("set_crate_axes", p);
    if (a) onAxes(a);
  };
  const any = Object.values(axes.on).some(Boolean);
  return (
    <Modal
      wide
      title="Organize the whole library"
      sub="Each track goes into every crate that fits it. Your own crates stay as they are."
      onClose={onClose}
      foot={
        <>
          <button className="btn" onClick={onClose}>
            Close
          </button>
          <button className="btn" disabled={!!task || !any} onClick={() => runTask("organize_crates", { dry_run: true })} data-testid="organize-preview">
            <Eye size={15} /> Preview
          </button>
          <button className="btn primary" disabled={!!task || !any} onClick={() => runTask("organize_crates")} data-testid="organize-run">
            {axes.own ? "Update the crates" : "Make the crates"}
          </button>
        </>
      }
    >
      {Object.entries(axes.names).map(([k, name]) => (
        <Option key={k} title={name} help={<span className="mono">{LOOKS[k]}</span>} on={axes.on[k]} onChange={(v) => set({ [k]: v })} />
      ))}
      <Option title="Keep them up to date" help="When tags, moods or files change, these crates and your smart crates follow by themselves." on={axes.live} onChange={(live) => set({ live })} />
      <div className="field-help">
        How countries and genres are grouped is set in{" "}
        <button className="link" onClick={() => nav("settings/genres")}>
          Genres & countries
        </button>
      </div>
      <Busy task="organize_crates" />
      {trees.error && <Callout tone="error">{trees.error}</Callout>}
      {trees.data && trees.run?.status !== "running" && (
        <>
          {trees.data.no_country > 0 && <Callout tone="info" action={<button className="btn sm" onClick={() => nav("settings/genres")}>Choose countries</button>}>{trees.data.no_country} track(s) have a genre but no country yet.</Callout>}
          <PlanTree rows={trees.data.rows} />
        </>
      )}

      <div className="split-head">Or a tree of your own</div>
      <div className="row wrap">
        {[0, 1, 2].map((i) => (
          <select key={i} className="input" style={{ width: 140 }} aria-label={`Level ${i + 1}`} value={levels[i] ?? ""} onChange={(e) => setLevels([...levels.slice(0, i), e.target.value, ...levels.slice(i + 1)].filter(Boolean))}>
            <option value="">{i ? "(nothing more)" : "Choose"}</option>
            {Object.entries(smart?.levels ?? {}).map(([k, v]) => (
              <option key={k} value={k} disabled={levels.includes(k) && levels[i] !== k}>
                {v}
              </option>
            ))}
          </select>
        ))}
        <button className="btn" disabled={!!task || !levels.length} onClick={() => runTask("crate_template", { levels, dry_run: true })} data-testid="template-preview">
          <Eye size={15} /> Preview
        </button>
        <button className="btn" disabled={!!task || !levels.length} onClick={() => runTask("crate_template", { levels })} data-testid="template-run">
          Make crates
        </button>
      </div>
      <div className="field-help">One crate for every combination, for example House › 90s › 04-06 Groove. Tracks missing a detail are left out.</div>
      <Busy task="crate_template" />
      {own.error && <Callout tone="error">{own.error}</Callout>}
      {own.data && own.run?.status !== "running" && (
        <div data-testid="template-plan">
          <PlanTree rows={own.data.crates.map((c: any) => ({ name: c.crate, state: c.new ? "new" : c.added ? "changed" : "same", before: c.total - c.added, after: c.total }))} />
          {own.data.left_out > 0 && <div className="small muted">{own.data.left_out} track(s) left out</div>}
        </div>
      )}
    </Modal>
  );
}

// ── smart crate builder ─────────────────────────────────────────────────────

type Value = string | string[] | (number | null)[];
export interface Rule {
  field: string;
  op: string;
  value: Value;
}
export interface Smart {
  name: string;
  match: string;
  order: string;
  limit: number;
  rules: Rule[];
  tracks?: number;
}
const NUM: [string, string][] = [["at_least", "at least"], ["at_most", "at most"], ["is", "is"], ["is_not", "is not"], ["between", "between"]];
const TXT: [string, string][] = [["is", "is"], ["is_not", "is not"], ["contains", "contains"], ["contains_not", "doesn't contain"]];
const YES: [string, string][] = [["is", "is"], ["is_not", "is not"]];
const RULES: Record<string, [string, [string, string][]]> = {
  country: ["Country", TXT],
  genre: ["Genre", TXT],
  decade: ["Decade", YES],
  year: ["Year", NUM],
  bpm: ["BPM", NUM],
  energy: ["Energy (1–10)", NUM],
  mood: ["Mood", TXT],
  version: ["Version", YES],
  camelot: ["Key (8A, 9A)", TXT],
  rating: ["Stars", NUM],
  label: ["Label", YES],
  artist: ["Artist", TXT],
  title: ["Title", TXT],
  comment: ["Comment", TXT],
  vocal: ["Vocal or Inst", YES],
  intro: ["Intro bars", NUM],
  added_days: ["Added in the last (days)", [["is", "is"]]],
};
export const BLANK: Smart = { name: "", match: "all", order: "flow", limit: 0, rules: [] };

const show = (v: Value) => (Array.isArray(v) ? v.map((x) => x ?? "…").join(", ") : String(v ?? ""));
export function describeRules(s: Smart) {
  return s.rules
    .map((r) => {
      const [label, ops] = RULES[r.field] ?? [r.field, []];
      if (r.op === "between" && Array.isArray(r.value)) return `${label} ${r.value[0] ?? "…"}–${r.value[1] ?? "…"}`;
      return `${label} ${ops.find((o) => o[0] === r.op)?.[1] ?? ""} ${show(r.value)}`;
    })
    .join(s.match === "any" ? " or " : " and ");
}

const LISTS = ["country", "genre", "decade", "mood", "version"];
const SPANS: Record<string, [number, number]> = { bpm: [60, 200], energy: [1, 10] };
/** A rule the pickers at the top can show; every other one is a line below. */
const isList = (r: Rule) => LISTS.includes(r.field) && r.op === "is" && Array.isArray(r.value);
const isSpan = (r: Rule) => r.field in SPANS && r.op === "between" && Array.isArray(r.value);

function Span({ field, value, onChange }: { field: string; value: (number | null)[] | null; onChange: (v: (number | null)[] | null) => void }) {
  const [min, max] = SPANS[field];
  const lo = value?.[0] ?? min;
  const hi = value?.[1] ?? max;
  const set = (a: number, b: number) => onChange(a <= min && b >= max ? null : [a <= min ? null : a, b >= max ? null : b]);
  const pct = (n: number) => ((Math.min(max, Math.max(min, n)) - min) / (max - min)) * 100;
  return (
    <div className="field">
      <span>
        {field === "bpm" ? "BPM" : "Energy"} <b className="muted">{value ? `${lo}–${hi}${value[1] == null ? "+" : ""}` : "any"}</b>
      </span>
      <div className="span-slider" style={{ "--a": `${pct(lo)}%`, "--b": `${pct(hi)}%` } as React.CSSProperties}>
        <input type="range" min={min} max={max} value={lo} aria-label={`${field} from`} onChange={(e) => set(Math.min(Number(e.target.value), hi), hi)} data-testid={`span-${field}-from`} />
        <input type="range" min={min} max={max} value={hi} aria-label={`${field} to`} onChange={(e) => set(lo, Math.max(Number(e.target.value), lo))} data-testid={`span-${field}-to`} />
      </div>
    </div>
  );
}

function PickMany({ label, all, value, onChange, id }: { label: string; all: [string, number][]; value: string[]; onChange: (v: string[]) => void; id: string }) {
  const [q, setQ] = useState("");
  const add = (v: string) => {
    const hit = all.find(([x]) => x.toLowerCase() === v.trim().toLowerCase())?.[0] ?? v.trim();
    if (hit && !value.includes(hit)) onChange([...value, hit]);
    setQ("");
  };
  const toggle = (v: string) => onChange(value.includes(v) ? value.filter((x) => x !== v) : [...value, v]);
  const few = all.length <= 10;
  return (
    <div className="field">
      <span>{label}</span>
      <div className="chips">
        {few
          ? all.map(([v, n]) => (
              <button key={v} type="button" className={`chip pick ${value.includes(v) ? "on" : ""}`} aria-pressed={value.includes(v)} onClick={() => toggle(v)} data-testid={`pick-${id}`}>
                {v} <small>{n}</small>
              </button>
            ))
          : value.map((v) => (
              <span key={v} className="chip on">
                {v}
                <button type="button" aria-label={`Remove ${v}`} onClick={() => toggle(v)}>
                  <X size={12} />
                </button>
              </span>
            ))}
        {!few && (
          <>
            <input
              className="input sm"
              list={`many-${id}`}
              placeholder={value.length ? "or…" : `Any ${label.toLowerCase()}`}
              aria-label={label}
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                if (all.some(([x]) => x === e.target.value)) add(e.target.value);
              }}
              onKeyDown={(e) => e.key === "Enter" && add(q)}
              data-testid={`many-${id}`}
            />
            <datalist id={`many-${id}`}>
              {all.map(([v, n]) => (
                <option key={v} value={v} label={`${v} (${n})`} />
              ))}
            </datalist>
          </>
        )}
        {!all.length && <span className="small muted">None in your library yet</span>}
      </div>
    </div>
  );
}

export function SmartBuilder({ start, onClose, onSaved }: { start: Smart; onClose: () => void; onSaved: (name: string) => void }) {
  const task = useStore((s) => s.task);
  const { data } = useEngine<{ crates: Smart[]; orders: Record<string, string> }>("smart_crates", {});
  const facets = useEngine<any>("library_facets", {});
  const [c, setC] = useState<Smart>({ ...start, rules: start.rules.map((r) => (LISTS.includes(r.field) && r.op === "is" && typeof r.value === "string" && r.value ? { ...r, value: r.value.split(",").map((x) => x.trim()) } : r)) });
  const [text, setText] = useState("");
  const [preview, setPreview] = useState<{ total: number; tracks: Track[] } | null>(null);
  const full = (r: Rule) => (Array.isArray(r.value) ? r.value.some((x) => x != null && x !== "") : !!String(r.value ?? "").trim());
  const ready = c.rules.length > 0 && c.rules.every(full);
  const old = start.name && data?.crates.some((x) => x.name === start.name) ? start.name : "";
  const taken = !!data?.crates.some((x) => x.name.toLowerCase() === c.name.trim().toLowerCase()) && c.name.trim().toLowerCase() !== old.toLowerCase();
  useEffect(() => {
    if (!ready) return setPreview(null);
    let gone = false;
    const t = setTimeout(async () => {
      const p = await ask<{ total: number; tracks: Track[] }>("smart_preview", { crate: c });
      if (!gone) setPreview(p);
    }, 300);
    return () => {
      gone = true;
      clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify([c.rules, c.match, c.order, c.limit]), ready]);
  const put = (field: string, test: (r: Rule) => boolean, rule: Rule | null) => {
    const at = c.rules.findIndex((r) => r.field === field && test(r));
    const rules = at < 0 ? (rule ? [...c.rules, rule] : c.rules) : rule ? c.rules.map((r, i) => (i === at ? rule : r)) : c.rules.filter((_, i) => i !== at);
    setC({ ...c, rules });
  };
  const line = (i: number, p: Partial<Rule>) => setC({ ...c, rules: c.rules.map((r, k) => (k === i ? { ...r, ...p } : r)) });
  // The first list or range of a field belongs to its picker above.
  const above = new Set([...LISTS.map((f) => c.rules.findIndex((r) => r.field === f && isList(r))), ...Object.keys(SPANS).map((f) => c.rules.findIndex((r) => r.field === f && isSpan(r)))]);
  const read = async () => {
    const rules = text.trim() && (await ask<Rule[]>("read_rules", { text }));
    if (rules) {
      setC({ ...c, rules, name: c.name || text.trim().slice(0, 60).replace(/[\\/:*?"<>|%]/g, " ") });
      setText("");
    }
  };
  const save = () => {
    runTask("smart_rule_crate", { crate: { ...c, name: c.name.trim() }, replaces: old });
    onSaved(c.name.trim());
  };
  return (
    <Modal
      wide
      title={old ? `Edit “${old}”` : "New smart crate"}
      sub="It fills itself: whenever your library changes, the crate in Serato follows."
      onClose={onClose}
      foot={
        <>
          <span className="small muted" style={{ marginRight: "auto", alignSelf: "center" }} data-testid="smart-count">
            {taken ? "There is a smart crate with this name already" : preview ? `${preview.total} track(s) match` : "Choose at least one rule"}
          </span>
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <button className="btn primary" disabled={!ready || !c.name.trim() || taken || !!task} onClick={save} data-testid="smart-save">
            <Check size={15} /> Save to Serato
          </button>
        </>
      }
    >
      <div className="row">
        <input className="input" placeholder="Describe it: Ugandan Dancehall 95-105 BPM, energy 6+" aria-label="Describe the crate" value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && read()} data-testid="smart-text" />
        <button className="btn" disabled={!text.trim()} onClick={read} data-testid="smart-read">
          <Sparkles size={14} /> Fill in
        </button>
      </div>
      <div className="split-head">Rules</div>
      <div className="builder">
        <Field label="Name">
          <input className="input" value={c.name} placeholder="Peak time house" onChange={(e) => setC({ ...c, name: e.target.value })} data-testid="smart-name" />
        </Field>
        <Field label="Order">
          <select className="input" value={c.order} onChange={(e) => setC({ ...c, order: e.target.value })} data-testid="smart-order">
            {Object.entries(data?.orders ?? { flow: "Set flow" }).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </Field>
        {LISTS.map((f) => (
          <PickMany key={f} id={f} label={RULES[f][0]} all={facets.data?.[f] ?? []} value={((c.rules.find((r) => r.field === f && isList(r))?.value as string[]) ?? []).map(String)} onChange={(v) => put(f, isList, v.length ? { field: f, op: "is", value: v } : null)} />
        ))}
        {Object.keys(SPANS).map((f) => (
          <Span key={f} field={f} value={(c.rules.find((r) => r.field === f && isSpan(r))?.value as (number | null)[]) ?? null} onChange={(v) => put(f, isSpan, v && { field: f, op: "between", value: v })} />
        ))}
      </div>
      {c.rules.map(
        (r, i) =>
          !above.has(i) && (
            <div className="row" key={i} style={{ marginBottom: 8 }}>
              <select className="input" style={{ width: 170 }} value={r.field} aria-label="Rule" onChange={(e) => line(i, { field: e.target.value, op: RULES[e.target.value][1][0][0], value: "" })} data-testid="rule-field">
                {Object.entries(RULES).map(([k, [label]]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
              </select>
              <select className="input" style={{ width: 130 }} value={r.op} aria-label="Comparison" onChange={(e) => line(i, { op: e.target.value, value: e.target.value === "between" ? [null, null] : Array.isArray(r.value) ? show(r.value) : r.value })} data-testid="rule-op">
                {(RULES[r.field]?.[1] ?? TXT).map(([k, label]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
              </select>
              {r.op === "between" ? (
                [0, 1].map((k) => (
                  <input key={k} className="input" style={{ width: 90 }} inputMode="decimal" aria-label={k ? "to" : "from"} value={(r.value as (number | null)[])[k] ?? ""} onChange={(e) => line(i, { value: [0, 1].map((j) => (j === k ? (e.target.value.trim() ? Number(e.target.value.replace(/[^\d.]/g, "")) : null) : ((r.value as (number | null)[])[j] ?? null))) })} />
                ))
              ) : (
                <input className="input" style={{ flex: 1 }} value={show(r.value)} aria-label="Value" list={["genre", "mood", "label", "country", "version"].includes(r.field) ? `facet-${r.field}` : undefined} onChange={(e) => line(i, { value: e.target.value })} data-testid="rule-value" />
              )}
              <button className="btn ghost icon" aria-label="Remove rule" onClick={() => setC({ ...c, rules: c.rules.filter((_, k) => k !== i) })}>
                <X size={14} />
              </button>
            </div>
          ),
      )}
      {["genre", "mood", "label", "country", "version"].map((k) => (
        <datalist id={`facet-${k}`} key={k}>
          {(facets.data?.[k] ?? []).map(([v]: [string]) => (
            <option key={v} value={v} />
          ))}
        </datalist>
      ))}
      <div className="row wrap">
        <button className="btn sm" onClick={() => setC({ ...c, rules: [...c.rules, { field: "artist", op: "contains", value: "" }] })} data-testid="rule-add">
          <Plus size={13} /> Another rule
        </button>
        <span className="spacer" />
        <select className="input sm" value={c.match} aria-label="Tracks must match" onChange={(e) => setC({ ...c, match: e.target.value })}>
          <option value="all">All rules must fit</option>
          <option value="any">Any rule may fit</option>
        </select>
        <label className="check-inline">
          At most
          <input className="input sm" style={{ width: 80 }} inputMode="numeric" placeholder="no limit" aria-label="At most" value={c.limit || ""} onChange={(e) => setC({ ...c, limit: Number(e.target.value.replace(/\D/g, "")) })} />
        </label>
      </div>
      {preview && preview.tracks.length > 0 && (
        <div style={{ marginTop: 14 }}>
          <TrackTable tracks={preview.tracks} hide={["rating", "year"]} height={230} />
        </div>
      )}
    </Modal>
  );
}

