import { expect, Page, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const root = process.env.CRATEMATE_TEST_ROOT!;
const song = path.join(root, "Library", "Nova Reyes - Night Signal.mp3");
const db = path.join(root, "djay", "djay Media Library", "MediaLibrary.db");

async function open(page: Page) {
  await page.goto("/#/djay");
  await expect(page.getByText("Engine ready")).toBeVisible();
  await expect(page.getByTestId("splash")).toHaveCount(0); // the start screen has gone
}

test.afterAll(() => [song, path.join(root, "djay")].forEach((f) => fs.rmSync(f, { force: true, recursive: true })));

test("cues from djay: preview, copy, undo", async ({ page }) => {
  await open(page);
  await expect(page.getByText("CrateMate didn't find it")).toBeVisible();

  execFileSync("ffmpeg", ["-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=330:duration=9", "-b:a", "128k", song]);
  const address = "file://" + encodeURI(song);
  execFileSync("python3", [path.resolve("../tests/djay_fixture.py"), db, JSON.stringify([
    { title: "Night Signal", artist: "Nova Reyes", duration: 9, addresses: [address], cues: [[1, 1.5, "Intro", 2], [2, 4, "Chorus", 14]] },
    { title: "Elsewhere", artist: "Nobody", duration: 9, addresses: ["file:///nowhere.mp3"], cues: [[1, 1, "Verse", 10]] },
  ])]);
  await page.reload();
  await expect(page.getByTestId("djay-path")).toContainText("MediaLibrary.db");
  const before = fs.readFileSync(song);
  const row = page.getByTestId("djay-row").filter({ hasText: "Night Signal" });
  await page.getByTestId("preview").click();
  await expect(row).toContainText("Would copy");
  await expect(row).toContainText("Chorus 0:04");
  await expect(page.getByTestId("djay-row").filter({ hasText: "Elsewhere" })).toContainText("File not found");
  expect(fs.readFileSync(song).equals(before)).toBe(true);

  await page.getByTestId("run").click();
  await expect(row).toContainText("Copied");
  expect(fs.readFileSync(song).includes("Serato Markers2")).toBe(true);
  if (process.env.OUT) await page.screenshot({ path: process.env.OUT + "/djay.png", fullPage: true });
  await page.getByTestId("nav-history").click();
  const step = page.getByTestId("history-rows").locator("tr").nth(0);
  await expect(step).toContainText("djay Pro link");
  await step.getByTestId("undo-step").click();
  await page.getByTestId("confirm-yes").click();
  await expect.poll(() => fs.readFileSync(song).includes("Serato Markers2")).toBe(false);
});
