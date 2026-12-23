import { useEffect, useMemo, useState } from "react";
import { ArrowDownUp, AudioLines, DatabaseBackup, Disc3, Eraser, Eye, FolderOpen, ListFilter, Merge, PencilLine, Plus, RefreshCw, RotateCcw, Search, Trash2, X } from "lucide-react";
import { Nav, PageHead } from "./pages";
import { NeedScan } from "./library";
import { openMenu } from "./menu";
import { browse, formatBytes, openPath, refresh, runKey, runTask, useStore } from "./store";
import { ask, Field, Modal, Track, TrackTable, useEngine } from "./tracks";
import { Callout, Empty, Option } from "./ui";

interface Crate {
  name: string;
  file: string;
  tracks: number;
}

/** Each crate directly above the crates inside it. */
function sortCrates(crates: Crate[]) {
  const parts = (c: Crate) => c.name.split(" › ");
  return [...crates].sort((a, b) => {
    const [x, y] = [parts(a), parts(b)];
    for (let i = 0; i < Math.min(x.length, y.length); i++) {
      const d = x[i].localeCompare(y[i], undefined, { numeric: true });
      if (d) return d;
    }
    return x.length - y.length;
  });
}

export function WaitingForSerato() {
  const waiting = useStore((s) => s.app?.serato.waiting ?? 0);
  if (!waiting) return null;
  return (
    <Callout tone="info">
      {waiting} change(s) are waiting for Serato. Close Serato DJ and they're written within a few seconds.
    </Callout>
  );
}

function NoSerato() {
  return (
    <div className="card">
      <Empty icon={<Disc3 size={30} />} title="No Serato library found">
        CrateMate looks for the _Serato_ folder in your Music folder and on your music drives. Open Serato DJ once and it appears.
      </Empty>
    </div>
  );
}

const ORDERS = [["harmonic", "Harmonic mix order"], ["bpm", "BPM"], ["camelot", "Key"], ["energy", "Energy"], ["artist", "Artist"], ["title", "Title"]];

export function CratesPage({ nav }: { nav: Nav }) {
  const task = useStore((s) => s.task);
  const list = useEngine<{ found: boolean; crates: Crate[] }>("serato_crates", {});
  const [file, setFile] = useState("");
  const [find, setFind] = useState("");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [dialog, setDialog] = useState<"" | "new" | "rename">("");
  const crates = useMemo(() => sortCrates(list.data?.crates ?? []), [list.data]);
  const crate = crates.find((c) => c.file === file) ?? null;
  const tracks = useEngine<Track[]>("crate_tracks", crate ? { file: crate.file } : null);
  useEffect(() => {
    if (!crate && crates.length) setFile(crates[0].file);
  }, [crate, crates]);
  useEffect(() => setSel(new Set()), [file]);
  const rows = crate ? (tracks.data ?? []) : [];
  const missing = rows.filter((t) => t.exists === false).length;
  const run = (o: Record<string, unknown>) => runTask("crate", { crate: crate?.file, ...o });
  const crateMenu = (at: { clientX: number; clientY: number }, c: Crate) => {
    const act = (o: Record<string, unknown>) => runTask("crate", { crate: c.file, ...o });
    setFile(c.file);
    openMenu(
      at,
      [
        { label: "Rename or move…", icon: PencilLine, disabled: !!task, go: () => setDialog("rename") },
        { label: "Sort by", icon: ArrowDownUp, disabled: !!task || c.tracks < 2, items: ORDERS.map(([order, label]) => ({ label, go: () => act({ action: "sort", order }) })) },
        { label: "Merge into", icon: Merge, disabled: !!task || crates.length < 2, items: crates.filter((x) => x.file !== c.file).map((x) => ({ label: x.name, go: () => act({ action: "merge", into: x.file }) })) },
        { label: "What fits in?", icon: AudioLines, go: () => { browse({ similarCrate: c.file }); nav("similar"); } },
        "-",
        { label: "New crate…", icon: Plus, go: () => setDialog("new") },
        { label: "Delete crate", icon: Trash2, danger: true, disabled: !!task, go: () => act({ action: "delete" }) },
      ],
      c.name,
    );
  };
  const trackMenu = (at: { clientX: number; clientY: number }, t: Track) => {
    const paths = sel.has(t.path) ? [...sel] : [t.path];
    openMenu(
      at,
      [
        paths.length === 1 && { label: "Show in library", icon: Search, go: () => { browse({ filters: { paths } }); nav("library"); } },
        paths.length === 1 && { label: "Find sound-alikes", icon: AudioLines, go: () => { browse({ similar: t.path }); nav("similar"); } },
        paths.length === 1 && { label: "Show folder", icon: FolderOpen, go: () => openPath(t.path.replace(/[\\/][^\\/]*$/, "")) },
        "-",
        { label: "Take out of this crate", icon: X, disabled: !!task, go: () => run({ action: "remove", paths }) },
      ],
      paths.length === 1 ? t.title || t.name : `${paths.length} tracks`,
    );
  };
  if (list.data && !list.data.found)
    return (
      <div className="page">
        <PageHead icon={<Disc3 size={22} />} title="Serato crates" sub="Rename, move, merge, sort and clean your crates." />
        <NoSerato />
      </div>
    );
  return (
    <div className="page wide">
      <PageHead icon={<Disc3 size={22} />} title="Serato crates" sub="Rename, move, merge, sort and clean your crates. Every change is backed up first and can be undone. Your music files are never touched." />
      <WaitingForSerato />
      <div className="crate-cols">
        <div className="card">
          <div className="row" style={{ marginBottom: 10 }}>
            <input className="input" data-search placeholder="Find a crate…" aria-label="Find a crate" value={find} onChange={(e) => setFind(e.target.value)} />
            <button className="btn icon" title="New crate" aria-label="New crate" onClick={() => setDialog("new")} data-testid="crate-new">
              <Plus size={16} />
            </button>
          </div>
          <div
            className="crate-list"
            data-testid="crate-list"
            onKeyDown={(e) => {
              const all = [...e.currentTarget.querySelectorAll<HTMLElement>(".crate-row")];
              const now = all.indexOf(document.activeElement as HTMLElement);
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                const next = all[now + (e.key === "ArrowDown" ? 1 : -1)];
                next?.focus();
                next?.click();
              } else if (e.key === "F2" && crate) setDialog("rename");
              else return;
              e.preventDefault();
            }}
          >
            {crates
              .filter((c) => c.name.toLowerCase().includes(find.toLowerCase()))
              .map((c) => {
                const parts = c.name.split(" › ");
                return (
                  <button key={c.file} className={`crate-row ${c.file === file ? "active" : ""}`} style={{ paddingLeft: 10 + (parts.length - 1) * 14 }} title={c.name} onClick={() => setFile(c.file)} onDoubleClick={() => setDialog("rename")} onContextMenu={(e) => { e.preventDefault(); crateMenu(e, c); }}>
                    <span className="ellipsis">{parts[parts.length - 1]}</span>
                    <span className="muted small">{c.tracks}</span>
                  </button>
                );
              })}
            {list.data && !crates.length && <div className="small muted">No crates yet.</div>}
          </div>
        </div>
        <div className="card" style={{ marginTop: 0, minWidth: 0 }}>
          {!crate ? (
            <Empty icon={<Disc3 size={30} />} title="Choose a crate" />
          ) : (
            <>
              <div className="card-title" data-testid="crate-title">
                {crate.name}
              </div>
              <div className="row wrap" style={{ margin: "10px 0 14px" }}>
                <select className="input sm" value="" aria-label="Sort crate" disabled={!!task || rows.length < 2} onChange={(e) => run({ action: "sort", order: e.target.value })} data-testid="crate-sort">
                  <option value="">Sort by…</option>
                  {ORDERS.map(([k, label]) => (
                    <option key={k} value={k}>
                      {label}
                    </option>
                  ))}
                </select>
                <button className="btn sm" disabled={!!task} onClick={() => setDialog("rename")} data-testid="crate-rename">
                  <PencilLine size={13} /> Rename or move
                </button>
                <select className="input sm" value="" aria-label="Merge into" disabled={!!task || crates.length < 2} onChange={(e) => run({ action: "merge", into: e.target.value })} data-testid="crate-merge">
                  <option value="">Merge into…</option>
                  {crates
                    .filter((c) => c.file !== file)
                    .map((c) => (
                      <option key={c.file} value={c.file}>
                        {c.name}
                      </option>
                    ))}
                </select>
                {missing > 0 && (
                  <button className="btn sm" disabled={!!task} onClick={() => run({ action: "clean" })}>
                    <Eraser size={13} /> Take out {missing} missing
                  </button>
                )}
                <button
                  className="btn sm"
                  onClick={() => {
                    browse({ similarCrate: crate.file });
                    nav("similar");
                  }}
                >
                  <AudioLines size={13} /> What fits in?
                </button>
                {sel.size > 0 && (
                  <button className="btn sm" disabled={!!task} onClick={() => run({ action: "remove", paths: [...sel] })}>
                    <X size={13} /> Take {sel.size} out
                  </button>
                )}
                <span className="spacer" />
                <button className="btn danger sm" disabled={!!task} onClick={() => run({ action: "delete" })} data-testid="crate-delete">
                  <Trash2 size={13} /> Delete crate
                </button>
              </div>
              {rows.length ? <TrackTable tracks={rows} hide={["genre", "year"]} numbered selected={sel} onSelect={setSel} onMenu={trackMenu} /> : tracks.data && <Empty icon={<Disc3 size={28} />} title="This crate is empty">Add tracks from Browse library.</Empty>}
            </>
          )}
        </div>
      </div>
      {dialog && <CrateName start={dialog === "rename" ? (crate?.name ?? "") : ""} title={dialog === "new" ? "New crate" : "Rename or move crate"} onClose={() => setDialog("")} onSave={(name) => (dialog === "new" ? runTask("crate", { action: "create", name }) : run({ action: "rename", name }))} />}
    </div>
  );
}

function CrateName({ start, title, onClose, onSave }: { start: string; title: string; onClose: () => void; onSave: (n: string) => void }) {
  const [name, setName] = useState(start);
  const go = () => {
    onSave(name);
    onClose();
  };
  return (
    <Modal
      title={title}
      onClose={onClose}
      foot={
        <>
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <button className="btn primary" disabled={!name.trim() || name === start} onClick={go} data-testid="crate-name-save">
            Save
          </button>
        </>
      }
    >
      <Field label="Name">
        <input className="input" autoFocus value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && name.trim() && go()} data-testid="crate-name" />
      </Field>
      <div className="field-help">Use “/” to put a crate inside another: House / Deep.</div>
    </Modal>
  );
}

// ── smart crates ───────────────────────────────────────────────────────────

interface Rule {
  field: string;
  op: string;
  value: string;
}
interface Smart {
  name: string;
  match: string;
  order: string;
  limit: number;
  rules: Rule[];
  tracks?: number;
}
const NUM: [string, string][] = [["at_least", "at least"], ["at_most", "at most"], ["is", "is"], ["is_not", "is not"]];
const TXT: [string, string][] = [["is", "is"], ["is_not", "is not"], ["contains", "contains"], ["contains_not", "doesn't contain"]];
const RULES: Record<string, [string, [string, string][]]> = {
  genre: ["Genre", TXT],
  bpm: ["BPM", NUM],
  energy: ["Energy (1–10)", NUM],
  camelot: ["Key (8A, 9A)", TXT],
  year: ["Year", NUM],
  rating: ["Stars", NUM],
  label: ["Label", [["is", "is"], ["is_not", "is not"]]],
  mood: ["Mood", TXT],
  artist: ["Artist", TXT],
  title: ["Title", TXT],
  comment: ["Comment", TXT],
  vocal: ["Vocal or Inst", [["is", "is"], ["is_not", "is not"]]],
  intro: ["Intro bars", NUM],
  added_days: ["Added in the last (days)", [["is", "is"]]],
};
const BLANK: Smart = { name: "", match: "all", order: "bpm", limit: 0, rules: [{ field: "genre", op: "is", value: "" }] };

export function SmartPage() {
  const task = useStore((s) => s.task);
  const runs = useStore((s) => s.runs);
  const { data, setData } = useEngine<{ crates: Smart[]; orders: Record<string, string>; levels: Record<string, string> }>("smart_crates", {});
  const facets = useEngine<any>("library_facets", {});
  const [c, setC] = useState<Smart>(BLANK);
  const [preview, setPreview] = useState<{ total: number; tracks: Track[] } | null>(null);
  const [levels, setLevels] = useState<string[]>(["genre", "decade", "energy"]);
  const ready = c.rules.length > 0 && c.rules.every((r) => String(r.value ?? "").trim());
  useEffect(() => {
    if (!ready) return setPreview(null);
    const t = setTimeout(async () => setPreview(await ask("smart_preview", { crate: c })), 350);
    return () => clearTimeout(t);
  }, [c.rules, c.match, c.order, c.limit, ready]);
  const rule = (i: number, p: Partial<Rule>) => setC({ ...c, rules: c.rules.map((r, k) => (k === i ? { ...r, ...p } : r)) });
  const template = runs[runKey("crate_template", { dry_run: true })];
  const plan = template?.reports.find((r) => r.kind === "template_plan")?.data;
  return (
    <div className="page">
      <PageHead icon={<ListFilter size={22} />} title="Smart crates" sub="Crates that fill themselves: from rules you set, or a whole tree from a template. They appear in Serato as normal crates." />
      <WaitingForSerato />
      <NeedScan facets={facets.data} />
      {data && data.crates.length > 0 && (
        <div className="card">
          <div className="row">
            <div className="card-title" style={{ margin: 0 }}>
              Your smart crates
            </div>
            <span className="spacer" />
            <button className="btn primary" disabled={!!task} onClick={() => runTask("smart_crates")} data-testid="smart-refresh">
              <RefreshCw size={15} /> Update in Serato
            </button>
          </div>
          {data.crates.map((s) => (
            <div className="checklist-item" key={s.name}>
              <div style={{ flex: 1 }}>
                <div style={{ fontWeight: 600 }}>{s.name}</div>
                <div className="small muted">{s.rules.map((r) => `${RULES[r.field]?.[0]} ${RULES[r.field]?.[1].find((o) => o[0] === r.op)?.[1] ?? ""} ${r.value}`).join(s.match === "any" ? " or " : " and ")}</div>
              </div>
              <span className="badge">{s.tracks} tracks</span>
              <button className="btn sm" onClick={() => setC(s)}>
                Edit
              </button>
              <button className="btn ghost sm" title="Its crate in Serato stays" onClick={async () => setData((await ask("save_smart_crate", { crate: s, delete: true })) ?? data)}>
                Forget
              </button>
            </div>
          ))}
        </div>
      )}
      <div className="card" data-testid="smart-editor">
        <div className="card-title">{data?.crates.some((x) => x.name === c.name) ? `Edit “${c.name}”` : "New smart crate"}</div>
        <div className="row wrap" style={{ margin: "12px 0", alignItems: "flex-end" }}>
          <Field label="Name" width={240}>
            <input className="input" value={c.name} placeholder="Peak time house" onChange={(e) => setC({ ...c, name: e.target.value })} data-testid="smart-name" />
          </Field>
          <Field label="Tracks must match">
            <select className="input" value={c.match} onChange={(e) => setC({ ...c, match: e.target.value })}>
              <option value="all">all rules</option>
              <option value="any">any rule</option>
            </select>
          </Field>
          <Field label="Order">
            <select className="input" value={c.order} onChange={(e) => setC({ ...c, order: e.target.value })}>
              {Object.entries(data?.orders ?? {}).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </Field>
          <Field label="At most" width={90}>
            <input className="input" inputMode="numeric" placeholder="no limit" value={c.limit || ""} onChange={(e) => setC({ ...c, limit: Number(e.target.value.replace(/\D/g, "")) })} />
          </Field>
        </div>
        {c.rules.map((r, i) => (
          <div className="row" key={i} style={{ marginBottom: 8 }}>
            <select className="input" style={{ width: 200 }} value={r.field} aria-label="Rule" onChange={(e) => rule(i, { field: e.target.value, op: RULES[e.target.value][1][0][0] })} data-testid={`rule-field-${i}`}>
              {Object.entries(RULES).map(([k, [label]]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
            <select className="input" style={{ width: 150 }} value={r.op} aria-label="Comparison" onChange={(e) => rule(i, { op: e.target.value })} data-testid={`rule-op-${i}`}>
              {RULES[r.field][1].map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
            <input className="input" style={{ flex: 1 }} value={r.value ?? ""} aria-label="Value" list={["genre", "mood", "label"].includes(r.field) ? `facet-${r.field}` : undefined} onChange={(e) => rule(i, { value: e.target.value })} data-testid={`rule-value-${i}`} />
            <button className="btn ghost icon" aria-label="Remove rule" disabled={c.rules.length < 2} onClick={() => setC({ ...c, rules: c.rules.filter((_, k) => k !== i) })}>
              <X size={14} />
            </button>
          </div>
        ))}
        {["genre", "mood", "label"].map((k) => (
          <datalist id={`facet-${k}`} key={k}>
            {(facets.data?.[k] ?? []).map(([v]: [string]) => (
              <option key={v} value={v} />
            ))}
          </datalist>
        ))}
        <div className="row wrap">
          <button className="btn sm" onClick={() => setC({ ...c, rules: [...c.rules, { field: "bpm", op: "at_least", value: "" }] })} data-testid="rule-add">
            <Plus size={13} /> Add rule
          </button>
          <span className="spacer" />
          {preview && (
            <span className="small muted" data-testid="smart-count">
              {preview.total} track(s) match
            </span>
          )}
          <button className="btn" onClick={() => setC(BLANK)}>
            Clear
          </button>
          <button
            className="btn primary"
            disabled={!ready || !c.name.trim()}
            data-testid="smart-save"
            onClick={async () => {
              const d = await ask<typeof data>("save_smart_crate", { crate: c });
              if (d) {
                setData(d);
                setC(BLANK);
              }
            }}
          >
            Save
          </button>
        </div>
        {preview && preview.tracks.length > 0 && (
          <div style={{ marginTop: 14 }}>
            <TrackTable tracks={preview.tracks} height={300} />
          </div>
        )}
      </div>
      <div className="card">
        <div className="card-title">Crate template</div>
        <div className="card-sub">One crate for every combination, for example House › 1990s › 04-06 Groove. Tracks missing a detail are left out.</div>
        <div className="row wrap">
          {[0, 1, 2].map((i) => (
            <select key={i} className="input" style={{ width: 150 }} aria-label={`Level ${i + 1}`} value={levels[i] ?? ""} onChange={(e) => setLevels([...levels.slice(0, i), e.target.value, ...levels.slice(i + 1)].filter(Boolean))}>
              <option value="">{i ? "(nothing more)" : "Choose"}</option>
              {Object.entries(data?.levels ?? {}).map(([k, v]) => (
                <option key={k} value={k} disabled={levels.includes(k) && levels[i] !== k}>
                  {v}
                </option>
              ))}
            </select>
          ))}
          <button className="btn" disabled={!!task || !levels.length} onClick={() => runTask("crate_template", { levels, dry_run: true })} data-testid="template-preview">
            <Eye size={15} /> Preview
          </button>
          <button className="btn primary" disabled={!!task || !levels.length} onClick={() => runTask("crate_template", { levels })} data-testid="template-run">
            Make crates
          </button>
        </div>
        {template?.status === "error" && <Callout tone="error">{template.error}</Callout>}
        {plan && (
          <div style={{ marginTop: 14 }} data-testid="template-plan">
            <div className="small muted" style={{ marginBottom: 8 }}>
              {plan.crates.length} crate(s); {plan.left_out} track(s) left out
            </div>
            <div className="table-wrap" style={{ maxHeight: 300 }}>
              <table>
                <tbody>
                  {plan.crates.map((x: any) => (
                    <tr key={x.crate}>
                      <td>{x.crate}</td>
                      <td className="num">{x.added} to add</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

// ── backups ────────────────────────────────────────────────────────────────

interface Backup {
  file: string;
  at: string;
  reason: string;
  source: string;
  size: number;
  crates: number;
  database: boolean;
}

export function BackupsPage() {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const { data } = useEngine<{ backups: Backup[]; running: boolean }>("serato_backups", {});
  const when = (s: string) => s.replace(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d).*/, "$1-$2-$3 $4:$5");
  return (
    <div className="page">
      <PageHead icon={<DatabaseBackup size={22} />} title="Serato backups" sub="CrateMate saves your crates and Serato's library before every change it makes there. The newest 20 are kept." />
      <WaitingForSerato />
      {data?.running && <Callout>Serato DJ is open. Close it to restore a backup.</Callout>}
      {app && !app.serato.found ? (
        <NoSerato />
      ) : (
        <>
          <div className="card">
            <Option
              title="Keep Serato in step with your files"
              help="When CrateMate renames, moves, converts or retags a file, your crates and Serato's library are updated too, so nothing shows up as missing. While Serato DJ is open, changes wait until you close it."
              on={app?.serato.follow ?? true}
              onChange={async (on) => {
                await ask("serato_follow", { on });
                refresh();
              }}
            />
          </div>
          <div className="card">
            <div className="row" style={{ marginBottom: 12 }}>
              <div className="card-title" style={{ margin: 0 }}>
                Backups
              </div>
              <span className="spacer" />
              <button className="btn primary" disabled={!!task} onClick={() => runTask("serato_backup")} data-testid="backup-now">
                <DatabaseBackup size={15} /> Back up now
              </button>
            </div>
            {data && !data.backups.length ? (
              <Empty icon={<DatabaseBackup size={30} />} title="No backups yet">
                The first one is made before CrateMate changes anything in Serato.
              </Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>When</th>
                      <th>Made for</th>
                      <th>Holds</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody data-testid="backups">
                    {data?.backups.map((b) => (
                      <tr key={b.file} title={b.source}>
                        <td>{when(b.at)}</td>
                        <td>{b.reason || "Backup"}</td>
                        <td className="muted">
                          {b.crates} crate(s){b.database ? " and Serato's library" : ""} · {formatBytes(b.size)}
                        </td>
                        <td style={{ textAlign: "right" }}>
                          <button className="btn sm" disabled={!!task || data.running} onClick={() => runTask("serato_restore", { file: b.file })}>
                            <RotateCcw size={13} /> Restore
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="field-help">Restoring puts those crates and Serato's library back. The present state is backed up first, and crates made since are left alone.</div>
          </div>
        </>
      )}
    </div>
  );
}
