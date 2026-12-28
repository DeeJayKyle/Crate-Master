import { expect, Page, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

const root = process.env.CRATEMATE_TEST_ROOT!;
const lib = path.join(root, "Library");
test.describe.configure({ mode: "serial" });

async function open(page: Page, hash: string) {
  await page.goto(`/#/${hash}`);
  await expect(page.getByText("Engine ready")).toBeVisible();
  await expect(page.getByTestId("splash")).toHaveCount(0);
}

test("duplicates: choose the copy to keep, or leave a group alone", async ({ page }) => {
  const [a, b] = ["House/Artist - Song.mp3", "Artist - Song.mp3"].map((f) => path.join(lib, f));
  await open(page, "duplicates");
  await page.getByTestId("preview").click();
  const group = page.getByTestId("dedup-group");
  await expect(group).toHaveCount(1); // the remix is another song
  await page.getByRole("checkbox", { name: /Remove the copies/ }).uncheck();
  await expect(page.getByTestId("apply-ticked")).toBeDisabled();
  await page.getByRole("checkbox", { name: /Remove the copies/ }).check();
  await expect(group.locator(".file-line").first()).toContainText("Keep");
  const other = (await group.locator(".file-line").nth(1).locator(".mono").getAttribute("title"))!.includes("House") ? a : b;
  await page.getByTestId("dedup-keep").click();
  await page.getByTestId("apply-ticked").click();
  await page.getByTestId("confirm-yes").click();
  await expect.poll(() => [a, b].filter((f) => fs.existsSync(f))).toEqual([other]);
  await page.getByTestId("nav-history").click();
  await page.getByTestId("undo").click();
  await page.getByTestId("confirm-yes").click();
  await expect.poll(() => [a, b].every((f) => fs.existsSync(f))).toBe(true);
});

test("a step whose files are gone says so and can be forgotten", async ({ page }) => {
  const file = path.join(root, "config", "undo_log.json");
  const log = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : { history: [] };
  const step = { id: "gone-1", operation: "Old rename", timestamp: "2020-01-01 10:00:00", actions: [{ type: "rename", src: path.join(root, "x.mp3"), dest: path.join(root, "y.mp3") }] };
  log.history.push(step);
  fs.writeFileSync(file, JSON.stringify(log));
  await open(page, "history");
  await expect(page.getByTestId("history-left")).toContainText("1 of 1");
  await page.getByTestId("forget-step").click();
  await page.getByTestId("question-yes").click();
  await expect(page.getByText("Old rename")).toHaveCount(0);
});

test("library backup, and a preview of putting it back", async ({ page }) => {
  await open(page, "backups");
  await page.getByTestId("library-backup-now").click();
  await expect(page.getByTestId("library-backup-made")).toContainText("4 songs");
  await page.getByTestId("restore-last").click();
  await page.getByTestId("restore-preview").click();
  await expect(page.getByTestId("restore-results")).toContainText(/Nothing to put back|The same already/);
});

test("Tab stays inside an open window, and closing it goes back", async ({ page }) => {
  await open(page, "rename");
  await page.getByTestId("run").click();
  await expect(page.getByTestId("question-no")).toBeFocused();
  for (let i = 0; i < 5; i++) {
    await page.keyboard.press("Tab");
    expect(await page.evaluate(() => !!document.activeElement?.closest("[data-testid=question]"))).toBe(true);
  }
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("question")).toHaveCount(0);
  await expect(page.getByTestId("run")).toBeFocused();
});

test("the player gets small, zooms, and problems lead to their tool", async ({ page }) => {
  await open(page, "library");
  await page.getByTestId("track-row").first().click();
  await expect(page.getByTestId("ins-pads")).toBeVisible();
  await page.getByTestId("ins-small").click();
  await expect(page.getByTestId("ins-pads")).toHaveCount(0);
  await page.getByTestId("ins-small").click();
  await open(page, "health");
  await page.getByTestId("fix-no_genre").click();
  await expect(page.getByRole("heading", { name: "Fix tags", exact: true })).toBeVisible();
  await open(page, "djay");
  await page.getByTestId("check-file-path").fill(path.join(lib, "Artist - Song.mp3"));
  await page.getByTestId("check-file-go").click();
  await expect(page.getByTestId("check-file-result")).toContainText("0 cue(s)");
});
