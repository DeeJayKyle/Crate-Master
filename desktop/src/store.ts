import { useSyncExternalStore } from "react";
import { askFirst } from "./ask";
import { engine, EngineMessage, isTauri } from "./engine";

export type KeyName = "GEMINI_API_KEY";

export interface CueRule {
  slot: number;
  section: string;
  nth: number;
  offset: number;
}

export interface AppState {
  version: string;
  library_dir: string;
  library_exists: boolean;
  track_count: number;
  config_dir: string;
  keys: Record<KeyName, { set: boolean; masked: string; builtin?: boolean }>;
  tracksense: TrackSense;
  search: SearchSettings;
  ffmpeg: boolean;
  ffmpeg_hint: string;
  cue_presets: { builtin: Record<string, string>; custom: Record<string, { slots: CueRule[] }> };
  section_colors: Record<string, string>;
  section_defaults: Record<string, string>;
  history: { id: string; operation: string; timestamp: string; count: number; failed?: number; stages?: { stage: string; count: number }[] }[];
  autopilot: AutopilotSettings;
  failed_tags: number;
  doubts: number;
  trash: { files: number; bytes: number };
  serato: { found: boolean; follow: boolean; waiting: number };
  music_folders: { path: string; online: boolean }[];
  watch: { folders: string[]; on: boolean; new: number };
  spotify: boolean;
  task: TaskInfo | null;
  waiting_tasks: WaitingTask[];
  /** Missing tags, damaged files and lost songs are fixed without asking. */
  look_after: boolean;
}

/** A task that was stopped halfway, or that runs after the present one. */
export interface WaitingTask {
  id: string;
  name: string;
  title: string;
  options: Record<string, unknown>;
  paused: boolean;
  stuck: boolean;
  queued: boolean;
}

/** Google is searched for a song when the first answer is less sure than the threshold. */
export interface SearchSettings {
  threshold: number;
  mode: "ultra_fast" | "balanced" | "strict" | "custom";
  modes: Record<string, number>;
  /** Set in .env, so not here. */
  locked: boolean;
}

export type TrackSenseMode = "models" | "offline";

/** How sections are found, always on this PC: by the models, or a quick analysis without them. */
export interface TrackSense {
  using: TrackSenseMode;
  models: boolean;
  beats: boolean;
  /** The quick way, not the large models. */
  quick: boolean;
  hardware: string;
}

export interface AutopilotSettings {
  preview: boolean;
}

export interface TaskInfo {
  tid: number;
  name: string;
  title: string;
  options: Record<string, unknown>;
  cancellable: boolean;
  /** Goes on when the app opens again. */
  resumable: boolean;
  paused: boolean;
}

export interface Report {
  kind: string;
  data: any;
  at: number;
}

export interface Run extends TaskInfo {
  status: "running" | "done" | "cancelled" | "error";
  error?: string | null;
  seconds?: number;
  reports: Report[];
  startedAt: number;
}

export interface Progress {
  current: number;
  total: number;
  message: string;
  eta: string;
}

export interface LogLine {
  tid: number | null;
  text: string;
}

export interface Toast {
  id: number;
  tone: "success" | "warning" | "error" | "info";
  title: string;
  body?: string;
  /** A page to open from it. */
  page?: string;
}

export interface Store {
  connected: boolean;
  engineError: string | null;
  app: AppState | null;
  task: TaskInfo | null;
  /** Runs by itself, steps aside for anything the user starts. */
  auto: TaskInfo | null;
  progress: Progress | null;
  logs: LogLine[];
  runs: Record<string, Run>;
  confirm: { cid: number; text: string; tid: number | null } | null;
  toasts: Toast[];
  quitAsk: boolean;
  dragging: boolean;
  /** The field under the pointer that takes a dropped folder, if any. */
  dragField: string | null;
  /** The Autopilot window is open. */
  autopilot: boolean;
  drop: { page: string; value: string; seq: number } | null;
  /** Goes up when files or crates may have changed; pages then read again. */
  rev: number;
  /** What the next page should show (a filter, a track, a crate). */
  browse: Browse | null;
}

export interface Browse {
  filters: Record<string, string | number | string[] | undefined>;
  similar?: string;
  similarCrate?: string;
  /** The crate Crate Studio opens. */
  crate?: string;
  /** A window Crate Studio opens, and the smart crate to finish in it. */
  open?: string;
  smart?: unknown;
  /** The track the library plays. */
  play?: string;
  /** Second it starts playing at. */
  at?: number;
  /** Songs are being chosen for this crate. */
  into?: { file: string; name: string };
}

const MAX_LOG = 4000;

let state: Store = {
  connected: false,
  engineError: null,
  app: null,
  task: null,
  auto: null,
  progress: null,
  logs: [],
  runs: {},
  confirm: null,
  toasts: [],
  quitAsk: false,
  dragging: false,
  dragField: null,
  autopilot: false,
  drop: null,
  rev: 0,
  browse: null,
};

const subscribers = new Set<() => void>();

function set(patch: Partial<Store> | ((s: Store) => Partial<Store>)) {
  const p = typeof patch === "function" ? patch(state) : patch;
  state = { ...state, ...p };
  subscribers.forEach((fn) => fn());
}

export function subscribe(fn: () => void): () => void {
  subscribers.add(fn);
  return () => void subscribers.delete(fn);
}

export function useStore<T>(select: (s: Store) => T): T {
  return useSyncExternalStore(subscribe, () => select(state));
}

export const getState = () => state;

let toastSeq = 0;
export function toast(t: Omit<Toast, "id">) {
  const id = ++toastSeq;
  set((s) => ({ toasts: [...s.toasts.slice(-2), { ...t, id }] }));
  setTimeout(() => dismissToast(id), t.tone === "error" ? 9000 : 4500);
}
export function dismissToast(id: number) {
  set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) }));
}

const runKeyByTid = new Map<number, string>();

/** The app itself is stopping the engine (quitting, or an update replaces it). */
let leaving = false;
export function leaveEngine(on = true) {
  leaving = on;
}
const crashes: number[] = [];
/** The engine crashed: start it again by itself, but not over and over. */
function startAgain() {
  const now = Date.now();
  while (crashes.length && now - crashes[0] > 5 * 60_000) crashes.shift();
  if (leaving || crashes.length >= 3) return;
  crashes.push(now);
  setTimeout(async () => {
    if (leaving || state.connected) return;
    await engine.restart().catch(() => {});
    toast({ tone: "warning", title: "The engine was restarted", body: "It had stopped. Your files are safe; a long job goes on where it was." });
  }, 1000 * crashes.length);
}

function onMessage(msg: EngineMessage) {
  switch (msg.event) {
    case "ready":
      set({ connected: true, engineError: null });
      refresh();
      break;
    case "engine_exit":
      set({ connected: false, task: null, auto: null, progress: null, confirm: null, engineError: String(msg.text || "stopped") });
      startAgain();
      break;
    case "log": {
      const tid = state.task?.tid ?? null;
      set((s) => {
        const logs = s.logs.length >= MAX_LOG ? s.logs.slice(-MAX_LOG + 500) : s.logs.slice();
        logs.push({ tid, text: String(msg.text ?? "") });
        return { logs };
      });
      break;
    }
    case "progress":
      if (msg.done) set({ progress: null });
      else
        set({
          progress: {
            current: Number(msg.current ?? 0),
            total: Number(msg.total ?? 1),
            message: String(msg.message ?? ""),
            eta: String(msg.eta ?? ""),
          },
        });
      break;
    case "task_started": {
      const info = msg as unknown as TaskInfo;
      const key = runKey(info.name, info.options);
      runKeyByTid.set(info.tid, key);
      set((s) => ({
        ...(info.options.auto ? { auto: info } : { task: info }),
        progress: null,
        runs: { ...s.runs, [key]: { ...info, status: "running", reports: [], startedAt: Date.now() } },
      }));
      break;
    }
    case "task_paused":
      set((s) => ({ task: s.task && { ...s.task, paused: !!msg.paused }, auto: s.auto && { ...s.auto, paused: !!msg.paused } }));
      break;
    case "report": {
      const tid = Number(msg.task);
      const key = runKeyByTid.get(tid);
      if (!key) break;
      set((s) => {
        const run = s.runs[key];
        if (!run) return {};
        return { runs: { ...s.runs, [key]: { ...run, reports: [...run.reports, { kind: String(msg.kind), data: msg.data, at: Date.now() }] } } };
      });
      break;
    }
    case "notice":
      toast({ tone: (msg.tone as Toast["tone"]) ?? "info", title: String(msg.title), body: String(msg.text ?? ""), page: msg.page ? String(msg.page) : undefined });
      break;
    case "changed":
      set((s) => ({ rev: s.rev + 1 }));
      refresh();
      break;
    case "confirm":
      set({ confirm: { cid: Number(msg.cid), text: String(msg.text), tid: state.task?.tid ?? null } });
      break;
    case "task_finished": {
      const tid = Number(msg.tid);
      const key = runKeyByTid.get(tid);
      const status = msg.status as Run["status"];
      set((s) => {
        const run = key ? s.runs[key] : undefined;
        return {
          task: null,
          auto: null,
          rev: s.rev + 1,
          progress: null,
          confirm: null,
          runs: run ? { ...s.runs, [key!]: { ...run, status, error: msg.error as string | null, seconds: Number(msg.seconds) } } : s.runs,
        };
      });
      refresh();
      if ((msg.options as TaskInfo["options"] | undefined)?.auto) break; // History has it
      // The Autopilot window says how it went itself.
      if (state.autopilot && (msg.name === "autopilot" || msg.name === "undo") && status !== "error") break;
      const title = String(msg.title);
      const preview = !!(msg.options as Record<string, unknown> | undefined)?.dry_run;
      if (status === "done" && msg.declined) toast({ tone: "info", title: "Nothing was changed", body: `${title} was cancelled before any files were touched.` });
      else if (status === "done")
        toast(
          preview
            ? { tone: "info", title: `${title}: preview ready`, body: "Nothing was changed. Review the results, then apply." }
            : { tone: "success", title: `${title} finished`, body: `Took ${formatSeconds(Number(msg.seconds))}` },
        );
      else if (status === "cancelled") toast({ tone: "warning", title: `${title} cancelled`, body: "Anything already done can be reverted from History." });
      else toast({ tone: "error", title: `${title} failed`, body: String(msg.error ?? "") });
      break;
    }
  }
}

/** Preview (dry run) and real runs of the same tool keep separate results. */
export function runKey(name: string, options: Record<string, unknown> = {}) {
  return options.dry_run ? `${name}:preview` : name;
}

export function formatSeconds(s: number) {
  if (!isFinite(s)) return "";
  if (s < 1) return "under a second";
  if (s < 60) return `${Math.round(s)}s`;
  return `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`;
}

/** "1 song", "12 songs". */
export const many = (n: number, one: string) => `${n.toLocaleString()} ${n === 1 ? one : one.endsWith("h") ? one + "es" : one + "s"}`;

export function formatBytes(n: number) {
  if (!n) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n >= 10 || i === 0 ? Math.round(n) : n.toFixed(1)} ${units[i]}`;
}

let refreshing: Promise<void> | null = null;
export function refresh() {
  if (refreshing) return refreshing;
  refreshing = engine
    .call<AppState>("get_state")
    .then((app) => set(app.task?.options.auto ? { app, auto: app.task } : { app, task: app.task ?? state.task }))
    .catch((e) => console.warn(e))
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

/** Everything on screen, read again. */
export function reloadAll() {
  set((s) => ({ rev: s.rev + 1 }));
  return refresh();
}

export async function runTask(name: string, options: Record<string, unknown> = {}) {
  try {
    await engine.call("run_task", { task: name, options });
  } catch (e) {
    toast({ tone: "error", title: "Couldn't start", body: (e as Error).message });
  }
}

/** Everything, on whatever was dropped: no questions, one undo. */
export async function startAutopilot(targets: string[], preview?: boolean) {
  if (!targets.length) return;
  set({ autopilot: true });
  const now = state.task?.title;
  try {
    const r = await engine.call<{ queued?: boolean }>("run_task", { task: "autopilot", options: { targets, dry_run: preview ?? !!state.app?.autopilot.preview }, queue: true });
    if (r.queued) toast({ tone: "info", title: "Autopilot is next", body: `It starts as soon as “${now}” is done.` });
  } catch (e) {
    toast({ tone: "error", title: "Couldn't start", body: (e as Error).message });
  }
}

export function showAutopilot(autopilot: boolean) {
  set({ autopilot });
}

export async function setAutopilot(change: Partial<AutopilotSettings>) {
  try {
    await engine.call("set_autopilot", change);
    await refresh();
  } catch (e) {
    toast({ tone: "error", title: "Couldn't save that", body: (e as Error).message });
  }
}

export async function pauseTask(on: boolean) {
  await engine.call("pause", { on });
}

/** Go on with a task that was stopped halfway, or forget it. */
export async function continueTask(id: string, go = true) {
  try {
    await engine.call(go ? "continue_task" : "drop_task", { id });
  } catch (e) {
    toast({ tone: "error", title: "Couldn't go on", body: (e as Error).message });
  }
  await refresh();
}

export async function cancelTask() {
  const r = await engine.call<{ ok: boolean }>("cancel");
  if (!r.ok) toast({ tone: "info", title: "This step can't be stopped halfway", body: "It will finish in a moment." });
}

export async function answerConfirm(ok: boolean) {
  const c = state.confirm;
  if (!c) return;
  set({ confirm: null });
  await engine.call("confirm_reply", { cid: c.cid, ok });
}

export async function setLibrary(path: string) {
  try {
    const { there } = await engine.call<{ there: boolean }>("is_folder", { path });
    if (!there && !(await askFirst({ title: "Make a new folder?", body: `There is no folder ${path}. If that is a typing mistake, choose Cancel. If its drive isn't connected, connect it first.`, yes: "Make the folder" }))) return;
    await engine.call("set_library_dir", { path, create: !there });
    await refresh();
    toast({ tone: "success", title: "Library folder changed", body: path });
  } catch (e) {
    toast({ tone: "error", title: "Couldn't use that folder", body: (e as Error).message });
  }
}

export async function setKey(name: KeyName, value: string) {
  try {
    const r = await engine.call<{ checked: boolean }>("set_api_key", { name, value });
    await refresh();
    if (value) toast(r.checked ? { tone: "success", title: "Key saved", body: "Google accepts it." } : { tone: "warning", title: "Key saved, but not checked", body: "Google couldn't be reached. It is used as soon as you are online." });
    return true;
  } catch (e) {
    toast({ tone: "error", title: "Key not saved", body: (e as Error).message });
    return false;
  }
}

export async function setQuickListening(on: boolean) {
  await engine.call("set_quick_listening", { on });
  await refresh();
}

/** Where djay Pro keeps its library ("" when it wasn't found), and whether its cues are copied by themselves. */
export interface DjayLink {
  path: string;
  auto: boolean;
}

export async function setLookAfter(on: boolean) {
  await engine.call("set_look_after", { on });
  await refresh();
}

export async function setSectionColors(colors: Record<string, string> | null) {
  try {
    await engine.call("set_section_colors", colors ? { colors } : { reset: true });
    await refresh();
  } catch (e) {
    toast({ tone: "error", title: "Couldn't save the colours", body: (e as Error).message });
  }
}

export async function openPath(path?: string, create = false) {
  await engine.call("open_path", { path, create });
}

export async function openUrl(url: string) {
  try {
    const { open } = await import("@tauri-apps/plugin-shell");
    await open(url);
  } catch {
    window.open(url, "_blank", "noopener");
  }
}

/** Tell the page that opens next what to show. */
export function browse(b: Partial<Browse>) {
  set({ browse: { filters: {}, ...b } });
}

export function clearLogs() {
  set({ logs: [] });
}

export async function connect() {
  engine.on(onMessage);
  await engine.start();
  // If "ready" was missed (e.g. a page reload while the engine kept running)
  // a ping tells us it's alive.
  try {
    await engine.call("ping");
    set({ connected: true });
    await refresh();
  } catch {
    /* waits for "ready" */
  }
}

// ── closing the window ─────────────────────────────────────────────────────

async function quitApp() {
  leaveEngine();
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("quit");
}

export function setQuitAsk(v: boolean) {
  set({ quitAsk: v });
}

/** Stop the running operation at a safe point, then quit. It goes on next time. */
export async function stopAndQuit() {
  leaveEngine();
  set({ quitAsk: false });
  if (state.task) {
    await engine.call("suspend").catch(() => undefined);
    if (state.confirm) await answerConfirm(false);
    const until = Date.now() + 30000;
    while (state.task && Date.now() < until) await new Promise((r) => setTimeout(r, 150));
  }
  await quitApp();
}

if (isTauri) {
  import("@tauri-apps/api/event").then(({ listen }) =>
    listen("close-requested", () => {
      if (state.task) set({ quitAsk: true });
      else quitApp();
    }),
  );
}

// ── drag & drop onto the window ───────────────────────────────────────────

// Anything dropped starts Autopilot, wherever it lands. The one exception is a
// folder field ([data-drop="page"]): a drop right on it only fills it in.
let dropSeq = 0;

/** Fill in the folder or file field of a page. */
export function fillField(page: string, value: string) {
  set({ drop: { page, value, seq: ++dropSeq } });
}
type Point = { x: number; y: number };

function fieldAt(at?: Point): HTMLElement | null {
  if (!at) return null;
  for (const el of document.elementsFromPoint(at.x, at.y)) {
    const field = el.closest<HTMLElement>("[data-drop]");
    if (field) return field;
  }
  return null;
}

export function setDragging(v: boolean, at?: Point) {
  const dragField = v ? (fieldAt(at)?.dataset.dropLabel ?? null) : null;
  if (state.dragging !== v || state.dragField !== dragField) set({ dragging: v, dragField });
}

export async function handleDrop(paths: string[], at?: Point) {
  const field = fieldAt(at);
  setDragging(false);
  if (!paths.length || !state.connected) return;
  const info = await engine.call<{ path: string; exists: boolean; is_dir: boolean; parent: string }[]>("inspect_paths", { paths });
  const existing = info.filter((i) => i.exists);
  if (!existing.length) return toast({ tone: "warning", title: "Nothing to read there", body: paths[0] });
  if (!field) return startAutopilot(paths.length > 50 ? paths : existing.map((i) => i.path));
  const value = field.dataset.dropFiles ? existing[0].path : (existing.find((i) => i.is_dir)?.path ?? existing[0].parent);
  fillField(field.dataset.drop!, value);
}

if (isTauri) {
  import("@tauri-apps/api/webview").then(({ getCurrentWebview }) =>
    getCurrentWebview().onDragDropEvent((e) => {
      const p = e.payload;
      if (p.type === "leave") return setDragging(false);
      const at = { x: p.position.x / window.devicePixelRatio, y: p.position.y / window.devicePixelRatio };
      if (p.type === "drop") handleDrop(p.paths, at);
      else setDragging(true, at);
    }),
  );
} else {
  // Browser development / UI tests have no real file paths; tests can
  // simulate a drop with window.__cratemateDrop(["C:/Music/New"]).
  Object.assign(window, { __cratemateDrop: handleDrop, __cratemateDrag: setDragging });
}
