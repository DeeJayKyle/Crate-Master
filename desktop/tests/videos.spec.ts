import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const lib = path.join(process.env.CRATEMATE_TEST_ROOT!, "Library");
const webm = path.join(lib, "Nova Reyes - Glass.webm");
const mp4 = webm.replace(".webm", ".mp4");

test.afterAll(() => [webm, mp4].forEach((f) => fs.rmSync(f, { force: true })));

test("a WebM becomes an MP4, and comes back", async ({ page }) => {
  execFileSync("ffmpeg", ["-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x120:r=10:d=2", "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libvpx", "-c:a", "libopus", webm]);
  await page.goto("/#/videos");
  await expect(page.getByText("Engine ready")).toBeVisible();
  await expect(page.getByTestId("splash")).toHaveCount(0);
  await page.getByTestId("preview").click();
  const row = page.locator("tr").filter({ hasText: "Glass" });
  await expect(row).toContainText("Would convert");
  expect(fs.existsSync(mp4)).toBe(false);
  await page.getByTestId("run").click();
  await expect(row).toContainText("Converted");
  expect([fs.existsSync(mp4), fs.existsSync(webm)]).toEqual([true, false]);
  await page.getByTestId("nav-history").click();
  await page.getByTestId("history-rows").locator("tr").nth(0).getByTestId("undo-step").click();
  await page.getByTestId("confirm-yes").click();
  await expect.poll(() => [fs.existsSync(mp4), fs.existsSync(webm)]).toEqual([false, true]);
});
