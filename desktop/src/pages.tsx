import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  Check,
  CheckCircle2,
  Eye,
  FolderOpen,
  History as HistoryIcon,
  KeyRound,
  Loader2,
  Monitor,
  Moon,
  Search,
  Sun,
  Music2,
  Play,
  RotateCcw,
  ShieldCheck,
  Trash2,
  Undo2,
} from "lucide-react";
import { RunResults } from "./results";
import { AppState, DjayLink, SearchSettings, browse, formatBytes, formatSeconds, KeyName, openPath, openUrl, refresh, Run, runKey, runTask, setKey, setLibrary, setLookAfter, startAutopilot, useStore, many } from "./store";
import { Need, ToolDef } from "./tools";
import { getTheme, setTheme, ThemeChoice } from "./theme";
import { checkForUpdates, getAutoUpdate, installUpdate, setAutoUpdate, updatesSupported, useUpdate } from "./updater";
import { SectionColorsCard } from "./autocue";
import { askFirst } from "./ask";
import { DropHere, StageUndo } from "./autopilot";
import { FixIssue, MusicFoldersCard } from "./library";
import { pageById } from "./nav";
import { GenresPage } from "./genres";
import { ReportButton, SeratoTest } from "./support";
import { ask, useEngine } from "./tracks";
import { isTauri, pickFiles, pickFolder } from "./engine";
import { Callout, Empty, Option, PathField, Stat } from "./ui";

export type Nav = (page: string) => void;

const NEED_TEXT: Record<Need, string> = {
  ffmpeg: "FFmpeg",
  library: "a library folder",
};

function missing(needs: Need[] | undefined, app: AppState | null): Need[] {
  if (!needs || !app) return [];
  return needs.filter((n) => {
    if (n === "ffmpeg") return !app.ffmpeg;
    if (n === "library") return !app.library_exists || app.track_count === 0;
    return false;
  });
}

function listJoin(items: string[]) {
  return items.length <= 1 ? items.join("") : items.slice(0, -1).join(", ") + " and " + items[items.length - 1];
}

export function usePersisted<T>(key: string, initial: T): [T, (v: T) => void] {
  const [v, setV] = useState<T>(() => {
    try {
      const raw = localStorage.getItem(key);
      return raw ? (JSON.parse(raw) as T) : initial;
    } catch {
      return initial;
    }
  });
  return [
    v,
    (nv: T) => {
      setV(nv);
      try {
        localStorage.setItem(key, JSON.stringify(nv));
      } catch {
        /* ignore */
      }
    },
  ];
}

export function PageHead({ icon, title, sub }: { icon: React.ReactNode; title: string; sub: string }) {
  return (
    <div className="page-head">
      <div className="page-icon">{icon}</div>
      <div>
        <h1 className="page-title">{title}</h1>
        <p className="page-sub">{sub}</p>
      </div>
    </div>
  );
}

// ── tool page ───────────────────────────────────────────────────────────────

/** djay Pro's library: where it is, and the switch that keeps the cues in step. */
function DjayCard() {
  const { data, reload } = useEngine<DjayLink>("djay", {});
  if (!data) return null;
  const set = (change: Partial<DjayLink>) => ask("djay", change).then(reload);
  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="card-title">djay Pro's library</div>
      {data.path ? (
        <p className="mono small" style={{ marginTop: 0 }} data-testid="djay-path">{data.path}</p>
      ) : (
        <Callout>CrateMate didn't find it. Choose the folder “djay” in your Music folder.</Callout>
      )}
      <button className="btn sm" style={{ marginBottom: 12 }} onClick={async () => { const f = await pickFolder("The folder “djay” in your Music folder"); if (f) set({ path: f }); }} data-testid="djay-choose">
        <FolderOpen size={14} /> Choose the folder…
      </button>
      <Option title="Copy new cues by itself" help="While CrateMate is open and Serato is closed: when djay's library changes, only the songs that changed there. What you undo or change in Serato afterwards stays that way." on={data.auto} disabled={!data.path} onChange={(auto) => set({ auto })} />
    </div>
  );
}

interface Checked {
  file: string;
  cues: { slot: number; name: string; color: string; sec: number }[];
  loops: { slot: number }[];
  notes: string[];
}

/** What Serato will find in one file: read from the file itself. */
function CheckFile() {
  const [path, setPath] = useState("");
  const [got, setGot] = useState<Checked | null>(null);
  const look = async (file: string) => file.trim() && setGot(await ask<Checked>("check_cues", { path: file.trim() }));
  return (
    <div className="card" style={{ marginTop: 16 }} data-testid="check-file">
      <div className="card-title">Can't see the cues in Serato?</div>
      <div className="card-sub">Choose a song to see which cues are really in its file.</div>
      <div className="path-field">
        <input className="input mono" aria-label="Song to check" placeholder="C:\Users\you\Music\Song.mp3" value={path} onChange={(e) => setPath(e.target.value)} onKeyDown={(e) => e.key === "Enter" && look(path)} data-testid="check-file-path" />
        {isTauri && (
          <button className="btn" onClick={async () => { const f = (await pickFiles("Song to check"))?.[0]; if (f) { setPath(f); look(f); } }}>
            <FolderOpen size={15} /> Browse…
          </button>
        )}
        <button className="btn" disabled={!path.trim()} onClick={() => look(path)} data-testid="check-file-go">
          <Search size={15} /> Check this file
        </button>
      </div>
      {got && (
        <div style={{ marginTop: 12 }} data-testid="check-file-result">
          <strong>{got.file}</strong>: {many(got.cues.length, "cue")}, {many(got.loops.length, "loop")}
          <div className="small" style={{ marginTop: 6 }}>
            {got.cues.map((c) => (
              <span key={c.slot} style={{ marginRight: 12, display: "inline-block" }}>
                <i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 4, background: c.color, marginRight: 4 }} />
                {c.slot}. {c.name || "Cue"} <span className="muted">{Math.floor(c.sec / 60)}:{String(Math.floor(c.sec % 60)).padStart(2, "0")}</span>
              </span>
            ))}
          </div>
          {got.notes.map((n) => <p key={n} className="small muted" style={{ marginBottom: 0 }}>{n}</p>)}
        </div>
      )}
    </div>
  );
}

export function ToolPage({ tool, nav }: { tool: ToolDef; nav: Nav }) {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const progress = useStore((s) => s.progress);
  const runs = useStore((s) => s.runs);
  const [folder, setFolder] = usePersisted<string>(`cm.${tool.id}.folder`, "");
  const [opts, setOpts] = usePersisted<Record<string, boolean>>(`cm.${tool.id}.opts`, {});

  const drop = useStore((s) => s.drop);
  useEffect(() => {
    if (drop && drop.page === tool.id) setFolder(drop.value);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [drop?.seq]);

  const blockers = missing(tool.needs, app);
  const busy = !!task;
  const mine = task?.name === tool.task;
  const needFolder = tool.folder && !tool.folder.optional && !folder.trim();

  const run: Run | undefined = useMemo(() => {
    const a = runs[runKey(tool.task)];
    const b = runs[runKey(tool.task, { dry_run: true })];
    if (!a) return b;
    if (!b) return a;
    return a.startedAt > b.startedAt ? a : b;
  }, [runs, tool.task]);

  const resultsRef = useRef<HTMLDivElement>(null);
  const runningTid = run?.status === "running" ? run.tid : null;
  useEffect(() => {
    if (runningTid) resultsRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [runningTid]);

  const free = useEngine<{ free: number }>("disk_free", tool.space ? {} : null, [run?.status]).data?.free;
  const start = async (dry: boolean) => {
    // A preview of just now has shown it all; without one, say what is about to happen.
    const seen = run?.options.dry_run && run.status === "done";
    if (!dry && tool.ask && !seen && !(await askFirst({
      title: `${tool.title}: your whole library?`,
      yes: tool.action,
      body: (
        <>
          <p style={{ marginTop: 0 }}>{(app?.track_count ?? 0).toLocaleString()} songs in <span className="mono">{app?.library_dir}</span>.</p>
          <p style={{ marginBottom: 0 }}>{tool.ask} You can undo it from History.</p>
        </>
      ),
    }))) return;
    const options: Record<string, unknown> = { dry_run: dry };
    for (const o of tool.options ?? []) {
      options[o.key] = !!(opts[o.key] ?? o.default) && missing(o.needs, app).length === 0;
    }
    if (tool.folder) {
      const f = folder.trim();
      if (tool.folder.option === "paths") options.paths = f ? [f] : [];
      else options.folder = f;
    }
    runTask(tool.task, options);
  };

  const Icon = tool.icon;
  return (
    <div className="page">
      <PageHead icon={<Icon size={22} />} title={tool.title} sub={tool.description} />

      {blockers.length > 0 && (
        <Callout
          action={
            blockers.includes("library") ? (
              <button className="btn sm" onClick={() => nav("dashboard")}>
                Add music
              </button>
            ) : (
              <button className="btn sm" onClick={() => nav("settings/about")}>
                Open settings
              </button>
            )
          }
        >
          {blockers.includes("library") ? (
            <>Your library is empty. Add some music first.</>
          ) : (
            <>
              This needs {listJoin(blockers.map((b) => NEED_TEXT[b]))}. {blockers.includes("ffmpeg") && app?.ffmpeg_hint}
            </>
          )}
        </Callout>
      )}

      {tool.id === "djay" && <DjayCard />}

      <div className="cols">
        <div className="card">
          {tool.folder && (
            <div style={{ marginBottom: tool.options?.length ? 18 : 6 }}>
              <label className="field-label">{tool.folder.label}</label>
              <div className={`dropzone ${folder ? "has-value" : ""}`} data-drop={tool.id} data-drop-label={tool.title} data-drop-files={tool.folder.option === "paths" || undefined}>
                <PathField
                  value={folder}
                  onChange={setFolder}
                  placeholder={tool.folder.placeholder}
                  dialogTitle={tool.folder.label}
                  testId={`${tool.id}-folder`}
                />
                <div className="field-help">{tool.folder.help} You can also drop a folder right here.</div>
              </div>
            </div>
          )}

          {tool.options?.map((o) => {
            const miss = missing(o.needs, app);
            return (
              <Option
                key={o.key}
                title={o.title}
                help={o.help}
                on={!!(opts[o.key] ?? o.default) && miss.length === 0}
                disabled={miss.length > 0}
                onChange={(v) => setOpts({ ...opts, [o.key]: v })}
                badge={
                  miss.length > 0 ? (
                    <button className="badge amber" style={{ border: 0, cursor: "pointer" }} onClick={() => nav("settings/about")}>
                      Needs {miss.map((m) => NEED_TEXT[m]).join(", ")}
                    </button>
                  ) : undefined
                }
              />
            );
          })}

          {!tool.folder && !tool.options?.length && (
            <p className="muted" style={{ marginTop: 0 }}>
              Runs on your whole library: <span className="mono">{app?.library_dir}</span>
            </p>
          )}

          <div className="row" style={{ marginTop: 18 }}>
            {tool.preview && (
              <button className="btn lg" disabled={busy || blockers.length > 0 || !!needFolder} onClick={() => start(true)} data-testid="preview">
                <Eye size={16} /> Preview
              </button>
            )}
            <button className="btn primary lg" disabled={busy || blockers.length > 0 || !!needFolder} onClick={() => start(false)} data-testid="run">
              {mine ? <Loader2 size={16} className="spin" /> : <Play size={16} />}
              {tool.action}
            </button>
            {busy && !mine && <span className="small muted">Waiting for “{task?.title}” to finish…</span>}
          </div>
          {tool.preview && <div className="field-help">Preview shows exactly what would change without touching any files.</div>}
          {tool.space && !!free && <div className="field-help" data-testid="disk-free">{formatBytes(free)} free on your library's drive.</div>}
        </div>

        <div className="card how">
          <div className="card-title">How it works</div>
          <ol className="steps">
            {tool.steps.map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ol>
          {tool.safety && (
            <div className="row small" style={{ marginTop: 10, color: "var(--green)", alignItems: "flex-start" }}>
              <ShieldCheck size={16} style={{ flex: "none", marginTop: 1 }} />
              <span>{tool.safety}</span>
            </div>
          )}
        </div>
      </div>

      <div className="card" style={{ marginTop: 16, scrollMarginTop: 12 }} data-testid="results" ref={resultsRef}>
        <div className="row" style={{ marginBottom: 14 }}>
          <div className="card-title" style={{ margin: 0 }}>
            Results
          </div>
          {run && (
            <>
              <span className={`badge ${run.options.dry_run ? "accent" : ""}`}>{run.options.dry_run ? "Preview" : "Applied"}</span>
              <RunStatus run={run} />
            </>
          )}
        </div>
        {mine && progress && (
          <div style={{ marginBottom: 16 }}>
            <div className="row small" style={{ marginBottom: 6 }}>
              <span className="ellipsis">{progress.message}</span>
              <span className="spacer" />
              <span className="muted">
                {progress.current}/{progress.total} {progress.eta && `· ${progress.eta}`}
              </span>
            </div>
            <div className="progress">
              <div className="progress-fill" style={{ width: `${(progress.current / Math.max(1, progress.total)) * 100}%` }} />
            </div>
          </div>
        )}
        {run ? (
          <RunResults run={run} />
        ) : (
          <Empty icon={<Icon size={30} />} title="Nothing here yet">
            {tool.preview ? "Run a preview first." : `Press “${tool.action}” to start.`}
          </Empty>
        )}
      </div>
      {tool.id === "djay" && <CheckFile />}
      {tool.id === "djay" && <SeratoTest />}
    </div>
  );
}

export function RunStatus({ run }: { run: Run }) {
  if (run.status === "running")
    return (
      <span className="badge accent">
        <Loader2 size={12} className="spin" /> Running
      </span>
    );
  if (run.status === "done") return <span className="badge green">Finished in {formatSeconds(run.seconds ?? 0)}</span>;
  if (run.status === "cancelled") return <span className="badge amber">Cancelled</span>;
  return <span className="badge red">Error</span>;
}

// ── dashboard ───────────────────────────────────────────────────────────────

export function Dashboard({ nav }: { nav: Nav }) {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const recent = app?.history.slice(0, 5) ?? [];
  const keys = app?.keys;

  const checklist: { ok: boolean; title: string; help: string; go: string; action: string }[] = [
    { ok: !!app?.library_exists, title: "Library folder", help: app?.library_dir ?? "", go: "settings/general", action: "Choose" },
    { ok: (app?.track_count ?? 0) > 0, title: "Your first songs", help: "Drop a folder of downloads above.", go: "autopilot", action: "Autopilot" },
    { ok: !!keys?.GEMINI_API_KEY.set, title: "Google key", help: "Finds more genres, moods and years. Free.", go: "settings/online", action: "Add key" },
    { ok: !!app?.ffmpeg, title: "FFmpeg", help: "Reads the sound: cues, quality and conversion.", go: "settings/about", action: "Details" },
  ];
  const health = useEngine<{ total: number; issues: { id: string; title: string; count: number }[] }>("library_health", {}).data;
  const todo = (health?.issues ?? []).filter((i) => i.count > 0 && i.id !== "not_tagged").slice(0, 6);
  const doneCount = checklist.filter((c) => c.ok).length;

  return (
    <div className="page">
      <h1 className="sr-only">Home</h1>
      {app && app.track_count === 0 && <FirstSteps nav={nav} />}
      <DropHere />
      <div className="grid grid-3" style={{ margin: "16px 0" }}>
        <Stat label="Songs in library" value={app ? app.track_count.toLocaleString() : "…"} tone="accent" go={() => nav("library")} testId="stat-tracks" icon={<Music2 size={14} />} />
        <Stat label="In the trash" value={app ? formatBytes(app.trash.bytes) : "…"} foot={app ? `${many(app.trash.files, "file")} you can still get back` : ""} go={() => nav("history")} icon={<Trash2 size={14} />} />
        <Stat label="Undo steps" value={app ? app.history.length : "…"} foot={app?.history[0] ? `Last: ${app.history[0].operation}` : "Nothing to undo"} go={() => nav("history")} icon={<Undo2 size={14} />} />
      </div>

      <div className="cols">
        <div className="card">
          <div className="row">
            <div className="card-title" style={{ margin: 0 }}>
              Worth a look
            </div>
            <span className="spacer" />
            <button className="btn ghost sm" onClick={() => nav("health")}>
              Library health <ArrowRight size={13} />
            </button>
            {todo.length > 0 && (
              <button className="btn primary sm" disabled={!!task || !app} onClick={() => app && startAutopilot([app.library_dir])} title="Autopilot on the whole library: names, tags and cue points. One undo takes it all back." data-testid="home-fix-all">
                Run Autopilot
              </button>
            )}
          </div>
          {!health ? (
            <p className="small muted">Checked after your library was scanned.</p>
          ) : todo.length || app?.doubts ? (
            [...(app?.doubts ? [{ id: "doubts", title: "Tags to check", count: app.doubts }] : []), ...todo].map((i) => (
              <div className="checklist-item" key={i.id}>
                <span className="todo-count">{i.count.toLocaleString()}</span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 600 }}>{i.title}</div>
                </div>
                <FixIssue id={i.id} nav={nav} />
                <button
                  className="btn ghost sm"
                  onClick={() => {
                    if (i.id === "doubts") return nav("health");
                    browse({ filters: { issue: i.id } });
                    nav("library");
                  }}
                >
                  Show
                </button>
              </div>
            ))
          ) : (
            <p className="small muted">{health.total ? "Nothing is missing. Your library is in good shape." : app?.track_count ? "Scan your library once (Library → Songs) to see what is missing." : "Your library is empty. Drop some music to start."}</p>
          )}
        </div>
        <div>
          <div className="card">
            <div className="card-title">Recent activity</div>
            {task && (
              <div className="checklist-item">
                <div className="check todo"><Loader2 size={13} className="spin" /></div>
                <div style={{ flex: 1, fontWeight: 600 }}>{task.title}</div>
                <span className="small muted">Running</span>
              </div>
            )}
            {!recent.length && !task && <div className="small muted">Nothing yet. What CrateMate changes is listed here and can be undone.</div>}
            {recent.map((h) => (
              <div key={h.id} className="checklist-item">
                <div className="check ok"><CheckCircle2 size={14} /></div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 600 }} className="ellipsis">{h.operation}</div>
                  <div className="small muted">{many(h.count, "change")} · {h.timestamp}</div>
                </div>
              </div>
            ))}
            {recent.length > 0 && (
              <button className="btn ghost sm" style={{ marginTop: 8 }} onClick={() => nav("history")}>
                All of it, and undo <ArrowRight size={13} />
              </button>
            )}
          </div>
          {doneCount < checklist.length && (
          <div className="card">
            <div className="row">
              <div className="card-title" style={{ margin: 0 }}>
                Setup
              </div>
              <span className="spacer" />
              <span className={`badge ${doneCount === checklist.length ? "green" : ""}`}>
                {doneCount}/{checklist.length}
              </span>
            </div>
            <div style={{ marginTop: 8 }}>
              {checklist.map((c) => (
                <div className="checklist-item" key={c.title}>
                  <div className={`check ${c.ok ? "ok" : "todo"}`}>{c.ok ? <Check size={14} /> : <span style={{ width: 6, height: 6, borderRadius: 9, background: "currentColor" }} />}</div>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ fontWeight: 600 }}>{c.title}</div>
                    <div className="small muted ellipsis" title={c.help}>
                      {c.help}
                    </div>
                  </div>
                  {!c.ok && (
                    <button className="btn sm" onClick={() => nav(c.go)}>
                      {c.action}
                    </button>
                  )}
                </div>
              ))}
            </div>
          </div>
          )}
        </div>
      </div>
    </div>
  );
}

/** The first time: three things, in order. */
function FirstSteps({ nav }: { nav: Nav }) {
  const app = useStore((s) => s.app)!;
  const [lib, setLib] = useState(app.library_dir);
  return (
    <div className="card" style={{ marginBottom: 16 }} data-testid="first-steps">
      <div className="card-title">Welcome. Three steps and you're set.</div>
      <ol className="steps">
        <li>
          <div style={{ flex: 1 }}>
            <strong>Where is your music?</strong> <span className="muted">Choose the folder your DJ music is in. Nothing in it changes until you say so.</span>
            <div className="row" style={{ marginTop: 8 }}>
              <div style={{ flex: 1 }}>
                <PathField value={lib} onChange={setLib} placeholder="C:\Users\you\Music\DJ" dialogTitle="Choose your music folder" testId="first-library" />
              </div>
              <button className="btn primary" disabled={!lib.trim() || (lib === app.library_dir && app.library_exists)} onClick={() => setLibrary(lib.trim())}>
                Use this folder
              </button>
            </div>
          </div>
        </li>
        <li>
          <div style={{ flex: 1 }}>
            <strong>Add a Google key</strong> <span className="muted">(optional). Finds more genres and years. YouTube works without one.</span>{" "}
            {app.keys.GEMINI_API_KEY.set ? <span className="badge green">Done</span> : <button className="btn sm" onClick={() => nav("settings/online")}>Add key</button>}
          </div>
        </li>
        <li>
          <span>
            <strong>Drop a few new songs below.</strong> <span className="muted">Autopilot names, tags and cues them, and one click takes it all back.</span>
          </span>
        </li>
      </ol>
    </div>
  );
}

// ── history & trash ─────────────────────────────────────────────────────────

export function HistoryPage() {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const runs = useStore((s) => s.runs);
  useEffect(() => {
    refresh();
  }, []);
  const lastUndo = runs["undo"];
  const left = useEngine<Record<string, number>>("history_left", {}, [app?.history.length]).data ?? {};
  const forget = async (h: AppState["history"][number]) => {
    if (await askFirst({ title: `Forget “${h.operation}”?`, yes: "Forget it", danger: true, body: "It leaves the list and can't be undone any more. Your files stay as they are now." })) {
      await ask("forget_step", { step: h.id });
      refresh();
    }
  };
  return (
    <div className="page">
      <PageHead
        icon={<HistoryIcon size={22} />}
        title="History & trash"
        sub="Every change is listed here. Undo any one of them; what you did since stays."
      />
      <div className="cols">
        <div className="card">
          <div className="row" style={{ marginBottom: 12 }}>
            <div className="card-title" style={{ margin: 0 }}>
              Undo history
            </div>
            <span className="spacer" />
            <button className="btn primary" disabled={!app?.history.length || !!task} onClick={() => runTask("undo")} data-testid="undo">
              <RotateCcw size={15} /> Undo latest
            </button>
          </div>
          {!app?.history.length ? (
            <Empty icon={<HistoryIcon size={30} />} title="Nothing to undo">
              Imports, tag fixes, renames, removals and conversions appear here.
            </Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Operation</th>
                    <th>When</th>
                    <th style={{ textAlign: "right" }}>Changes</th>
                    <th><span className="sr-only">Undo</span></th>
                  </tr>
                </thead>
                <tbody data-testid="history-rows">
                  {app.history.map((h, i) => (
                    <tr key={h.id}>
                      <td>
                        <span style={{ fontWeight: 600 }}>{h.operation}</span> {i === 0 && <span className="badge accent">Latest</span>}
                        <StageUndo step={h} />
                        {!!h.failed && <div className="small" style={{ color: "var(--amber)" }}>{many(h.failed, "change")} not undone. Close programs that use the files, then try again.</div>}
                        {!h.failed && left[h.id] > 0 && <div className="small muted" data-testid="history-left">{left[h.id]} of {h.count} can't be put back: the files aren't there now.</div>}
                      </td>
                      <td className="muted">{h.timestamp}</td>
                      <td className="num">{h.count}</td>
                      <td style={{ textAlign: "right" }}>
                        <button className="btn sm" disabled={!!task} onClick={() => runTask("undo", { step: h.id })} aria-label={`Undo ${h.operation}`} data-testid="undo-step">
                          <RotateCcw size={13} /> {h.failed ? "Try again" : "Undo"}
                        </button>
                        {(!!h.failed || left[h.id] >= h.count) && (
                          <button className="btn ghost sm" disabled={!!task} onClick={() => forget(h)} data-testid="forget-step">
                            Forget
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {lastUndo?.status === "done" && <div className="small muted" style={{ marginTop: 10 }}>Last undo finished in {formatSeconds(lastUndo.seconds ?? 0)}.</div>}
        </div>

        <div className="card">
          <div className="card-title">
            <Trash2 size={16} /> CrateMate trash
          </div>
          <div className="card-sub">Duplicates, cleaned-up downloads and converted FLACs end up here.</div>
          <div className="grid grid-2" style={{ marginBottom: 16 }}>
            <Stat label="Files" value={app?.trash.files ?? "…"} />
            <Stat label="Size" value={app ? formatBytes(app.trash.bytes) : "…"} tone="amber" />
          </div>
          <div className="row wrap">
            <button className="btn danger" disabled={!app?.trash.files || !!task} onClick={() => runTask("empty_trash")} data-testid="empty-trash">
              <Trash2 size={15} /> Empty trash
            </button>
            <button className="btn" disabled={!app?.trash.files || !!task} onClick={() => runTask("empty_trash", { older_than: 30 })} data-testid="empty-old-trash">
              Only older than 30 days
            </button>
            <button className="btn" onClick={() => app && openPath(app.library_dir + (app.library_dir.includes("\\") ? "\\" : "/") + ".cratemate-trash")} disabled={!app?.trash.files}>
              <FolderOpen size={15} /> Open
            </button>
          </div>
          <div className="field-help">Emptying is permanent: undo can no longer bring those files back.</div>
        </div>
      </div>
    </div>
  );
}

// ── settings ────────────────────────────────────────────────────────────────

const KEYS: { name: KeyName; label: string; help: string; url: string }[] = [
  { name: "GEMINI_API_KEY", label: "Google key", help: "Google calls it a Gemini API key. It's free, and stays on this PC.", url: "https://aistudio.google.com/apikey" },
];

function KeyRow({ k, state }: { k: (typeof KEYS)[number]; state?: { set: boolean; masked: string; builtin?: boolean } }) {
  const [value, setValue] = useState("");
  const [saving, setSaving] = useState(false);
  const save = async (v: string) => {
    setSaving(true);
    try {
      if (await setKey(k.name, v)) setValue("");
    } finally {
      setSaving(false);
    }
  };
  return (
    <div className="option" data-testid={`key-${k.name}`}>
      <div className="option-text">
        <div className="option-title">
          {k.label}
          {state?.builtin ? (
            <span className="badge green" title="Came with this private copy of CrateMate">
              Built in
            </span>
          ) : state?.set ? (
            <span className="badge green">Saved · {state.masked}</span>
          ) : (
            <span className="badge">Not set</span>
          )}
        </div>
        <div className="option-help">
          {k.help}{" "}
          <a
            href={k.url}
            onClick={(e) => {
              e.preventDefault();
              openUrl(k.url);
            }}
            style={{ color: "var(--accent-hover)" }}
          >
            Get one
          </a>
        </div>
        <div className="row" style={{ marginTop: 10 }}>
          <input
            className="input mono"
            type="password"
            autoComplete="off"
            placeholder={state?.builtin ? "Optional: paste your own to use it instead" : state?.set ? "Paste a new value to replace it" : "Paste key here"}
            value={value}
            aria-label={k.label}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && value.trim() && save(value)}
          />
          <button className="btn primary" disabled={!value.trim() || saving} onClick={() => save(value)}>
            Save
          </button>
          {state?.set && !state.builtin && (
            <button className="btn ghost" disabled={saving} onClick={() => save("")} title="Forget this key">
              Remove
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export function SettingsPage({ tab }: { tab: string }) {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const upkeep = useStore((s) => s.runs[runKey("look_after", { dry_run: true })]);
  const def = pageById(`settings/${tab}`)!;
  const [lib, setLib] = useState(app?.library_dir ?? "");
  useEffect(() => {
    if (app) setLib(app.library_dir);
  }, [app?.library_dir]);
  if (tab === "genres")
    return (
      <div className="page">
        <GenresPage />
      </div>
    );
  return (
    <div className="page">
      <PageHead icon={<def.icon size={22} />} title={def.title} sub={def.short} />

      {tab === "general" && (
        <>
      <div className="card">
        <div className="card-title">Library folder</div>
        <div className="card-sub">Imported music is organized here. Point this at your existing DJ library to use the library tools on it.</div>
        <PathField value={lib} onChange={setLib} placeholder="C:\Users\you\Music\DJ_Library" dialogTitle="Choose your library folder" testId="library-input" />
        <div className="row" style={{ marginTop: 12 }}>
          <button className="btn primary" disabled={!lib.trim() || lib === app?.library_dir} onClick={() => setLibrary(lib.trim())} data-testid="library-save">
            Use this folder
          </button>
          <button className="btn" onClick={() => app && openPath(app.library_dir, true)}>
            <FolderOpen size={15} /> Open in Explorer
          </button>
          <span className="spacer" />
          {app && <span className="small muted">{app.track_count.toLocaleString()} songs</span>}
        </div>
      </div>

      <MusicFoldersCard />
        <div className="card">
          <div className="card-title">Upkeep</div>
          <Option
            title="Fix problems by itself"
            help="When nothing else runs and Serato is closed: fills in missing genres and years, asks again where Google's limit was reached and finds songs your crates lost. A damaged file is replaced by a repaired copy only when nearly all of it still plays, and the original waits in the trash. Tags that are already there are never changed. Undo from History."
            on={!!app?.look_after}
            onChange={setLookAfter}
          />
          <div className="row" style={{ marginTop: 10 }}>
            <button className="btn" disabled={!!task} onClick={() => runTask("look_after", { dry_run: true })} data-testid="look-after-preview">
              Preview
            </button>
            <span className="small muted">Shows what it would fix now. Nothing is changed.</span>
          </div>
          {upkeep && (
            <div style={{ marginTop: 14 }} data-testid="upkeep-results">
              {upkeep.status === "running" ? <span className="small muted">Looking…</span> : <RunResults run={upkeep} />}
            </div>
          )}
        </div>
        <div className="card">
          <div className="card-title">Appearance</div>
          <div className="card-sub">“System” follows your Windows light/dark setting.</div>
          <ThemePicker />
        </div>
        </>
      )}
      {tab === "online" && (
        <>
          <div className="card">
            <div className="card-title">
              <KeyRound size={16} /> Looking up tags
            </div>
            <div className="card-sub">Song names and tags are sent to Google to look them up. Your music never leaves this PC. YouTube is checked first and needs no key.</div>
            {KEYS.map((k) => (
              <KeyRow key={k.name} k={k} state={app?.keys[k.name]} />
            ))}
          </div>
          <SearchCard />
        </>
      )}
      {tab === "cues" && <SectionColorsCard />}
      {tab === "about" && (
        <div className="grid grid-2">
        <div className="card" style={{ marginTop: 0 }}>
          <div className="card-title">CrateMate</div>
          <div className="small muted" style={{ marginBottom: 12 }}>
            CrateMate {app?.version ?? ""}
          </div>
          {updatesSupported && <UpdatesPanel />}
          <div className="row wrap">
            <button className="btn" onClick={() => app && openPath(app.config_dir, true)}>
              <FolderOpen size={15} /> Open settings folder
            </button>
            <button className="btn ghost" onClick={() => openUrl("https://github.com/DeeJayKyle/Crate-Master")}>
              Project page <ArrowRight size={14} />
            </button>
            <ReportButton />
          </div>
        </div>
        <div className="card" style={{ marginTop: 0 }} data-testid="privacy">
          <div className="card-title">What leaves this PC</div>
          <div className="small muted">
            Song names and tags are sent to YouTube and Google (Gemini and Google Search) to look them up. Your music never leaves this PC. Cues, sections and loudness are worked out here.
          </div>
        </div>
        <div className="card" style={{ marginTop: 0 }}>
          <div className="card-title">Audio tools</div>
          <div className="checklist-item">
            <div className={`check ${app?.ffmpeg ? "ok" : "todo"}`}>{app?.ffmpeg ? <Check size={14} /> : "!"}</div>
            <div style={{ flex: 1 }}>
              <div style={{ fontWeight: 600 }}>FFmpeg</div>
              <div className="small muted">{app?.ffmpeg ? "Ready." : app?.ffmpeg_hint}</div>
            </div>
          </div>
        </div>
        </div>
      )}
    </div>
  );
}

const SEARCH_MODES: [SearchSettings["mode"], string, string][] = [
  ["ultra_fast", "Rarely", "Quickest. Only searches for songs it knows next to nothing about."],
  ["balanced", "Sometimes", "Searches when it isn't quite sure. Right for most libraries."],
  ["strict", "Often", "Slower, and best for rare and regional music."],
];

/** When a Google search is worth its time. */
function SearchCard() {
  const s = useStore((x) => x.app?.search);
  if (!s) return null;
  const now = SEARCH_MODES.find(([m]) => m === s.mode);
  return (
    <div className="card" data-testid="search-mode">
      <div className="card-title">
        <Search size={16} /> How hard should CrateMate look?
      </div>
      <div className="card-sub">When the first answer isn't sure enough, the song is searched on Google.</div>
      <div className="segmented" role="radiogroup" aria-label="How hard should CrateMate look?">
        {SEARCH_MODES.map(([mode, label]) => (
          <button key={mode} role="radio" aria-checked={s.mode === mode} className={s.mode === mode ? "on" : ""} disabled={s.locked} onClick={async () => (await ask("set_search", { mode })) && refresh()} data-testid={`search-${mode}`}>
            {label} ({s.modes[mode].toFixed(2)})
          </button>
        ))}
      </div>
      <div className="field-help">
        {s.locked ? `CRATEMATE_SEARCH_THRESHOLD in the .env file decides: ${s.threshold.toFixed(2)}.` : now ? now[2] : `Your own limit: ${s.threshold.toFixed(2)}.`}
      </div>
    </div>
  );
}

function ThemePicker() {
  const [theme, set] = useState<ThemeChoice>(getTheme);
  const opts: [ThemeChoice, string, React.ReactNode][] = [
    ["system", "System", <Monitor size={14} key="m" />],
    ["dark", "Dark", <Moon size={14} key="d" />],
    ["light", "Light", <Sun size={14} key="l" />],
  ];
  return (
    <div className="segmented" role="radiogroup" aria-label="Theme">
      {opts.map(([v, label, icon]) => (
        <button
          key={v}
          role="radio"
          aria-checked={theme === v}
          className={theme === v ? "on" : ""}
          data-testid={`theme-${v}`}
          onClick={() => {
            setTheme(v);
            set(v);
          }}
        >
          {icon} {label}
        </button>
      ))}
    </div>
  );
}

function UpdatesPanel() {
  const u = useUpdate();
  const [auto, setAuto] = useState(getAutoUpdate);
  const busy = u.status === "checking" || u.status === "downloading" || u.status === "installing";
  const status =
    u.status === "checking"
      ? "Checking…"
      : u.status === "available"
        ? `Version ${u.version} is available.`
        : u.status === "downloading"
          ? "Downloading the update…"
          : u.status === "installing"
            ? "Installing…"
            : u.status === "uptodate"
              ? "You have the latest version."
              : u.status === "error"
                ? "Couldn't check for updates."
                : "";
  return (
    <div style={{ marginBottom: 14 }}>
      <div className="row wrap" style={{ marginBottom: 8 }}>
        {u.status === "available" ? (
          <button className="btn primary" onClick={installUpdate}>
            Install {u.version} & restart
          </button>
        ) : (
          <button className="btn" disabled={busy} onClick={() => checkForUpdates(true)} data-testid="check-updates">
            {u.status === "checking" ? <Loader2 size={15} className="spin" /> : <RotateCcw size={15} />} Check for updates
          </button>
        )}
        <span className="small muted">{status}</span>
      </div>
      <Option
        title="Check for updates automatically"
        help="When a new version is out, CrateMate offers to install it. Nothing installs without your OK."
        on={auto}
        onChange={(v) => {
          setAuto(v);
          setAutoUpdate(v);
        }}
      />
    </div>
  );
}
