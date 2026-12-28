// Auto-Cue & Energy Crates: pick tracks, preview their sections and cues on a
// timeline, adjust them, then write everything to the files and Serato.
import { useEffect, useMemo, useState } from "react";
import { GraduationCap, Eye, ListStart, Loader2, Merge, Mic2, Minus, Palette, Play, Plus, RotateCcw, Scissors, ShieldCheck, Trash2, X } from "lucide-react";
import { askFirst } from "./ask";
import { useTrap } from "./dialogs";
import { crateForSerato } from "./library";
import { engine } from "./engine";
import { Nav, PageHead, RunStatus, usePersisted } from "./pages";
import { refresh, Run, runKey, runTask, setQuickListening, setSectionColors, toast, useStore } from "./store";
import { useEngine } from "./tracks";
import { Callout, Empty, Option, PathField, Stat } from "./ui";

export interface Section {
  label: string;
  start_sec: number;
  end_sec: number;
  start_bar: number;
  bar_count: number;
  energy_1_to_10: number;
  /** The energy was set by hand. */
  energy_set?: boolean;
  has_vocals: boolean;
  /** 0–1 per stem; null without the listening models. */
  stem_energy?: Record<"drums" | "bass" | "vocals" | "other", number> | null;
  color: string;
}
/** What a section is, in one line. */
export function about(s: Section) {
  const stems = s.stem_energy && ` · ${Object.entries(s.stem_energy).map(([k, v]) => `${k} ${Math.round(v * 100)}%`).join(", ")}`;
  return `${s.label} · ${s.bar_count} bars · ${clock(s.start_sec)}–${clock(s.end_sec)} · energy ${s.energy_1_to_10} · ${s.has_vocals ? "vocals" : "no vocals"}${stems || ""}`;
}
export interface Cue {
  slot: number;
  name: string;
  bar: number;
  sec: number;
  color: string;
}
export interface Point {
  bar: number;
  sec: number;
}
export interface Track {
  path: string;
  file: string;
  status: string;
  error?: string;
  /** As Serato wrote it into the file. */
  bpm?: number | null;
  steady: boolean;
  duration: number;
  downbeats: number[];
  sections: Section[];
  vocal_segments: [number, number][];
  cues: Cue[];
  peak_energy: number;
  intro_bars: number;
  vocal_tag: string;
  lufs?: number | null;
  mix_in?: Point | null;
  mix_out?: Point | null;
  vocal_in?: Point | null;
  vocal_out?: Point | null;
  comment_preview: string;
  serato_crates: string[];
  /** Its sections were corrected by hand. */
  corrected?: boolean;
  /** What found the sections. */
  source?: "models" | "offline" | "earlier";
  has_cues: boolean;
  can_cue: boolean;
}
interface Mark {
  label: string;
  bar: number;
  energy?: number;
}
export interface Edit {
  sections?: Mark[];
  cues?: { slot: number; bar: number; name?: string }[];
}
interface Crate {
  name: string;
  file: string;
  tracks: number;
}
type Source = "library" | "crates" | "crate" | "path";

const PAGE = 25;
export const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const plural = (n: number, one: string, many = one + "s") => `${n.toLocaleString()} ${n === 1 ? one : many}`;

// Changes made in the preview, kept while you visit other pages.
const kept: { tid: number; edits: Record<string, Edit>; tracks: Record<string, Track>; skip: Record<string, boolean> } = { tid: 0, edits: {}, tracks: {}, skip: {} };

/** Black or white, whichever reads better on a colour. */
export function ink(hex: string) {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.2 ? "#0b0c0f" : "#ffffff";
}

export function AutoCuePage({ nav }: { nav: Nav }) {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const progress = useStore((s) => s.progress);
  const runs = useStore((s) => s.runs);
  const drop = useStore((s) => s.drop);
  const [source, setSource] = usePersisted<Source>("cm.auto-cue.source", "library");
  const [folder, setFolder] = usePersisted<string>("cm.auto-cue.folder", "");
  const [crate, setCrate] = usePersisted<string>("cm.auto-cue.crate", "");
  const [preset, setPreset] = usePersisted<string>("cm.auto-cue.preset", "automatic");
  const [overwrite, setOverwrite] = usePersisted("cm.auto-cue.overwrite", false);
  const [serato, setSerato] = useState<{ found: boolean; crates: Crate[] } | null>(null);
  const [learning, setLearning] = useState(false);

  useEffect(() => {
    engine.call<{ found: boolean; crates: Crate[] }>("serato_crates").then(setSerato).catch(() => setSerato({ found: false, crates: [] }));
  }, [app?.library_dir, task]);
  useEffect(() => {
    if (drop && drop.page === "auto-cue") {
      setFolder(drop.value);
      setSource("path");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [drop?.seq]);

  const custom = app?.cue_presets?.custom ?? {};
  const chosen = preset in custom || preset in (app?.cue_presets?.builtin ?? { automatic: "" }) ? preset : "automatic";
  const preview = runs[runKey("tracksense_analyze", { dry_run: true })];
  const applied = runs[runKey("tracksense_apply")];
  const run: Run | undefined = !applied ? preview : !preview || applied.startedAt > preview.startedAt ? applied : preview;
  if (preview && kept.tid !== preview.tid) Object.assign(kept, { tid: preview.tid, edits: {}, tracks: {}, skip: {} });

  const targets = source === "library" ? [] : source === "crates" ? ["all-crates"] : source === "crate" ? [crate] : [folder.trim()];
  const nothingChosen = (source === "library" && !app?.track_count) || targets.some((t) => !t) || (source === "crates" && !serato?.crates.length);
  const mine = !!task?.name.startsWith("tracksense");
  const missing = app && !app.ffmpeg;
  const blocked = !!task || !!missing || nothingChosen;
  const settings = JSON.stringify([targets, chosen]);
  const previewSettings = preview && JSON.stringify([preview.options.targets, preview.options.preset]);

  const noBpm = useEngine<{ issues: { id: string; count: number }[] }>("library_health", {}).data?.issues.find((i) => i.id === "no_bpm")?.count ?? 0;
  const start = async (apply: boolean) => {
    const seen = preview?.status === "done" && settings === previewSettings;
    if (apply && source === "library" && !seen && !(await askFirst({
      title: `Set cues for ${plural(app?.track_count ?? 0, "track")}?`,
      yes: "Write cues & tags",
      body: `This is your whole library, and you haven't seen a preview of it. Songs with cues of their own ${overwrite ? "get new ones, because Overwrite is on" : "keep them"}. You can undo it from History.`,
    }))) return;
    runTask(apply ? "tracksense_apply" : "tracksense_analyze", {
      targets,
      preset: chosen,
      cues: true,
      comments: true,
      crates: true,
      overwrite,
      dry_run: !apply,
      ...(apply ? { edits: kept.edits, exclude: Object.keys(kept.skip).filter((p) => kept.skip[p]) } : {}),
    });
  };
  const removePreset = async () => {
    await engine.call("delete_cue_preset", { name: chosen });
    setPreset("automatic");
    await refresh();
  };

  return (
    <div className="page">
      <PageHead
        icon={<ListStart size={22} />}
        title="Auto-Cue & Energy Crates"
        sub="Finds each track's sections and the exact beat they start on, then sets colour-coded Serato hot cues, an energy comment and energy crates. Check and adjust everything before it's written."
      />
      {missing && (
        <Callout>
          This needs FFmpeg. {app.ffmpeg_hint}
        </Callout>
      )}

      <div className="cols">
        <div className="card" data-drop="auto-cue" data-drop-label="Auto-Cue" data-drop-files>
          <label className="field-label">Which tracks?</label>
          <div className="segmented" role="radiogroup" aria-label="Which tracks">
            {(
              [
                ["library", "Whole library"],
                ["crates", "All Serato crates"],
                ["crate", "One crate"],
                ["path", "Folder or track"],
              ] as [Source, string][]
            ).map(([v, label]) => (
              <button key={v} role="radio" aria-checked={source === v} className={source === v ? "on" : ""} onClick={() => setSource(v)} data-testid={`source-${v}`}>
                {label}
              </button>
            ))}
          </div>
          <div style={{ margin: "10px 0 16px" }}>
            {source === "library" && <div className="field-help">{app ? `${plural(app.track_count, "track")} in ${app.library_dir}` : ""}</div>}
            {(source === "crates" || source === "crate") && serato && !serato.crates.length && (
              <div className="field-help">{serato.found ? "Serato has no crates yet." : "No Serato library was found on this library's drive or in your Music folder."}</div>
            )}
            {source === "crates" && !!serato?.crates.length && <div className="field-help">{plural(serato.crates.length, "crate")}. A track in several crates is analysed and cued once.</div>}
            {source === "crate" && !!serato?.crates.length && (
              <select className="input" value={crate} onChange={(e) => setCrate(e.target.value)} aria-label="Serato crate" data-testid="crate-select">
                <option value="">Choose a crate…</option>
                {serato.crates.map((c) => (
                  <option key={c.file} value={c.file}>
                    {c.name} ({c.tracks})
                  </option>
                ))}
              </select>
            )}
            {source === "path" && <PathField value={folder} onChange={setFolder} placeholder="C:\Users\you\Music\New tracks" dialogTitle="Folder or track" testId="auto-cue-folder" />}
          </div>

          <label className="field-label" htmlFor="cue-preset">
            Cue points
          </label>
          <div className="row wrap">
            <select id="cue-preset" className="input" style={{ width: 240 }} value={chosen} onChange={(e) => setPreset(e.target.value)} data-testid="cue-preset">
              {Object.entries(app?.cue_presets?.builtin ?? {}).map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
              {Object.keys(custom).length > 0 && (
                <optgroup label="Your presets">
                  {Object.keys(custom).map((n) => (
                    <option key={n}>{n}</option>
                  ))}
                </optgroup>
              )}
            </select>
            <button className="btn" onClick={() => setLearning(true)} disabled={!!task || !!missing} data-testid="learn">
              <GraduationCap size={15} /> Learn from my cues
            </button>
            {chosen in custom && (
              <button className="btn ghost icon" onClick={removePreset} title={`Delete “${chosen}”`} aria-label={`Delete ${chosen}`}>
                <Trash2 size={15} />
              </button>
            )}
          </div>
          <div className="field-help" style={{ marginBottom: 14 }}>
            {chosen in custom
              ? custom[chosen].slots.map((r) => `${r.slot} ${r.section}${r.nth > 1 ? ` (${r.nth})` : ""}${r.offset ? ` ${r.offset > 0 ? "+" : "−"} ${Math.abs(r.offset)}` : ""}`).join(" · ")
              : chosen === "mix_points"
                ? "Where to mix in and out, the drop or chorus, where vocals come and go, breakdown and build-up; free pads warn 16 and 8 bars before mixing out."
                : chosen === "vocal_sections"
                  ? "Intro, verses, choruses, vocal break, bridge and outro."
                  : "Mix-in and mix-out, where vocals come and go, and the biggest moments of each track, in order. All on the first beat of a bar."}
          </div>

          {app?.tracksense.models && (
            <Option title="Exact listening (slow)" help="Off: a few seconds a song. On: larger models separate vocals, drums and bass first, which takes a minute or more a song without a good graphics card. Also used by Autopilot." on={!app.tracksense.quick} onChange={(on) => setQuickListening(!on)} />
          )}
          <Option title="Overwrite existing cues" help="Off: tracks that already have cues keep them. Loops and beatgrids are always kept." on={overwrite} onChange={setOverwrite} />

          {noBpm > 0 && source === "library" && (
            <Callout tone="info" action={<button className="btn sm" disabled={!!task} onClick={() => crateForSerato("no_bpm")} data-testid="bpm-crate">Crate for Serato</button>}>
              {plural(noBpm, "track")} {noBpm === 1 ? "has" : "have"} no BPM yet. Analyse {noBpm === 1 ? "it" : "them"} in Serato first: cues land more surely on the beat then.
            </Callout>
          )}

          <div className="row" style={{ marginTop: 18 }}>
            <button className="btn lg" disabled={blocked} onClick={() => start(false)} data-testid="preview">
              <Eye size={16} /> Preview
            </button>
            <button className="btn primary lg" disabled={blocked} onClick={() => start(true)} data-testid="run">
              {task?.name === "tracksense_apply" ? <Loader2 size={16} className="spin" /> : <Play size={16} />} Write cues & tags
            </button>
            {task && !mine && <span className="small muted">Waiting for “{task.title}” to finish…</span>}
          </div>
        </div>

        <div className="card">
          <div className="card-title">How it works</div>
          <ol className="steps">
            <li>Finds the bars, then where the music changes. BPM and key stay as Serato wrote them.</li>
            <li>{HOW[app?.tracksense.using ?? "models"]}</li>
            <li>Click a section in the preview to rename, split or merge it, or to move cues.</li>
            <li>Writes cues, comments and crates when you press “Write cues & tags”.</li>
          </ol>
          <div className="small muted" style={{ marginTop: 10 }}>
            Section names are an estimate made by listening, so check a few first. Each track is listened to once; after that it's remembered.
          </div>
          <div className="row small" style={{ marginTop: 10, color: "var(--green)", alignItems: "flex-start" }}>
            <ShieldCheck size={16} style={{ flex: "none", marginTop: 1 }} />
            <span>Everything can be undone from History. Serato's crates are backed up first.</span>
          </div>
        </div>
      </div>

      <div className="card" style={{ marginTop: 16 }} data-testid="results">
        <div className="row" style={{ marginBottom: 14 }}>
          <div className="card-title" style={{ margin: 0 }}>
            Results
          </div>
          {run && (
            <>
              <span className={`badge ${run === preview ? "accent" : ""}`}>{run === preview ? "Preview" : "Applied"}</span>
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
        {run === preview && preview?.status === "done" && settings !== previewSettings && (
          <Callout tone="info">The tracks or cue preset changed since this preview. Preview again to see the new result — it's quick now.</Callout>
        )}
        {run ? (
          <Results key={run.tid} run={run} editable={run === preview && !task} preset={chosen} />
        ) : (
          <Empty icon={<ListStart size={30} />} title="No results yet">
            Start with Preview to see each track's sections and cues.
          </Empty>
        )}
        {!app?.library_exists && source === "library" && (
          <button className="btn sm" onClick={() => nav("settings/general")}>
            Choose your library folder
          </button>
        )}
      </div>
      {learning && <LearnDialog crates={serato?.crates ?? []} close={() => setLearning(false)} done={setPreset} />}
    </div>
  );
}

const HOW = {
  models: "Models on this PC separate vocals, drums, bass and the rest, name each section, score its energy 1–10 and mark where vocals are. Nothing is sent anywhere.",
  offline: "Names each section from loudness and bass, scores its energy 1–10 and marks where vocals are.",
};

function Results({ run, editable, preset }: { run: Run; editable: boolean; preset: string }) {
  const [shown, setShown] = useState(PAGE);
  const [query, setQuery] = useState("");
  const [, redraw] = useState(0);
  const tracks = useMemo(() => run.reports.filter((r) => r.kind === "tracksense_track").map((r) => r.data as Track), [run.reports]);
  const summary = run.reports.find((r) => r.kind === "tracksense_summary")?.data;
  if (!tracks.length)
    return run.status === "running" ? (
      <div className="small muted">Listening to the first tracks…</div>
    ) : (
      <Empty icon={<ListStart size={30} />} title={run.status === "error" ? "That didn't work" : "No tracks found"}>{run.error ?? "Nothing to analyse there."}</Empty>
    );
  const words = query.trim().toLowerCase();
  const list = words ? tracks.filter((t) => t.file.toLowerCase().includes(words)) : tracks;

  const change = async (t: Track, edit: Edit | null) => {
    try {
      const data = await engine.call<Track>("tracksense_update", { path: t.path, preset, edit });
      if (edit) kept.edits[t.path] = edit;
      else delete kept.edits[t.path];
      kept.tracks[t.path] = { ...t, ...data };
      redraw((n) => n + 1);
    } catch (e) {
      toast({ tone: "error", title: "Couldn't change that", body: (e as Error).message });
    }
  };

  return (
    <>
      {summary && (
        <div className="grid grid-4" style={{ marginBottom: 16 }}>
          <Stat label="Tracks analysed" value={summary.tracks} tone="accent" testId="stat-tracks-analysed" />
          {summary.dry_run ? <Stat label="Keep their own cues" value={summary.kept} /> : <Stat label="Cues written" value={summary.cued} tone="green" testId="stat-cued" />}
          {summary.dry_run ? <Stat label="Serato crates" value={summary.crates.length} foot={summary.crates.length ? "to add tracks to" : ""} /> : <Stat label="Comments written" value={summary.commented} tone="green" />}
          <Stat label="Skipped" value={summary.failed} tone={summary.failed ? "amber" : undefined} />
        </div>
      )}
      {summary?.crate_error && <Callout tone="error">Serato crates were not changed. {summary.crate_error}</Callout>}
      {summary?.crates.length > 0 && (
        <div className="group" style={{ marginBottom: 14 }}>
          <div className="group-title">Serato crates</div>
          <div className="genre-chips" style={{ marginTop: 0 }}>
            {summary.crates.map((c: { crate: string; added: number }) => (
              <span className="badge" key={c.crate}>
                {c.crate} · +{c.added}
              </span>
            ))}
          </div>
        </div>
      )}
      {tracks.length > 8 && <input className="input" style={{ marginBottom: 12 }} placeholder="Find a track" aria-label="Find a track" value={query} onChange={(e) => setQuery(e.target.value)} />}
      {list.slice(0, shown).map((t) => (
        <TrackCard
          key={t.path}
          track={editable ? (kept.tracks[t.path] ?? t) : t}
          edit={kept.edits[t.path]}
          editable={editable}
          skip={editable && !!kept.skip[t.path]}
          onSkip={() => {
            kept.skip[t.path] = !kept.skip[t.path];
            redraw((n) => n + 1);
          }}
          onEdit={(e) => change(t, e)}
        />
      ))}
      {list.length > shown && (
        <button className="btn" style={{ marginTop: 12 }} onClick={() => setShown(shown + PAGE)}>
          Show more ({list.length - shown} left)
        </button>
      )}
    </>
  );
}

const TRACK_STATUS: Record<string, [string, string]> = {
  written: ["Written", "green"],
  kept: ["Own cues kept", ""],
  analyzed: ["No change", ""],
  failed: ["Skipped", "amber"],
};

function TrackCard({ track: t, edit, editable, skip, onSkip, onEdit }: { track: Track; edit?: Edit; editable: boolean; skip: boolean; onSkip: () => void; onEdit: (e: Edit | null) => void }) {
  const [open, setOpen] = useState<number | null>(null); // start bar of the section being edited
  if (t.status === "failed")
    return (
      <div className="group ts-track">
        <div className="row">
          <span className="ts-name ellipsis">{t.file}</span>
          <span className="spacer" />
          <span className="badge amber">Skipped</span>
        </div>
        <div className="small muted">{t.error}</div>
      </div>
    );
  const [label, tone] = TRACK_STATUS[t.status] ?? [];
  const at = (s: number) => `${(Math.min(s, t.duration) / t.duration) * 100}%`;
  const section = t.sections.find((s) => s.bar_count > 0 && s.start_bar === open);
  return (
    <div className={`group ts-track ${skip ? "skipped" : ""}`} data-testid="ts-track">
      <div className="row wrap">
        <span className="ts-name ellipsis" title={t.path}>
          {t.file}
        </span>
        <span className="spacer" />
        {t.has_cues && t.status === "preview" && <span className="badge">Has its own cues</span>}
        {!t.can_cue && <span className="badge">No cues in this file type</span>}
        {!t.steady && (
          <span className="badge amber" title="The tempo drifts, so bars are followed one by one">
            Tempo drifts
          </span>
        )}
        {!!t.bpm && <span className="badge">{Math.round(t.bpm * 10) / 10} BPM</span>}
        <span className="badge energy" style={{ "--e": t.peak_energy } as React.CSSProperties} title="Peak energy, 1–10">
          E{t.peak_energy}
        </span>
        <span className="badge" title="Intro length in bars">
          {t.intro_bars}B intro
        </span>
        <span className="badge">{t.vocal_tag === "Vocal" ? "Vocal" : "Instrumental"}</span>
        {t.source === "offline" && (
          <span className="badge amber" title="Found with the quick analysis on this PC, so names are often wrong. The listening models, which come with the installer, are much better.">
            Quick analysis
          </span>
        )}
        {label && <span className={`badge ${tone}`}>{label}</span>}
        {editable && edit && (
          <button className="btn ghost sm" onClick={() => onEdit(null)} title="Drop the changes made here">
            <RotateCcw size={13} /> Reset
          </button>
        )}
        {editable && <Corrected track={t} edit={edit} onEdit={onEdit} />}
        {editable && (
          <button className="btn ghost sm" onClick={onSkip}>
            {skip ? "Include" : "Skip"}
          </button>
        )}
      </div>

      <div className="ts-strip">
        <div className="ts-vocals" title="Vocals">
          {t.vocal_segments.map(([a, b]) => (
            <span key={a} style={{ left: at(a), width: `${((b - a) / t.duration) * 100}%` }} title={`Vocals ${clock(a)}–${clock(b)}`} />
          ))}
        </div>
        <div className="ts-sections">
          {t.sections.map((s, i) => (
            <button
              key={i}
              className={`ts-section ${s.bar_count === 0 ? "silence" : ""} ${s.bar_count > 0 && s.start_bar === open ? "open" : ""}`}
              style={{ width: `${((s.end_sec - s.start_sec) / t.duration) * 100}%`, background: s.color, color: ink(s.color) }}
              disabled={!editable || s.bar_count === 0}
              onClick={() => setOpen(open === s.start_bar ? null : s.start_bar)}
              title={about(s)}
              data-testid="ts-section"
            >
              {s.bar_count > 0 && (
                <>
                  <span className="ts-label">
                    {s.label} · {s.bar_count}B
                  </span>
                  <span className="ts-time">
                    {clock(s.start_sec)}
                    {s.has_vocals && <Mic2 size={11} aria-label="Has vocals" />}
                  </span>
                </>
              )}
            </button>
          ))}
        </div>
        <div className="ts-cues">
          {t.cues.map((c, i) => {
            const next = t.cues.filter((o) => o.sec > c.sec).reduce((m, o) => Math.min(m, o.sec), t.duration);
            return (
              <span key={c.slot} className="ts-cue" style={{ left: at(c.sec), maxWidth: `${((next - c.sec) / t.duration) * 100}%` }} title={`Hot cue ${c.slot}: ${c.name} at ${clock(c.sec)}`} data-testid={i === 0 ? "ts-cue-first" : undefined}>
                <b style={{ background: c.color, color: ink(c.color) }}>{c.slot}</b>
                <span className="ellipsis">{c.name}</span>
              </span>
            );
          })}
        </div>
      </div>

      {editable && section && <SectionEditor key={section.start_bar} track={t} section={section} edit={edit} onEdit={onEdit} move={setOpen} />}
      <div className="small muted selectable" style={{ marginTop: 8 }}>
        {t.comment_preview}
      </div>
    </div>
  );
}

/** Shown on tracks whose sections were put right by hand; one click goes back to the detected ones. */
export function Corrected({ track, edit, onEdit }: { track: Track; edit?: Edit; onEdit: (e: Edit | null) => void }) {
  if (!track.corrected || edit?.sections) return null;
  return (
    <span className="badge accent" title="Your corrections are kept, also when the track is analysed again or moved" data-testid="corrected">
      Sections corrected
      <button className="link" onClick={() => onEdit({ ...edit, sections: [] })} data-testid="use-detected">
        Use detected
      </button>
    </span>
  );
}

export function SectionEditor({ track: t, section: s, edit, onEdit, move }: { track: Track; section: Section; edit?: Edit; onEdit: (e: Edit | null) => void; move: (bar: number | null) => void }) {
  const colors = useStore((st) => st.app?.section_defaults) ?? {};
  const [bar, setBar] = useState(0); // offset inside the section
  const marks: Mark[] = edit?.sections?.length ? edit.sections : t.sections.filter((x) => x.bar_count > 0).map((x) => ({ label: x.label, bar: x.start_bar, ...(x.energy_set ? { energy: x.energy_1_to_10 } : {}) }));
  const i = marks.findIndex((m) => m.bar === s.start_bar);
  const cues = edit?.cues ?? t.cues.map(({ slot, bar: b, name }) => ({ slot, bar: b, name }));
  const here = s.start_bar + bar;
  const pad = cues.find((c) => c.bar === here)?.slot ?? 0;
  if (i < 0) return null;

  const setMarks = (next: Mark[]) => onEdit({ ...edit, sections: next });
  const patch = (p: Partial<Mark>) => setMarks(marks.map((m, k) => (k === i ? { ...m, ...p } : m)));
  const setPad = (slot: number) => {
    const rest = cues.filter((c) => c.bar !== here && c.slot !== slot);
    onEdit({ ...edit, sections: edit?.sections, cues: slot ? [...rest, { slot, bar: here }] : rest });
  };
  const offsets = Array.from({ length: s.bar_count }, (_, k) => k);
  return (
    <div className="ts-editor" data-testid="ts-editor">
      <div className="ts-field">
        <label>Section</label>
        <select className="input" value={s.label} onChange={(e) => patch({ label: e.target.value })} data-testid="ts-relabel">
          {Object.keys(colors).map((l) => (
            <option key={l}>{l}</option>
          ))}
        </select>
      </div>
      <div className="ts-field">
        <label>Energy</label>
        <div className="row" style={{ gap: 4 }}>
          <button className="btn sm icon" aria-label="Less energy" disabled={s.energy_1_to_10 <= 1} onClick={() => patch({ energy: s.energy_1_to_10 - 1 })}>
            <Minus size={13} />
          </button>
          <b style={{ width: 22, textAlign: "center" }} data-testid="ts-energy">
            {s.energy_1_to_10}
          </b>
          <button className="btn sm icon" aria-label="More energy" disabled={s.energy_1_to_10 >= 10} onClick={() => patch({ energy: s.energy_1_to_10 + 1 })}>
            <Plus size={13} />
          </button>
        </div>
      </div>
      <div className="ts-field">
        <label>At bar</label>
        <select className="input" value={bar} onChange={(e) => setBar(Number(e.target.value))} data-testid="ts-bar">
          {offsets.map((k) => (
            <option key={k} value={k}>
              {k === 0 ? "Start" : `+ ${k}`} · {clock(t.downbeats[s.start_bar + k])}
            </option>
          ))}
        </select>
      </div>
      <div className="ts-field">
        <label>Hot cue there</label>
        <select className="input" value={pad} onChange={(e) => setPad(Number(e.target.value))} disabled={s.label === "Trim"} data-testid="ts-pad">
          <option value={0}>None</option>
          {[1, 2, 3, 4, 5, 6, 7, 8].map((n) => (
            <option key={n} value={n}>
              Pad {n}
              {cues.some((c) => c.slot === n && c.bar !== here) ? " (move here)" : ""}
            </option>
          ))}
        </select>
      </div>
      <button className="btn sm" disabled={bar === 0} title={bar === 0 ? "Choose a bar inside the section first" : undefined} onClick={() => setMarks([...marks, { ...marks[i], bar: here }].sort((a, b) => a.bar - b.bar))} data-testid="ts-split">
        <Scissors size={13} /> Split at bar
      </button>
      <button
        className="btn sm"
        disabled={i === 0}
        onClick={() => {
          move(marks[i - 1].bar);
          setMarks(marks.filter((_, k) => k !== i));
        }}
        data-testid="ts-merge"
      >
        <Merge size={13} /> Merge with previous
      </button>
      <span className="spacer" />
      <button className="btn ghost sm icon" onClick={() => move(null)} aria-label="Close">
        <X size={14} />
      </button>
    </div>
  );
}

function LearnDialog({ crates, close, done }: { crates: Crate[]; close: () => void; done: (preset: string) => void }) {
  const task = useStore((s) => s.task);
  const progress = useStore((s) => s.progress);
  const run = useStore((s) => s.runs["tracksense_learn_preset"]);
  const trap = useTrap<HTMLDivElement>();
  const [crate, setCrate] = useState("");
  const [folder, setFolder] = useState("");
  const [name, setName] = useState("My cues");
  const [tid, setTid] = useState<number | null>(null); // runs before this one don't count
  const mine = run && tid !== null && run.tid > tid ? run : null;
  const result = mine?.reports.find((r) => r.kind === "tracksense_preset")?.data;
  const running = mine?.status === "running";
  useEffect(() => {
    if (result && mine?.status === "done") done(result.name);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mine?.status]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [close]);
  return (
    <div className="overlay" role="dialog" aria-modal aria-labelledby="learn-title" ref={trap} data-testid="learn-dialog">
      <div className="modal">
        <div className="modal-head">
          <div className="modal-icon" style={{ background: "var(--accent-soft)", color: "var(--accent-hover)" }}>
            <GraduationCap size={20} />
          </div>
          <div>
            <div style={{ fontWeight: 700, fontSize: 17 }} id="learn-title">
              Learn from my cues
            </div>
            <div className="small muted">Reads tracks you cued yourself in Serato and finds where each pad usually lands. Your files aren't changed.</div>
          </div>
        </div>
        <div className="modal-body">
          {result ? (
            <>
              <p style={{ marginTop: 0 }}>
                <strong>“{result.name}”</strong> is saved and selected. Learned from {plural(result.tracks, "track")}:
              </p>
              {result.support.map((r: { slot: number; name: string; nth: number; tracks: number; of: number }) => (
                <div className="file-line" key={r.slot}>
                  <span className="badge accent">{r.slot}</span> {r.name}
                  {r.nth > 1 && ` (number ${r.nth})`}
                  <span className="spacer" />
                  <span className="muted small">
                    {r.tracks} of {plural(r.of, "track")}
                  </span>
                </div>
              ))}
            </>
          ) : (
            <>
              {crates.length > 0 && (
                <>
                  <label className="field-label" htmlFor="learn-crate">
                    Serato crate
                  </label>
                  <select
                    id="learn-crate"
                    className="input"
                    value={crate}
                    onChange={(e) => {
                      setCrate(e.target.value);
                      setFolder("");
                    }}
                  >
                    <option value="">Choose a crate…</option>
                    {crates.map((c) => (
                      <option key={c.file} value={c.file}>
                        {c.name} ({c.tracks})
                      </option>
                    ))}
                  </select>
                  <div className="field-help" style={{ margin: "8px 0" }}>
                    or
                  </div>
                </>
              )}
              <label className="field-label">Folder</label>
              <PathField
                value={folder}
                onChange={(v) => {
                  setFolder(v);
                  setCrate("");
                }}
                placeholder="A folder of tracks you've cued"
                dialogTitle="Folder of cued tracks"
                testId="learn-folder"
              />
              <label className="field-label" style={{ marginTop: 14 }} htmlFor="learn-name">
                Preset name
              </label>
              <input id="learn-name" className="input" value={name} maxLength={40} onChange={(e) => setName(e.target.value)} />
              {running && (
                <div className="small muted" style={{ marginTop: 12 }}>
                  {progress ? `${progress.current}/${progress.total} · ${progress.message}` : "Starting…"}
                </div>
              )}
              {mine?.status === "error" && (
                <div style={{ marginTop: 12 }}>
                  <Callout tone="error">{mine.error}</Callout>
                </div>
              )}
            </>
          )}
        </div>
        <div className="modal-foot">
          <button className="btn" onClick={close}>
            {result ? "Done" : "Close"}
          </button>
          {!result && (
            <button
              className="btn primary"
              disabled={!!task || !(crate || folder.trim()) || !name.trim()}
              onClick={() => {
                setTid(run?.tid ?? 0);
                runTask("tracksense_learn_preset", { source: crate || folder.trim(), name: name.trim() });
              }}
              data-testid="learn-start"
            >
              {running ? <Loader2 size={15} className="spin" /> : <GraduationCap size={15} />} Learn
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export function SectionColorsCard() {
  const app = useStore((s) => s.app);
  if (!app?.section_colors) return null;
  const changed = Object.keys(app.section_defaults).some((k) => app.section_defaults[k] !== app.section_colors[k]);
  return (
    <div className="card" data-testid="section-colors">
      <div className="card-title">
        <Palette size={16} /> Section colours
      </div>
      <div className="card-sub">Used on the Auto-Cue timeline and for the hot cues it writes.</div>
      <div className="ts-colors">
        {Object.entries(app.section_colors).map(([label, color]) => (
          <label key={label}>
            <input type="color" key={color} defaultValue={color.toLowerCase()} aria-label={label} onBlur={(e) => e.target.value.toUpperCase() !== color && setSectionColors({ [label]: e.target.value })} />
            {label}
          </label>
        ))}
      </div>
      {changed && (
        <button className="btn ghost sm" style={{ marginTop: 12 }} onClick={() => setSectionColors(null)}>
          <RotateCcw size={14} /> Reset
        </button>
      )}
    </div>
  );
}
