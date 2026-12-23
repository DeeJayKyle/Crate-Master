// Dragging tracks and crates inside the window. Windows hands the app files that are
// dropped on it, and while it does the browser's own drag and drop is off: so this
// follows the pointer itself.

export interface Target {
  el: HTMLElement;
  /** in: onto it; before / after: a line above or below it. */
  how: "in" | "before" | "after";
  drop: (shift: boolean) => void;
}

const MARKS = ["drop-in", "drop-before", "drop-after"];

/** Call on pointerdown. ``find`` says what is under the pointer; nothing happens before
 * the pointer has moved a little, so clicks stay clicks. */
export function startDrag(e: React.PointerEvent, label: string, find: (el: HTMLElement, x: number, y: number) => Target | null, hint = "") {
  if (e.button !== 0 || e.pointerType === "touch") return;
  const from = { x: e.clientX, y: e.clientY };
  let at: Target | null = null;
  let ghost: HTMLElement | null = null;
  let last = from;
  let timer = 0;
  const mark = (t: Target | null) => {
    at?.el.classList.remove(...MARKS);
    at = t;
    at?.el.classList.add(`drop-${at.how}`);
    ghost?.classList.toggle("ok", !!at);
  };
  const look = () => {
    const el = document.elementFromPoint(last.x, last.y) as HTMLElement | null;
    mark(el ? find(el, last.x, last.y) : null);
    // Near the edge of a list it scrolls on.
    const box = el?.closest<HTMLElement>("[data-scroll]");
    if (!box) return;
    const r = box.getBoundingClientRect();
    const by = last.y < r.top + 34 ? -14 : last.y > r.bottom - 34 ? 14 : 0;
    if (by) box.scrollBy(0, by);
  };
  const move = (m: PointerEvent) => {
    last = { x: m.clientX, y: m.clientY };
    if (!ghost) {
      if (Math.hypot(last.x - from.x, last.y - from.y) < 6) return;
      ghost = document.createElement("div");
      ghost.className = "drag-ghost";
      ghost.textContent = label;
      if (hint) ghost.append(Object.assign(document.createElement("small"), { textContent: hint }));
      document.body.append(ghost);
      document.body.classList.add("dragging-row");
      window.getSelection()?.removeAllRanges();
      timer = window.setInterval(look, 40);
    }
    ghost.style.transform = `translate(${last.x + 14}px, ${last.y + 12}px)`;
    look();
  };
  const end = (drop: boolean, shift = false) => {
    clearInterval(timer);
    const t = at;
    mark(null);
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    window.removeEventListener("pointercancel", stop);
    window.removeEventListener("keydown", key, true);
    document.body.classList.remove("dragging-row");
    if (!ghost) return;
    ghost.remove();
    // The click that follows belongs to the drag, not to the row.
    const eat = (c: Event) => (c.stopPropagation(), c.preventDefault());
    window.addEventListener("click", eat, { capture: true, once: true });
    setTimeout(() => window.removeEventListener("click", eat, true), 0);
    if (drop) t?.drop(shift);
  };
  const up = (u: PointerEvent) => end(true, u.shiftKey);
  const stop = () => end(false);
  const key = (k: KeyboardEvent) => {
    if (k.key !== "Escape" || !ghost) return;
    k.stopPropagation();
    end(false);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
  window.addEventListener("pointercancel", stop);
  window.addEventListener("keydown", key, true);
}
