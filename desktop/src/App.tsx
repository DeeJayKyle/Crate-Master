import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Download,
  FolderOpen,
  History,
  Info,
  House,
  Loader2,
  RefreshCw,
  Search,
  Settings,
  Square,
  Terminal,
  X,
  XCircle,
} from "lucide-react";
import { engine } from "./engine";
import { CleanPlan, DedupPlan, RenamePlan } from "./results";
import { answerConfirm, cancelTask, clearLogs, dismissToast, formatBytes, getState, openPath, runKey, setQuitAsk, showAutopilot, stopAndQuit, useStore } from "./store";
import { AutopilotPage, AutopilotWindow, DropOverlay } from "./autopilot";
import { Dashboard, HistoryPage, SettingsPage, ToolPage, usePersisted } from "./pages";
import { AutoCuePage } from "./autocue";
import { toolById } from "./tools";
import { AssistantPage, MoodPage, SimilarPage } from "./ai";
import { BackupsPage, CratesPage, SmartPage } from "./crates";
import { HealthPage, LibraryPage } from "./library";
import { FOOT, GROUPS, MAIN, PAGES } from "./nav";
import { PlaylistsPage, SongsPage, WatchPage } from "./newmusic";
import { Palette } from "./palette";
import { dismissUpdate, installUpdate, useUpdate } from "./updater";

function usePage(): [string, (p: string) => void] {
  const read = () => window.location.hash.replace(/^#\/?/, "") || "dashboard";
  const [page, setPage] = useState(read);
  useEffect(() => {
    const on = () => setPage(read());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return [
    page,
    (p: string) => {
      window.location.hash = "/" + p;
      document.querySelector(".content")?.scrollTo({ top: 0 });
    },
  ];
}

function Logo() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="white" aria-hidden>
      {[3, 7, 11, 15, 19].map((x, i) => {
        const h = [8, 14, 20, 12, 6][i];
        return <rect key={x} x={x} y={12 - h / 2} width="2.6" height={h} rx="1.3" />;
      })}
    </svg>
  );
}

function Sidebar({ page, nav }: { page: string; nav: (p: string) => void }) {
  const connected = useStore((s) => s.connected);
  const task = useStore((s) => s.task);
  const version = useStore((s) => s.app?.version);
  const fresh = useStore((s) => s.app?.watch.new ?? 0);
  const [open, setOpen] = usePersisted<string[]>("cm.nav.open", []);
  const running = (id: string) => {
    if (!task) return false;
    if (id === "history") return task.name === "undo" || task.name === "empty_trash";
    if (id === "auto-cue") return task.name.startsWith("tracksense");
    return toolById(id)?.task === task.name || !!PAGES.find((p) => p.id === id)?.tasks?.includes(task.name);
  };
  const item = (id: string) => {
    const def = id === "history" ? { title: "History & trash", icon: History } : id === "settings" ? { title: "Settings", icon: Settings } : id === "dashboard" ? { title: "Home", icon: House } : (toolById(id) ?? PAGES.find((p) => p.id === id)!);
    const Icon = def.icon;
    return (
      <button key={id} className={`nav-item ${page === id ? "active" : ""}`} aria-current={page === id ? "page" : undefined} onClick={() => nav(id)} data-testid={`nav-${id}`}>
        <Icon size={17} />
        <span className="ellipsis">{id === "auto-cue" ? "Auto-Cue" : def.title}</span>
        {id === "watch" && fresh > 0 && <span className="nav-count">{fresh}</span>}
        {running(id) && <span className="nav-dot" title="Running" />}
      </button>
    );
  };
  return (
    <aside className="sidebar">
      <div className="brand">
        <div className="brand-mark">
          <Logo />
        </div>
        <div>
          <div className="brand-name">CrateMate</div>
          <div className="brand-sub">DJ library manager</div>
        </div>
      </div>
      <nav aria-label="Pages">
        {["dashboard", ...MAIN].map(item)}
        <div className="nav-line" />
        {GROUPS.map((g) => {
          const on = open.includes(g.title) || g.items.includes(page);
          return (
            <div key={g.title}>
              <button className="nav-group" aria-expanded={on} onClick={() => setOpen(open.includes(g.title) ? open.filter((x) => x !== g.title) : [...open, g.title])} data-testid={`group-${g.title}`}>
                {g.title}
                {!on && g.items.some(running) && <span className="nav-dot" title="Running" />}
                {!on && fresh > 0 && g.items.includes("watch") && <span className="nav-count">{fresh}</span>}
                <ChevronDown size={14} className={on ? "" : "shut"} />
              </button>
              {on && g.items.map(item)}
            </div>
          );
        })}
      </nav>
      <div className="nav-foot">{FOOT.map(item)}</div>
      <div className="sidebar-foot">
        <span className={`status-dot ${connected ? "" : "off"}`} />
        {connected ? "Engine ready" : "Engine offline"}
        <span className="spacer" />
        <span>{version}</span>
      </div>
    </aside>
  );
}

/** "C:\Users\me\Music\DJ_Library" → "C:\…\Music\DJ_Library" when long. */
function shortPath(p: string, max = 60) {
  if (p.length <= max) return p;
  const sep = p.includes("\\") ? "\\" : "/";
  const parts = p.split(sep);
  let tail = parts.pop() ?? "";
  while (parts.length > 1 && (parts[0] + sep + "…" + sep + parts[parts.length - 1] + sep + tail).length <= max) {
    tail = parts.pop() + sep + tail;
  }
  return parts[0] + sep + "…" + sep + tail;
}

function TopBar({ nav }: { nav: (p: string) => void }) {
  const app = useStore((s) => s.app);
  return (
    <header className="topbar">
      <div className="lib-chip" title={app?.library_dir}>
        <FolderOpen size={15} color="var(--muted)" style={{ flex: "none" }} />
        <span className="path" data-testid="library-path">
          {app ? shortPath(app.library_dir) : "Loading…"}
        </span>
        <span className="count" data-testid="library-count">
          {app ? `${app.track_count.toLocaleString()} tracks` : "…"}
        </span>
      </div>
      <button className="btn ghost sm" onClick={() => app && openPath(app.library_dir, true)} title="Open the library in Explorer">
        Open
      </button>
      <button className="btn ghost sm" onClick={() => nav("settings")}>
        Change
      </button>
      <button className="btn ghost sm quick" onClick={() => window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", ctrlKey: true }))} data-testid="quick-search">
        <Search size={14} /> Search <span className="kbd">Ctrl K</span>
      </button>
    </header>
  );
}

function logClass(t: string) {
  if (/error|failed|couldn't|✗/i.test(t)) return "err";
  if (/✓|done!|imported|updated \d|moved \d|converted \d|freed/i.test(t)) return "ok";
  return "";
}

function Dock() {
  const task = useStore((s) => s.task);
  const progress = useStore((s) => s.progress);
  const logs = useStore((s) => s.logs);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);

  useEffect(() => {
    const el = ref.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [logs, open]);

  const pct = progress ? Math.min(100, (progress.current / Math.max(1, progress.total)) * 100) : 0;
  const last = logs.length ? logs[logs.length - 1].text : "";

  return (
    <div className="dock" data-testid="dock">
      <div className="dock-bar">
        {task ? (
          <>
            <Loader2 size={18} className="spin" color="var(--accent-hover)" />
            <div style={{ minWidth: 0, width: 260 }}>
              <div className="dock-title">{task.title}</div>
              <div className="dock-msg ellipsis">{progress?.message || last || "Starting…"}</div>
            </div>
            <div style={{ flex: 1, minWidth: 120 }}>
              <div className={`progress ${progress ? "" : "indeterminate"}`}>
                <div className="progress-fill" style={{ width: `${pct}%` }} />
              </div>
            </div>
            <div className="small muted" style={{ whiteSpace: "nowrap", minWidth: 120, textAlign: "right" }}>
              {progress ? `${progress.current}/${progress.total}` : ""} {progress?.eta ? `· ${progress.eta}` : ""}
            </div>
            {task.name === "autopilot" && (
              <button className="btn sm" onClick={() => showAutopilot(true)} data-testid="dock-autopilot">
                Show stages
              </button>
            )}
            <button className="btn sm" onClick={cancelTask} disabled={!task.cancellable} title={task.cancellable ? "Stop after the current file" : "This step can't be stopped halfway"} data-testid="cancel">
              <Square size={12} /> Cancel
            </button>
          </>
        ) : (
          <>
            <CheckCircle2 size={18} color="var(--green)" />
            <div style={{ minWidth: 0, flex: 1 }}>
              <div className="dock-title">Ready</div>
              <div className="dock-msg ellipsis">{last || "Drop music anywhere to start."}</div>
            </div>
          </>
        )}
        <button className="btn ghost sm" onClick={() => setOpen(!open)} data-testid="toggle-log">
          <Terminal size={14} /> Activity log {open ? <ChevronDown size={14} /> : <ChevronUp size={14} />}
        </button>
        {open && (
          <button className="btn ghost sm icon" title="Clear log" onClick={clearLogs}>
            <X size={14} />
          </button>
        )}
      </div>
      {open && (
        <div
          className="log"
          ref={ref}
          data-testid="log"
          onScroll={(e) => {
            const el = e.currentTarget;
            pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 30;
          }}
        >
          {logs.length === 0 ? <span className="muted">Output from each operation appears here.</span> : logs.map((l, i) => <div key={i} className={logClass(l.text)}>{l.text || "\u00a0"}</div>)}
        </div>
      )}
    </div>
  );
}

function ConfirmDialog() {
  const confirm = useStore((s) => s.confirm);
  const task = useStore((s) => s.task);
  const runs = useStore((s) => s.runs);
  const okRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!confirm) return;
    okRef.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && answerConfirm(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [confirm]);

  const plan = useMemo(() => {
    if (!task) return null;
    const run = runs[runKey(task.name, task.options)];
    return run?.reports[run.reports.length - 1] ?? null;
  }, [runs, task]);

  if (!confirm) return null;
  const destructive = /delete|trash|permanently|undo/i.test(confirm.text);
  const permanent = /permanently/i.test(confirm.text);

  let body: React.ReactNode = null;
  if (plan?.kind === "dedup_plan") body = <DedupPlan plan={plan.data} compact />;
  else if (plan?.kind === "clean_plan") body = <CleanPlan plan={plan.data} compact />;
  else if (plan?.kind === "rename_plan") body = <RenamePlan plan={plan.data} compact />;
  else if (plan?.kind === "undo_plan")
    body = (
      <div className="group">
        <div className="group-title">
          {plan.data.operation} <span className="muted small">· {plan.data.timestamp}</span>
        </div>
        {(plan.data.actions as string[]).slice(0, 10).map((a, i) => (
          <div className="file-line small" key={i}>
            <RefreshCw size={12} color="var(--muted)" /> {a}
          </div>
        ))}
        {plan.data.count > 10 && <div className="small muted">…and {plan.data.count - 10} more</div>}
      </div>
    );
  else if (plan?.kind === "trash_plan")
    body = (
      <p style={{ margin: 0 }}>
        {plan.data.files} file(s), <strong>{formatBytes(plan.data.bytes)}</strong> will be deleted for good. Undo can no longer bring them back.
      </p>
    );

  const summary =
    plan?.kind === "dedup_plan"
      ? `${plan.data.groups.length} group(s) · ${formatBytes(plan.data.bytes)} freed`
      : plan?.kind === "clean_plan"
        ? `${plan.data.matches.length} file(s) · ${formatBytes(plan.data.bytes)}`
        : plan?.kind === "rename_plan"
          ? `${plan.data.renames.length} file(s)`
          : "";

  return (
    <div className="overlay" role="dialog" aria-modal aria-labelledby="confirm-title" data-testid="confirm">
      <div className="modal">
        <div className="modal-head">
          <div className="modal-icon" style={permanent ? { background: "var(--red-soft)", color: "var(--red)" } : undefined}>
            <AlertTriangle size={20} />
          </div>
          <div>
            <div style={{ fontWeight: 700, fontSize: 17 }} id="confirm-title">
              {confirm.text}
            </div>
            <div className="small muted">
              {task?.title}
              {summary && ` · ${summary}`}
            </div>
          </div>
        </div>
        {body && <div className="modal-body">{body}</div>}
        <div className="modal-foot">
          {!permanent && destructive && <span className="small muted" style={{ marginRight: "auto", alignSelf: "center" }}>You can reverse this from History.</span>}
          <button className="btn" onClick={() => answerConfirm(false)} data-testid="confirm-no">
            Cancel
          </button>
          <button ref={okRef} className={`btn ${permanent ? "danger" : "primary"}`} onClick={() => answerConfirm(true)} data-testid="confirm-yes">
            {permanent ? "Delete permanently" : /undo/i.test(confirm.text) ? "Undo" : "Continue"}
          </button>
        </div>
      </div>
    </div>
  );
}

function QuitDialog() {
  const ask = useStore((s) => s.quitAsk);
  const task = useStore((s) => s.task);
  if (!ask) return null;
  return (
    <div className="overlay" role="dialog" aria-modal>
      <div className="modal">
        <div className="modal-head">
          <div className="modal-icon">
            <AlertTriangle size={20} />
          </div>
          <div>
            <div style={{ fontWeight: 700, fontSize: 17 }}>{task ? `“${task.title}” is still running` : "Quit CrateMate?"}</div>
            <div className="small muted">Quitting stops it after the current file. Everything done so far stays recorded in History and can be undone.</div>
          </div>
        </div>
        <div className="modal-foot">
          <button className="btn" onClick={() => setQuitAsk(false)}>
            Keep working
          </button>
          <button className="btn danger" onClick={stopAndQuit}>
            Stop and quit
          </button>
        </div>
      </div>
    </div>
  );
}

function Toasts() {
  const toasts = useStore((s) => s.toasts);
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((t) => {
        const Icon = t.tone === "success" ? CheckCircle2 : t.tone === "error" ? XCircle : t.tone === "warning" ? AlertTriangle : Info;
        return (
          <div key={t.id} className={`toast ${t.tone}`} data-testid="toast">
            <Icon size={18} style={{ flex: "none", marginTop: 1 }} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div className="toast-title">{t.title}</div>
              {t.body && <div className="toast-body">{t.body}</div>}
            </div>
            <button className="btn ghost sm icon" onClick={() => dismissToast(t.id)} aria-label="Dismiss">
              <X size={14} />
            </button>
          </div>
        );
      })}
    </div>
  );
}

function UpdateBanner() {
  const u = useUpdate();
  const task = useStore((s) => s.task);
  const [notes, setNotes] = useState(false);
  if (u.dismissed || !["available", "downloading", "installing"].includes(u.status)) return null;
  const busy = u.status !== "available";
  const pct = u.total ? Math.round(((u.downloaded ?? 0) / u.total) * 100) : 0;
  return (
    <div className="callout info update-banner" style={{ margin: "16px 28px 0", flexWrap: "wrap" }} data-testid="update-banner">
      <Download size={17} />
      <div style={{ flex: 1, minWidth: 240 }}>
        <strong>CrateMate {u.version} is available.</strong>{" "}
        {u.status === "downloading" ? `Downloading… ${pct}%` : u.status === "installing" ? "Installing — CrateMate will restart." : "Your library and settings are kept."}
        {notes && u.notes && <div className="update-notes selectable">{u.notes}</div>}
      </div>
      {!busy && u.notes && (
        <button className="btn ghost sm" onClick={() => setNotes(!notes)}>
          {notes ? "Hide" : "What's new"}
        </button>
      )}
      {!busy && (
        <button className="btn ghost sm" onClick={dismissUpdate}>
          Later
        </button>
      )}
      <button className="btn primary sm" disabled={busy || !!task} onClick={installUpdate} title={task ? "Available when the current operation finishes" : undefined}>
        {busy ? <Loader2 size={13} className="spin" /> : <Download size={13} />} Install & restart
      </button>
    </div>
  );
}

function EngineDown() {
  const err = useStore((s) => s.engineError);
  const connected = useStore((s) => s.connected);
  if (connected || !err) return null;
  return (
    <div className="callout error" style={{ margin: "16px 28px 0" }}>
      <XCircle size={17} />
      <div>
        The CrateMate engine stopped ({err}). Your files are safe — restart it to continue.
      </div>
      <button className="btn sm" onClick={() => engine.restart()}>
        Restart engine
      </button>
    </div>
  );
}

const PAGE_VIEWS: Record<string, (nav: (p: string) => void) => React.ReactNode> = {
  autopilot: (nav) => <AutopilotPage nav={nav} />,
  assistant: (nav) => <AssistantPage nav={nav} />,
  watch: () => <WatchPage />,
  songs: () => <SongsPage />,
  playlists: () => <PlaylistsPage />,
  library: (nav) => <LibraryPage nav={nav} />,
  health: (nav) => <HealthPage nav={nav} />,
  crates: (nav) => <CratesPage nav={nav} />,
  smart: () => <SmartPage />,
  backups: () => <BackupsPage />,
  similar: () => <SimilarPage />,
  mood: (nav) => <MoodPage nav={nav} />,
};

export default function App() {
  const [page, nav] = usePage();
  const tool = toolById(page);

  // Warn before closing the window mid-operation.
  useEffect(() => {
    const on = (e: BeforeUnloadEvent) => {
      if (getState().task) e.preventDefault();
    };
    window.addEventListener("beforeunload", on);
    return () => window.removeEventListener("beforeunload", on);
  }, []);

  return (
    <div className="app">
      <Sidebar page={page} nav={nav} />
      <div className="main">
        <TopBar nav={nav} />
        <EngineDown />
        <UpdateBanner />
        <main className="content">
          {tool?.id === "auto-cue" ? (
            <AutoCuePage nav={nav} />
          ) : tool ? (
            <ToolPage key={tool.id} tool={tool} nav={nav} />
          ) : PAGE_VIEWS[page] ? (
            PAGE_VIEWS[page](nav)
          ) : page === "history" ? (
            <HistoryPage />
          ) : page === "settings" ? (
            <SettingsPage />
          ) : (
            <Dashboard nav={nav} />
          )}
        </main>
        <Dock />
      </div>
      <Palette nav={nav} />
      <AutopilotWindow nav={nav} />
      <ConfirmDialog />
      <QuitDialog />
      <DropOverlay />
      <Toasts />
    </div>
  );
}
