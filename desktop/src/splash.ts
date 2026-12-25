/** Takes the start screen (index.html, public/splash.css) away once the engine is ready.
 * Trouble with the engine, a click, a key or 8 seconds end it too: it never stands in the way. */
import { getState, subscribe } from "./store";

const SEEN_FOR = 1100; // long enough to be a greeting rather than a flicker
const AT_MOST = 8000;

export function endSplash() {
  const splash = document.getElementById("splash");
  if (!splash) return;
  let leaving = false;
  const leave = () => {
    if (leaving) return;
    leaving = true;
    stop();
    clearTimeout(limit);
    window.removeEventListener("keydown", leave, true);
    splash.classList.add("leaving");
    setTimeout(() => splash.remove(), 400);
  };
  const check = () => {
    const { connected, engineError } = getState();
    if (engineError) leave();
    else if (connected) setTimeout(leave, Math.max(0, SEEN_FOR - performance.now()));
  };
  const stop = subscribe(check);
  const limit = setTimeout(leave, AT_MOST);
  splash.addEventListener("pointerdown", leave);
  window.addEventListener("keydown", leave, true);
  check();
}
