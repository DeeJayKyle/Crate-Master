// While a track plays: which section it is in, how many bars are left until the
// next one, and buttons that jump straight to a section.
import { useEffect, useState } from "react";
import { Mic2 } from "lucide-react";
import { ink, Section, Track } from "./autocue";

/** The bar playing at a time: the last bar line at or before it (-1: before the first). */
export function barAt(downbeats: number[], sec: number) {
  let a = 0;
  let b = downbeats.length;
  while (a < b) {
    const m = (a + b) >> 1;
    if (downbeats[m] <= sec + 0.02) a = m + 1;
    else b = m;
  }
  return a - 1;
}

/** Calls again on every frame while playing, and after each jump; draws only on a change. */
function useBar(downbeats: number[], player: () => HTMLAudioElement, playing: boolean) {
  const [bar, setBar] = useState(-1);
  useEffect(() => {
    const el = player();
    let f = 0;
    const look = () => setBar(barAt(downbeats, el.currentTime || 0));
    const loop = () => {
      look();
      f = requestAnimationFrame(loop);
    };
    playing ? loop() : look();
    for (const e of ["seeking", "seeked", "loadedmetadata"]) el.addEventListener(e, look);
    return () => {
      cancelAnimationFrame(f);
      for (const e of ["seeking", "seeked", "loadedmetadata"]) el.removeEventListener(e, look);
    };
  }, [downbeats, player, playing]);
  return bar;
}

const music = (t: Track) => t.sections.filter((s) => s.bar_count > 0);

export function SectionMeter({ track, player, playing }: { track: Track; player: () => HTMLAudioElement; playing: boolean }) {
  const bar = Math.max(0, useBar(track.downbeats, player, playing));
  const all = music(track);
  const i = Math.max(0, all.findIndex((s) => bar >= s.start_bar && bar < s.start_bar + s.bar_count));
  const now = all[i];
  const next: Section | undefined = all[i + 1];
  if (!now) return null;
  const left = now.start_bar + now.bar_count - bar;
  const bars = `${left} ${left === 1 ? "bar" : "bars"}`;
  return (
    <div className={`meter ${left <= 4 ? "soon" : ""}`} style={{ "--c": now.color, "--ink": ink(now.color) } as React.CSSProperties} role="group" aria-label="Section meter" data-testid="meter">
      <span className="meter-now" data-testid="meter-now">
        {now.has_vocals && <Mic2 size={13} aria-label="Has vocals" />}
        {now.label}
      </span>
      <b className="meter-left" data-testid="meter-left">
        {left}
      </b>
      <span className="meter-next">
        <span className="small" data-testid="meter-next">
          {next ? (
            <>
              {left === 1 ? "bar" : "bars"} to <strong>{next.label}</strong>
              {next.has_vocals && !now.has_vocals && <em> · vocals start</em>}
            </>
          ) : (
            `${left === 1 ? "bar" : "bars"} to the end`
          )}
        </span>
        <span className="meter-bar" role="progressbar" aria-label={`${bars} left`} aria-valuemin={0} aria-valuemax={now.bar_count} aria-valuenow={bar - now.start_bar}>
          <i style={{ width: `${((bar - now.start_bar) / now.bar_count) * 100}%` }} />
        </span>
      </span>
    </div>
  );
}

/** One button for each kind of section, in track order. Clicking again goes on to the next one of its kind. */
export function SectionJumps({ track, player, disabled, jump }: { track: Track; player: () => HTMLAudioElement; disabled: boolean; jump: (sec: number) => void }) {
  const kinds = new Map<string, Section[]>();
  for (const s of music(track)) kinds.set(s.label, [...(kinds.get(s.label) ?? []), s]);
  const go = (list: Section[]) => {
    const bar = barAt(track.downbeats, player().currentTime || 0);
    const here = list.findIndex((s) => bar >= s.start_bar && bar < s.start_bar + s.bar_count);
    jump(list[(here + 1) % list.length].start_sec);
  };
  const point = (name: string, p: { sec: number } | null | undefined, title: string) =>
    p && (
      <button className="jump line" disabled={disabled} onClick={() => jump(p.sec)} title={title} data-testid="jump">
        {name}
      </button>
    );
  return (
    <div className="row wrap jumps" role="group" aria-label="Jump to a section" data-testid="jumps">
      {point("Mix-In", track.mix_in, "Start this track here: its main part lands 16 bars later")}
      {[...kinds].map(([label, list]) => (
        <button key={label} className="jump" style={{ "--c": list[0].color } as React.CSSProperties} disabled={disabled} onClick={() => go(list)} title={list.length > 1 ? `Play ${label}. Click again for the next of ${list.length}` : `Play ${label}`} data-testid="jump">
          {label}
          {list.length > 1 && <small>×{list.length}</small>}
        </button>
      ))}
      {point("Mix-Out", track.mix_out, "Start the next track here")}
    </div>
  );
}
