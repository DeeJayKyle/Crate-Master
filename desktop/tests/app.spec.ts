import { expect, Page, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const root = process.env.CRATEMATE_TEST_ROOT!;
const lib = path.join(root, "Library");
const countMp3 = (dir: string): number =>
  fs.readdirSync(dir, { withFileTypes: true }).reduce((n, e) => {
    if (e.name.startsWith(".")) return n;
    const p = path.join(dir, e.name);
    return n + (e.isDirectory() ? countMp3(p) : e.name.endsWith(".mp3") ? 1 : 0);
  }, 0);

test.describe.configure({ mode: "serial" });

async function open(page: Page, hash = "dashboard") {
  await page.goto(`/#/${hash}`);
  await expect(page.getByText("Engine ready")).toBeVisible();
  await expect(page.getByTestId("splash")).toHaveCount(0); // the start screen has gone
}

test("dashboard shows the library", async ({ page }) => {
  await open(page);
  await expect(page.getByTestId("library-count")).toHaveText("4 songs");
  await expect(page.getByTestId("stat-tracks")).toContainText("4");
  await page.getByTestId("expand-library").click();
  await page.getByTestId("sub-health").click();
  await expect(page.getByRole("heading", { name: "Library health" })).toBeVisible();
});

test("clean up downloads: preview, confirm, undo", async ({ page }) => {
  const old = path.join(root, "Old downloads");
  fs.mkdirSync(old, { recursive: true });
  fs.copyFileSync(path.join(lib, "House", "Artist - Song.mp3"), path.join(old, "Artist - Song.mp3"));
  await open(page, "clean-source");
  await expect(page.getByTestId("tab-clean-source")).toHaveAttribute("aria-selected", "true"); // a tab while it's open
  await expect(page.getByTestId("run")).toBeDisabled(); // no folder yet
  await page.getByTestId("clean-source-folder").fill(old);
  await page.getByTestId("preview").click();
  await expect(page.getByTestId("results")).toContainText("Artist - Song");
  expect(countMp3(old)).toBe(1);

  // Declining changes nothing
  await page.getByTestId("run").click();
  await expect(page.getByTestId("confirm")).toBeVisible();
  await page.getByTestId("confirm-no").click();
  await expect(page.getByTestId("confirm")).toBeHidden();
  await expect(page.getByTestId("toast").filter({ hasText: "was cancelled before any files were touched" })).toBeVisible();
  await expect(page.getByTestId("run")).toBeEnabled();
  expect(countMp3(old)).toBe(1);

  await page.getByTestId("run").click();
  await page.getByTestId("confirm-yes").click();
  await expect(page.getByTestId("toast").filter({ hasText: "Clean up downloads finished" })).toBeVisible();
  expect(countMp3(old)).toBe(0);
  expect(countMp3(lib)).toBe(4);

  await page.getByTestId("nav-history").click();
  await page.getByTestId("undo").click();
  await expect(page.getByTestId("confirm")).toContainText("Artist - Song.mp3");
  await page.getByTestId("confirm-yes").click();
  await expect.poll(() => countMp3(old)).toBe(1);
});

test("settings: a Google key unlocks the lookups", async ({ page }) => {
  await open(page, "assistant");
  await expect(page.locator(".callout")).toContainText("Google key");

  await page.locator(".callout").getByRole("button", { name: "Open settings" }).click();
  const row = page.getByTestId("key-GEMINI_API_KEY");
  await row.getByRole("textbox").fill("AIzaTEST-not-a-real-key-123");
  await row.getByRole("button", { name: "Save" }).click();
  await expect(row).toContainText("Saved");
  await expect(row).not.toContainText("not-a-real");
  expect(fs.readFileSync(path.join(root, "config", ".env"), "utf8")).toContain("GEMINI_API_KEY=AIzaTEST");

  await page.getByTestId("nav-assistant").click();
  await expect(page.locator(".callout")).toHaveCount(0);

  // Remove it again
  await open(page, "settings/online");
  await row.getByRole("button", { name: "Remove" }).click();
  await expect(row).toContainText("Not set");
});

test("theme can follow the system or be forced", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await open(page, "settings/general");
  const html = page.locator("html");
  await expect(html).toHaveAttribute("data-theme", "light"); // system = light
  await page.getByTestId("theme-dark").click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(html).toHaveAttribute("data-theme", "dark"); // remembered
  await page.getByTestId("theme-system").click();
  await expect(html).toHaveAttribute("data-theme", "light");
});

test("an available update shows a banner with its notes", async ({ page }) => {
  await open(page, "dashboard");
  await expect(page.getByTestId("update-banner")).toHaveCount(0);
  await page.evaluate(() =>
    (window as any).__cratemateUpdate({ status: "available", version: "2.1.0", notes: "Faster scans." }),
  );
  const banner = page.getByTestId("update-banner");
  await expect(banner).toContainText("CrateMate 2.1.0 is available.");
  await banner.getByRole("button", { name: "What's new" }).click();
  await expect(banner).toContainText("Faster scans.");
  await banner.getByRole("button", { name: "Later" }).click();
  await expect(banner).toHaveCount(0);
});

test("countries and genres: search, add, other names, grouping, reset", async ({ page }) => {
  await open(page, "settings/genres");
  const card = page.getByTestId("genres");
  const country = (name: string) => card.getByTestId("country").filter({ hasText: name });
  await expect(country("Uganda")).toContainText("Kidandali");
  await page.getByTestId("genre-search").fill("kidandali");
  await expect(card.getByTestId("country")).toHaveCount(1);
  await country("Uganda").getByTestId("subgenre-add").fill("Lugaflow");
  await country("Uganda").getByTestId("subgenre-add").press("Enter");
  await country("Uganda").getByRole("button", { name: "Remove Uganda", exact: true }).click();
  await page.getByTestId("question-no").click(); // it asks first
  await expect(country("Uganda")).toContainText("Lugaflow");
  await card.getByRole("button", { name: "Remove Kidandali" }).click();
  await expect(card.getByTestId("country")).toHaveCount(0);
  await page.getByTestId("genre-search").fill("");
  await page.getByTestId("country-add").fill("Zambia");
  await page.getByTestId("country-add").press("Enter");
  await expect(country("Zambia")).toBeVisible();
  await page.getByTestId("genres-names").click();
  await page.getByTestId("alias-from").fill("Band music");
  await page.getByTestId("alias-to").fill("Kadongo Kamu");
  await page.getByTestId("alias-to").press("Enter");
  await expect(page.getByTestId("aliases")).toContainText("Kadongo Kamu");
  await page.getByTestId("exception-add").fill("Techno");
  await page.getByTestId("exception-add").press("Enter");
  await expect(page.getByTestId("exceptions")).toContainText("Techno");
  await page.getByTestId("genres-countries").click();
  await page.getByTestId("grouping-both").click();
  await page.reload();
  await expect(page.getByTestId("grouping-both")).toHaveAttribute("aria-checked", "true");
  await expect(country("Uganda")).toContainText("Lugaflow");
  await card.getByRole("button", { name: "Reset" }).click();
  await expect(country("Uganda")).toContainText("Kidandali");
  await expect(country("Uganda")).not.toContainText("Lugaflow");
  await page.getByTestId("grouping-country_genre").click();
});

test("genre rules: add, change, search, reset", async ({ page }) => {
  await open(page, "settings/genres");
  await page.getByTestId("genres-rules").click();
  const card = page.getByTestId("genre-rules");
  const rule = (name: string) => card.getByTestId("rule").filter({ has: page.getByText(name, { exact: true }) });
  await card.getByTestId("rule-search").fill("david lutalo");
  await expect(card.getByTestId("rule")).toHaveCount(1);
  await rule("Kidandali").getByRole("button", { name: /Kidandali/ }).click();
  await expect(rule("Kidandali").getByTestId("rule-country")).toHaveValue("Uganda");
  await rule("Kidandali").getByTestId("rule-artist").fill("New Star, Other Star");
  await rule("Kidandali").getByTestId("rule-artist").press("Enter");
  await expect(rule("Kidandali")).toContainText("Other Star");

  await card.getByTestId("rule-add").fill("Zed Beats");
  await card.getByTestId("rule-add").press("Enter");
  await rule("Zed Beats").getByTestId("rule-country").selectOption("Zambia");
  await rule("Zed Beats").getByTestId("rule-keyword").fill("zambian music");
  await rule("Zed Beats").getByTestId("rule-keyword").press("Enter");
  await expect(rule("Zed Beats")).toContainText("zambian music");
  const saved = JSON.parse(fs.readFileSync(path.join(root, "config", "config.json"), "utf8")).genre_rules;
  expect(Object.keys(saved).sort()).toEqual(["Kidandali", "Zed Beats"]);
  expect(saved["Zed Beats"]).toEqual({ country: "Zambia", keywords: ["zambian music"], seed_artists: [] });

  await page.reload();
  await card.getByTestId("rule-search").fill("zambian");
  await expect(card.getByTestId("rule")).toHaveCount(1);
  await card.getByRole("button", { name: "Reset" }).click();
  await expect(card.getByTestId("rule")).toHaveCount(0);
});

test("when Google is searched can be chosen and is kept", async ({ page }) => {
  await open(page, "settings/online");
  await expect(page.getByTestId("search-balanced")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("search-balanced")).toHaveText("Sometimes (0.80)");
  await page.getByTestId("search-strict").click();
  await expect(page.getByTestId("search-strict")).toHaveAttribute("aria-checked", "true");
  await page.reload();
  await expect(page.getByTestId("search-strict")).toHaveAttribute("aria-checked", "true");
  expect(JSON.parse(fs.readFileSync(path.join(root, "config", "config.json"), "utf8")).search_confidence_threshold).toBe(0.92);
  await page.getByTestId("search-balanced").click();
  await expect(page.getByTestId("search-balanced")).toHaveAttribute("aria-checked", "true");
});

test("full screen, and windows of any size", async ({ page }) => {
  await open(page, "crates");
  await page.keyboard.press("F11");
  await expect(page.getByRole("button", { name: "Minimise" })).toBeVisible();
  await page.keyboard.press("F11");
  await expect(page.getByRole("button", { name: "Minimise" })).toHaveCount(0);
  await page.getByTestId("fullscreen").click();
  await expect(page.getByTestId("fullscreen")).toHaveAttribute("aria-label", "Leave full screen");
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("fullscreen")).toHaveAttribute("aria-label", "Full screen");
  // From the smallest window to a 4K screen nothing is cut off sideways.
  for (const [width, height] of [[720, 480], [911, 560], [1093, 615], [1366, 728], [1920, 1040], [3840, 2080]]) {
    await page.setViewportSize({ width, height });
    for (const id of ["dashboard", "library", "health", "crates", "backups", "watch", "convert", "settings/genres", "settings/general", "autopilot"]) {
      await page.goto(`/#/${id}`);
      await expect(page.locator(".content .page").first()).toBeVisible();
      const over = await page.evaluate(() => {
        const c = document.querySelector(".content")!;
        return [document.documentElement.scrollWidth - innerWidth, c.scrollWidth - c.clientWidth, document.querySelector(".dock")!.getBoundingClientRect().bottom - innerHeight];
      });
      expect(over.every((x) => x <= 1), `${id} at ${width}×${height}: ${over}`).toBe(true);
    }
  }
});

test("auto-cue: preview a Serato crate, adjust, write, learn, undo", async ({ page }) => {
  test.setTimeout(180_000);
  // A real (synthetic) song outside the library, listed in a Serato crate.
  const songs = path.join(root, "Songs");
  fs.mkdirSync(songs, { recursive: true });
  const repo = path.resolve("..");
  const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
  const run = (code: string) =>
    execFileSync(python, ["-c", `import sys; sys.path[:0] = [sys.argv[1], sys.argv[1] + "/tests"]\nfrom pathlib import Path\nimport cratemate as cm\nsongs, serato = Path(sys.argv[2]), Path(sys.argv[3])\n${code}`, repo, songs, path.join(root, "_Serato_")], {
      encoding: "utf-8",
      env: { ...process.env, CRATEMATE_CONFIG_DIR: path.join(root, "config"), PYTHONIOENCODING: "utf-8" },
    });
  run(`from song_fixture import *
for n, bpm in (("Night Bus - Signal (Extended Mix)", 124), ("Aya Sol - Warm Water", 126)):
    write_audio(songs / f"{n}.mp3", song(CLUB, bpm=bpm, lead_silence=1.5, tail_silence=3)[0])
files = sorted(songs.glob("*.mp3"))
(serato / "Subcrates" / "Friday%%Warm up.crate").write_bytes(cm.new_serato_crate([f.relative_to(f.anchor).as_posix() for f in files]))`);

  await open(page, "auto-cue");
  await page.getByTestId("source-crate").click();
  await page.getByTestId("crate-select").selectOption({ label: "Friday › Warm up (2)" });
  await page.getByTestId("preview").click();
  const results = page.getByTestId("results");
  await expect(page.getByTestId("stat-tracks-analysed")).toContainText("2", { timeout: 150_000 });
  const card = page.getByTestId("ts-track").filter({ hasText: "Signal" });
  await expect(card.getByTestId("ts-section")).toHaveText([/^$/, /^Intro · 16B/, /^Verse · 16B/, /^Buildup · 8B/, /^Drop · 16B/, /^Breakdown · 16B/, /^Buildup · 8B/, /^Drop · 16B/, /^Outro · 16B/, /^$/]);
  await expect(card).toContainText("124 BPM");

  // Rename the verse, split it, and move a cue inside it.
  await card.getByTestId("ts-section").nth(2).click();
  const editor = page.getByTestId("ts-editor");
  await editor.getByTestId("ts-relabel").selectOption("Solo");
  await expect(card).toContainText("Intro→Solo→Buildup");
  await editor.getByTestId("ts-bar").selectOption("8");
  await editor.getByTestId("ts-pad").selectOption("2");
  await expect(card.locator(".ts-cue").nth(1)).toContainText("Solo + 8");
  await editor.getByTestId("ts-split").click();
  await expect(card.getByTestId("ts-section")).toHaveCount(11);
  await card.getByTestId("ts-section").nth(3).click();
  await editor.getByTestId("ts-merge").click();
  await expect(card.getByTestId("ts-section")).toHaveCount(10);
  if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, "autocue-preview.png") });

  await page.getByTestId("run").click();
  await expect(page.getByTestId("stat-cued")).toContainText("2", { timeout: 60_000 });
  await expect(results).toContainText("Written");
  const cues = () => run('print([c["name"] for c in cm.read_serato_cues(songs / "Night Bus - Signal (Extended Mix).mp3")])');
  expect(cues()).toContain("'Solo + 8'");

  await page.getByTestId("learn").click();
  await page.getByTestId("learn-folder").fill(songs);
  await page.getByTestId("learn-start").click();
  await expect(page.getByTestId("learn-dialog")).toContainText("is saved and selected", { timeout: 60_000 });
  if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, "autocue-learn.png") });
  await page.getByRole("button", { name: "Done" }).click();
  await expect(page.getByTestId("cue-preset")).toHaveValue("My cues");

  await page.getByTestId("nav-history").click();
  await expect(page.getByTestId("history-rows")).toContainText("Auto-cue & energy");
  await page.getByTestId("undo").click();
  await page.getByTestId("confirm-yes").click();
  await expect(page.getByTestId("toast").filter({ hasText: "Undo finished" })).toBeVisible();
  expect(cues().trim()).toBe("[]");
});
