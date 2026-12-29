// Crate Studio: every drive's crates in one tree, the songs of the chosen crate, and
// everything that makes, fills, fixes or rearranges crates. Smart crates live here too.
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowDownUp, AudioLines, ChevronRight, Copy, DatabaseZap, Disc3, Ellipsis, Eraser, Eye, FolderInput, FolderOpen, FolderOutput, HardDrive, HeartPulse, Layers, ListChecks, ListFilter, ListMusic, Loader2, Merge, PencilLine, Plus, RefreshCw, Search, Terminal, Trash2, X } from "lucide-react";
import { Axes, BLANK, Crate, CrateToFolder, describeRules, Drive, FixMissing, FolderToCrates, Organize, PlanTree, Smart, SmartBuilder, Studio, useOutcome } from "./cratedialogs";
import { CrateName, NoSerato, WaitingForSerato } from "./crates";
import { startDrag, Target } from "./drag";
import { EditDialog } from "./library";
import { Entry, openMenu } from "./menu";
import { Nav, PageHead, usePersisted } from "./pages";
import { browse, getState, openPath, runTask, useStore, many } from "./store";
import { SetBuilder } from "./sets";
import { ask, ColumnsButton, Track, TrackList, TrackSource, useEngine } from "./tracks";
import { Callout, Empty } from "./ui";

interface Node {
  key: string;
  name: string;
  label: string;
  crate?: Crate;
  smart?: Smart;
  kids: Node[];
  missing: number;
  order: number;
}
/** The groups of the tree: id, title, and the crate they stand for. */
const GROUPS: [string, string, string][] = [
  ["mine", "My crates", ""],
  ["genres", "Genres by country", "Genres"],
  ["decades", "Decades & years", "Decades"],
  ["energy", "Energy", "Energy"],
  ["bpm", "BPM zones", "BPM"],
  ["mood", "Mood", "Mood"],
  ["ready", "Mix ready", "CrateMate › Mix Ready"],
  ["smart", "Smart crates", "CrateMate › Smart"],
];
const ORDERS = [["harmonic", "Harmonic mix order"], ["flow", "Set flow: key, rising energy"], ["bpm", "BPM"], ["camelot", "Key"], ["energy", "Energy"], ["year", "Year"], ["artist", "Artist"], ["title", "Title"]];

function buildGroups(crates: Crate[], smart: Smart[]) {
  const roots = Object.fromEntries(GROUPS.map(([id]) => [id, [] as Node[]])) as Record<string, Node[]>;
  const all = new Map<string, Node>();
  const place = (name: string): Node => {
    const had = all.get(name.toLowerCase());
    if (had) return had;
    const group = GROUPS.find(([, , root]) => root && name.toLowerCase().startsWith(root.toLowerCase() + " › "));
    const parts = name.split(" › ");
    const top = group ? group[2].split(" › ").length : 0;
    const node: Node = { key: name.toLowerCase(), name, label: parts[parts.length - 1], kids: [], missing: 0, order: Infinity };
    all.set(node.key, node);
    if (parts.length - 1 <= top) roots[group?.[0] ?? "mine"].push(node);
    else place(parts.slice(0, -1).join(" › ")).kids.push(node);
    return node;
  };
  const groupOf = (name: string) => GROUPS.find((g) => g[2].toLowerCase() === name.toLowerCase())?.[0];
  const heads: Record<string, Crate> = {};
  for (const c of crates) {
    const head = groupOf(c.name);
    if (head) heads[head] = c;
    else place(c.name).crate = c;
  }
  for (const s of smart) place(`CrateMate › Smart › ${s.name}`).smart = s;
  const finish = (list: Node[]) => {
    for (const n of list) {
      finish(n.kids);
      n.missing = (n.crate?.missing ?? 0) + n.kids.reduce((a, k) => a + k.missing, 0);
      n.order = Math.min(n.crate?.order ?? Infinity, ...n.kids.map((k) => k.order));
    }
    list.sort((a, b) => (a.order === b.order ? 0 : a.order - b.order) || a.label.localeCompare(b.label, undefined, { numeric: true }));
  };
  Object.values(roots).forEach(finish);
  // "CrateMate" itself is only shown when it holds more than the smart crates.
  roots.mine = roots.mine.filter((n) => n.crate || n.kids.length);
  return { roots, all, heads };
}
const countIn = (n: Node): number => (n.crate || n.smart ? 1 : 0) + n.kids.reduce((a, k) => a + countIn(k), 0);

/** What was open, for coming back from another page. */
let kept = { drive: "", key: "" };

type Dialog = "" | "new" | "rename" | "fix" | "from-folder" | "to-folder" | "organize" | "smart" | "set";

export function CratesPage({ nav }: { nav: Nav }) {
  const task = useStore((s) => s.task);
  const start = useStore((s) => s.browse);
  const { data, setData } = useEngine<Studio>("crates_list_tree", {});
  const smart = useEngine<{ crates: Smart[] }>("smart_crates", {});
  const [drive, setDrive] = useState(kept.drive);
  const [key, setKey] = useState(kept.key);
  const [find, setFind] = useState("");
  const [shut, setShut] = usePersisted<Record<string, boolean>>("cm.crates.open", {});
  const [dialog, setDialog] = useState<Dialog>("");
  const [builder, setBuilder] = useState<Smart>(BLANK);
  const place = data?.drives.find((d) => d.serato === drive) ?? data?.drives[0];
  const crates = useMemo(() => (data?.crates ?? []).filter((c) => c.serato === place?.serato), [data, place?.serato]);
  const { roots, all, heads } = useMemo(() => buildGroups(crates, smart.data?.crates ?? []), [crates, smart.data]);
  const node = all.get(key);
  const head = GROUPS.find(([id]) => `#${id}` === key);
  const crate = node?.crate ?? (head && heads[head[0]]) ?? null;
  const go = (k: string) => {
    kept = { drive: place?.serato ?? "", key: k };
    setKey(k);
  };
  const isOpen = (k: string, byDefault: boolean) => shut[k] ?? byDefault;
  const toggle = (k: string, now: boolean) => setShut({ ...shut, [k]: !now });
  const build = (s: Smart) => {
    setBuilder(s);
    setDialog("smart");
  };

  // Sent here for one crate, or with a smart crate to finish.
  const came = useRef<unknown>(null);
  useEffect(() => {
    if (!data || came.current === start) return;
    came.current = start;
    const c = data.crates.find((x) => x.file === start?.crate);
    if (c) {
      setDrive(c.serato);
      kept = { drive: c.serato, key: c.name.toLowerCase() };
      setKey(kept.key);
    }
    if (start?.smart) build(start.smart as Smart);
    if (start?.open) setDialog(start.open as Dialog);
    if (start?.crate || start?.smart || start?.open) browse({});
  }, [data, start]);
  useEffect(() => {
    // While a task runs, a crate may be on its way to a new name.
    if (!data || getState().task || node || head || !crates.length) return;
    const first = [...roots.mine, ...GROUPS.flatMap(([id]) => roots[id])].find((n) => n.crate) ?? [...all.values()].find((n) => n.crate);
    if (first) setKey(first.key);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, place?.serato]);

  if (data && !data.drives.length)
    return (
      <div className="page">
        <PageHead icon={<Disc3 size={22} />} title="Crate Studio" sub="Build, fix and rearrange your Serato crates." />
        <NoSerato />
      </div>
    );

  const rename = (n: Node, to: string) => {
    if (!n.crate || !to.trim() || to === n.name) return;
    // Its new place in the tree stays selected and in sight.
    go(to.replace(/\s*(?:›|\/)\s*/g, " › ").toLowerCase());
    runTask("crate_rename", { crate: n.crate.file, name: to });
  };
  const remove = (n: Node) => n.crate && runTask("crate_delete", { crate: n.crate.file });

  const crateMenu = (at: { clientX: number; clientY: number } | HTMLElement, n: Node) => {
    go(n.key);
    const c = n.crate;
    const act = (o: Record<string, unknown>) => runTask("crate_update_tracks", { crate: c?.file, ...o });
    const s = n.smart;
    const others = crates.filter((x) => x.file !== c?.file && !x.auto);
    openMenu(
      at,
      [
        !!s && { label: "Edit rules…", icon: ListFilter, go: () => build(s) },
        !!s && { label: "Update now", icon: RefreshCw, disabled: !!task, go: () => runTask("smart_crates", { names: [s.name] }) },
        !!s && { label: "Forget the rules", icon: X, hint: "crate stays", go: async () => (await ask("save_smart_crate", { crate: s, delete: true })) && smart.reload() },
        !!s && "-",
        !!c && !c.auto && { label: "Rename or move…", icon: PencilLine, hint: "F2", disabled: !!task, go: () => setDialog("rename") },
        !!c && !c.auto && { label: "Sort by", icon: ArrowDownUp, disabled: !!task || c.tracks < 2, items: ORDERS.map(([order, label]) => ({ label, go: () => act({ action: "sort", order }) })) },
        !!c && !c.auto && { label: "Merge into", icon: Merge, disabled: !!task || !others.length, items: others.map((x) => ({ label: x.name, go: () => act({ action: "merge", into: x.file }) })) },
        !!c && !c.auto && { label: "Take doubles out", icon: Eraser, disabled: !!task || c.tracks < 2, go: () => act({ action: "dedup" }) },
        !!c && { label: "Copy to a folder…", icon: FolderOutput, go: () => setDialog("to-folder") },
        !!c && { label: "What fits in?", icon: AudioLines, go: () => { browse({ similarCrate: c.file }); nav("similar"); } },
        "-",
        { label: "New crate inside…", icon: Plus, go: () => setDialog("new") },
        !!c && { label: n.kids.length ? "Delete with everything inside" : "Delete crate", icon: Trash2, danger: true, hint: "Del", disabled: !!task, go: () => remove(n) },
      ],
      n.name,
    );
  };

  /** Under the pointer while a crate is dragged: into another one, before or after it. */
  const crateTarget = (n: Node) => (el: HTMLElement, _x: number, y: number): Target | null => {
    const row = el.closest<HTMLElement>("[data-crate]");
    const parent = n.name.split(" › ").slice(0, -1).join(" › ");
    if (!row) {
      const top = el.closest<HTMLElement>("[data-root]");
      return top && parent ? { el: top, how: "in", drop: () => rename(n, n.label) } : null;
    }
    const t = all.get(row.dataset.crate!);
    if (!t || t === n || t.crate?.auto || t.smart || t.name.toLowerCase().startsWith(n.name.toLowerCase() + " › ")) return null;
    const r = row.getBoundingClientRect();
    const at = (y - r.top) / r.height;
    const siblings = t.name.split(" › ").slice(0, -1).join(" › ") === parent;
    if (place?.orderable && siblings && t.crate && (at < 0.28 || at > 0.72)) {
      const list = parent ? (all.get(parent.toLowerCase())?.kids ?? []) : roots.mine;
      const next = list.filter((x) => x !== n && x.crate);
      const before = at < 0.28 ? t : next[next.indexOf(t) + 1];
      return { el: row, how: at < 0.28 ? "before" : "after", drop: () => runTask("crate_place", { crate: n.crate!.file, before: before?.crate?.file ?? "" }) };
    }
    return t.name === parent ? null : { el: row, how: "in", drop: () => (setShut({ ...shut, [t.key]: true }), rename(n, `${t.name} › ${n.label}`)) };
  };

  const q = find.trim().toLowerCase();
  const fits = (n: Node): boolean => !q || n.label.toLowerCase().includes(q) || n.kids.some(fits);
  const line = (n: Node, depth: number, group: string): React.ReactNode => {
    if (!fits(n)) return null;
    const open = !!n.kids.length && (q ? true : isOpen(n.key, group === "mine" && depth < 2));
    return (
      <div key={n.key} role="none">
        <div role="none" className={`crate-line ${n.key === key ? "active" : ""}`} data-crate={n.key} style={{ paddingLeft: 4 + depth * 14 }}>
          {n.kids.length ? (
            <button className={`twist ${open ? "open" : ""}`} tabIndex={-1} aria-hidden title={open ? "Close" : "Open"} onClick={() => toggle(n.key, open)}>
              <ChevronRight size={13} />
            </button>
          ) : (
            <i className="twist" />
          )}
          <button
            className="crate-row"
            role="treeitem"
            aria-selected={n.key === key}
            aria-expanded={n.kids.length ? open : undefined}
            aria-level={depth + 2}
            title={n.name}
            onClick={() => go(n.key)}
            onDoubleClick={() => (n.smart ? build(n.smart) : n.crate && !n.crate.auto && setDialog("rename"))}
            onContextMenu={(e) => {
              e.preventDefault();
              crateMenu(e, n);
            }}
            onPointerDown={(e) => n.crate && !n.crate.auto && !task && startDrag(e, n.label, crateTarget(n))}
          >
            <span className="ellipsis">{n.label}</span>
            <Missing own={n.crate?.missing ?? 0} inside={open ? 0 : n.missing} />
            <span className="muted small">{n.crate ? n.crate.tracks : n.smart ? "–" : ""}</span>
          </button>
        </div>
        {open && <div role="group">{n.kids.map((k) => line(k, depth + 1, group))}</div>}
      </div>
    );
  };
  const keys = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const rows = [...e.currentTarget.querySelectorAll<HTMLElement>(".crate-row, .crate-group")];
    const now = rows.indexOf(document.activeElement as HTMLElement);
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (step) {
      const to = rows[now + step];
      to?.focus();
      if (to?.classList.contains("crate-row")) to.click();
    } else if (!node) return;
    else if (e.key === "ArrowRight" && node.kids.length) toggle(node.key, false);
    else if (e.key === "ArrowLeft" && node.kids.length) toggle(node.key, true);
    else if (e.key === "F2" && node.crate && !node.crate.auto) setDialog("rename");
    else if (e.key === "Delete" && !task) remove(node);
    else return;
    e.preventDefault();
  };

  return (
    <div className="page wide studio">
      <PageHead icon={<Disc3 size={22} />} title="Crate Studio" sub="Everything is backed up first and can be undone." />
      <WaitingForSerato />
      {data && data.waiting.length > 0 && <Callout tone="info">Waiting until Serato DJ is closed: {data.waiting.join(", ")}.</Callout>}
      {data && <Drives data={data} at={place} onPick={(d) => (setDrive(d.serato), setKey(""), (kept = { drive: d.serato, key: "" }))} />}

      <div className="row wrap studio-bar">
        <button className={`btn ${place?.missing ? "primary" : ""}`} onClick={() => setDialog("fix")} title="Looks for the files your crates lost, and links them again" data-testid="open-fix">
          <HeartPulse size={15} /> Scan & fix missing songs
        </button>
        <button className="btn" onClick={() => build(BLANK)} title="A crate that fills itself by rules" data-testid="open-smart">
          <ListFilter size={15} /> New smart crate
        </button>
        <button className="btn" onClick={() => setDialog("set")} title="An order to play from a crate, by key, tempo and energy" data-testid="open-set">
          <ListMusic size={15} /> Build a set
        </button>
        <button className="btn" onClick={() => setDialog("organize")} title="Crates by genre, country, decade and more, filled from your tags" data-testid="open-organize">
          <Layers size={15} /> Organize library
        </button>
        <button
          className="btn"
          aria-haspopup="menu"
          onClick={(e) =>
            openMenu(e.currentTarget, [
              { label: "Folder → crates…", icon: FolderInput, hint: "one crate per folder", go: () => setDialog("from-folder") },
              { label: "Crate → folder…", icon: FolderOutput, hint: "copies for a USB stick", go: () => setDialog("to-folder") },
              { label: "Update smart crates", icon: RefreshCw, disabled: !!task, go: () => runTask("smart_crates") },
            ], "More")
          }
          data-testid="studio-more"
        >
          <Ellipsis size={15} /> More
        </button>
      </div>
      <CommandBar examples={data?.examples ?? []} />

      <div className="crate-cols">
        <div className="card">
          <div className="row" style={{ marginBottom: 10 }}>
            <input className="input" data-search placeholder="Find a crate…" aria-label="Find a crate" value={find} onChange={(e) => setFind(e.target.value)} />
            <button className="btn icon" title="New crate" aria-label="New crate" onClick={() => setDialog("new")} data-testid="crate-new">
              <Plus size={16} />
            </button>
          </div>
          <div className="crate-list" role="tree" aria-label="Crates" onKeyDown={keys} data-scroll data-testid="crate-list">
            {GROUPS.map(([id, title]) => {
              const list = roots[id];
              const n = list.reduce((a, x) => a + countIn(x), 0);
              if (q && !list.some(fits)) return null;
              const open = q ? true : isOpen(`#${id}`, id === "mine" || id === "smart");
              const missing = list.reduce((a, x) => a + x.missing, 0);
              return (
                <div key={id} role="none" data-testid={`group-${id}`}>
                  <button
                    className="crate-group"
                    role="treeitem"
                    aria-level={1}
                    aria-selected={key === `#${id}`}
                    aria-expanded={open}
                    data-root={id === "mine" ? "1" : undefined}
                    onClick={() => (toggle(`#${id}`, open), heads[id] && go(`#${id}`))}
                    onContextMenu={(e) => {
                      e.preventDefault();
                      const items: Entry[] =
                        id === "mine"
                          ? [{ label: "New crate…", icon: Plus, go: () => (go(""), setDialog("new")) }]
                          : id === "smart"
                            ? [
                                { label: "New smart crate…", icon: ListFilter, go: () => build(BLANK) },
                                { label: "Update all now", icon: RefreshCw, disabled: !!task || !n, go: () => runTask("smart_crates") },
                              ]
                            : [{ label: "Organize library…", icon: Layers, go: () => setDialog("organize") }];
                      openMenu(e, items, title);
                    }}
                  >
                    <ChevronRight size={13} className={`twist ${open ? "open" : ""}`} />
                    <span className="ellipsis">{title}</span>
                    <Missing own={0} inside={open ? 0 : missing} />
                    <span className="muted small">{n || ""}</span>
                  </button>
                  {open && list.length > 0 && <div role="group">{list.map((x) => line(x, 0, id))}</div>}
                  {open && data && !n && (
                    <div role="group" className="small muted crate-none">
                      {id === "mine" ? (
                        <span role="treeitem" aria-level={2} aria-selected={false}>
                          No crates yet.
                        </span>
                      ) : (
                        <button className="link" role="treeitem" aria-level={2} aria-selected={false} onClick={() => (id === "smart" ? build(BLANK) : setDialog("organize"))}>
                          {id === "smart" ? "Make a crate that fills itself" : "Make these crates"}
                        </button>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
        <div className="card" style={{ marginTop: 0, minWidth: 0 }}>
          {crate ? (
            <CrateTracks key={crate.file} crate={crate} crates={crates} smart={node?.smart} nav={nav} dialog={setDialog} build={build} all={all} onDelete={() => runTask("crate_delete", { crate: crate.file })} />
          ) : node?.smart ? (
            <SmartHead s={node.smart} build={build} />
          ) : (
            <Empty icon={<Disc3 size={30} />} title={node ? node.label : "Choose a crate"}>
              {node && "It holds no songs itself, only the crates inside it."}
            </Empty>
          )}
        </div>
      </div>

      {(dialog === "new" || (dialog === "rename" && node)) && (
        <CrateName
          start={dialog === "rename" ? node!.name : node && !node.crate?.auto && !node.smart ? `${node.name} › ` : ""}
          title={dialog === "new" ? "New crate" : "Rename or move crate"}
          onClose={() => setDialog("")}
          onSave={(to) => {
            if (dialog === "rename") return rename(node!, to);
            go(to.replace(/\s*(?:›|\/)\s*/g, " › ").trim().toLowerCase());
            runTask("crate_create", { name: to, into: crate?.file });
          }}
        />
      )}
      {dialog === "fix" && data && <FixMissing studio={data} crate={crate} onClose={() => setDialog("")} />}
      {dialog === "from-folder" && <FolderToCrates crate={crate?.auto ? null : crate} onClose={() => setDialog("")} />}
      {dialog === "to-folder" && <CrateToFolder crates={crates} crate={crate} onClose={() => setDialog("")} />}
      {dialog === "set" && (
        <SetBuilder
          crates={crates}
          crate={crate}
          onClose={() => setDialog("")}
          onSaved={(n) => {
            setDialog("");
            go(n.replace(/\s*(?:›|\/)\s*/g, " › ").toLowerCase());
          }}
        />
      )}
      {dialog === "organize" && data && <Organize axes={data.axes} onAxes={(axes: Axes) => setData({ ...data, axes })} nav={nav} onClose={() => setDialog("")} />}
      {dialog === "smart" && (
        <SmartBuilder
          start={builder}
          onClose={() => setDialog("")}
          onSaved={(n) => {
            setDialog("");
            setShut({ ...shut, "#smart": true });
            go(`cratemate › smart › ${n.toLowerCase()}`);
          }}
        />
      )}
      <datalist id="f2c-parents">
        {crates.filter((c) => !c.auto).map((c) => (
          <option key={c.file} value={c.name} />
        ))}
      </datalist>
    </div>
  );
}

/** How many of a crate's own songs are missing; a dot when only crates inside it miss some. */
function Missing({ own, inside }: { own: number; inside: number }) {
  if (own) return <span className="badge red" title={`${many(own, "song")} missing`}>{own}</span>;
  return inside ? <span className="miss-dot" role="img" aria-label="Missing songs inside" title="Songs are missing in a crate inside" /> : null;
}

// ── drives ──────────────────────────────────────────────────────────────────

function Drives({ data, at, onPick }: { data: Studio; at?: Drive; onPick: (d: Drive) => void }) {
  const task = useStore((s) => s.task);
  const count = (d: Drive) => data.crates.filter((c) => c.serato === d.serato).length;
  const behind = data.drives.reduce((a, d) => a + d.db.unlisted + d.db.stale, 0);
  return (
    <div className="drives" role="radiogroup" aria-label="Drive" data-testid="drives">
      {data.drives.map((d) => {
        const out = d.db.unlisted + d.db.stale;
        const bad = d.missing + d.damaged + out;
        return (
          <button key={d.serato} role="radio" aria-checked={d === at} className={`drive ${d === at ? "on" : ""}`} title={d.serato} onClick={() => onPick(d)} data-testid="drive">
            <HardDrive size={18} color={bad ? "var(--amber)" : "var(--green)"} />
            <span>
              <strong>{d.drive}</strong>
              <small>
                {count(d)} crates · {d.tracks.toLocaleString()} songs
              </small>
            </span>
            <span className="drive-health">
              {d.missing > 0 ? <span className="badge red">{d.missing} missing</span> : <span className="badge green">All found</span>}
              {!d.db.exists ? <span className="badge">No library file yet</span> : out > 0 ? <span className="badge amber" title={`${d.db.unlisted} not listed, ${d.db.stale} wrongly marked as missing`}>Library: {out} behind</span> : <span className="badge green">Library in sync</span>}
              {d.damaged > 0 && <span className="badge red">{d.damaged} damaged</span>}
            </span>
          </button>
        );
      })}
      {behind > 0 && (
        <button className="btn" disabled={!!task} onClick={() => runTask("crates_sync")} title="Lists every crate song in Serato's own library and clears wrong “missing” marks" data-testid="crates-sync">
          <DatabaseZap size={15} /> Update Serato's library
        </button>
      )}
      {data.running && <span className="small muted">Serato DJ is open: changes wait until it closes.</span>}
    </div>
  );
}

// ── a sentence that rearranges crates ───────────────────────────────────────

function CommandBar({ examples }: { examples: string[] }) {
  const task = useStore((s) => s.task);
  const [text, setText] = useState("");
  const [gone, setGone] = useState(0);
  const { run, data, preview, error } = useOutcome("crate_reorganize_command", "crate_tree_plan");
  const said = String(run?.options.command ?? "");
  const show = run && run.tid !== gone && said === text.trim();
  const look = () => text.trim() && runTask("crate_reorganize_command", { command: text.trim(), dry_run: true });
  const busy = task?.name === "crate_reorganize_command";
  return (
    <div className="card command" data-testid="command">
      <div className="row">
        <Terminal size={16} color="var(--muted)" style={{ flex: "none" }} />
        <input className="input" placeholder={examples[0] ? `Say what to do: ${examples[0]}` : "Say what to do with your crates"} aria-label="Crate command" value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && !task && look()} data-testid="command-text" />
        <button className="btn ghost sm" aria-haspopup="menu" onClick={(e) => openMenu(e.currentTarget, examples.map((x) => ({ label: x, go: () => setText(x) })), "Examples")}>
          Examples
        </button>
        <button className="btn" disabled={!text.trim() || !!task} onClick={look} data-testid="command-preview">
          {busy ? <Loader2 size={15} className="spin" /> : <Eye size={15} />} Preview
        </button>
      </div>
      {show && error && <div style={{ marginTop: 10 }}><Callout tone="error">{error}</Callout></div>}
      {show && data && run.status !== "running" && (
        <div style={{ marginTop: 12 }}>
          <ol className="steps">
            {data.steps.map((s: string) => (
              <li key={s}>{s}</li>
            ))}
          </ol>
          <PlanTree rows={data.rows} max={300} />
          {data.left_out > 0 && <div className="small muted">{many(data.left_out, "song")} without a value for this yet. Left where they are.</div>}
          <div className="row" style={{ marginTop: 12 }}>
            {data.by === "gemini" && <span className="badge amber">Check this before you apply</span>}
            <span className="spacer" />
            {preview ? (
              <>
                <button className="btn" onClick={() => setGone(run.tid)}>
                  Drop it
                </button>
                <button className="btn primary" disabled={!!task || !data.changed} onClick={() => runTask("crate_reorganize_command", { command: said, plan: data.plan })} data-testid="command-apply">
                  Apply to {many(data.changed, "crate")}
                </button>
              </>
            ) : (
              <button className="btn" onClick={() => (setGone(run.tid), setText(""))}>
                Done
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

// ── the songs of a crate ────────────────────────────────────────────────────

function SmartHead({ s, build }: { s: Smart; build: (s: Smart) => void }) {
  const task = useStore((x) => x.task);
  return (
    <div className="smart-head">
      <ListFilter size={15} />
      <span className="small" style={{ flex: 1 }}>
        {describeRules(s)}
      </span>
      <button className="btn sm" onClick={() => build(s)} data-testid="smart-edit">
        <ListFilter size={13} /> Edit rules
      </button>
      <button className="btn sm" disabled={!!task} onClick={() => runTask("smart_crates", { names: [s.name] })} data-testid="smart-refresh">
        <RefreshCw size={13} /> Update now
      </button>
    </div>
  );
}

function CrateTracks({ crate, crates, smart, nav, dialog, build, all, onDelete }: { crate: Crate; crates: Crate[]; smart?: Smart; nav: Nav; dialog: (d: Dialog) => void; build: (s: Smart) => void; all: Map<string, Node>; onDelete: () => void }) {
  const task = useStore((s) => s.task);
  const got = useEngine<Track[]>("crate_get_tracks", { file: crate.file });
  const [rows, setRows] = useState<Track[]>([]);
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [current, setCurrent] = useState<string>();
  const [edit, setEdit] = useState<Track[] | null>(null);
  const [ready, setReady] = useState<{ total: number; ready: number; problems: { id: string; title: string; paths: string[] }[] } | null>(null);
  const [checking, setChecking] = useState(false);
  const check = async () => {
    setChecking(true);
    setReady(await ask("check_crate", { file: crate.file }));
    setChecking(false);
  };
  useEffect(() => setRows(got.data ?? []), [got.data]);
  useEffect(() => {
    const there = new Set(rows.map((t) => t.path));
    if ([...sel].some((p) => !there.has(p))) setSel(new Set([...sel].filter((p) => there.has(p))));
  }, [rows, sel]);
  const own = !crate.auto;
  const others = crates.filter((c) => c.file !== crate.file && !c.auto);
  const gone = rows.filter((t) => t.exists === false).length;
  const act = (o: Record<string, unknown>) => runTask("crate_update_tracks", { crate: crate.file, ...o });
  const chosen = (t: Track) => (sel.has(t.path) ? rows.filter((x) => sel.has(x.path)).map((x) => x.path) : [t.path]);
  const list: TrackSource = useMemo(() => ({ total: got.data ? rows.length : null, row: (i) => rows[i], show: () => undefined, key: crate.file }), [rows, got.data, crate.file]);

  /** The new order shows at once; the crate is written behind it. */
  const arrange = (paths: string[], to: number) => {
    const move = new Set(paths);
    const before = rows.slice(0, to).filter((t) => !move.has(t.path));
    const after = rows.slice(to).filter((t) => !move.has(t.path));
    const next = [...before, ...rows.filter((t) => move.has(t.path)), ...after];
    if (next.every((t, i) => t === rows[i])) return;
    setRows(next);
    act({ action: "arrange", paths: next.map((t) => t.path) });
  };
  const drag = (e: React.PointerEvent, t: Track) => {
    if (task) return;
    const paths = chosen(t);
    startDrag(
      e,
      paths.length === 1 ? t.title || t.name : `${paths.length} songs`,
      (el, _x, y) => {
        const row = el.closest<HTMLElement>(".vt-line");
        if (row && own) {
          const i = Number(row.dataset.index);
          const r = row.getBoundingClientRect();
          const low = y > r.top + r.height / 2;
          return { el: row, how: low ? "after" : "before", drop: () => arrange(paths, i + (low ? 1 : 0)) };
        }
        const line = el.closest<HTMLElement>("[data-crate]");
        const c = line && all.get(line.dataset.crate!)?.crate;
        if (!line || !c || c.auto || c.file === crate.file) return null;
        return { el: line, how: "in", drop: (shift) => act({ action: shift && own ? "move" : "copy", into: c.file, paths }) };
      },
      own ? "Onto a crate: copy, with Shift: move" : "Onto a crate: copy",
    );
  };
  const menu = (at: { clientX: number; clientY: number } | HTMLElement, t: Track) => {
    const paths = chosen(t);
    const one = paths.length === 1;
    const into = (action: string) => others.map((c) => ({ label: c.name, go: () => act({ action, into: c.file, paths }) }));
    openMenu(
      at,
      [
        one && { label: "Play and check cues", icon: Search, go: () => { browse({ filters: { paths }, play: t.path }); nav("library"); } },
        one && { label: "Edit tags…", icon: PencilLine, hint: "Enter", go: () => setEdit([t]) },
        one && { label: "Find sound-alikes", icon: AudioLines, go: () => { browse({ similar: t.path }); nav("similar"); } },
        one && { label: "Show folder", icon: FolderOpen, go: () => openPath(t.path.replace(/[\\/][^\\/]*$/, "")) },
        "-",
        others.length > 0 && { label: "Copy to crate", icon: Copy, disabled: !!task, items: into("copy") },
        own && others.length > 0 && { label: "Move to crate", icon: Disc3, disabled: !!task, items: into("move") },
        own && { label: "Take out of this crate", icon: X, hint: "Del", disabled: !!task, go: () => act({ action: "remove", paths }) },
      ],
      one ? t.title || t.name : `${paths.length} songs`,
    );
  };
  return (
    <>
      <div className="card-title ellipsis" title={crate.name} data-testid="crate-title">
        {crate.name}
      </div>
      {smart && <SmartHead s={smart} build={build} />}
      {crate.auto === "axis" && (
        <div className="smart-head">
          <ListFilter size={15} />
          <span className="small" style={{ flex: 1 }}>
            CrateMate fills this crate from your tags and keeps it up to date.
          </span>
          <button className="btn sm" onClick={() => dialog("organize")}>
            <Layers size={13} /> Organize library
          </button>
        </div>
      )}
      <div className="row wrap" style={{ margin: "10px 0 12px" }}>
        {own && (
          <>
            <button className="btn sm" onClick={() => { browse({ into: { file: crate.file, name: crate.name } }); nav("library"); }} data-testid="crate-add">
              <Plus size={13} /> Add songs
            </button>
            <select className="input sm" value="" aria-label="Sort crate" disabled={!!task || rows.length < 2} onChange={(e) => act({ action: "sort", order: e.target.value })} data-testid="crate-sort">
              <option value="">Sort by…</option>
              {ORDERS.map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
            <select className="input sm" value="" aria-label="Merge into" disabled={!!task || !others.length} onChange={(e) => act({ action: "merge", into: e.target.value })} data-testid="crate-merge">
              <option value="">Merge into…</option>
              {others.map((c) => (
                <option key={c.file} value={c.file}>
                  {c.name}
                </option>
              ))}
            </select>
            <button className="btn sm" disabled={!!task} onClick={() => dialog("rename")} data-testid="crate-rename">
              <PencilLine size={13} /> Rename or move
            </button>
            {gone > 0 && (
              <button className="btn sm" disabled={!!task} title="“Scan & fix missing songs” may still find them" onClick={() => act({ action: "clean" })}>
                <Eraser size={13} /> Take out {gone} missing
              </button>
            )}
            {sel.size > 0 && (
              <button className="btn sm" disabled={!!task} onClick={() => act({ action: "remove", paths: [...sel] })} data-testid="crate-remove">
                <X size={13} /> Take {sel.size} out
              </button>
            )}
          </>
        )}
        <span className="spacer" />
        <button className="btn sm" disabled={!rows.length || checking} onClick={check} title="Missing files, songs without BPM, key or cues, and low quality" data-testid="crate-check">
          {checking ? <Loader2 size={13} className="spin" /> : <ListChecks size={13} />} Ready to play?
        </button>
        <ColumnsButton />
        <button className="btn ghost sm" disabled={!!task} onClick={onDelete} data-testid="crate-delete">
          <Trash2 size={13} /> Delete crate
        </button>
      </div>
      {got.error && <Callout tone="error">{got.error}</Callout>}
      {ready && (
        <div className="group" style={{ marginBottom: 12 }} data-testid="crate-ready">
          <div className="row">
            <strong>{ready.ready === ready.total ? `All ${ready.total} songs are ready to play.` : `${ready.ready} of ${ready.total} songs are ready to play.`}</strong>
            <span className="spacer" />
            <button className="btn ghost sm icon" aria-label="Close the check" onClick={() => setReady(null)}>
              <X size={13} />
            </button>
          </div>
          {ready.problems.map((p) => (
            <div className="checklist-item" key={p.id}>
              <div style={{ flex: 1 }}>{p.title}</div>
              <span className="badge amber">{p.paths.length}</span>
              <button className="btn ghost sm" onClick={() => setSel(new Set(p.paths))}>
                Select
              </button>
            </div>
          ))}
        </div>
      )}
      {rows.length > 0 ? (
        <TrackList
          list={list}
          numbered
          selected={sel}
          onSelect={setSel}
          selectAll={() => setSel(new Set(rows.map((t) => t.path)))}
          current={current}
          onOpen={(t, at) => {
            if (at === undefined) return setCurrent(t.path);
            browse({ filters: { paths: [t.path] }, play: t.path, at });
            nav("library");
          }}
          onEdit={(t) => t.exists !== false && setEdit([t])}
          onMenu={menu}
          onDrag={drag}
          onRemove={own && !task ? (t) => act({ action: "remove", paths: chosen(t) }) : undefined}
          onMove={own && !task ? (t, by) => { const i = rows.indexOf(t); arrange([t.path], by < 0 ? i - 1 : i + 2); } : undefined}
        />
      ) : (
        got.data && (
          <Empty icon={<Disc3 size={28} />} title="This crate is empty">
            {own ? "“Add songs” opens your library, or drag songs here from another crate." : "Nothing in your library fits it yet."}
          </Empty>
        )
      )}
      {edit && <EditDialog tracks={edit} onClose={() => setEdit(null)} />}
    </>
  );
}
