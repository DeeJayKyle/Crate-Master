import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  AudioLines,
  Check,
  CheckCircle2,
  Eye,
  FolderOpen,
  History as HistoryIcon,
  KeyRound,
  Loader2,
  Monitor,
  Moon,
  Zap,
  PiggyBank,
  Gauge,
  Sun,
  Music2,
  Tags,
  Play,
  RotateCcw,
  ShieldCheck,
  Trash2,
  Undo2,
} from "lucide-react";
import { RunResults } from "./results";
import { AppState, browse, formatBytes, formatSeconds, KeyName, openPath, openUrl, refresh, Run, runKey, runTask, setGoogleMode, setKey, setLibrary, setTagSourcesDisabled, TrackSenseMode, useStore } from "./store";
import { Need, ToolDef } from "./tools";
import { getTheme, setTheme, ThemeChoice } from "./theme";
import { checkForUpdates, getAutoUpdate, installUpdate, setAutoUpdate, updatesSupported, useUpdate } from "./updater";
import { SectionColorsCard } from "./autocue";
import { DropHere } from "./autopilot";
import { pageOfTask, pageById } from "./nav";
import { GenresPage } from "./genres";
import { ISSUE_TOOL, MusicFoldersCard } from "./library";
import { ask, useEngine } from "./tracks";
import { Callout, Empty, Option, PathField, Stat } from "./ui";

export type Nav = (page: string) => void;

const NEED_TEXT: Record<Need, string> = {
  ffmpeg: "FFmpeg",
  gemini: "a Gemini API key",
  numpy: "the numpy audio library",
  library: "a library folder",
};

function missing(needs: Need[] | undefined, app: AppState | null): Need[] {
  if (!needs || !app) return [];
  return needs.filter((n) => {
    if (n === "ffmpeg") return !app.ffmpeg;
    if (n === "gemini") return !app.keys.GEMINI_API_KEY.set;
    if (n === "numpy") return !app.numpy;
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

  const start = (dry: boolean) => {
    const options: Record<string, unknown> = { dry_run: dry };
    for (const o of tool.options ?? []) {
      options[o.key] = !!opts[o.key] && missing(o.needs, app).length === 0;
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
              <button className="btn sm" onClick={() => nav("import")}>
                Import music
              </button>
            ) : (
              <button className="btn sm" onClick={() => nav(blockers.includes("gemini") ? "settings/tags" : "settings/about")}>
                Open settings
              </button>
            )
          }
        >
          {blockers.includes("library") ? (
            <>Your library is empty — import some music first.</>
          ) : (
            <>
              This needs {listJoin(blockers.map((b) => NEED_TEXT[b]))}. {blockers.includes("ffmpeg") && app?.ffmpeg_hint}
            </>
          )}
        </Callout>
      )}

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
                on={!!opts[o.key] && miss.length === 0}
                disabled={miss.length > 0}
                onChange={(v) => setOpts({ ...opts, [o.key]: v })}
                badge={
                  miss.length > 0 ? (
                    <button className="badge amber" style={{ border: 0, cursor: "pointer" }} onClick={() => nav(miss.includes("gemini") ? "settings/tags" : "settings/about")}>
                      Needs {miss.map((m) => (m === "gemini" ? "Gemini key" : NEED_TEXT[m])).join(", ")}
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
        </div>

        <div className="card">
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
          <Empty icon={<Icon size={30} />} title="No results yet">
            {tool.preview ? "Start with Preview to see what would change." : `Press “${tool.action}” to start.`}
          </Empty>
        )}
      </div>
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
  const runs = useStore((s) => s.runs);
  const recent = Object.values(runs)
    .sort((a, b) => b.startedAt - a.startedAt)
    .slice(0, 5);
  const keys = app?.keys;
  const active = app ? TAG_SOURCES.filter((s) => sourceReady(app, s) && !app.tag_sources.disabled.includes(s.name)) : [];
  const sources = active.length;
  const missing = app ? TAG_SOURCES.filter((s) => !sourceReady(app, s)).map((s) => s.name).join(" & ") : "";

  const checklist: { ok: boolean; title: string; help: string; go: string; action: string }[] = [
    { ok: !!app?.library_exists, title: "Library folder", help: app?.library_dir ?? "", go: "settings/library", action: "Choose" },
    { ok: (app?.track_count ?? 0) > 0, title: "Import your first tracks", help: "Bring in a folder of downloads.", go: "import", action: "Import" },
    { ok: !!keys?.GEMINI_API_KEY.set, title: "Gemini key", help: "Google Search (AI) tags, AI name fixing, batch rename and genre tagging.", go: "settings/tags", action: "Add key" },
    { ok: !!app?.ffmpeg, title: "FFmpeg", help: "FLAC conversion and fake-bitrate detection.", go: "settings/about", action: "Details" },
  ];
  const health = useEngine<{ total: number; issues: { id: string; title: string; count: number }[] }>("library_health", {}).data;
  const todo = (health?.issues ?? []).filter((i) => i.count > 0).slice(0, 6);
  const doneCount = checklist.filter((c) => c.ok).length;

  return (
    <div className="page">
      <DropHere />
      <div className="grid grid-4" style={{ margin: "16px 0" }}>
        <Stat label="Tracks in library" value={app ? app.track_count.toLocaleString() : "…"} tone="accent" go={() => nav("library")} testId="stat-tracks" icon={<Music2 size={14} />} />
        <Stat label="In the trash" value={app ? formatBytes(app.trash.bytes) : "…"} foot={app ? `${app.trash.files} file(s) — restorable` : ""} go={() => nav("history")} icon={<Trash2 size={14} />} />
        <Stat label="Undo steps" value={app ? app.history.length : "…"} foot={app?.history[0] ? `Last: ${app.history[0].operation}` : "Nothing to undo"} go={() => nav("history")} icon={<Undo2 size={14} />} />
        <Stat label="Tag sources" value={`${sources}/${TAG_SOURCES.length}`} foot={missing ? `Add keys for ${missing} in Settings` : active.map((s) => s.short).join(" · ")} go={() => nav("settings/tags")} icon={<KeyRound size={14} />} />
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
          </div>
          {!health ? (
            <p className="small muted">Checked after your library was scanned.</p>
          ) : todo.length ? (
            todo.map((i) => (
              <div className="checklist-item" key={i.id}>
                <span className="todo-count">{i.count.toLocaleString()}</span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 600 }}>{i.title}</div>
                </div>
                <button
                  className="btn ghost sm"
                  onClick={() => {
                    browse({ filters: { issue: i.id } });
                    nav("library");
                  }}
                >
                  Show
                </button>
                {ISSUE_TOOL[i.id] && (
                  <button className="btn sm" onClick={() => nav(ISSUE_TOOL[i.id][0])}>
                    {ISSUE_TOOL[i.id][1]}
                  </button>
                )}
              </div>
            ))
          ) : (
            <p className="small muted">{health.total ? "Nothing is missing. Your library is in good shape." : "Your library is empty. Drop some music to start."}</p>
          )}
        </div>
        <div>
          <div className="card">
            <div className="card-title">Recent activity</div>
            {recent.length === 0 ? (
              <div className="small muted">Nothing yet this session.</div>
            ) : (
              recent.map((r) => (
                <div key={r.tid} className="checklist-item">
                  <div className={`check ${r.status === "done" ? "ok" : "todo"}`}>
                    {r.status === "running" ? <Loader2 size={13} className="spin" /> : <CheckCircle2 size={14} />}
                  </div>
                  <div style={{ flex: 1 }}>
                    <div style={{ fontWeight: 600 }}>
                      <a href={`#/${pageOfTask(r.name) ?? "dashboard"}`}>{r.title}</a>
                      {r.options.dry_run ? <span className="muted"> · preview</span> : null}
                    </div>
                    <div className="small muted">{r.status === "done" ? `Finished in ${formatSeconds(r.seconds ?? 0)}` : r.status}</div>
                  </div>
                </div>
              ))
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

// ── history & trash ─────────────────────────────────────────────────────────

export function HistoryPage() {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const runs = useStore((s) => s.runs);
  useEffect(() => {
    refresh();
  }, []);
  const lastUndo = runs["undo"];
  return (
    <div className="page">
      <PageHead
        icon={<HistoryIcon size={22} />}
        title="History & trash"
        sub="Every change CrateMate makes is recorded so it can be reversed, newest first. Removed files wait in the trash until you empty it."
      />
      <div className="cols">
        <div className="card">
          <div className="row" style={{ marginBottom: 12 }}>
            <div className="card-title" style={{ margin: 0 }}>
              Undo history
            </div>
            <span className="spacer" />
            {(app?.history[0]?.stages?.length ?? 0) > 1 && (
              <select className="input sm" value="" disabled={!!task} aria-label="Undo only the later stages" onChange={(e) => runTask("undo", { keep_stages: Number(e.target.value) })}>
                <option value="">Go back to…</option>
                {app!.history[0].stages!.slice(0, -1).map((c, i) => (
                  <option key={i} value={i + 1}>
                    after “{c.stage}”
                  </option>
                ))}
              </select>
            )}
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
                  </tr>
                </thead>
                <tbody data-testid="history-rows">
                  {app.history.map((h, i) => (
                    <tr key={i}>
                      <td>
                        <span style={{ fontWeight: 600 }}>{h.operation}</span> {i === 0 && <span className="badge accent">Next to undo</span>}
                      </td>
                      <td className="muted">{h.timestamp}</td>
                      <td className="num">{h.count}</td>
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
          <div className="card-sub">Duplicates, cleaned-up downloads and converted FLACs are moved here — on the same drive, so it's instant.</div>
          <div className="grid grid-2" style={{ marginBottom: 16 }}>
            <Stat label="Files" value={app?.trash.files ?? "…"} />
            <Stat label="Size" value={app ? formatBytes(app.trash.bytes) : "…"} tone="amber" />
          </div>
          <div className="row wrap">
            <button className="btn danger" disabled={!app?.trash.files || !!task} onClick={() => runTask("empty_trash")} data-testid="empty-trash">
              <Trash2 size={15} /> Empty trash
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
  { name: "GEMINI_API_KEY", label: "Gemini API key", help: "Powers Google Search (AI) tags, TrackSense, AI name fixing, batch rename and genre tagging.", url: "https://aistudio.google.com/apikey" },
];

function KeyRow({ k, state }: { k: (typeof KEYS)[number]; state?: { set: boolean; masked: string; builtin?: boolean } }) {
  const [value, setValue] = useState("");
  const [saving, setSaving] = useState(false);
  const save = async (v: string) => {
    setSaving(true);
    try {
      await setKey(k.name, v);
      setValue("");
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
            <span className="badge green" title="Included with this copy of CrateMate">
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
            placeholder={state?.builtin ? "Optional — paste your own to use it instead" : state?.set ? "Paste a new value to replace it" : "Paste key here"}
            value={value}
            aria-label={k.label}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && value.trim() && save(value)}
          />
          <button className="btn primary" disabled={!value.trim() || saving} onClick={() => save(value)}>
            Save
          </button>
          {state?.set && !state.builtin && (
            <button className="btn ghost" disabled={saving} onClick={() => save("")} title="Forget this key (the built-in one is used again, if there is one)">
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

      {tab === "library" && (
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
          {app && <span className="small muted">{app.track_count.toLocaleString()} tracks</span>}
        </div>
      </div>

      <MusicFoldersCard />
        </>
      )}
      {tab === "tags" && (
        <>
      <div className="card">
        <div className="card-title">
          <KeyRound size={16} /> Online services
        </div>
        <div className="card-sub">The Gemini key runs Google Search (AI) and the AI tools. YouTube Music and YouTube need no key. Keys are stored only on this PC, in {app?.config_dir ?? "your profile"}.</div>
        {KEYS.map((k) => (
          <KeyRow key={k.name} k={k} state={app?.keys[k.name]} />
        ))}
      </div>

      <TagSourcesCard />
        </>
      )}
      {tab === "cues" && (
        <>
          <TrackSenseCard />
          <TempoCard />
          <SectionColorsCard />
        </>
      )}
      {tab === "look" && (
        <div className="card">
          <div className="card-title">Appearance</div>
          <div className="card-sub">“System” follows your Windows light/dark setting.</div>
          <ThemePicker />
        </div>
      )}
      {tab === "about" && (
        <div className="grid grid-2">
        <div className="card" style={{ marginTop: 0 }}>
          <div className="card-title">CrateMate</div>
          <div className="small muted" style={{ marginBottom: 12 }}>
            CrateMate {app?.version ?? ""} · desktop edition
          </div>
          {updatesSupported && <UpdatesPanel />}
          <div className="row wrap">
            <button className="btn" onClick={() => app && openPath(app.config_dir, true)}>
              <FolderOpen size={15} /> Open settings folder
            </button>
            <button className="btn ghost" onClick={() => openUrl("https://github.com/DeeJayKyle/Crate-Master")}>
              Project page <ArrowRight size={14} />
            </button>
          </div>
        </div>
        <div className="card" style={{ marginTop: 0 }}>
          <div className="card-title">Audio tools</div>
          <div className="checklist-item">
            <div className={`check ${app?.ffmpeg ? "ok" : "todo"}`}>{app?.ffmpeg ? <Check size={14} /> : "!"}</div>
            <div style={{ flex: 1 }}>
              <div style={{ fontWeight: 600 }}>FFmpeg</div>
              <div className="small muted">{app?.ffmpeg ? "Ready — FLAC conversion and quality analysis are available." : app?.ffmpeg_hint}</div>
            </div>
          </div>
          <div className="checklist-item">
            <div className={`check ${app?.numpy ? "ok" : "todo"}`}>{app?.numpy ? <Check size={14} /> : "!"}</div>
            <div style={{ flex: 1 }}>
              <div style={{ fontWeight: 600 }}>Spectrum analysis</div>
              <div className="small muted">{app?.numpy ? "Ready." : "numpy is missing from this build."}</div>
            </div>
          </div>
        </div>
        </div>
      )}
    </div>
  );
}

export const TAG_SOURCES: { name: string; short: string; help: string; needs?: KeyName[] }[] = [
  { name: "Google Search", short: "Google", help: "Google Search (AI): Gemini searches Google for each track, like AI Mode. Genre, year, artist and title for almost anything — searched a few tracks ahead, several at once.", needs: ["GEMINI_API_KEY"] },
  { name: "YouTube Music", short: "YT Music", help: "No key needed. Official artist and title, the album's release year and cover art." },
  { name: "YouTube", short: "YouTube", help: "No key needed. Genre from the words in video tags; names and year from official videos only." },
];

function sourceReady(app: AppState, s: (typeof TAG_SOURCES)[number]) {
  return !s.needs || s.needs.every((k) => app.keys[k]?.set);
}

function TagSourcesCard() {
  const app = useStore((s) => s.app);
  if (!app) return null;
  const disabled = app.tag_sources?.disabled ?? [];
  const toggle = (name: string, on: boolean) =>
    setTagSourcesDisabled(on ? disabled.filter((n) => n !== name) : [...disabled, name]);
  return (
    <div className="card" data-testid="tag-sources">
      <div className="card-title">
        <Tags size={16} /> Tag sources
      </div>
      <div className="card-sub">
        Every switched-on source works on each track at the same time, as a team. The first to answer with both <strong>genre and year</strong> tags the file — with <strong>artist and title</strong> fixed when it's sure — and the others move on to the next file. BPM, key and cues are left to Serato or Rekordbox.
      </div>
      {TAG_SOURCES.map((s) => {
        const ready = sourceReady(app, s);
        const on = ready && !disabled.includes(s.name);
        return (
          <div key={s.name}>
            <Option
              title={s.name}
              help={s.help}
              on={on}
              disabled={!ready}
              onChange={(v) => toggle(s.name, v)}
              badge={!ready ? <span className="badge amber">Needs a key</span> : on ? <span className="badge green">On</span> : <span className="badge">Off</span>}
            />
            {s.name === "Google Search" && on && <GoogleModePicker mode={app.tag_sources.google_mode ?? "race"} />}
          </div>
        );
      })}
    </div>
  );
}

function GoogleModePicker({ mode }: { mode: "race" | "save" }) {
  const opts: ["race" | "save", string, React.ReactNode, string][] = [
    ["race", "Every track — fastest", <Zap size={14} key="z" />, "Google joins the race on every track and searches a few tracks ahead."],
    ["save", "Only when YouTube falls short", <PiggyBank size={14} key="p" />, "YouTube goes first; Google is asked only for genres and years YouTube can't find. Far fewer Google searches."],
  ];
  return (
    <div className="google-mode" data-testid="google-mode">
      <div className="segmented" role="radiogroup" aria-label="When to use Google">
        {opts.map(([v, label, icon]) => (
          <button key={v} role="radio" aria-checked={mode === v} className={mode === v ? "on" : ""} data-testid={`google-mode-${v}`} onClick={() => setGoogleMode(v)}>
            {icon} {label}
          </button>
        ))}
      </div>
      <div className="muted small">
        {opts.find(([v]) => v === mode)?.[3]} Tracks still missing tags always get a second, deeper Google search.
      </div>
    </div>
  );
}

const MODES: { id: TrackSenseMode; title: string; badge?: string; help: string }[] = [
  { id: "hybrid", title: "Hybrid Gemini + Beat-Snap", badge: "Recommended", help: "Gemini listens to the whole track and names its sections, vocals, energy and mood. This PC finds the beats, and every cue lands on beat 1. Sends a small mono copy of each track to Google, once." },
  { id: "models", title: "Offline listening models", help: "Three models on this PC separate the track into stems and find its sections. Nothing is sent. Takes minutes per track without a graphics card." },
  { id: "offline", title: "Offline quick", help: "Finds sections from loudness, bass and changes in the mix. Takes seconds and sends nothing, but names are often wrong." },
];

function TrackSenseCard() {
  const ts = useStore((s) => s.app?.tracksense);
  if (!ts) return null;
  const pick = async (mode: TrackSenseMode) => (await ask("set_tracksense_mode", { mode })) && refresh();
  return (
    <div className="card" data-testid="tracksense">
      <div className="card-title">
        <AudioLines size={16} /> TrackSense mode
      </div>
      <div className="card-sub">How Auto-Cue and Autopilot listen to your music. Each track is analysed once; changing the mode affects tracks that haven't been.</div>
      <div role="radiogroup" aria-label="TrackSense mode" className="modes">
        {MODES.map((m) => {
          const off = m.id === "models" && !ts.models;
          return (
            <button key={m.id} role="radio" aria-checked={ts.mode === m.id} className={`mode ${ts.mode === m.id ? "on" : ""}`} disabled={off} onClick={() => pick(m.id)} data-testid={`mode-${m.id}`}>
              <span className="mode-dot" aria-hidden />
              <span>
                <b>{m.title}</b> {m.badge && <span className="badge accent">{m.badge}</span>} {off && <span className="badge">Not installed</span>}
                <span className="small muted">{m.help}</span>
              </span>
            </button>
          );
        })}
      </div>
      {ts.mode === "hybrid" && (
        <div className="field-help" data-testid="mode-status">
          {ts.hybrid_off ? (
            <>
              Not active: {ts.hybrid_off}. The quick analysis is used until then.{" "}
              <a className="link" href="#/settings/tags">
                Add a Gemini key
              </a>
            </>
          ) : (
            `Listens with ${ts.model}. Google may charge your key for it; without internet or when the quota is used up, the quick analysis is used.`
          )}
        </div>
      )}
    </div>
  );
}

/** Half or double time: the range measured tempos are brought into. */
function TempoCard() {
  const range = useStore((s) => s.app?.bpm_range);
  const [low, setLow] = useState("");
  const [high, setHigh] = useState("");
  useEffect(() => {
    if (range) setLow(String(range[0])), setHigh(String(range[1]));
  }, [range?.[0], range?.[1]]);
  if (!range) return null;
  const changed = low !== String(range[0]) || high !== String(range[1]);
  const box = (v: string, set: (x: string) => void, label: string) => <input className="input" style={{ width: 80 }} inputMode="numeric" aria-label={label} value={v} onChange={(e) => set(e.target.value.replace(/\D/g, ""))} />;
  return (
    <div className="card" data-testid="tempo">
      <div className="card-title">
        <Gauge size={16} /> Tempo range
      </div>
      <div className="card-sub">A beat can be counted at half or double speed. Tempos CrateMate measures are brought into this range; Drum & Bass, Hardcore and Singeli keep theirs, and so does a BPM from Serato.</div>
      <div className="row wrap">
        {box(low, setLow, "Lowest BPM")}
        <span className="muted">to</span>
        {box(high, setHigh, "Highest BPM")}
        <span className="muted">BPM</span>
        <button className="btn primary" disabled={!changed || !low || !high} onClick={async () => (await ask("set_bpm_range", { low: Number(low), high: Number(high) })) && refresh()} data-testid="tempo-save">
          Save
        </button>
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
