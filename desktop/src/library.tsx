import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowRight, AudioLines, Check, CheckCircle2, CheckSquare, Copy, Disc3, FolderOpen, HeartPulse, Library, ListFilter, ListStart, PencilLine, Play, Plus, RefreshCw, Search, Tag, WandSparkles, X } from "lucide-react";
import { KEPT_ASIDE } from "./engine";
import { Nav, PageHead } from "./pages";
import { browse, fillField, openPath, refresh, runTask, startAutopilot, toast, useStore } from "./store";
import { Inspector } from "./inspector";
import { closeMenu, openMenu } from "./menu";
import { ask, ColumnsButton, Field, Filters, Modal, Stars, Track, TrackList, useEngine, useTrackPages } from "./tracks";
import { Callout, Empty, Option, PathField, Stat } from "./ui";

interface Facets {
  genre: [string, number][];
  mood: [string, number][];
  country: [string, number][];
  decade: [string, number][];
  camelot: [string, number][];
  label: [string, number][];
  folder: [string, number][];
  version?: [string, number][];
  kind: [string, number][];
  total: number;
  scanned: boolean;
  folders: { path: string; online: boolean }[];
}

export function ScanButton({ primary }: { primary?: boolean }) {
  const task = useStore((s) => s.task);
  return (
    <button className={`btn ${primary ? "primary lg" : ""}`} disabled={!!task} onClick={() => runTask("scan")} data-testid="scan">
      <RefreshCw size={15} className={task?.name === "scan" ? "spin" : ""} /> Scan library
    </button>
  );
}

/** Shown on pages that need the track list before it exists. */
export function NeedScan({ facets }: { facets: Facets | null }) {
  if (!facets || facets.scanned) return null;
  return (
    <div className="card">
      <Empty icon={<Library size={30} />} title="Scan your library first">
        CrateMate reads the tags of every track once. After that only new and changed files are read.
        <div style={{ marginTop: 14 }}>
          <ScanButton primary />
        </div>
      </Empty>
    </div>
  );
}

function neighbours(k: string): string[] {
  const n = Number(k.slice(0, -1));
  const m = k.slice(-1);
  return [k, `${(n % 12) + 1}${m}`, `${((n + 10) % 12) + 1}${m}`, `${n}${m === "A" ? "B" : "A"}`];
}

/** The list as it was left, for coming back from another tab. */
let kept: { start: unknown; f: Filters; sort: [string, boolean] } | null = null;

export function LibraryPage({ nav }: { nav: Nav }) {
  const start = useStore((s) => s.browse);
  const was = useRef(kept?.start === start ? kept : null).current;
  const task = useStore((s) => s.task);
  const into = start?.into;
  const [f, setF] = useState<Filters>(was?.f ?? start?.filters ?? {});
  const [q, setQ] = useState(String((was?.f ?? start?.filters)?.q ?? ""));
  const [sort, setSort] = useState<[string, boolean]>(was?.sort ?? ["artist", false]);
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [edit, setEdit] = useState<Track[] | null>(null);
  const [current, setCurrent] = useState<Track | null>(null);
  const [from, setFrom] = useState<{ sec: number }>();
  /** Opens a track; with a time, it plays from there. */
  const openTrack = (t: Track | null, sec?: number) => {
    setCurrent(t);
    setFrom(sec === undefined ? undefined : { sec });
  };
  const [mixes, setMixes] = useState(false);
  const [more, setMore] = useState(false);
  useEffect(() => {
    if (!start || kept?.start === start) return;
    setF(start.filters);
    setQ(String(start.filters.q ?? ""));
  }, [start]);
  const play = (path: string, sec?: number) => ask<{ tracks: Track[] }>("library", { filters: { paths: [path] }, limit: 1 }).then((d) => d?.tracks[0] && openTrack(d.tracks[0], sec));
  useEffect(() => {
    if (start?.play && was === null) play(start.play, start.at);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [start]);
  useEffect(() => {
    kept = { start, f, sort };
  }, [start, f, sort]);
  useEffect(() => {
    const t = setTimeout(() => setF((x) => ((x.q ?? "") === q ? x : { ...x, q })), 180);
    return () => clearTimeout(t);
  }, [q]);
  useEffect(() => {
    setSel(new Set());
  }, [f, sort]);
  const facets = useEngine<Facets>("library_facets", {});
  const list = useTrackPages({ filters: f, sort: sort[0], desc: sort[1] });
  const crates = useEngine<{ crates: { name: string; file: string }[]; found: boolean }>("serato_crates", {});
  const total = list.total ?? 0;
  const loaded = list.loaded();
  const chosen = loaded.filter((t) => sel.has(t.path));
  // The open track follows edits made elsewhere.
  const shown = current && (loaded.find((t) => t.path === current.path) ?? current);
  const editAll = async () => {
    if (chosen.length === sel.size) return setEdit(chosen);
    const all = await ask<{ tracks: Track[] }>("library", { filters: { paths: [...sel] }, limit: 100000 });
    if (all) setEdit(all.tracks);
  };
  const selectAll = async () => {
    const paths = await ask<string[]>("library_paths", { filters: f });
    if (paths) setSel(new Set(paths));
  };
  const set = (k: string, v: string | number | string[] | undefined) => setF((x) => ({ ...x, [k]: v === "" ? undefined : v }));
  const active = Object.entries(f).filter(([k, v]) => v !== undefined && v !== "" && k !== "q").length;

  const info = async (paths: string[], change: Record<string, unknown>) => {
    if (await ask("track_info", { paths, ...change })) {
      list.reload();
      facets.reload();
    }
  };
  /** Right-click: for the selection when the track is part of it, else for the track. */
  const menu = (at: { clientX: number; clientY: number } | HTMLElement, t: Track) => {
    const paths = sel.has(t.path) ? [...sel] : [t.path];
    const one = paths.length === 1;
    openMenu(
      at,
      [
        one && { label: "Play and check cues", icon: Play, go: () => openTrack(t) },
        { label: "Edit tags…", icon: PencilLine, hint: "Enter", go: () => (one ? setEdit([t]) : editAll()) },
        { node: <Stars value={one ? t.rating : 0} label="Rate" onChange={(n) => { closeMenu(); info(paths, { rating: n }); }} /> },
        "-",
        crates.data?.found && !!crates.data.crates.length && { label: "Add to crate", icon: Disc3, disabled: !!task, items: crates.data.crates.map((c) => ({ label: c.name, go: () => runTask("crate_update_tracks", { action: "add", crate: c.file, paths }) })) },
        one && { label: "Find sound-alikes", icon: AudioLines, go: () => { browse({ similar: t.path }); nav("similar"); } },
        one && { label: "Set cues in Auto-Cue", icon: ListStart, go: () => { fillField("auto-cue", t.path); nav("auto-cue"); } },
        { label: "Run Autopilot", icon: WandSparkles, go: () => startAutopilot(paths) },
        "-",
        one && !!t.artist && { label: `More by ${t.artist}`, icon: Search, go: () => browse({ filters: { q: t.artist } }) },
        one && !!t.genre && { label: `More ${t.genre}`, icon: ListFilter, go: () => browse({ filters: { genre: t.genre } }) },
        one && { label: "Show folder", icon: FolderOpen, go: () => openPath(t.path.replace(/[\\/][^\\/]*$/, "")) },
        { label: one ? "Copy file path" : "Copy file paths", icon: Copy, go: () => navigator.clipboard.writeText(paths.join("\n")).catch(() => undefined) },
        "-",
        { label: sel.has(t.path) && one ? "Unselect" : "Select all", icon: CheckSquare, hint: sel.has(t.path) && one ? "X" : "Ctrl A", go: () => (sel.has(t.path) && one ? setSel(new Set()) : selectAll()) },
      ],
      one ? t.title || t.name : `${paths.length} tracks`,
    );
  };
  const num = (k: string, label: string, width = 70) => (
    <input className="input" style={{ width }} inputMode="numeric" placeholder={label} aria-label={label} value={String(f[k] ?? "")} onChange={(e) => set(k, e.target.value.replace(/[^\d.]/g, ""))} />
  );
  const pick = (k: "genre" | "country" | "decade" | "mood" | "label" | "folder" | "version", all: string) =>
    (facets.data?.[k]?.length ?? 0) > (k === "folder" ? 1 : 0) && (
      <select className="input" value={String(f[k] ?? "")} aria-label={all} onChange={(e) => set(k, e.target.value)} data-testid={`filter-${k}`}>
        <option value="">{all}</option>
        {facets.data![k]!.map(([v, n]) => (
          <option key={v} value={v}>
            {v} ({n})
          </option>
        ))}
      </select>
    );
  const key = Array.isArray(f.camelot) ? f.camelot[0] : "";

  return (
    <div className="page wide">
      {shown && <h1 className="sr-only">Tracks</h1>}
      {!shown && <PageHead icon={<Library size={22} />} title="Tracks" sub="Every track in your music folders, with Serato's BPM, key, colours and cues. Click a track to hear it and check its cues." />}
      <NeedScan facets={facets.data} />
      {into && (
        <Callout tone="info" action={<button className="btn sm" onClick={() => { browse({ crate: into.file }); nav("crates"); }} data-testid="into-done">Back to the crate</button>}>
          Select songs and add them to <strong>{into.name}</strong>.
        </Callout>
      )}
      {facets.data?.folders.some((d) => !d.online) && (
        <Callout tone="info">
          Not connected: {facets.data.folders.filter((d) => !d.online).map((d) => d.path).join(", ")}. Its tracks stay listed.
        </Callout>
      )}
      {shown && <Inspector key={shown.path} track={shown} from={from} onClose={() => openTrack(null)} onTags={() => setEdit([shown])} onPlay={play} />}
      {facets.data?.scanned && (
        <div className="card">
          <div className="row">
            <div className="search">
              <Search size={15} />
              <input className="input" placeholder="Search artist, title, album, genre, comment…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search" data-testid="library-search" />
            </div>
            <ScanButton />
          </div>
          <div className="filters">
            {pick("genre", "All genres")}
            {pick("country", "All countries")}
            <select
              className="input"
              value={key}
              aria-label="Key"
              onChange={(e) => set("camelot", e.target.value ? (mixes ? neighbours(e.target.value) : [e.target.value]) : undefined)}
            >
              <option value="">All keys</option>
              {(facets.data.camelot ?? [])
                .slice()
                .sort((a, b) => parseInt(a[0]) - parseInt(b[0]) || a[0].localeCompare(b[0]))
                .map(([k, n]) => (
                  <option key={k} value={k}>
                    {k} ({n})
                  </option>
                ))}
            </select>
            {key && (
              <label className="check-inline">
                <input
                  type="checkbox"
                  checked={mixes}
                  onChange={(e) => {
                    setMixes(e.target.checked);
                    set("camelot", e.target.checked ? neighbours(key) : [key]);
                  }}
                />
                and keys that mix
              </label>
            )}
            {num("bpm_min", "BPM from", 98)}
            {num("bpm_max", "to", 56)}
            {num("energy_min", "Energy from", 116)}
            {(more || f.year_min) && num("year_min", "Year from", 98)}
            {(more || f.rating_min) && num("rating_min", "Stars from", 104)}
            {(more || f.decade) && pick("decade", "All decades")}
            {(more || f.version) && pick("version", "All versions")}
            {(more || f.mood) && pick("mood", "All moods")}
            {(more || f.label) && pick("label", "All labels")}
            {(more || f.folder) && pick("folder", "All folders")}
            {((more && facets.data.kind.length > 1) || f.kind) && (
              <select className="input" value={String(f.kind ?? "")} aria-label="Audio or video" onChange={(e) => set("kind", e.target.value)}>
                <option value="">Audio and video</option>
                <option value="audio">Audio</option>
                <option value="video">Music videos</option>
              </select>
            )}
            <button className="btn ghost sm" aria-expanded={more} onClick={() => setMore(!more)} data-testid="more-filters">
              <ListFilter size={13} /> {more ? "Fewer filters" : "More filters"}
            </button>
            {Array.isArray(f.paths) && <span className="badge accent">{f.paths.length === 1 ? "One track" : `These ${f.paths.length} tracks`}</span>}
            {f.issue && <span className="badge amber">Health: {String(f.issue).replace("_", " ")}</span>}
            <span className="spacer" />
            <ColumnsButton />
            {active > 0 && (
              <button
                className="btn ghost sm"
                onClick={() => {
                  setF({ q });
                  setMixes(false);
                }}
              >
                <X size={13} /> Clear filters
              </button>
            )}
          </div>

          <div className="row wrap select-bar" data-testid="select-bar">
            {sel.size === 0 ? (
              <span className="small muted" data-testid="library-total">
                {total.toLocaleString()} track(s)
              </span>
            ) : (
              <>
                <strong>{sel.size} selected</strong>
                {into && (
                  <button className="btn primary sm" disabled={!!task} onClick={() => runTask("crate_update_tracks", { action: "add", crate: into.file, paths: [...sel] })} data-testid="add-into">
                    <Plus size={13} /> Add to {into.name}
                  </button>
                )}
                <button className="btn sm" onClick={editAll} data-testid="edit-tags">
                  <PencilLine size={13} /> Edit tags
                </button>
                <Stars value={0} label="Rate the selected tracks" onChange={(n) => info([...sel], { rating: n })} />
                <LabelInput known={facets.data.label.map((l) => l[0])} used={[...new Set(chosen.flatMap((t) => t.labels))]} onAdd={(l) => info([...sel], { add_labels: [l] })} onRemove={(l) => info([...sel], { remove_labels: [l] })} />
                {crates.data?.found && (
                  <select
                    className="input sm"
                    value=""
                    aria-label="Add to a Serato crate"
                    disabled={!!task}
                    data-testid="add-to-crate"
                    onChange={(e) => runTask("crate_update_tracks", { action: "add", crate: e.target.value, paths: [...sel] })}
                  >
                    <option value="">Add to crate…</option>
                    {crates.data.crates.map((c) => (
                      <option key={c.file} value={c.file}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                )}
                {sel.size === 1 && (
                  <>
                    <button
                      className="btn sm"
                      onClick={() => {
                        browse({ similar: [...sel][0] });
                        nav("similar");
                      }}
                    >
                      <AudioLines size={13} /> Sound-alikes
                    </button>
                    <button className="btn ghost sm" onClick={() => openPath([...sel][0].replace(/[\\/][^\\/]*$/, ""))}>
                      <FolderOpen size={13} /> Show folder
                    </button>
                  </>
                )}
                <button className="btn ghost sm" onClick={() => setSel(new Set())}>
                  Clear
                </button>
              </>
            )}
          </div>
          {list.error && <Callout tone="error">{list.error}</Callout>}
          {total > 0 ? (
            <TrackList
              list={list}
              selected={sel}
              onSelect={setSel}
              selectAll={selectAll}
              current={current?.path}
              sort={sort[0]}
              desc={sort[1]}
              onSort={(c, desc) => setSort([c, desc ?? (sort[0] === c ? !sort[1] : ["rating", "energy", "year"].includes(c))])}
              onRate={(t, n) => info([t.path], { rating: n })}
              onOpen={openTrack}
              onEdit={(t) => setEdit([t])}
              onMenu={menu}
            />
          ) : (
            list.total === 0 && <Empty icon={<Search size={28} />} title="No tracks match">Change the search or clear the filters.</Empty>
          )}
        </div>
      )}
      {edit && <EditDialog tracks={edit} onClose={() => setEdit(null)} />}
    </div>
  );
}

function LabelInput({ known, used, onAdd, onRemove }: { known: string[]; used: string[]; onAdd: (l: string) => void; onRemove: (l: string) => void }) {
  const [v, setV] = useState("");
  return (
    <span className="row" style={{ gap: 6 }}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (v.trim()) onAdd(v.trim());
          setV("");
        }}
      >
        <input className="input sm" style={{ width: 120 }} list="known-labels" placeholder="Add label…" aria-label="Add label" value={v} onChange={(e) => setV(e.target.value)} data-testid="add-label" />
      </form>
      <datalist id="known-labels">
        {known.map((k) => (
          <option key={k} value={k} />
        ))}
      </datalist>
      {used.slice(0, 5).map((l) => (
        <button key={l} className="badge" style={{ border: 0, cursor: "pointer" }} title="Remove this label" onClick={() => onRemove(l)}>
          <Tag size={11} /> {l} <X size={11} />
        </button>
      ))}
    </span>
  );
}

const EDIT: [keyof Track, string][] = [
  ["artist", "Artist"],
  ["title", "Title"],
  ["album", "Album"],
  ["genre", "Genre"],
  ["year", "Year"],
  ["bpm", "BPM"],
  ["key", "Key"],
  ["comment", "Comment"],
];

export function EditDialog({ tracks, onClose }: { tracks: Track[]; onClose: () => void }) {
  const task = useStore((s) => s.task);
  const same = useMemo(() => Object.fromEntries(EDIT.map(([k]) => [k, tracks.every((t) => t[k] === tracks[0][k]) ? String(tracks[0][k] ?? "") : null])), [tracks]);
  const [v, setV] = useState<Record<string, string>>({});
  const [rename, setRename] = useState(false);
  const changed = Object.keys(v).filter((k) => v[k] !== (same[k] ?? ""));
  const save = () => {
    const values = Object.fromEntries(changed.map((k) => [k, v[k]]));
    runTask("edit_tags", { changes: Object.fromEntries(tracks.map((t) => [t.path, values])), rename });
    onClose();
  };
  return (
    <Modal
      title={tracks.length === 1 ? "Edit tags" : `Edit ${tracks.length} tracks`}
      sub={tracks.length === 1 ? tracks[0].name : "Only the fields you change are written."}
      onClose={onClose}
      foot={
        <>
          <span className="small muted" style={{ marginRight: "auto", alignSelf: "center" }}>
            {tracks.some((t) => KEPT_ASIDE.test(t.name)) ? "MPG, VOB and similar files can't hold tags: CrateMate keeps them, and tells Serato." : "Undo from History. Serato is updated too."}
          </span>
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <button className="btn primary" disabled={!changed.length || !!task} onClick={save} data-testid="save-tags">
            Save
          </button>
        </>
      }
    >
      <div className="edit-grid">
        {EDIT.map(([k, label]) => (
          <Field key={k} label={label}>
            <input className="input" value={v[k] ?? same[k] ?? ""} placeholder={same[k] === null ? "(different values)" : ""} onChange={(e) => setV({ ...v, [k]: e.target.value })} data-testid={`edit-${k}`} />
          </Field>
        ))}
      </div>
      {(changed.includes("artist") || changed.includes("title")) && (
        <Option title="Rename the file to match" help="“Artist - Title (Mix)”. The mix in the file name is kept, so type the title without it." on={rename} onChange={setRename} />
      )}
    </Modal>
  );
}

// ── health ─────────────────────────────────────────────────────────────────

interface Health {
  total: number;
  score: number;
  issues: { id: string; title: string; help: string; count: number }[];
  crates: { name: string; file: string; missing: number }[];
}

interface Doubt {
  path: string;
  file: string;
  field: "genre" | "year";
  now: string;
  options: { value: string; from: string }[];
  why: string;
}

/** Tags the sources can't agree on: pick one, and it stays. */
function CheckTags({ nav }: { nav: Nav }) {
  const task = useStore((s) => s.task);
  const { data } = useEngine<Doubt[]>("doubts", {}, [task?.tid]);
  const [picked, setPicked] = useState<Record<string, string>>({});
  if (!data?.length) return null;
  const id = (d: Doubt) => `${d.field}|${d.path}`;
  const chosen = data.filter((d) => picked[id(d)]);
  const save = (choices: { path: string; field: string; value: string }[]) => {
    setPicked({});
    runTask("settle_tags", { choices });
  };
  return (
    <div className="card" data-testid="check-tags">
      <div className="row">
        <div className="card-title" style={{ margin: 0 }}>
          Check these tags
        </div>
        <span className="badge amber">{data.length.toLocaleString()}</span>
        <span className="spacer" />
        <button className="btn" disabled={!!task || !data.some((d) => d.now)} onClick={() => save(data.filter((d) => d.now).map((d) => ({ path: d.path, field: d.field, value: d.now })))}>
          Keep all as they are
        </button>
        <button className="btn primary" disabled={!!task || !chosen.length} onClick={() => save(chosen.map((d) => ({ path: d.path, field: d.field, value: picked[id(d)] })))} data-testid="check-tags-save">
          <Check size={15} /> Save {chosen.length || ""} {chosen.length === 1 ? "choice" : "choices"}
        </button>
      </div>
      <div className="card-sub">These couldn't be settled for sure. What you pick stays, and a corrected genre is used for the artist's other songs.</div>
      <div className="check-tags">
        {data.slice(0, 200).map((d) => (
          <div className="checklist-item" key={id(d)} data-testid="check-tag">
            <div style={{ flex: 1, minWidth: 0 }}>
              <button
                className="link ellipsis"
                onClick={() => {
                  browse({ filters: { paths: [d.path] } });
                  nav("library");
                }}
              >
                {d.file}
              </button>
              <div className="small muted">{d.why}</div>
            </div>
            <div className="segmented" role="radiogroup" aria-label={`${d.field === "genre" ? "Genre" : "Year"} of ${d.file}`}>
              {[...(d.now ? [{ value: d.now, from: "in the file now" }] : []), ...d.options].map((o, i) => (
                <button key={o.value} role="radio" aria-checked={picked[id(d)] === o.value} title={i || !d.now ? `From ${o.from}` : "In the file now"} className={picked[id(d)] === o.value ? "on" : ""} onClick={() => setPicked((p) => ({ ...p, [id(d)]: p[id(d)] === o.value ? "" : o.value }))}>
                  {o.value}
                  {!i && d.now && <span className="small muted">now</span>}
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

/** What each problem is fixed with. The page it opens shows a preview first. */
const FIX: Record<string, [string, string]> = {
  missing: ["Find them", "crates"],
  no_genre: ["Fix tags", "fix-tags"],
  no_country: ["Fix tags", "fix-tags"],
  no_year: ["Fix tags", "fix-tags"],
  not_tagged: ["Fix tags", "fix-tags"],
  low_bitrate: ["Check quality", "quality"],
  no_cues: ["Auto-Cue", "auto-cue"],
  unreadable: ["Upkeep", "settings/general"],
};
export function FixIssue({ id, nav }: { id: string; nav: Nav }) {
  const task = useStore((s) => s.task);
  if (id === "no_bpm" || id === "no_key")
    return (
      <button className="btn sm" disabled={!!task} onClick={() => crateForSerato(id)} title="Makes a crate of them, to analyse in Serato" data-testid={`fix-${id}`}>
        Crate for Serato
      </button>
    );
  const fix = FIX[id];
  if (!fix) return null;
  return (
    <button
      className="btn sm"
      onClick={() => {
        if (id === "missing") browse({ open: "fix" });
        nav(fix[1]);
      }}
      data-testid={`fix-${id}`}
    >
      {fix[0]}
    </button>
  );
}

/** BPM and key come from Serato: a crate of the songs it hasn't analysed yet. */
export async function crateForSerato(issue: "no_bpm" | "no_key") {
  const paths = await ask<string[]>("library_paths", { filters: { issue } });
  if (paths?.length) runTask("crate_create", { name: `CrateMate checks / Analyse in Serato (${issue === "no_bpm" ? "no BPM" : "no key"}) ${new Date().toLocaleDateString("sv")}`, paths });
}

export function HealthPage({ nav }: { nav: Nav }) {
  const { data } = useEngine<Health>("library_health", {});
  const facets = useEngine<Facets>("library_facets", {});
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const show = (issue: string) => {
    browse({ filters: { issue } });
    nav("library");
  };
  return (
    <div className="page">
      <PageHead icon={<HeartPulse size={22} />} title="Library health" sub="What's missing or broken in your library. Autopilot does names, tags and cues; duplicates and sound quality have their own tools." />
      <NeedScan facets={facets.data} />
      {data && data.total > 0 && (
        <>
          <div className="grid grid-3" style={{ marginBottom: 16 }}>
            <Stat label="Health" value={`${data.score}%`} tone={data.score >= 85 ? "green" : data.score >= 60 ? "amber" : "red"} foot="Files, artist, genre, year and quality" testId="health-score" />
            <Stat label="Tracks" value={data.total.toLocaleString()} foot={`${app?.music_folders.length ?? 1} music folder(s)`} />
            <Stat label="Crates with missing files" value={data.crates.length} tone={data.crates.length ? "amber" : "green"} />
          </div>
          <CheckTags nav={nav} />
          <div className="card">
            <div className="row">
              <div className="card-title" style={{ margin: 0 }}>
                Checks
              </div>
              <span className="spacer" />
              <ScanButton />
              <button className="btn primary" disabled={!!task || !app} onClick={() => app && startAutopilot([app.library_dir])} title="Autopilot on the whole library: names, tags and cue points. One undo takes it all back." data-testid="fix-all">
                <WandSparkles size={15} /> Run Autopilot
              </button>
            </div>
            {data.issues.map((i) => (
              <div className="checklist-item" key={i.id} data-testid={`issue-${i.id}`}>
                <div className={`check ${i.count ? "todo" : "ok"}`}>{i.count ? <AlertTriangle size={13} /> : <CheckCircle2 size={14} />}</div>
                <div style={{ flex: 1 }}>
                  <div style={{ fontWeight: 600 }}>{i.title}</div>
                  {i.count > 0 && i.help && <div className="small muted">{i.help}</div>}
                </div>
                <span className={i.count ? "" : "muted"}>{i.count.toLocaleString()}</span>
                {i.count > 0 && <FixIssue id={i.id} nav={nav} />}
                {i.count > 0 && (
                  <button className="btn sm" onClick={() => show(i.id)}>
                    Show
                  </button>
                )}
              </div>
            ))}
          </div>
          {data.crates.length > 0 && (
            <div className="card">
              <div className="row">
                <div className="card-title" style={{ margin: 0 }}>
                  Serato crates with missing files
                </div>
                <span className="spacer" />
                <button className="btn" onClick={() => { browse({ open: "fix" }); nav("crates"); }} data-testid="health-fix-missing">
                  <HeartPulse size={15} /> Find the songs
                </button>
              </div>
              <div className="card-sub">These crates list files that are no longer there.</div>
              {data.crates.map((c) => (
                <div className="checklist-item" key={c.file}>
                  <div style={{ flex: 1, fontWeight: 600 }}>{c.name}</div>
                  <span className="badge amber">{c.missing} missing</span>
                  <button className="btn ghost sm" onClick={() => { browse({ crate: c.file }); nav("crates"); }}>
                    Open crate <ArrowRight size={13} />
                  </button>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}

// ── music folders (Settings) ───────────────────────────────────────────────

export function MusicFoldersCard() {
  const app = useStore((s) => s.app);
  const [v, setV] = useState("");
  const extra = (app?.music_folders ?? []).slice(1);
  const save = async (folders: string[]) => {
    if (await ask("set_music_folders", { folders })) {
      setV("");
      await refresh();
      toast({ tone: "success", title: "Music folders saved", body: "Scan the library to see the change." });
    }
  };
  return (
    <div className="card" data-testid="music-folders">
      <div className="card-title">More music folders</div>
      <div className="card-sub">Other folders or drives to browse, search and match along with your library. Tracks on a drive that isn't connected stay listed.</div>
      {extra.map((d) => (
        <div className="checklist-item" key={d.path}>
          <span className={`status-dot ${d.online ? "" : "off"}`} title={d.online ? "Connected" : "Not connected"} />
          <span className="mono ellipsis" style={{ flex: 1 }}>
            {d.path}
          </span>
          {!d.online && <span className="badge amber">Not connected</span>}
          <button className="btn ghost sm" onClick={() => save(extra.filter((x) => x.path !== d.path).map((x) => x.path))}>
            Remove
          </button>
        </div>
      ))}
      <div className="row" style={{ marginTop: 12 }}>
        <div style={{ flex: 1 }}>
          <PathField value={v} onChange={setV} placeholder="E:\Music" dialogTitle="Add a music folder" testId="music-folder-input" />
        </div>
        <button className="btn primary" disabled={!v.trim()} onClick={() => save([...extra.map((x) => x.path), v.trim()])} data-testid="music-folder-add">
          <Plus size={15} /> Add
        </button>
      </div>
    </div>
  );
}
