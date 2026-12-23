import { expect, Page, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

const root = process.env.CRATEMATE_TEST_ROOT!;
const lib = path.join(root, "Library");
const crateDir = path.join(root, "_Serato_", "Subcrates");
const crates = () => fs.readdirSync(crateDir).filter((f) => f.endsWith(".crate")).sort();

test.describe.configure({ mode: "serial" });

async function open(page: Page, hash: string) {
  await page.goto(`/#/${hash}`);
  await expect(page.getByText("Engine ready")).toBeVisible();
}
const toast = (page: Page, text: string) => expect(page.getByTestId("toast").filter({ hasText: text }).last()).toBeVisible();

test("scan, search, label and edit a track, then undo", async ({ page }) => {
  await open(page, "library");
  await page.getByTestId("scan").click();
  await expect(page.getByTestId("library-total")).toHaveText("4 track(s)");
  await page.getByTestId("library-search").fill("skrillex");
  await expect(page.getByTestId("library-total")).toHaveText("1 track(s)");
  await page.getByTestId("tracks").getByRole("radio", { name: "4 stars" }).click();
  await page.getByRole("checkbox", { name: /Select Other/ }).click();
  await page.getByTestId("add-label").fill("Peak time");
  await page.getByTestId("add-label").press("Enter");
  await expect(page.getByTestId("tracks")).toContainText("Peak time");

  await page.getByTestId("edit-tags").click();
  await page.getByTestId("edit-genre").fill("Techno");
  await page.getByTestId("edit-year").fill("2020");
  await page.getByTestId("save-tags").click();
  await toast(page, "Edit tags finished");
  await expect(page.getByTestId("tracks")).toContainText("Techno");
  await expect(page.getByTestId("tracks")).toContainText("Peak time");
  await expect(page.getByTestId("tracks").getByRole("radio", { name: "4 stars" })).toHaveAttribute("aria-checked", "true");

  await page.getByTestId("nav-history").click();
  await page.getByTestId("undo").click();
  await page.getByTestId("confirm-yes").click();
  await toast(page, "Undo finished");
  await page.getByTestId("nav-library").click();
  await page.getByTestId("library-search").fill("skrillex");
  await expect(page.getByTestId("tracks")).not.toContainText("Techno");
});

test("quick search opens a track and a page", async ({ page }) => {
  await open(page, "dashboard");
  await page.keyboard.press("Control+k");
  await page.getByTestId("palette-input").fill("smart");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Smart crates" })).toBeVisible();
  await page.getByTestId("quick-search").click();
  await page.getByTestId("palette-input").fill("skrillex");
  await page.getByTestId("palette-list").getByText("Skrillex Remix").click();
  await expect(page.getByTestId("library-total")).toHaveText("1 track(s)");
});

test("health lists problems and opens them", async ({ page }) => {
  await open(page, "health");
  await expect(page.getByTestId("issue-no_genre")).toContainText("4");
  await page.getByTestId("issue-no_genre").getByRole("button", { name: "Show" }).click();
  await expect(page.getByTestId("library-total")).toHaveText("4 track(s)");
});

test("smart crate and template reach Serato, and undo", async ({ page }) => {
  const before = crates();
  await open(page, "smart");
  await page.getByTestId("smart-name").fill("Other tunes");
  await page.getByTestId("rule-field-0").selectOption("artist");
  await page.getByTestId("rule-value-0").fill("other");
  await expect(page.getByTestId("smart-count")).toHaveText("2 track(s) match");
  await page.getByTestId("smart-save").click();
  await page.getByTestId("smart-refresh").click();
  await toast(page, "Refresh smart crates finished");
  expect(crates()).toContain("CrateMate%%Smart%%Other tunes.crate");
  await page.getByTestId("nav-history").click();
  await page.getByTestId("undo").click();
  await page.getByTestId("confirm-yes").click();
  await toast(page, "Undo finished");
  expect(crates()).toEqual(before);
});

test("crate manager: create, fill, rename, delete, restore a backup", async ({ page }) => {
  await open(page, "crates");
  await page.getByTestId("crate-new").click();
  await page.getByTestId("crate-name").fill("Club / Deep");
  await page.getByTestId("crate-name-save").click();
  await expect(page.getByTestId("crate-list")).toContainText("Deep");
  expect(crates()).toContain("Club%%Deep.crate");

  await page.getByTestId("nav-library").click();
  await page.getByRole("checkbox", { name: "Select all" }).click();
  await page.getByTestId("add-to-crate").selectOption({ label: "Club › Deep" });
  await toast(page, "Serato crate finished");

  await page.getByTestId("nav-serato").click();
  await page.getByTestId("tab-crates").click();
  await page.getByTestId("crate-list").getByText("Deep", { exact: true }).click();
  await expect(page.getByTestId("tracks").locator("tr")).toHaveCount(4);
  await page.getByTestId("crate-sort").selectOption("title");
  await page.getByTestId("crate-rename").click();
  await page.getByTestId("crate-name").fill("Night");
  await page.getByTestId("crate-name-save").click();
  await expect(page.getByTestId("crate-list")).toContainText("Night");
  await page.getByTestId("crate-list").getByText("Night").click();
  await expect(page.getByTestId("crate-title")).toHaveText("Night");
  await page.getByTestId("crate-delete").click();
  await expect(page.getByTestId("confirm")).toContainText("Night");
  await page.getByTestId("confirm-yes").click();
  await expect(page.getByTestId("crate-list")).not.toContainText("Night");
  expect(crates()).not.toContain("Night.crate");

  await page.getByTestId("nav-serato").click();
  await page.getByTestId("tab-backups").click();
  await page.getByTestId("backups").locator("tr").first().getByRole("button", { name: "Restore" }).click();
  await page.getByTestId("confirm-yes").click();
  await toast(page, "Restore Serato backup finished");
  expect(crates()).toContain("Night.crate");
  fs.unlinkSync(path.join(crateDir, "Night.crate"));
});

test("song list shows what is there and what is missing", async ({ page }) => {
  await open(page, "songs");
  await page.getByTestId("songs-text").fill("1. Artist - Song\n2. Nobody - Nothing");
  await page.getByTestId("songs-run").click();
  const m = page.getByTestId("song-matches");
  await expect(m).toContainText("1 of 2");
  await expect(m.getByRole("button", { name: "Beatport" })).toHaveCount(1);
  await open(page, "playlists");
  await page.getByTestId("playlist-link").fill("https://example.com/list");
  await page.getByTestId("playlist-preview").click();
  await toast(page, "Playlist link failed");
});

test("watch folder settings", async ({ page }) => {
  await open(page, "watch");
  await page.getByTestId("watch-folder").fill(lib);
  await page.getByTestId("watch-save").click();
  await toast(page, "That didn't work"); // the library can't watch itself
  await page.getByTestId("watch-folder").fill(path.join(root, "Downloads"));
  await page.getByTestId("watch-save").click();
  await expect(page.getByRole("switch", { name: "Watch for new songs" })).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("watch-new")).toContainText("0"); // old downloads aren't new
  await page.getByRole("switch", { name: "Watch for new songs" }).click();
  await expect(page.getByRole("switch", { name: "Autopilot" })).toBeDisabled();
});

test("AI pages explain what they need", async ({ page }) => {
  for (const id of ["assistant", "mood"]) {
    await open(page, id);
    await expect(page.locator(".callout")).toContainText("Gemini API key");
  }
  await open(page, "similar");
  await page.getByTestId("similar-search").fill("skrillex");
  await page.locator(".picker-list button").first().click();
  await expect(page.locator(".callout")).toContainText("hasn't listened");
});

test("another music folder", async ({ page }) => {
  const extra = path.join(root, "USB");
  fs.mkdirSync(extra, { recursive: true });
  await open(page, "settings");
  await page.getByTestId("music-folder-input").fill(extra);
  await page.getByTestId("music-folder-add").click();
  await expect(page.getByTestId("music-folders")).toContainText(extra);
  await page.getByTestId("music-folders").getByRole("button", { name: "Remove" }).click();
  await expect(page.getByTestId("music-folders")).not.toContainText(extra);
});
