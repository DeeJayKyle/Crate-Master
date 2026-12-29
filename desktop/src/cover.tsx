// The covers in the song lists: small, read only for the songs on screen, and kept while the app is open.
import { useEffect, useState } from "react";
import { Disc3 } from "lucide-react";
import { engine } from "./engine";

const known = new Map<string, string>();
const wanted = new Map<string, Set<() => void>>();
let timer = 0;
let busy = false;

async function read() {
  timer = 0;
  if (busy || !wanted.size) return;
  busy = true;
  // The latest first: those are the ones on screen now.
  const paths = [...wanted.keys()].slice(-12);
  try {
    const got = await engine.call<Record<string, string>>("covers", { paths });
    for (const p of paths) known.set(p, got[p] ?? "");
  } catch {
    for (const p of paths) known.set(p, "");
  }
  for (const p of paths) {
    const tell = wanted.get(p);
    wanted.delete(p);
    tell?.forEach((f) => f());
  }
  for (const p of [...known.keys()].slice(0, Math.max(0, known.size - 2000))) known.delete(p);
  busy = false;
  if (wanted.size) read();
}

/** ``has``: whether the song has a cover at all, when the list knows. */
export function Cover({ path, has, large }: { path: string; has?: boolean; large?: boolean }) {
  const [, show] = useState(0);
  const src = known.get(path);
  useEffect(() => {
    if (!has || known.has(path)) return;
    const tell = () => show((n) => n + 1);
    const mine = wanted.get(path) ?? new Set();
    mine.add(tell);
    wanted.set(path, mine);
    timer ||= window.setTimeout(read, 90);
    return () => {
      mine.delete(tell);
      if (!mine.size) wanted.delete(path); // scrolled past
    };
  }, [path, has]);
  return (
    <span className={`cover ${large ? "large" : ""}`} aria-hidden="true">
      {src ? <img src={src} alt="" draggable={false} data-testid="cover" /> : <Disc3 size={large ? 26 : 16} />}
    </span>
  );
}
