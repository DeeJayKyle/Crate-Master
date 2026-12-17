// Theme: "system" follows Windows' light/dark setting live.
export type ThemeChoice = "system" | "dark" | "light";

const KEY = "cm.theme";
const media = window.matchMedia("(prefers-color-scheme: light)");

export function getTheme(): ThemeChoice {
  const v = localStorage.getItem(KEY);
  return v === "dark" || v === "light" ? v : "system";
}

function apply() {
  const choice = getTheme();
  const light = choice === "light" || (choice === "system" && media.matches);
  document.documentElement.dataset.theme = light ? "light" : "dark";
}

export function setTheme(choice: ThemeChoice) {
  localStorage.setItem(KEY, choice);
  apply();
}

media.addEventListener("change", apply);
apply();
