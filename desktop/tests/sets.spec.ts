import { expect, Page, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const root = process.env.CRATEMATE_TEST_ROOT!;
const dir = path.join(root, "Library", "Set songs");
test.describe.configure({ mode: "serial" });

async function open(page: Page, hash: string) {
  await page.goto(`/#/${hash}`);
  await expect(page.getByText("Engine ready")).toBeVisible();
  await expect(page.getByTestId("splash")).toHaveCount(0);
}

const SONGS: [string, number, string][] = [["Alpha (Clean)", 100, "Am"], ["Bravo", 101, "Am"], ["Delta", 102, "Em"], ["Echo", 103, "Em"], ["Far Off", 140, "F#"]];
test.beforeAll(() => {
  fs.mkdirSync(dir, { recursive: true });
  SONGS.forEach(([title, bpm, key], i) =>
    execFileSync("ffmpeg", ["-y", "-v", "error", "-f", "lavfi", "-i", `sine=frequency=${300 + i * 40}:duration=12`, "-b:a", "128k", "-id3v2_version", "3", "-metadata", `title=${title}`, "-metadata", `artist=Setter ${i}`, "-metadata", `TBPM=${bpm}`, "-metadata", `TKEY=${key}`, path.join(dir, `Setter ${i} - ${title}.mp3`)]),
  );
});
test.afterAll(() => fs.rmSync(dir, { recursive: true, force: true }));

test("a set is built, rearranged and saved as a crate", async ({ page }) => {
  await open(page, "library");
  await page.getByTestId("scan").click();
  await expect(page.getByTestId("track-row").filter({ hasText: "Bravo" })).toBeVisible();
  // The badge says "Clean", so the title doesn't.
  await expect(page.getByTestId("track-row").filter({ hasText: "Alpha" }).locator("strong").first()).toHaveText("Alpha");
  await expect(page.getByTestId("track-row").filter({ hasText: "Alpha" }).getByTestId("version")).toHaveText("Clean");

  await open(page, "crates");
  await page.getByTestId("studio-more").click();
  await page.getByText("Folder → crates…").click();
  await page.getByTestId("f2c-folder").fill(dir);
  await page.getByTestId("f2c-run").click();
  await expect(page.getByTestId("crate-list")).toContainText("Set songs");
  await page.keyboard.press("Escape");
  await page.getByTestId("crate-list").getByText("Set songs").click();
  await page.getByTestId("open-set").click();
  await page.getByTestId("set-build").click();
  const rows = page.getByTestId("set-row");
  await expect(rows).toHaveCount(5);
  await expect(page.getByText("This crate fills only")).toBeVisible();
  await rows.filter({ hasText: "Far Off" }).getByRole("button", { name: /out of the set/ }).click();
  await expect(rows).toHaveCount(4);
  await expect(page.getByText("Every mix fits")).toBeVisible();
  const first = (await rows.nth(0).locator("strong").textContent())!;
  await rows.nth(0).getByRole("button", { name: /down/ }).click();
  await expect(rows.nth(1)).toContainText(first);
  await expect(rows.nth(0)).toContainText("Opens the set");
  await rows.nth(3).locator(".set-why").dragTo(rows.nth(0), { targetPosition: { x: 200, y: 3 } });
  const order = await rows.locator("strong").allTextContents();
  await page.getByTestId("set-name").fill("Sets / Friday");
  await page.getByTestId("set-save").click();
  await expect(page.getByTestId("crate-title")).toHaveText("Sets › Friday");
  await expect(page.getByTestId("track-row")).toHaveCount(4);
  const saved = await page.getByTestId("track-row").locator("strong").allTextContents();
  expect(saved).toEqual(order);
});

test("the song after this one: the nearest when nothing fits", async ({ page }) => {
  await open(page, "library");
  await page.getByTestId("track-row").filter({ hasText: "Far Off" }).click();
  await expect(page.getByTestId("next-close")).toBeVisible();
  await expect(page.getByTestId("next-track").first()).toContainText("BPM slower");
});

test("the Serato test song and what comes of it", async ({ page }) => {
  await open(page, "djay");
  const song = path.join(dir, "Setter 1 - Bravo.mp3");
  const before = fs.readFileSync(song);
  await page.getByTestId("serato-test-path").fill(song);
  await page.getByTestId("serato-test-make").click();
  await expect(page.getByTestId("serato-test-steps")).toContainText("Green at 0:05");
  await page.getByTestId("seen-none").click();
  await page.getByTestId("serato-test-done").click();
  // Pointed at, the button keeps its colour: its dark text must stay readable.
  const colour = () => page.getByTestId("serato-test-done").evaluate((e) => getComputedStyle(e).backgroundColor);
  const pointed = await colour();
  await page.mouse.move(0, 0);
  expect(await colour()).toBe(pointed);
  await expect(page.getByTestId("serato-test-result")).toContainText("Serato hasn't written to it");
  expect(fs.readFileSync(song).equals(before)).toBe(true);
});

test("a problem report to read, change and save", async ({ page }) => {
  await open(page, "settings/about");
  await page.getByTestId("report-problem").click();
  const text = page.getByTestId("report-text");
  await expect(text).toHaveValue(/CrateMate: v\d+\.\d+/);
  expect(await text.inputValue()).not.toContain(root);
  await text.fill("It stopped on song 5");
  await page.getByTestId("report-save").click();
  const dirOf = path.join(root, "config", "Reports");
  await expect.poll(() => (fs.existsSync(dirOf) ? fs.readdirSync(dirOf).map((f) => fs.readFileSync(path.join(dirOf, f), "utf8")) : [])).toContain("It stopped on song 5");
});
