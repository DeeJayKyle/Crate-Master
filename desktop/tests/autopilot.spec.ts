import { expect, Page, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const root = process.env.CRATEMATE_TEST_ROOT!;
const lib = path.join(root, "Library");
const inbox = path.join(root, "Party");
const files = () => fs.readdirSync(lib).filter((f) => f.endsWith(".mp3")).sort();
const drop = (page: Page, paths: string[], at?: { x: number; y: number }) => page.evaluate(([p, a]) => (window as any).__cratemateDrop(p, a), [paths, at] as const);

test.describe.configure({ mode: "serial" });

async function open(page: Page, hash: string) {
  await page.goto(`/#/${hash}`);
  await expect(page.getByText("Engine ready")).toBeVisible();
  await expect(page.getByTestId("splash")).toHaveCount(0); // the start screen has gone
}

/** 32 songs: enough work that Autopilot is still busy when a click comes. */
function tones(folder: string, hz: number) {
  fs.mkdirSync(folder, { recursive: true });
  const words = ["amber", "bravo", "cobalt", "delta", "ember", "falcon", "garnet", "harbor"];
  const last = ["tune", "night", "river", "signal"];
  words.forEach((w, i) => last.forEach((l, j) => execFileSync("ffmpeg", ["-y", "-v", "error", "-f", "lavfi", "-i", `sine=frequency=${hz + 20 * (i * 4 + j)}:duration=40`, "-b:a", "64k", path.join(folder, `${w} singer - ${words[7 - i]} ${l}.mp3`)])));
}

test.beforeAll(() => {
  fs.mkdirSync(inbox, { recursive: true });
  const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
  execFileSync(python, ["-c", `import sys; sys.path[:0] = [sys.argv[1], sys.argv[1] + "/tests"]
from pathlib import Path
from song_fixture import *
write_audio(Path(sys.argv[2]), song(CLUB, bpm=124, lead_silence=1.5, tail_silence=3)[0])`, path.resolve(".."), path.join(inbox, "01_nova_reyes-night_signal_(extended_mix)_320.mp3")], { env: { ...process.env, CRATEMATE_CONFIG_DIR: path.join(root, "config") } });
  fs.writeFileSync(path.join(inbox, "broken.mp3"), "not music");
});

test("a drop on any page runs all three stages, and one click takes it back", async ({ page }) => {
  test.setTimeout(+(process.env.T ?? 150_000));
  const before = files();
  tones(inbox, 225);
  await open(page, "settings");
  await page.evaluate(() => (window as any).__cratemateDrag(true));
  await expect(page.getByTestId("drop-overlay")).toContainText("Drop to start Autopilot");
  await drop(page, [inbox]);
  await expect(page.getByTestId("drop-overlay")).toBeHidden();
  await expect(page.getByTestId("autopilot-title")).toHaveText("Autopilot is working");

  // It keeps going while hidden
  await page.getByTestId("autopilot-close").click();
  await expect(page.getByTestId("autopilot")).toBeHidden();
  await page.getByTestId("dock-autopilot").click();

  await expect(page.getByTestId("autopilot-title")).toHaveText("Done. Ready to play.", { timeout: 120_000 });
  await expect(page.locator(".ap-stage")).toHaveCount(3);
  for (const n of [1, 2, 3]) await expect(page.getByTestId(`stage-${n}`)).toHaveAttribute("data-status", "done");
  await expect(page.getByTestId("confirm")).toBeHidden(); // nothing was asked
  expect(files()).toContain("Nova Reyes - Night Signal (Extended Mix).mp3");
  expect(fs.readdirSync(inbox)).toContain("01_nova_reyes-night_signal_(extended_mix)_320.mp3"); // the originals stay

  await page.getByTestId("autopilot-undo").click();
  await expect(page.getByTestId("autopilot-title")).toHaveText("Undone. Everything is as it was.");
  expect(files()).toEqual(before);
});

test("preview changes nothing until you say so; the track player checks the cues", async ({ page }) => {
  test.setTimeout(+(process.env.T ?? 150_000));
  const before = files();
  const song = path.join(inbox, "01_nova_reyes-night_signal_(extended_mix)_320.mp3");
  await open(page, "autopilot");
  await page.getByRole("switch", { name: "Preview only" }).click();
  await expect(page.getByRole("switch", { name: "Preview only" })).toHaveAttribute("aria-checked", "true");
  await open(page, "dashboard");
  await page.getByTestId("autopilot-path").fill(song);
  await page.getByTestId("autopilot-start").click();
  await expect(page.getByTestId("autopilot-title")).toHaveText("Preview ready. Nothing was changed.", { timeout: 90_000 });
  expect(files()).toEqual(before);
  await page.getByTestId("autopilot-apply").click();
  await expect(page.getByTestId("autopilot-title")).toHaveText("Done. Ready to play.", { timeout: 90_000 });

  await page.getByTestId("autopilot-show").click();
  await expect(page.getByTestId("library-total")).toHaveText("1 track(s)");
  await page.getByTestId("track-row").click();
  await expect(page.getByTestId("ins-pad-1")).toContainText("Mix-In");
  await expect(page.getByTestId("ins-section").filter({ hasText: "Drop" }).first()).toBeVisible();

  // Pads jump and play
  await expect(page.getByTestId("ins-play")).toBeEnabled();
  await page.keyboard.press("3");
  await expect(page.getByTestId("ins-play")).toHaveAttribute("data-playing", "true");
  await expect(page.getByTestId("ins-time")).not.toHaveText(/^0:0/);
  await page.keyboard.press("Space");
  await expect(page.getByTestId("ins-play")).toHaveAttribute("data-playing", "false");

  // Bar lengths on the waveform, the section meter, and jumps to sections
  await expect(page.getByTestId("ins-region")).toHaveText(["16B", "16B", "8B", "16B", "16B", "8B", "16B", "16B"]);
  const jump = (name: string) => page.getByTestId("jump").filter({ hasText: name }).click();
  await jump("Verse");
  await expect(page.getByTestId("ins-play")).toHaveAttribute("data-playing", "true");
  await expect(page.getByTestId("meter-now")).toHaveText("Verse");
  await expect(page.getByTestId("meter-next")).toHaveText("bars to Buildup");
  await expect(page.getByTestId("meter-left")).toHaveText("16");
  await expect(page.getByTestId("meter-left")).toHaveText("15", { timeout: 6_000 }); // counts down with the music
  await jump("Buildup");
  await expect(page.getByTestId("meter-next")).toHaveText("bars to Drop");
  await jump("Buildup"); // on to the second one
  await expect(page.getByTestId("meter-next")).toHaveText("bars to Drop");
  await jump("Mix-Out");
  await expect(page.getByTestId("meter-now")).toHaveText("Outro");
  await expect(page.getByTestId("meter-next")).toHaveText("bars to the end");
  await page.keyboard.press("Space");
  await expect(page.getByTestId("ins-play")).toHaveAttribute("data-playing", "false");

  // The song's parts in the list: a click plays from there, also with the track closed
  await page.getByTestId("ins-close").click();
  await page.getByTestId("structure").locator("i").nth(3).click();
  await expect(page.getByTestId("ins-play")).toHaveAttribute("data-playing", "true");
  await expect(page.getByTestId("meter-now")).toHaveText("Drop");
  await page.getByTestId("structure").locator("i").first().click();
  await expect(page.getByTestId("meter-now")).toHaveText("Intro");
  await page.keyboard.press("Space");
  await expect(page.getByTestId("ins-play")).toHaveAttribute("data-playing", "false");

  // Correct it: clear a pad, rename a section, write it
  await page.getByTestId("ins-view-new").click();
  await page.getByRole("button", { name: "Clear pad 2" }).click();
  await expect(page.getByTestId("ins-pad-2")).toContainText("Set here");
  await page.getByTestId("ins-section").filter({ hasText: "Breakdown" }).first().click();
  await page.getByTestId("ts-relabel").selectOption("Bridge");
  await expect(page.getByTestId("ins-section").filter({ hasText: "Bridge" })).toHaveCount(1);
  await page.getByTestId("ins-save").click();
  await expect(page.getByTestId("ins-view-file")).toHaveAttribute("aria-checked", "true", { timeout: 30_000 });
  await expect(page.getByTestId("ins-pad-2")).not.toContainText("Set here");
  await expect(page.getByTestId("ins-pads")).toContainText("Bridge");

  // The correction is still there when the track is opened again, and can be dropped
  await page.getByTestId("ins-close").click();
  await page.getByTestId("track-row").click();
  await expect(page.getByTestId("ins-section").filter({ hasText: "Bridge" })).toHaveCount(1);
  await expect(page.getByTestId("corrected")).toBeVisible();
  await page.getByTestId("use-detected").click();
  await expect(page.getByTestId("ins-section").filter({ hasText: "Breakdown" })).toHaveCount(1);
  await expect(page.getByTestId("corrected")).toHaveCount(0);

  // Take back both steps and the option
  await page.getByTestId("nav-history").click();
  await expect(page.getByTestId("history-rows").locator("tr").first()).toContainText("cue");
  await page.getByTestId("undo").click();
  await page.getByTestId("confirm-yes").click();
  await page.getByTestId("nav-add").click();
  await expect(page.getByTestId("undo-last-autopilot")).toBeEnabled({ timeout: 20_000 });
  await page.getByTestId("undo-last-autopilot").click();
  await expect(page.getByTestId("undo-last-autopilot")).toBeDisabled();
  await expect.poll(files).toEqual(before);
  await page.getByRole("switch", { name: "Preview only" }).click();
  await expect(page.getByRole("switch", { name: "Preview only" })).toHaveAttribute("aria-checked", "false");
});

test("a folder field takes a drop right on it", async ({ page }) => {
  await open(page, "clean-source");
  const box = (await page.getByTestId("clean-source-folder").boundingBox())!;
  const at = { x: box.x + 20, y: box.y + 10 };
  await page.evaluate((a) => (window as any).__cratemateDrag(true, a), at);
  await expect(page.getByTestId("drop-overlay")).toContainText("Drop to use with Clean up source folder");
  await drop(page, [path.join(root, "Downloads", "New Artist - Fresh Track (Extended Mix).mp3")], at);
  await expect(page.getByTestId("clean-source-folder")).toHaveValue(path.join(root, "Downloads"));
  await expect(page.getByTestId("autopilot")).toBeHidden();
});

test("pause, close, open again: it goes on where it stopped", async ({ page }) => {
  test.setTimeout(+(process.env.T ?? 150_000));
  const before = files();
  const many = path.join(root, "Many");
  tones(many, 220);
  await open(page, "autopilot");
  await drop(page, [many]);
  await page.getByTestId("autopilot").getByTestId("pause").dispatchEvent("click"); // while the window still slides in
  await expect(page.getByTestId("autopilot-title")).toHaveText("Paused");
  await page.getByTestId("autopilot-close").click();
  await expect(page.getByTestId("dock")).toContainText("Paused");

  // A paused task survives a crash of the engine and waits for a click.
  await page.request.post("/bridge/restart");
  await page.reload();
  await expect(page.getByTestId("dock-left")).toContainText("Autopilot is paused");
  await page.getByTestId("dock-continue").click();
  await page.getByTestId("dock-autopilot").click();
  await expect(page.getByTestId("autopilot-title")).toHaveText("Done. Ready to play.", { timeout: 120_000 });
  expect(files().length).toBe(before.length + 32);
  await page.getByTestId("autopilot-undo").click();
  await expect(page.getByTestId("autopilot-title")).toHaveText("Undone. Everything is as it was.", { timeout: 60_000 });
  expect(files()).toEqual(before);
});
