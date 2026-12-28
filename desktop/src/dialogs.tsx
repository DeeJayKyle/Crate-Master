import { useEffect, useLayoutEffect, useRef } from "react";
import { asked } from "./ask";

const CAN_FOCUS = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Tab stays inside a window while it is open, and closing it goes back to where you were.
 *  Put the result on the window's outer element. */
export function useTrap<T extends HTMLElement>(open = true) {
  const box = useRef<T>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!open || !el) return;
    const before = document.activeElement as HTMLElement | null;
    // autoFocus has run already; without one the window itself takes the keys.
    if (!el.contains(document.activeElement)) {
      el.tabIndex = -1;
      el.focus({ preventScroll: true });
    }
    const on = (e: KeyboardEvent) => {
      if (e.key !== "Tab" || e.ctrlKey || e.altKey) return;
      const windows = document.querySelectorAll<HTMLElement>("[data-trap]");
      if (windows[windows.length - 1] !== el) return; // another window is on top
      const all = [...el.querySelectorAll<HTMLElement>(CAN_FOCUS)].filter((x) => x.offsetParent !== null || x.getClientRects().length > 0);
      if (!all.length) return e.preventDefault();
      const now = document.activeElement as HTMLElement | null;
      const [first, last] = [all[0], all[all.length - 1]];
      if (!now || !el.contains(now) || now === (e.shiftKey ? first : last) || now === el) {
        e.preventDefault();
        (e.shiftKey ? last : first).focus();
      }
    };
    el.dataset.trap = "";
    window.addEventListener("keydown", on, true);
    return () => {
      window.removeEventListener("keydown", on, true);
      delete el.dataset.trap;
      if (before?.isConnected) before.focus({ preventScroll: true });
    };
  }, [open]);
  return box;
}

export function QuestionDialog() {
  const now = asked.use();
  const box = useTrap<HTMLDivElement>(!!now);
  const no = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!now) return;
    no.current?.focus(); // Enter by mistake changes nothing
    const on = (e: KeyboardEvent) => e.key === "Escape" && done(false);
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [now]);
  if (!now) return null;
  const done = (ok: boolean) => {
    asked.set(null);
    now.answer(ok);
  };
  return (
    <div className="overlay" role="dialog" aria-modal aria-labelledby="question-title" data-testid="question" ref={box}>
      <div className="modal">
        <div className="modal-head">
          <div style={{ fontWeight: 700, fontSize: 17 }} id="question-title">
            {now.q.title}
          </div>
        </div>
        {now.q.body && <div className="modal-body">{now.q.body}</div>}
        <div className="modal-foot">
          <button ref={no} className="btn" onClick={() => done(false)} data-testid="question-no">
            Cancel
          </button>
          <button className={`btn ${now.q.danger ? "danger" : "primary"}`} onClick={() => done(true)} data-testid="question-yes">
            {now.q.yes}
          </button>
        </div>
      </div>
    </div>
  );
}
