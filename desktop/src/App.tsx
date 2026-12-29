import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  CircleHelp,
  Download,
  FolderOpen,
  HeartPulse,
  Info,
  Library as LibraryIcon,
  Loader2,
  Maximize2,
  Minimize2,
  Minus,
  Pause,
  Play,
  RefreshCw,
  Search,
  Settings,
  Square,
  Terminal,
  X,
  XCircle,
} from "lucide-react";
import { engine } from "./engine";
import { QuestionDialog, useTrap } from "./dialogs";
import { CleanPlan, DedupPlan, RenamePlan } from "./results";
import { answerConfirm, cancelTask, clearLogs, continueTask, dismissToast, formatBytes, getState, openPath, runKey, runTask, setQuitAsk, showAutopilot, stopAndQuit, useStore, many } from "./store";
import { AutopilotPage, AutopilotWindow, DropOverlay, PauseButton } from "./autopilot";
import { Callout } from "./ui";
import { Dashboard, HistoryPage, SettingsPage, ToolPage, usePersisted } from "./pages";
import { AutoCuePage } from "./autocue";
import { toolById } from "./tools";
import { ReportButton } from "./support";
import { AssistantPage, SimilarPage } from "./ai";
import { BackupsPage } from "./crates";
import { CratesPage } from "./studio";
import { HealthPage, LibraryPage } from "./library";
import { ShortcutsDialog, say, useSaid, useShortcuts } from "./keys";
import { MenuHost, openMenu } from "./menu";
import { FOOT, Hub, hubOf, HUBS, pageAt, pageById, pageOfTask, RELATED, tabName, tabsOf } from "./nav";
import { PlaylistsPage, SongsPage, WatchPage } from "./newmusic";
import { Palette } from "./palette";
import { closeWindow, minimise, toggleFullScreen, useFullScreen } from "./window";
import { dismissUpdate, installUpdate, useUpdate } from "./updater";

function usePage(): [string, (p: string) => void] {
  const read = () => {
    const p = window.location.hash.replace(/^#\/?/, "") || "dashboard";
    return pageAt(p);
  };
  const [page, setPage] = useState(read);
  useEffect(() => {
    const on = () => {
      setPage(read());
      document.querySelector(".content")?.scrollTo({ top: 0 });
    };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const nav = useCallback((p: string) => {
    window.location.hash = "/" + p;
  }, []);
  return [page, nav];
}

/** Opens a section where it was left; its first page when it's already open. */
function useOpenHub(page: string, nav: (p: string) => void) {
  const [last, setLast] = usePersisted<Record<string, string>>("cm.nav.last", {});
  const hub = hubOf(page);
  useEffect(() => {
    if (last[hub.id] !== page) setLast({ ...last, [hub.id]: page });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page]);
  return useCallback(
    (id: string) => {
      const h = [...HUBS, ...FOOT].find((x) => x.id === id)!;
      nav(hub.id === id || !h.pages.includes(last[id]) ? h.pages[0] : last[id]);
    },
    [hub.id, last, nav],
  );
}

/** Which pages have something going on: a running task, or new downloads. */
function useMarks() {
  const task = useStore((s) => s.task?.name);
  const fresh = useStore((s) => s.app?.watch.new ?? 0);
  const running = task ? pageOfTask(task) : undefined;
  return (pages: string[]) => ({ busy: !!running && pages.includes(running), fresh: pages.includes("watch") ? fresh : 0 });
}

function Marks({ busy, fresh }: { busy: boolean; fresh: number }) {
  return (
    <>
      {fresh > 0 && <span className="nav-count" title={`${many(fresh, "new download")}`}>{fresh}</span>}
      {busy && <span className="nav-dot" title="Running" />}
    </>
  );
}

function Logo() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
      {[3, 7, 11, 15, 19].map((x, i) => {
        const h = [8, 14, 20, 12, 6][i];
        return <rect key={x} x={x} y={12 - h / 2} width="2.6" height={h} rx="1.3" />;
      })}
    </svg>
  );
}

function Sidebar({ page, nav, openHub }: { page: string; nav: (p: string) => void; openHub: (id: string) => void }) {
  const connected = useStore((s) => s.connected);
  const version = useStore((s) => s.app?.version);
  const [open, setOpen] = usePersisted<string[]>("cm.nav.open", []);
  const marks = useMarks();
  const at = hubOf(page);
  const toggle = (id: string, on = !open.includes(id)) => setOpen(on ? [...open.filter((x) => x !== id), id] : open.filter((x) => x !== id));
  // Arrow keys walk through the sidebar; right and left open and close a section.
  const keys = (e: React.KeyboardEvent<HTMLElement>) => {
    const all = [...e.currentTarget.querySelectorAll<HTMLElement>("[data-nav]")];
    const now = all.indexOf(document.activeElement as HTMLElement);
    const hub = (document.activeElement as HTMLElement)?.dataset.hub;
    if (now < 0) return;
    if (e.key === "ArrowDown") all[Math.min(all.length - 1, now + 1)].focus();
    else if (e.key === "ArrowUp") all[Math.max(0, now - 1)].focus();
    else if (e.key === "Home") all[0].focus();
    else if (e.key === "End") all[all.length - 1].focus();
    else if (e.key === "ArrowRight" && hub) toggle(hub, true);
    else if (e.key === "ArrowLeft" && hub) toggle(hub, false);
    else return;
    e.preventDefault();
    e.stopPropagation();
  };
  const item = (h: Hub, i: number) => {
    const many = h.pages.length > 1;
    const on = many && open.includes(h.id);
    return (
      <div key={h.id}>
        <div className={`nav-item ${at.id === h.id ? "active" : ""}`}>
          <button className="nav-main" title={h.title} data-nav data-hub={many ? h.id : undefined} aria-current={at.id === h.id && !on ? "page" : undefined} aria-keyshortcuts={i >= 0 ? `Control+${i + 1}` : undefined} onClick={() => openHub(h.id)} data-testid={`nav-${h.id}`}>
            <h.icon size={17} />
            <span className="ellipsis">{h.title}</span>
            {!on && <Marks {...marks(h.pages)} />}
          </button>
          {many && (
            <button className="nav-more" tabIndex={-1} aria-label={`Pages in ${h.title}`} aria-expanded={on} onClick={() => toggle(h.id)} data-testid={`expand-${h.id}`}>
              <ChevronDown size={14} className={on ? "" : "shut"} />
            </button>
          )}
        </div>
        {on && (
          <div className="nav-sub">
            {h.pages.map((id) => (
              <button key={id} data-nav className={page === id ? "on" : ""} aria-current={page === id ? "page" : undefined} onClick={() => nav(id)} data-testid={`sub-${id}`}>
                <span className="ellipsis">{tabName(id)}</span>
                <Marks {...marks([id])} />
              </button>
            ))}
          </div>
        )}
      </div>
    );
  };
  return (
    <aside className="sidebar" onKeyDown={keys}>
      <div className="brand">
        <div className="brand-mark">
          <Logo />
        </div>
        <div>
          <div className="brand-name">CrateMate</div>
          <div className="brand-sub">DJ library manager</div>
        </div>
      </div>
      <nav aria-label="Sections">{HUBS.map(item)}</nav>
      <div className="nav-foot">{FOOT.map((h) => item(h, -1))}</div>
      <div className="sidebar-foot">
        <span className={`status-dot ${connected ? "" : "off"}`} />
        <span className="engine">{connected ? "Engine ready" : "Engine offline"}</span>
        <span className="spacer" />
        <span className="engine">{version}</span>
      </div>
    </aside>
  );
}

/** The pages of a section, side by side. */
function Tabs({ page, nav }: { page: string; nav: (p: string) => void }) {
  const hub = hubOf(page);
  const marks = useMarks();
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    box.current?.querySelector(".on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [page]);
  const pages = tabsOf(page);
  if (pages.length < 2) return null;
  const keys = (e: React.KeyboardEvent) => {
    const n = pages.length;
    const i = pages.indexOf(page);
    const to = e.key === "ArrowRight" ? (i + 1) % n : e.key === "ArrowLeft" ? (i + n - 1) % n : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : -1;
    if (to < 0 || e.altKey || e.ctrlKey) return;
    e.preventDefault();
    e.stopPropagation(); // the player uses these keys too
    nav(pages[to]);
    box.current?.querySelectorAll<HTMLElement>("[role=tab]")[to].focus();
  };
  return (
    <nav aria-label={`${hub.title}: pages`}>
    <div className="tabs" role="tablist" aria-label={hub.title} ref={box} onKeyDown={keys} data-testid="tabs">
      {pages.map((id) => {
        const Icon = pageById(id)!.icon;
        return (
          <button key={id} role="tab" aria-selected={page === id} tabIndex={page === id ? 0 : -1} title={pageById(id)!.short} className={page === id ? "on" : ""} onClick={() => nav(id)} data-testid={`tab-${id}`}>
            <Icon size={15} /> {tabName(id)}
            <Marks {...marks([id])} />
          </button>
        );
      })}
    </div>
    </nav>
  );
}

function Related({ page }: { page: string }) {
  const links = RELATED[page];
  if (!links) return null;
  return (
    <nav className="related" aria-label="Related pages" data-testid="related">
      <span>Related</span>
      {links.map((id) => (
        <a key={id} href={`#/${id}`} title={pageById(id)!.short}>
          {pageById(id)!.title}
        </a>
      ))}
    </nav>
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

function TopBar({ page, nav }: { page: string; nav: (p: string) => void }) {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const walk = (window as unknown as { navigation?: { canGoBack: boolean; canGoForward: boolean } }).navigation;
  const full = useFullScreen();
  const [can, setCan] = useState({ back: true, on: true });
  useEffect(() => {
    if (walk) setCan({ back: walk.canGoBack, on: walk.canGoForward });
  }, [page, walk]);
  const library = (e: React.MouseEvent<HTMLElement>) =>
    openMenu(e.currentTarget, [
      { label: "Browse songs", icon: LibraryIcon, hint: "Ctrl L", go: () => nav("library") },
      { label: "Open in Explorer", icon: FolderOpen, go: () => app && openPath(app.library_dir, true) },
      { label: "Look for new and changed files", icon: RefreshCw, disabled: !!task, go: () => runTask("scan") },
      { label: "Check library health", icon: HeartPulse, go: () => nav("health") },
      "-",
      { label: "Change library folder…", icon: Settings, go: () => nav("settings/general") },
    ]);
  return (
    <header className="topbar">
      <div className="walk">
        <button className="btn ghost sm icon" aria-label="Back" title="Back (Alt ←)" disabled={!can.back} onClick={() => history.back()} data-testid="back">
          <ArrowLeft size={16} />
        </button>
        <button className="btn ghost sm icon" aria-label="Forward" title="Forward (Alt →)" disabled={!can.on} onClick={() => history.forward()} data-testid="forward">
          <ArrowRight size={16} />
        </button>
      </div>
      <button className="lib-chip" title={app?.library_dir} aria-haspopup="menu" aria-label="Library" onClick={library} data-testid="library-menu">
        <FolderOpen size={15} color="var(--muted)" style={{ flex: "none" }} />
        <span className="path" data-testid="library-path">
          {app ? shortPath(app.library_dir) : "Loading…"}
        </span>
        <span className="count" data-testid="library-count">
          {app ? `${app.track_count.toLocaleString()} songs` : "…"}
        </span>
        <ChevronDown size={14} color="var(--muted)" style={{ flex: "none" }} />
      </button>
      <button className="btn ghost sm quick" onClick={() => say("cm:palette")} data-testid="quick-search">
        <Search size={14} /> Search <span className="kbd">Ctrl K</span>
      </button>
      <button className="btn ghost sm icon" aria-label="Keyboard shortcuts" title="Keyboard and mouse (F1)" onClick={() => say("cm:keys")} data-testid="help">
        <CircleHelp size={16} />
      </button>
      <button className="btn ghost sm icon" aria-label={full ? "Leave full screen" : "Full screen"} title={full ? "Leave full screen (F11)" : "Full screen, without the taskbar (F11)"} onClick={toggleFullScreen} data-testid="fullscreen">
        {full ? <Minimize2 size={16} /> : <Maximize2 size={16} />}
      </button>
      {full && (
        <span className="winbtns">
          <button className="btn ghost sm icon" aria-label="Minimise" title="Minimise" onClick={minimise}>
            <Minus size={16} />
          </button>
          <button className="btn ghost sm icon close" aria-label="Close CrateMate" title="Close" onClick={closeWindow}>
            <X size={16} />
          </button>
        </span>
      )}
    </header>
  );
}

function logClass(t: string) {
  if (/error|failed|couldn't|✗/i.test(t)) return "err";
  if (/✓|done!|imported|updated \d|moved \d|converted \d|freed/i.test(t)) return "ok";
  return "";
}

function Dock() {
  const task = useStore((s) => s.task ?? s.auto);
  const progress = useStore((s) => s.progress);
  const logs = useStore((s) => s.logs);
  const [open, setOpen] = useState(false);
  useSaid("cm:log", () => setOpen(!open));
  const ref = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);

  useEffect(() => {
    const el = ref.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [logs, open]);

  const left = useStore((s) => s.app?.waiting_tasks.find((t) => t.paused || t.stuck));

  const pct = progress ? Math.min(100, (progress.current / Math.max(1, progress.total)) * 100) : 0;
  const last = logs.length ? logs[logs.length - 1].text : "";

  return (
    <div className="dock" role="region" aria-label="Activity" data-testid="dock">
      <div className="dock-bar">
        {task ? (
          <>
            {task.paused ? <Pause size={18} color="var(--amber)" /> : <Loader2 size={18} className="spin" color="var(--accent-hover)" />}
            <div style={{ minWidth: 0, width: 260 }}>
              <div className="dock-title">{task.title}</div>
              <div className="dock-msg ellipsis">{task.paused ? "Paused" : progress?.message || last || "Starting…"}</div>
            </div>
            <div style={{ flex: 1, minWidth: 120 }}>
              <div className={`progress ${progress || task.paused ? "" : "indeterminate"}`}>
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
            {task.cancellable && <PauseButton paused={task.paused} />}
            <button className="btn sm" onClick={cancelTask} disabled={!task.cancellable} title={task.cancellable ? "Stop after the current file" : "This step can't be stopped halfway"} data-testid="cancel">
              <Square size={12} /> Cancel
            </button>
          </>
        ) : left ? (
          <>
            <Pause size={18} color="var(--amber)" />
            <div style={{ minWidth: 0, flex: 1 }} data-testid="dock-left">
              <div className="dock-title">{left.title} is {left.stuck ? "waiting" : "paused"}</div>
              <div className="dock-msg ellipsis">{left.stuck ? "CrateMate stopped several times during this. Try once more, or leave it." : "It goes on where it stopped."}</div>
            </div>
            <button className="btn primary sm" onClick={() => continueTask(left.id)} data-testid="dock-continue">
              <Play size={12} /> Continue
            </button>
            <button className="btn sm" onClick={() => continueTask(left.id, false)} title="What is done stays, and can be undone from History" data-testid="dock-drop">
              Leave it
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
        <button className="btn ghost sm" title="Activity log (Ctrl J)" aria-expanded={open} onClick={() => setOpen(!open)} data-testid="toggle-log">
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
  const noRef = useRef<HTMLButtonElement>(null);
  const box = useTrap<HTMLDivElement>(!!confirm);

  useEffect(() => {
    if (!confirm) return;
    noRef.current?.focus(); // Enter by mistake changes nothing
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
        {plan.data.only_copies > 0 && <Callout>{many(plan.data.only_copies, "song")} left without an original, because the downloads are gone. The library copy goes to the CrateMate trash instead of being deleted.</Callout>}
        {plan.data.alone && <div className="small muted">Only this is undone. What you did since stays.</div>}
        {plan.data.lost > 0 && <Callout>{many(plan.data.lost, "song")} it added changed since then and will be removed with those changes.</Callout>}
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
        {many(plan.data.files, "file")}, <strong>{formatBytes(plan.data.bytes)}</strong> will be deleted for good. Undo can no longer bring them back.
      </p>
    );

  const summary =
    plan?.kind === "dedup_plan"
      ? `${many(plan.data.groups.length, "group")} · ${formatBytes(plan.data.bytes)} freed`
      : plan?.kind === "clean_plan"
        ? `${many(plan.data.matches.length, "file")} · ${formatBytes(plan.data.bytes)}`
        : plan?.kind === "rename_plan"
          ? `${many(plan.data.renames.length, "file")}`
          : "";

  const files = (n: number, what: string) => `${n.toLocaleString()} ${what}${n === 1 ? "" : "s"}`;
  // Say what happens to how much, not just "Undo?".
  const title =
    plan?.kind === "undo_plan"
      ? `Undo “${plan.data.operation}” (${files(plan.data.count, "change")})?`
      : plan?.kind === "dedup_plan"
        ? `Move ${files((plan.data.groups as any[]).reduce((a, g) => a + g.remove.length, 0), "duplicate")} to the trash?`
        : plan?.kind === "clean_plan"
          ? `Move ${files(plan.data.matches.length, "download")} to the trash?`
          : plan?.kind === "rename_plan"
            ? `Rename ${files(plan.data.renames.length, "file")}?`
            : plan?.kind === "trash_plan"
              ? `Permanently delete ${files(plan.data.files, "file")}${plan.data.older_than ? ` older than ${plan.data.older_than} days` : ""}?`
              : confirm.text;

  return (
    <div className="overlay" role="dialog" aria-modal aria-labelledby="confirm-title" data-testid="confirm" ref={box}>
      <div className="modal">
        <div className="modal-head">
          <div className="modal-icon" style={permanent ? { background: "var(--red-soft)", color: "var(--red)" } : undefined}>
            <AlertTriangle size={20} />
          </div>
          <div>
            <div style={{ fontWeight: 700, fontSize: 17 }} id="confirm-title">
              {title}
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
          <button ref={noRef} className="btn" onClick={() => answerConfirm(false)} data-testid="confirm-no">
            Cancel
          </button>
          <button className={`btn ${permanent ? "danger" : "primary"}`} onClick={() => answerConfirm(true)} data-testid="confirm-yes">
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
  const box = useTrap<HTMLDivElement>(!!ask);
  if (!ask) return null;
  return (
    <div className="overlay" role="dialog" aria-modal aria-label="Quit CrateMate" ref={box}>
      <div className="modal">
        <div className="modal-head">
          <div className="modal-icon">
            <AlertTriangle size={20} />
          </div>
          <div>
            <div style={{ fontWeight: 700, fontSize: 17 }}>{task ? `“${task.title}” is still running` : "Quit CrateMate?"}</div>
            <div className="small muted">{!task || task.resumable ? "It stops after the current file and goes on by itself when you open CrateMate again. What is done can be undone from History." : "Quitting stops it after the current file. Everything done so far stays recorded in History and can be undone."}</div>
          </div>
        </div>
        <div className="modal-foot">
          <button className="btn" onClick={() => setQuitAsk(false)}>
            Keep working
          </button>
          <button className={`btn ${task?.resumable ? "primary" : "danger"}`} onClick={stopAndQuit} data-testid="quit">
            {task?.resumable ? "Quit, go on later" : "Stop and quit"}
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
              {t.page && (
                <a className="link small" href={`#/${t.page}`} onClick={() => dismissToast(t.id)}>
                  Open
                </a>
              )}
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
        {u.status === "downloading" ? `Downloading… ${pct}%` : u.status === "installing" ? "Installing. CrateMate will restart." : "Your library and settings are kept."}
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
        The CrateMate engine stopped ({err}). Your files are safe. Restart it to go on.
      </div>
      <button className="btn sm" onClick={() => engine.restart()}>
        Restart engine
      </button>
      <ReportButton small />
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
  backups: () => <BackupsPage />,
  similar: () => <SimilarPage />,
};

export default function App() {
  const [page, nav] = usePage();
  const tool = toolById(page);
  const openHub = useOpenHub(page, nav);
  const [slim, setSlim] = usePersisted("cm.nav.slim", false);
  useSaid("cm:sidebar", () => setSlim(!slim));
  useShortcuts(page, nav, openHub);

  // Warn before closing the window mid-operation.
  useEffect(() => {
    const on = (e: BeforeUnloadEvent) => {
      if (getState().task) e.preventDefault();
    };
    window.addEventListener("beforeunload", on);
    return () => window.removeEventListener("beforeunload", on);
  }, []);

  return (
    <div className={`app ${slim ? "slim" : ""}`}>
      <Sidebar page={page} nav={nav} openHub={openHub} />
      <div className="main">
        <TopBar page={page} nav={nav} />
        <Tabs page={page} nav={nav} />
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
          ) : page.startsWith("settings/") ? (
            <SettingsPage tab={page.slice(9)} />
          ) : (
            <Dashboard nav={nav} />
          )}
          <Related page={page} />
        </main>
        <Dock />
      </div>
      <Palette nav={nav} />
      <AutopilotWindow nav={nav} />
      <ConfirmDialog />
      <QuitDialog />
      <QuestionDialog />
      <DropOverlay />
      <ShortcutsDialog />
      <MenuHost />
      <Toasts />
    </div>
  );
}
