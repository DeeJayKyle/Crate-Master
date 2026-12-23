import { expect, Page, test } from "@playwright/test";

test.describe.configure({ mode: "serial" });

async function open(page: Page, hash = "dashboard") {
  await page.goto(`/#/${hash}`);
  await expect(page.getByText("Engine ready")).toBeVisible();
}
const heading = (page: Page, name: string) => expect(page.getByRole("heading", { name, exact: true })).toBeVisible();

test("sections hold their pages as tabs and open where they were left", async ({ page }) => {
  await open(page);
  await expect(page.getByTestId("tabs")).toHaveCount(0); // Home is one page
  await page.getByTestId("nav-files").click();
  await heading(page, "Remove duplicates");
  await page.getByTestId("tab-convert").click();
  await heading(page, "Convert FLAC to MP3");
  await page.getByTestId("tab-convert").press("ArrowRight");
  await heading(page, "Clean up source folder");
  await expect(page.getByTestId("tab-clean-source")).toBeFocused();
  await page.getByTestId("nav-tags").click();
  await heading(page, "Fix tags");
  await page.getByTestId("nav-files").click();
  await heading(page, "Clean up source folder");
  await page.getByTestId("related").getByRole("link", { name: "Remove duplicates" }).click();
  await heading(page, "Remove duplicates");
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("tab-settings/look").click();
  await expect(page.getByTestId("theme-dark")).toBeVisible();
});

test("the sidebar works with arrow keys and opens a section's pages", async ({ page }) => {
  await open(page);
  await page.getByTestId("nav-dashboard").focus();
  for (const k of ["ArrowDown", "ArrowDown", "ArrowRight", "ArrowDown", "ArrowDown"]) await page.keyboard.press(k);
  await expect(page.getByTestId("sub-watch")).toBeFocused();
  await page.keyboard.press("Enter");
  await heading(page, "Watch folders");
  await page.keyboard.press("Control+b");
  await expect(page.getByTestId("sub-watch")).toBeHidden();
  await expect(page.getByTestId("nav-add")).toBeVisible();
});

test("shortcuts: sections, tabs, back and forward, help", async ({ page }) => {
  await open(page);
  await page.keyboard.press("Control+4");
  await heading(page, "Browse library");
  await page.keyboard.press("Control+Tab");
  await heading(page, "Library health");
  await page.keyboard.press("Control+Shift+Tab");
  await heading(page, "Browse library");
  await page.keyboard.press("Alt+ArrowLeft");
  await heading(page, "Library health");
  await page.keyboard.press("Alt+ArrowRight");
  await heading(page, "Browse library");
  await page.getByTestId("back").click();
  await heading(page, "Library health");
  await page.keyboard.press("Control+,");
  await heading(page, "Library folders");
  await page.keyboard.press("F1");
  await expect(page.getByTestId("shortcuts")).toContainText("Undo the last change");
  await page.keyboard.press("Control+4"); // nothing moves behind a window
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("shortcuts")).toHaveCount(0);
  await heading(page, "Library folders");
  await page.keyboard.press("Control+j");
  await expect(page.getByTestId("log")).toBeVisible();
  await page.keyboard.press("Control+z");
  // The other test files may have left changes: then it asks first.
  const asks = page.getByTestId("confirm");
  await expect(asks.or(page.getByTestId("toast").filter({ hasText: "Nothing to undo" }))).toBeVisible();
  if (await asks.isVisible()) {
    await page.getByTestId("confirm-no").click();
    await expect(asks).toBeHidden();
  }
});

test("quick search does things too", async ({ page }) => {
  await open(page);
  await page.keyboard.press("/");
  await page.getByTestId("palette-input").fill("rescan");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("toast").filter({ hasText: "finished" }).first()).toBeVisible();
});

test("tracks: mouse, keyboard and the right-click menu", async ({ page }) => {
  await open(page, "library");
  const rows = page.getByTestId("track-row");
  await expect(rows).toHaveCount(4);
  await rows.nth(0).click({ modifiers: ["Control"] });
  await rows.nth(2).click({ modifiers: ["Shift"] });
  await expect(page.getByTestId("select-bar")).toContainText("3 selected");
  await rows.nth(1).click({ button: "right" });
  await expect(page.getByTestId("menu")).toContainText("3 tracks");
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("menu")).toHaveCount(0);

  await rows.nth(3).click({ button: "right" }); // outside the selection: only this one
  const menu = page.getByTestId("menu");
  await expect(menu).toContainText("Play and check cues");
  await menu.getByRole("menuitem", { name: "Find sound-alikes" }).click();
  await heading(page, "Sound-alikes");
  await page.keyboard.press("Alt+ArrowLeft");

  const list = page.getByTestId("track-list");
  await list.focus();
  await page.keyboard.press("Home");
  await expect(rows.nth(0)).toHaveClass(/current/);
  await page.keyboard.press("End");
  await expect(rows.nth(3)).toHaveClass(/current/);
  await page.keyboard.press("x");
  await expect(page.getByTestId("select-bar")).toContainText("1 selected");
  await page.keyboard.press("Control+a");
  await expect(page.getByTestId("select-bar")).toContainText("4 selected");
  await page.keyboard.press("F2");
  await expect(page.getByTestId("save-tags")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("save-tags")).toHaveCount(0);
});

test("the list is as it was after a look at another tab", async ({ page }) => {
  await open(page, "library");
  await page.getByTestId("library-search").fill("skrillex");
  await expect(page.getByTestId("library-total")).toHaveText("1 track(s)");
  await page.getByTestId("tab-health").click();
  await page.getByTestId("tab-library").click();
  await expect(page.getByTestId("library-search")).toHaveValue("skrillex");
  await expect(page.getByTestId("library-total")).toHaveText("1 track(s)");
});

test("choose how tracks are listened to", async ({ page }) => {
  await page.goto("/#/settings/cues");
  const card = page.getByTestId("tempo");
  await expect(card.getByTestId("mode-hybrid")).toHaveAttribute("aria-checked", "true");
  await expect(card.getByTestId("mode-status")).toContainText("no Gemini key");
  await expect(card.getByTestId("mode-models")).toBeDisabled(); // the models aren't part of the tests
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/cues-tempo.png` });
  await card.getByTestId("mode-offline").click();
  await expect(card.getByTestId("mode-offline")).toHaveAttribute("aria-checked", "true");
  await expect(card.getByTestId("mode-status")).toContainText("sends nothing");
  await page.reload();
  await expect(card.getByTestId("mode-offline")).toHaveAttribute("aria-checked", "true");
  await card.getByTestId("mode-hybrid").click();
  await card.getByRole("link", { name: "Add a Gemini key" }).click();
  await expect(page).toHaveURL(/settings\/tags/);
});
