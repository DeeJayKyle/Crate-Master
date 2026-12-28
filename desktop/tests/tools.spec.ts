import { expect, Page, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const root = process.env.CRATEMATE_TEST_ROOT!;
const lib = path.join(root, "Library");
const messy = path.join(lib, "zoe_example-side_street_(club_mix)_320.mp3");
const clean = path.join(lib, "Zoe Example - Side Street (Club Mix).mp3");

test.describe.configure({ mode: "serial" });

async function open(page: Page, hash: string) {
  await page.goto(`/#/${hash}`);
  await expect(page.getByText("Engine ready")).toBeVisible();
  await expect(page.getByTestId("splash")).toHaveCount(0); // the start screen has gone
}
const rows = (page: Page) => page.getByTestId("history-rows").locator("tr");

test.beforeAll(() => {
  execFileSync("ffmpeg", ["-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=523:duration=8", "-b:a", "128k", messy]);
});
test.afterAll(() => [messy, clean].forEach((f) => fs.rmSync(f, { force: true })));

test("each feature has a page of its own", async ({ page }) => {
  await open(page, "dashboard");
  await page.getByTestId("nav-tools").click();
  for (const [id, title] of [["rename", "Clean names"], ["fix-tags", "Fix tags"], ["duplicates", "Remove duplicates"], ["quality", "Sound quality & loudness"], ["exports", "Rekordbox & Traktor"]]) {
    await page.getByTestId(`tab-${id}`).click();
    await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
    await expect(page.getByTestId("run")).toBeEnabled();
  }
});

test("names and loudness on their own; the older one is undone and the newer one stays", async ({ page }) => {
  test.setTimeout(90_000);
  await open(page, "rename");
  await page.getByTestId("run").click();
  await expect(page.getByTestId("question")).toContainText("your whole library?"); // no preview yet: it asks
  await page.getByTestId("question-no").click();
  expect(fs.existsSync(messy)).toBe(true);
  await page.getByTestId("preview").click();
  await expect(page.getByTestId("results")).toContainText("Zoe Example - Side Street");
  await page.getByRole("checkbox", { name: /Rename zoe_example/ }).uncheck();
  await expect(page.getByRole("checkbox", { name: /Rename zoe_example/ })).not.toBeChecked();
  await page.getByRole("checkbox", { name: /Rename zoe_example/ }).check();
  await page.getByTestId("apply-ticked").click();
  await expect.poll(() => fs.existsSync(clean)).toBe(true);
  await page.getByTestId("tab-quality").click();
  await page.getByTestId("run").click();
  await page.getByTestId("question-yes").click();
  await expect(page.getByText("LUFS").first()).toBeVisible({ timeout: 60_000 });

  await page.getByTestId("nav-history").click();
  await expect(rows(page).nth(0)).toContainText("oudness");
  await expect(rows(page).nth(1)).toContainText("Clean names");
  const count = await rows(page).count();
  await rows(page).nth(1).getByTestId("undo-step").click();
  await expect(page.getByTestId("confirm")).toContainText("What you did since stays");
  await page.getByTestId("confirm-yes").click();
  await expect.poll(() => fs.existsSync(messy)).toBe(true);
  expect(fs.existsSync(clean)).toBe(false);
  await expect(rows(page)).toHaveCount(count - 1);
  await expect(rows(page).nth(0)).toContainText("oudness");
  await rows(page).nth(0).getByTestId("undo-step").click();
  await page.getByTestId("confirm-yes").click();
  await expect(page.getByText("oudness")).toHaveCount(0);
});

test("one stage of an Autopilot run is undone alone", async ({ page }) => {
  test.setTimeout(90_000);
  await open(page, "autopilot");
  await page.evaluate((p) => (window as any).__cratemateDrop([p]), messy);
  await expect(page.getByTestId("autopilot-title")).toHaveText("Done. Ready to play.", { timeout: 60_000 });
  expect(fs.existsSync(clean)).toBe(true);
  await page.getByTestId("autopilot").getByTestId("undo-stage").selectOption("Clean names");
  await expect.poll(() => fs.existsSync(messy)).toBe(true);
  await expect(page.getByTestId("autopilot-title")).toHaveText("Done. Ready to play."); // the rest stays
  await page.getByTestId("autopilot-close").click();
  await page.getByTestId("nav-history").click();
  await expect(rows(page).nth(0)).toContainText("Autopilot");
  await rows(page).nth(0).getByTestId("undo-step").click();
  await page.getByTestId("confirm-yes").click();
  await expect(page.getByText(/^Autopilot: zoe/)).toHaveCount(0);
});
