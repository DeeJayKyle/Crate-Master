import { expect, test } from "@playwright/test";

test("the start screen moves, then makes way for the app", async ({ page }) => {
  await page.goto("/", { waitUntil: "commit" });
  const splash = page.getByTestId("splash");
  await expect(splash).toBeVisible();
  expect(await splash.evaluate((e) => e.getAnimations({ subtree: true }).length)).toBeGreaterThan(5);
  await expect(page.getByText("Engine ready")).toBeVisible();
  await expect(splash).toHaveCount(0);
});

test("a key ends the start screen while the engine is still starting", async ({ page }) => {
  await page.route("**/bridge/**", () => {}); // the engine never answers
  await page.goto("/");
  await expect(page.getByText("Engine offline")).toBeAttached();
  await expect(page.getByTestId("splash")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("splash")).toHaveCount(0, { timeout: 2000 });
});

test("an engine that never answers doesn't keep the start screen up", async ({ page }) => {
  await page.route("**/bridge/**", () => {});
  await page.goto("/");
  await expect(page.getByTestId("splash")).toHaveCount(0, { timeout: 12_000 });
});

test("no movement for people who switched animations off", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/", { waitUntil: "commit" });
  const splash = page.getByTestId("splash");
  await expect(splash).toBeVisible();
  expect(await splash.evaluate((e) => e.getAnimations({ subtree: true }).length)).toBe(0);
  await expect(splash).toHaveCount(0);
});
