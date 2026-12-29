// One track up close: player, waveform in section colours, vocals, hot cues,
// and corrections that are written to the file.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { AudioWaveform, ChevronDown, ChevronRight, ChevronUp, Loader2, Mic2, Pause, PencilLine, Play, Repeat, RotateCcw, Save, Volume2, X } from "lucide-react";
import { about, clock, Corrected, Cue, Edit, ink, Section, SectionEditor, Track as Analysed } from "./autocue";
import { SectionJumps, SectionMeter } from "./sections";
import { engine } from "./engine";
import { usePersisted } from "./pages";
import { Cover } from "./cover";
import { runTask, toast, useStore } from "./store";
import { shortTitle, Track, useEngine } from "./tracks";

interface Wave {
  duration: number;
  peaks: number[];
}
interface Inspect {
  track: Analysed | null;
  cues: Omit<Cue, "bar">[];
}

// One player for the whole app: opening another track stops the last one.
let audio: HTMLAudioElement | null = null;
let gain: GainNode | null = null;
let context: AudioContext | null = null;
function player() {
  if (!audio) {
    audio = new Audio();
    audio.crossOrigin = "anonymous";
    audio.preload = "auto";
  }
  return audio;
}
/** Sound goes through WebAudio, so jumps fade for a moment instead of clicking. */
function wire() {
  if (context) return void context.resume();
  context = new AudioContext();
  gain = context.createGain();
  context.createMediaElementSource(player()).connect(gain).connect(context.destination);
}
function dip(volume: number) {
  if (!gain || !context) return;
  const t = context.currentTime;
  gain.gain.cancelScheduledValues(t);
  gain.gain.setValueAtTime(0, t);
  gain.gain.linearRampToValueAtTime(volume, t + 0.02);
}

/** Loads the track: over the local address, or as data when that is refused. */
function useAudio(path: string) {
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  const [playing, setPlaying] = useState(false);
  useEffect(() => {
    const el = player();
    let gone = false;
    let blob = "";
    let second = false;
    let loaded = false; // then the slower way is no longer needed
    setState("loading");
    el.pause();
    const asData = async () => {
      if (gone || second) return;
      second = true;
      try {
        const d = await engine.call<{ type: string; base64: string }>("audio_data", { path });
        if (gone || loaded) return;
        blob = URL.createObjectURL(new Blob([Uint8Array.from(atob(d.base64), (c) => c.charCodeAt(0))], { type: d.type }));
        el.src = blob;
      } catch {
        if (!gone) setState("error");
      }
    };
    const ready = () => {
      clearTimeout(slow);
      loaded = true;
      setState("ready");
    };
    const failed = () => {
      loaded = false;
      second ? setState("error") : asData();
    };
    const slow = setTimeout(asData, 6000);
    const on = () => setPlaying(!el.paused);
    el.addEventListener("loadedmetadata", ready);
    el.addEventListener("error", failed);
    for (const e of ["play", "pause", "ended"]) el.addEventListener(e, on);
    engine
      .call<{ url: string }>("play_url", { path })
      .then((r) => !gone && !second && (el.src = r.url))
      .catch(() => !gone && setState("error"));
    return () => {
      gone = true;
      clearTimeout(slow);
      el.removeEventListener("loadedmetadata", ready);
      el.removeEventListener("error", failed);
      for (const e of ["play", "pause", "ended"]) el.removeEventListener(e, on);
      el.pause();
      el.removeAttribute("src");
      el.load();
      setPlaying(false);
      if (blob) URL.revokeObjectURL(blob);
    };
  }, [path]);
  return { state, playing };
}

const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/** The waveform as bars, each in the colour of its section. */
function Waveform({ wave, sections, duration }: { wave: Wave; sections: Section[]; duration: number }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const theme = useStore((s) => s.app?.section_colors);
  const draw = useCallback(() => {
    const c = ref.current;
    if (!c) return;
    const { clientWidth: w, clientHeight: h } = c;
    const dpr = window.devicePixelRatio || 1;
    c.width = w * dpr;
    c.height = h * dpr;
    const g = c.getContext("2d")!;
    g.scale(dpr, dpr);
    const step = 3;
    const bars = Math.floor(w / step);
    const plain = css("--muted");
    let k = 0;
    for (let i = 0; i < bars; i++) {
      const a = Math.floor((i / bars) * wave.peaks.length);
      const b = Math.max(a + 1, Math.floor(((i + 1) / bars) * wave.peaks.length));
      let top = 0;
      for (let j = a; j < b; j++) top = Math.max(top, wave.peaks[j]);
      const at = ((i + 0.5) / bars) * duration;
      while (k < sections.length - 1 && sections[k].end_sec <= at) k++;
      const s = sections[k];
      g.fillStyle = s && at >= s.start_sec && at < s.end_sec ? s.color : plain;
      const tall = Math.max(2, (top / 100) * (h - 4));
      g.beginPath();
      g.roundRect(i * step, (h - tall) / 2, step - 1, tall, 1);
      g.fill();
    }
  }, [wave, sections, duration, theme]);
  useLayoutEffect(() => {
    draw();
    const o = new ResizeObserver(draw);
    if (ref.current) o.observe(ref.current);
    return () => o.disconnect();
  }, [draw]);
  return <canvas ref={ref} className="ins-canvas" aria-hidden />;
}

export function Inspector({ track, from, onClose, onTags, onPlay }: { track: Track; /** Where to start playing. */ from?: { sec: number }; onClose: () => void; onTags: () => void; onPlay: (path: string) => void }) {
  const { path } = track;
  const task = useStore((s) => s.task);
  const progress = useStore((s) => s.progress);
  const listening = useStore((s) => s.app?.tracksense);
  const got = useEngine<Inspect>("inspect_track", { path });
  const wave = useEngine<Wave>("waveform", { path });
  const { state, playing } = useAudio(path);
  const [edited, setEdited] = useState<Analysed | null>(null);
  const [edit, setEdit] = useState<Edit | null>(null);
  const [view, setView] = useState<"file" | "new" | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [volume, setVolume] = usePersisted("cm.volume", 0.8);
  const [small, setSmall] = usePersisted("cm.player.small", false);
  const [zoom, setZoom] = useState(1);
  const [loop, setLoop] = useState<[number, number] | null>(null);
  const roll = useRef<HTMLDivElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const dim = useRef<HTMLDivElement>(null);
  const time = useRef<HTMLSpanElement>(null);

  const data = got.data;
  const analysed = edited ?? data?.track ?? null;
  const duration = wave.data?.duration ?? analysed?.duration ?? track.duration ?? 0;
  const own = data?.cues ?? [];
  const showing = view ?? (own.length && !edit ? "file" : "new");
  const cues: Omit<Cue, "bar">[] = showing === "file" ? own : (analysed?.cues ?? []);
  const sections = useMemo(() => analysed?.sections ?? [], [analysed]);
  const busy = !!task && task.name.startsWith("tracksense");
  const at = (s: number) => `${(Math.min(s, duration) / (duration || 1)) * 100}%`;

  useEffect(() => {
    if (gain) gain.gain.value = volume;
  }, [volume]);

  // The playhead moves every frame without drawing anything else again.
  useEffect(() => {
    let f = 0;
    const move = () => {
      let t = player().currentTime || 0;
      if (loop && playing && t >= loop[1]) player().currentTime = t = loop[0];
      const x = `${duration ? Math.min(1, t / duration) * 100 : 0}%`;
      if (head.current) head.current.style.left = x;
      if (dim.current) dim.current.style.width = x;
      if (time.current) time.current.textContent = clock(t);
      const r = roll.current;
      if (r && playing && r.scrollWidth > r.clientWidth) {
        // Zoomed in: the waveform turns its page when the music leaves it.
        const px = (t / (duration || 1)) * r.scrollWidth;
        if (px < r.scrollLeft || px > r.scrollLeft + r.clientWidth * 0.95) r.scrollLeft = px - r.clientWidth * 0.05;
      }
      if (playing) f = requestAnimationFrame(move);
    };
    move();
    const el = player();
    el.addEventListener("seeked", move);
    return () => {
      cancelAnimationFrame(f);
      el.removeEventListener("seeked", move);
    };
  }, [playing, duration, state, loop]);

  const toggle = useCallback(() => {
    if (state !== "ready") return;
    wire();
    dip(volume);
    const el = player();
    el.paused ? el.play().catch(() => undefined) : el.pause();
  }, [state, volume]);
  const jump = useCallback(
    (sec: number, start = false) => {
      if (state !== "ready") return;
      const el = player();
      wire();
      dip(volume);
      el.currentTime = Math.max(0, Math.min(sec, (el.duration || duration) - 0.05));
      if (start && el.paused) el.play().catch(() => undefined);
    },
    [state, volume, duration],
  );
  useEffect(() => {
    if (from && state === "ready") jump(from.sec, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [from, state]);

  const change = async (next: Edit | null) => {
    try {
      setEdited(await engine.call<Analysed>("tracksense_update", { path, edit: next }));
      setEdit(next);
      setView("new");
    } catch (e) {
      toast({ tone: "error", title: "Couldn't change that", body: (e as Error).message });
    }
  };
  /** An empty pad takes the bar nearest to the playhead; × empties a pad. */
  const setPad = (slot: number, on: boolean) => {
    if (!analysed) return;
    const list: NonNullable<Edit["cues"]> = (edit?.cues ?? analysed.cues.map(({ slot: s, bar, name }) => ({ slot: s, bar, name }))).filter((c) => c.slot !== slot);
    if (on) {
      const t = player().currentTime;
      const bar = analysed.downbeats.reduce((best, d, i) => (Math.abs(d - t) < Math.abs(analysed.downbeats[best] - t) ? i : best), 0);
      list.splice(0, list.length, ...list.filter((c) => c.bar !== bar), { slot, bar });
    }
    change({ ...edit, cues: list });
  };
  const analyse = () => runTask("tracksense_analyze", { targets: [path], dry_run: true });
  const save = async () => {
    player().pause();
    await runTask("tracksense_apply", { targets: [path], cues: true, overwrite: true, comments: true, edits: edit ? { [path]: edit } : {} });
    setView("file");
  };
  const looked = useStore((s) => s.runs["tracksense_analyze:preview"]);
  const failed: string | undefined = !analysed && looked?.reports.find((r) => r.kind === "tracksense_track" && r.data.path === path && r.data.status === "failed")?.data.error;
  // Once written, the file itself holds the corrections.
  const applied = useStore((s) => s.runs["tracksense_apply"]);
  useEffect(() => {
    if (applied?.status === "done" && edit && (applied.options.targets as string[])?.[0] === path) setEdit(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [applied?.status, applied?.tid]);

  // Together with the buttons: a key pressed as soon as they light up counts.
  useLayoutEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (/^(INPUT|TEXTAREA|SELECT)$/.test((e.target as HTMLElement).tagName) || document.querySelector(".overlay") || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === " ") toggle();
      else if (/^[1-8]$/.test(e.key)) {
        const c = cues.find((x) => x.slot === Number(e.key));
        if (!c) return;
        jump(c.sec, true);
      } else if (e.key === "ArrowLeft" || e.key === "ArrowRight") jump(player().currentTime + (e.key === "ArrowLeft" ? -5 : 5));
      else if (e.key.toLowerCase() === "l" && sections.length) loopHere();
      else if (e.key === "Escape") onClose();
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [cues, jump, toggle, onClose, sections, loop]);

  /** The part that is playing, again and again; once more: on it goes. */
  function loopHere() {
    if (loop) return setLoop(null);
    const t = player().currentTime || 0;
    const s = sections.find((x) => x.bar_count > 0 && t < x.end_sec);
    if (s) {
      setLoop([s.start_sec, s.end_sec]);
      if (t < s.start_sec) jump(s.start_sec);
    }
  }

  const section = sections.find((s) => s.bar_count > 0 && s.start_bar === open);
  return (
    <section className={`inspector ${small ? "small-player" : ""}`} aria-label={`Song: ${track.title || track.name}`} data-testid="inspector">
      <div className="row ins-head">
        <button className="btn primary ins-play" onClick={toggle} disabled={state !== "ready"} aria-label={playing ? "Pause" : "Play"} title="Space" data-testid="ins-play" data-playing={playing}>
          {state === "loading" ? <Loader2 size={18} className="spin" /> : playing ? <Pause size={18} fill="currentColor" /> : <Play size={18} fill="currentColor" />}
        </button>
        <Cover path={track.path} has={!!track.has_art} large />
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="ins-title ellipsis">{track.title || track.name}</div>
          <div className="small muted ellipsis">
            {[track.artist, track.genre, track.year].filter(Boolean).join(" · ") || "No tags"}
            {state === "error" && " · can't be played"}
          </div>
        </div>
        <span className="mono small" style={{ whiteSpace: "nowrap" }}>
          <span ref={time} data-testid="ins-time">
            0:00
          </span>{" "}
          <span className="muted">/ {clock(duration)}</span>
        </span>
        <span className="row" style={{ gap: 6 }} title="Volume">
          <Volume2 size={15} color="var(--muted)" />
          <input type="range" min={0} max={1} step={0.02} value={volume} onChange={(e) => setVolume(Number(e.target.value))} aria-label="Volume" style={{ width: 80 }} />
        </span>
        {!!(analysed?.bpm || track.bpm) && <span className="badge">{Math.round((analysed?.bpm || track.bpm!) * 10) / 10} BPM</span>}
        {track.camelot && <span className="badge">{track.camelot}</span>}
        {analysed && (
          <>
            <span className="badge energy" style={{ "--e": analysed.peak_energy } as React.CSSProperties} title="Peak energy, 1–10">
              E{analysed.peak_energy}
            </span>
            <span className="badge">{analysed.vocal_tag === "Vocal" ? "Vocal" : "Instrumental"}</span>
            {data?.track?.lufs != null && <span className="badge">{Math.round(data.track.lufs * 10) / 10} LUFS</span>}
          </>
        )}
        <button className="btn ghost sm" onClick={onTags} title="Artist, title, genre…">
          <PencilLine size={14} /> Tags
        </button>
        <button className="btn ghost sm icon" onClick={() => setSmall(!small)} aria-label={small ? "Show pads and sections" : "Small player"} title={small ? "Show pads and sections" : "Small player: more room for the list"} aria-expanded={!small} data-testid="ins-small">
          {small ? <ChevronDown size={16} /> : <ChevronUp size={16} />}
        </button>
        <button className="btn ghost sm icon" onClick={onClose} aria-label="Close" data-testid="ins-close">
          <X size={16} />
        </button>
      </div>

      <div className="ins-track">
        <div className="ins-roll" ref={roll}>
        <div style={{ width: `${zoom * 100}%` }}>
        <div className="ins-vocals" title="Where vocals are">
          <div>
            {analysed?.vocal_segments.map(([a, b]) => (
              <span key={a} style={{ left: at(a), width: `${((b - a) / (duration || 1)) * 100}%` }} title={`Vocals ${clock(a)}–${clock(b)}`} />
            ))}
          </div>
        </div>
        <div
          className="ins-wave"
          data-testid="ins-wave"
          onClick={(e) => {
            const r = e.currentTarget.getBoundingClientRect();
            jump(((e.clientX - r.left) / r.width) * duration);
          }}
        >
          {sections.map((s, i) => (
            <span key={i} className="ins-region" style={{ left: at(s.start_sec), width: `${((s.end_sec - s.start_sec) / (duration || 1)) * 100}%`, "--c": s.color } as React.CSSProperties} data-testid={s.bar_count ? "ins-region" : undefined}>
              {s.bar_count > 0 && <b>{s.bar_count}B</b>}
            </span>
          ))}
          {wave.data ? <Waveform wave={wave.data} sections={sections} duration={duration} /> : <div className="small muted ins-none">{wave.error || "Reading the sound…"}</div>}
          <div className="ins-dim" ref={dim} />
          {loop && <span className="ins-loop" style={{ left: at(loop[0]), width: `${((loop[1] - loop[0]) / (duration || 1)) * 100}%` }} />}
          {cues.map((c) => (
            <i key={c.slot} className="ins-line" style={{ left: at(c.sec), background: c.color }} />
          ))}
          <div className="ins-head-line" ref={head} />
        </div>
        {!small && sections.length > 0 && (
          <div className="ts-sections ins-sections">
            {sections.map((s, i) => (
              <button
                key={i}
                className={`ts-section ${s.bar_count === 0 ? "silence" : ""} ${s.bar_count > 0 && s.start_bar === open ? "open" : ""}`}
                style={{ width: `${((s.end_sec - s.start_sec) / (duration || 1)) * 100}%`, background: s.color, color: ink(s.color) }}
                disabled={s.bar_count === 0}
                onClick={() => {
                  jump(s.start_sec);
                  setOpen(open === s.start_bar ? null : s.start_bar);
                }}
                title={about(s)}
                data-testid="ins-section"
              >
                {s.bar_count > 0 && (
                  <span className="ts-label">
                    {s.has_vocals && <Mic2 size={11} aria-label="Has vocals" />} {s.label}
                  </span>
                )}
              </button>
            ))}
          </div>
        )}
        </div>
        </div>
        {!small && analysed && sections.length > 0 && (
          <div className="row wrap ins-now">
            <SectionMeter track={analysed} player={player} playing={playing} />
            <SectionJumps track={analysed} player={player} disabled={state !== "ready"} jump={(sec) => jump(sec, true)} />
            <button className={`btn sm ${loop ? "primary" : ""}`} aria-pressed={!!loop} disabled={state !== "ready"} onClick={loopHere} title="Repeat the section that is playing (L)" data-testid="ins-loop">
              <Repeat size={13} /> Loop section
            </button>
            <span className="segmented" role="radiogroup" aria-label="Zoom">
              {[1, 2, 4, 8].map((z) => (
                <button key={z} role="radio" aria-checked={zoom === z} className={zoom === z ? "on" : ""} onClick={() => setZoom(z)} data-testid={`zoom-${z}`}>
                  {z}×
                </button>
              ))}
            </span>
          </div>
        )}
      </div>

      {!small && analysed && section && <SectionEditor key={section.start_bar} track={analysed} section={section} edit={edit ?? undefined} onEdit={change} move={setOpen} />}

      {!small && (
      <>
      <div className="row wrap ins-pads" data-testid="ins-pads">
        {[1, 2, 3, 4, 5, 6, 7, 8].map((slot) => {
          const c = cues.find((x) => x.slot === slot);
          const can = showing === "new" && !!analysed;
          return (
            <div key={slot} className={`ins-pad ${c ? "on" : ""}`} style={c ? ({ "--pad": c.color, "--ink": ink(c.color) } as React.CSSProperties) : undefined}>
              <button disabled={!c && !can} onClick={() => (c ? jump(c.sec, true) : setPad(slot, true))} title={c ? `${c.name || "Cue"} at ${clock(c.sec)} (key ${slot})` : can ? "Set here, on the nearest bar" : ""} data-testid={`ins-pad-${slot}`}>
                <b>{slot}</b>
                <span className="ellipsis">{c ? c.name || clock(c.sec) : can ? "Set here" : ""}</span>
              </button>
              {c && can && (
                <button className="x" onClick={() => setPad(slot, false)} aria-label={`Clear pad ${slot}`}>
                  <X size={11} />
                </button>
              )}
            </div>
          );
        })}
      </div>

      <div className="row wrap" style={{ marginTop: 10 }}>
        {own.length > 0 && analysed && (
          <div className="segmented" role="radiogroup" aria-label="Which cues">
            {(["file", "new"] as const).map((v) => (
              <button key={v} role="radio" aria-checked={showing === v} className={showing === v ? "on" : ""} onClick={() => setView(v)} data-testid={`ins-view-${v}`}>
                {v === "file" ? "In the file" : "Suggested"}
              </button>
            ))}
          </div>
        )}
        {data && !analysed && (
          <button className="btn" onClick={analyse} disabled={!!task} data-testid="ins-analyse">
            {busy ? <Loader2 size={15} className="spin" /> : <AudioWaveform size={15} />} Find sections and cues
          </button>
        )}
        {analysed && <Corrected track={analysed} edit={edit ?? undefined} onEdit={change} />}
        <span className="small muted ellipsis" style={{ flex: 1 }}>
          {busy && progress ? progress.message : !data ? got.error : !analysed ? failed ? `No sections found: ${failed}` : `Listens to the whole song once${listening?.using === "models" ? ` (${listening.hardware})` : ""}. Nothing is written.` : showing === "file" ? "These cues are stored in the file. Pick “Suggested” to change them." : edit ? "Changed. Save to write the cues to the file and keep your sections." : "Click a section to correct it, or an empty pad to set a cue."}
        </span>
        {edit && (
          <button className="btn ghost" onClick={() => change(null).then(() => setEdited(null))}>
            <RotateCcw size={14} /> Reset
          </button>
        )}
        {analysed && showing === "new" && (
          <button className="btn primary" disabled={!!task || !(analysed.can_cue || edit?.sections)} title={analysed.can_cue ? "Undo from History" : edit?.sections ? "Keeps your sections in CrateMate; this file type can't hold cues" : "This file type can't hold cues"} onClick={save} data-testid="ins-save">
            <Save size={15} /> {!analysed.can_cue ? "Save sections" : own.length ? "Replace cues in the file" : "Save to the file"}
          </button>
        )}
      </div>
      <NextTracks path={path} onPlay={onPlay} />
      </>
      )}
    </section>
  );
}

interface Next {
  path: string;
  artist: string;
  title: string;
  bpm: number | null;
  camelot: string;
  energy: number | null;
  score: number;
  why: string[];
  /** It doesn't quite fit: shown because little else does. */
  close: boolean;
  versions?: string[];
}

/** What mixes well after this track, with the reasons. */
function NextTracks({ path, onPlay }: { path: string; onPlay: (path: string) => void }) {
  const [open, setOpen] = usePersisted("cm.next", true);
  const { data, error } = useEngine<Next[]>("next_tracks", open ? { path, limit: 12 } : null);
  return (
    <div className="next-tracks" data-testid="next-tracks">
      <button className="crate-group" aria-expanded={open} onClick={() => setOpen(!open)}>
        <ChevronRight size={13} className={`twist ${open ? "open" : ""}`} />
        <span>What to play next</span>
      </button>
      {open && error && <div className="small muted">{error}</div>}
      {open && data && !data.length && <div className="small muted">Nothing to compare with yet: this song or the others have no key or BPM. Analyse them in Serato first.</div>}
      {open && !!data?.length && data.every((t) => t.close) && <div className="small muted" style={{ margin: "4px 0" }} data-testid="next-close">Nothing fits by key and tempo. These come closest.</div>}
      {open && !!data?.length && (
        <div className="next-list">
          {data.map((t) => (
            <button key={t.path} className={t.close ? "close" : ""} title={t.why.join(", ")} onClick={() => onPlay(t.path)} data-testid="next-track">
              <b>{t.score}%</b>
              <span className="ellipsis">
                <strong>{shortTitle(t)}</strong> <span className="muted">{t.artist}</span>
              </span>
              <small className="muted ellipsis">{t.why.join(", ")}</small>
              <span className="muted num">
                {t.bpm ? Math.round(t.bpm) : ""} {t.camelot} {t.energy ? `E${t.energy}` : ""}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
