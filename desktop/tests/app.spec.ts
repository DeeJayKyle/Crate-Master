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
}

test("dashboard shows the library", async ({ page }) => {
  await open(page);
  await expect(page.getByTestId("library-count")).toHaveText("4 tracks");
  await expect(page.getByTestId("stat-tracks")).toContainText("4");
  await page.getByTestId("tile-duplicates").click();
  await expect(page.getByRole("heading", { name: "Remove duplicates" })).toBeVisible();
});

test("remove duplicates: preview, confirm, undo", async ({ page }) => {
  await open(page, "duplicates");
  await page.getByTestId("preview").click();
  const results = page.getByTestId("results");
  await expect(results.locator(".group")).toHaveCount(1); // the remix is a different track
  await expect(results).toContainText("Artist — Song");
  expect(countMp3(lib)).toBe(4);

  // Declining changes nothing
  await page.getByTestId("run").click();
  await expect(page.getByTestId("confirm")).toBeVisible();
  await page.getByTestId("confirm-no").click();
  await expect(page.getByTestId("confirm")).toBeHidden();
  await expect(page.getByTestId("toast").filter({ hasText: "was cancelled before any files were touched" })).toBeVisible();
  await expect(page.getByTestId("run")).toBeEnabled();
  expect(countMp3(lib)).toBe(4);

  await page.getByTestId("run").click();
  await expect(page.getByTestId("confirm")).toContainText("Move 1 duplicate(s) to the CrateMate trash?");
  await page.getByTestId("confirm-yes").click();
  await expect(page.getByTestId("toast").filter({ hasText: "Remove duplicates finished" })).toBeVisible();
  await expect(page.getByTestId("library-count")).toHaveText("3 tracks");
  expect(countMp3(lib)).toBe(3);
  expect(fs.existsSync(path.join(lib, "House", "Artist - Song.mp3"))).toBe(true);

  await page.getByTestId("nav-history").click();
  await expect(page.getByTestId("history-rows")).toContainText("Remove duplicates");
  await page.getByTestId("undo").click();
  await expect(page.getByTestId("confirm")).toContainText("restore Artist - Song.mp3 from trash");
  await page.getByTestId("confirm-yes").click();
  await expect(page.getByTestId("library-count")).toHaveText("4 tracks");
  expect(countMp3(lib)).toBe(4);
});

test("import preview changes nothing", async ({ page }) => {
  await open(page, "import");
  await expect(page.getByTestId("run")).toBeDisabled(); // no folder yet
  await page.getByTestId("import-folder").fill(path.join(root, "Downloads"));
  await page.getByTestId("preview").click();
  await expect(page.getByTestId("stat-imported")).toContainText("1", { timeout: 45_000 });
  await expect(page.getByTestId("results")).toContainText("Fresh Track");
  expect(countMp3(lib)).toBe(4);
  await page.getByTestId("toggle-log").click();
  await expect(page.getByTestId("log")).toContainText("Import Summary");
});

test("settings: API key unlocks AI tools", async ({ page }) => {
  await open(page, "rename");
  await expect(page.locator(".callout")).toContainText("Gemini API key");
  await expect(page.getByTestId("run")).toBeDisabled();

  await page.getByTestId("nav-settings").click();
  const row = page.getByTestId("key-GEMINI_API_KEY");
  await row.getByRole("textbox").fill("AIzaTEST-not-a-real-key-123");
  await row.getByRole("button", { name: "Save" }).click();
  await expect(row).toContainText("Saved");
  await expect(row).not.toContainText("not-a-real");
  expect(fs.readFileSync(path.join(root, "config", ".env"), "utf8")).toContain("GEMINI_API_KEY=AIzaTEST");

  await page.getByTestId("nav-rename").click();
  await expect(page.locator(".callout")).toHaveCount(0);
  await expect(page.getByTestId("run")).toBeEnabled();

  // Remove it again
  await page.getByTestId("nav-settings").click();
  await row.getByRole("button", { name: "Remove" }).click();
  await expect(row).toContainText("Not set");
});

test("dropping a track opens Import with its folder", async ({ page }) => {
  await open(page, "dashboard");
  const track = path.join(root, "Downloads", "New Artist - Fresh Track (Extended Mix).mp3");
  await page.evaluate((p) => (window as any).__cratemateDrop([p]), track);
  await expect(page.getByRole("heading", { name: "Import music" })).toBeVisible();
  await expect(page.getByTestId("import-folder")).toHaveValue(path.join(root, "Downloads"));
  await expect(page.getByTestId("run")).toBeEnabled();

  // On the fake-bitrate page a single track is used as-is
  await page.getByTestId("nav-fakes").click();
  await page.evaluate((p) => (window as any).__cratemateDrop([p]), track);
  await expect(page.getByTestId("fakes-folder")).toHaveValue(track);
});

test("theme can follow the system or be forced", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await open(page, "settings");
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

test("tag sources can be switched off and back on", async ({ page }) => {
  await open(page, "settings");
  const card = page.getByTestId("tag-sources");
  const yt = card.getByRole("switch", { name: "YouTube", exact: true });
  await expect(yt).toHaveAttribute("aria-checked", "true");
  await expect(card.getByRole("switch", { name: "Google Search" })).toBeDisabled(); // no Gemini key here
  await yt.click();
  await expect(yt).toHaveAttribute("aria-checked", "false");
  await page.reload();
  await expect(page.getByTestId("tag-sources").getByRole("switch", { name: "YouTube", exact: true })).toHaveAttribute("aria-checked", "false");
  await page.getByTestId("tag-sources").getByRole("switch", { name: "YouTube", exact: true }).click();
  await expect(page.getByTestId("tag-sources").getByRole("switch", { name: "YouTube", exact: true })).toHaveAttribute("aria-checked", "true");
});

test("genres can be added, removed and reset", async ({ page }) => {
  await open(page, "settings");
  const card = page.getByTestId("genres");
  await expect(card).toContainText("Afrobeats");
  await card.getByLabel("Add genres").fill("Afro Tech, Kwaito");
  await card.getByRole("button", { name: "Add" }).click();
  await expect(card).toContainText("Kwaito");
  await card.getByRole("button", { name: "Remove Afrobeats" }).click();
  await expect(card.getByRole("button", { name: "Remove Afrobeats" })).toHaveCount(0);
  await page.reload();
  await expect(page.getByTestId("genres")).toContainText("Afro Tech");
  await page.getByTestId("genres").getByRole("button", { name: "Reset" }).click();
  await expect(page.getByTestId("genres")).toContainText("Afrobeats");
  await expect(page.getByTestId("genres")).not.toContainText("Kwaito");
});

test("Google can be limited to tracks YouTube can't finish", async ({ page }) => {
  await open(page, "settings");
  const row = page.getByTestId("key-GEMINI_API_KEY");
  await row.getByRole("textbox").fill("AIzaTEST-not-a-real-key-123");
  await row.getByRole("button", { name: "Save" }).click();
  await expect(page.getByTestId("google-mode-race")).toHaveAttribute("aria-checked", "true");
  await page.getByTestId("google-mode-save").click();
  await page.reload();
  await expect(page.getByTestId("google-mode-save")).toHaveAttribute("aria-checked", "true");
  await page.getByTestId("google-mode-race").click();
  await expect(page.getByTestId("google-mode-race")).toHaveAttribute("aria-checked", "true");
  await page.getByTestId("key-GEMINI_API_KEY").getByRole("button", { name: "Remove" }).click();
  await expect(page.getByTestId("google-mode")).toHaveCount(0);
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
  await editor.getByTestId("ts-relabel").selectOption("Groove");
  await expect(card).toContainText("Intro→Groove→Buildup");
  await editor.getByTestId("ts-bar").selectOption("8");
  await editor.getByTestId("ts-pad").selectOption("2");
  await expect(card.locator(".ts-cue").nth(1)).toContainText("Groove + 8");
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
  expect(cues()).toContain("'Groove + 8'");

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
