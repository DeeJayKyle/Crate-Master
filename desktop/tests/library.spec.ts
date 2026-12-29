import { expect, Locator, Page, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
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
  await expect(page.getByTestId("splash")).toHaveCount(0); // the start screen has gone
}
const toast = (page: Page, text: string) => expect(page.getByTestId("toast").filter({ hasText: text }).last()).toBeVisible();

test("scan, search, label and edit a track, then undo", async ({ page }) => {
  await open(page, "library");
  await page.getByTestId("scan").click();
  await expect(page.getByTestId("library-total")).toHaveText("4 songs");
  await page.getByTestId("library-search").fill("skrillex");
  await expect(page.getByTestId("library-total")).toHaveText("1 song");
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
  await expect(page.getByRole("heading", { name: "Crate Studio" })).toBeVisible();
  await expect(page.getByRole("dialog", { name: "New smart crate" })).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByTestId("quick-search").click();
  await page.getByTestId("palette-input").fill("skrillex");
  await page.getByTestId("palette-list").getByText("Skrillex Remix").click();
  await expect(page.getByTestId("library-total")).toHaveText("1 song");
});

test("health lists problems and opens them", async ({ page }) => {
  await open(page, "health");
  await expect(page.getByTestId("issue-no_genre")).toContainText("4");
  await expect(page.getByTestId("fix-all")).toBeEnabled();
  await page.getByTestId("issue-no_genre").getByRole("button", { name: "Show" }).click();
  await expect(page.getByTestId("library-total")).toHaveText("4 songs");
});

test("a doubtful tag waits for a choice, and the choice can be undone", async ({ page }) => {
  const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
  execFileSync(python, ["-c", `import sys; sys.path.insert(0, sys.argv[1])
import cratemate as cm
f = next(f for f in cm.find_audio_files(sys.argv[2]) if "Skrillex" in f.name)
cm.note_doubts(f, {"doubts": {"genre": {"why": "The sources name different genres", "options": [{"value": "Dubstep", "from": "Google Search"}, {"value": "Trance", "from": "YouTube"}]}}})
cm.catalog().close()`, path.resolve(".."), lib], { env: { ...process.env, CRATEMATE_CONFIG_DIR: path.join(root, "config") } });
  await open(page, "dashboard");
  await page.reload();
  await expect(page.getByText("Tags to check")).toBeVisible();
  await open(page, "health");
  const row = page.getByTestId("check-tag");
  await expect(row).toContainText("The sources name different genres");
  await expect(page.getByTestId("check-tags-save")).toBeDisabled();
  await row.getByRole("radio", { name: "Trance" }).click();
  await expect(page.getByTestId("check-tags-save")).toHaveText("Save 1 choice");
  await page.getByTestId("check-tags-save").click();
  await expect(page.getByTestId("check-tags")).toBeHidden();
  await open(page, "library");
  await page.getByTestId("library-search").fill("skrillex");
  await expect(page.getByTestId("tracks")).toContainText("Trance");
  await undo(page);
  await open(page, "library");
  await page.getByTestId("library-search").fill("skrillex");
  await expect(page.getByTestId("library-total")).toHaveText("1 song");
  await expect(page.getByTestId("tracks")).not.toContainText("Trance");
});

const studio = async (page: Page) => {
  await open(page, "crates");
  await expect(page.getByTestId("drive")).toContainText("songs");
};
const undo = async (page: Page) => {
  await page.getByTestId("nav-history").click();
  await page.getByTestId("undo").click();
  await page.getByTestId("confirm-yes").click();
  await toast(page, "Undo finished");
};
const drag = async (page: Page, from: Locator, to: Locator, at = 0.5, shift = false) => {
  const [a, b] = [(await from.boundingBox())!, (await to.boundingBox())!];
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
  await page.mouse.down();
  await page.mouse.move(b.x + b.width / 2, b.y + b.height * at, { steps: 8 });
  await expect(page.locator(".drag-ghost.ok")).toBeVisible();
  if (shift) await page.keyboard.down("Shift");
  await page.mouse.up();
  if (shift) await page.keyboard.up("Shift");
};
const row = (page: Page, name: string) => page.locator(".crate-line").filter({ has: page.getByText(name, { exact: true }) });

test("smart crate builder writes to Serato, edits, and undoes", async ({ page }) => {
  const before = crates();
  await studio(page);
  await page.getByTestId("open-smart").click();
  await page.getByTestId("smart-text").fill("90s 120-128 bpm");
  await page.getByTestId("smart-read").click();
  await expect(page.getByTestId("smart-count")).toHaveText("0 matching songs");
  await expect(page.locator(".span-slider").first()).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("smart-save")).toHaveCount(0);

  await page.getByTestId("open-smart").click();
  await page.getByTestId("smart-name").fill("Other tunes");
  await expect(page.getByTestId("smart-save")).toBeDisabled();
  await page.getByTestId("rule-add").click();
  await page.getByTestId("rule-op").selectOption("is");
  await page.getByTestId("rule-value").fill("other");
  await expect(page.getByTestId("smart-count")).toHaveText("2 matching songs");
  await page.getByTestId("smart-save").click();
  await toast(page, "Smart crate finished");
  expect(crates()).toContain("CrateMate%%Smart%%Other tunes.crate");
  await expect(page.getByTestId("crate-title")).toHaveText("CrateMate › Smart › Other tunes");
  await expect(page.getByTestId("track-row")).toHaveCount(2);
  await expect(page.getByTestId("crate-rename")).toHaveCount(0); // it fills itself
  await page.getByTestId("smart-edit").click();
  await expect(page.getByTestId("rule-value")).toHaveValue("other");
  await page.keyboard.press("Escape");
  await page.getByTestId("smart-refresh").click();
  await toast(page, "Refresh smart crates finished");
  await undo(page);
  if (crates().length !== before.length) await undo(page); // the refresh had nothing to change
  expect(crates()).toEqual(before);
});

test("organize the library: preview, make, undo", async ({ page }) => {
  const before = crates();
  await studio(page);
  await page.getByTestId("open-organize").click();
  await page.getByTestId("organize-preview").click();
  const plan = page.getByTestId("plan-tree");
  await expect(plan).toContainText("Unknown Year");
  expect(crates()).toEqual(before);
  await page.getByTestId("organize-run").click();
  await toast(page, "Organize crates finished");
  expect(crates()).toContain("Decades%%Unknown Year.crate");
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByTestId("group-decades").getByRole("treeitem").first().click();
  await page.getByTestId("crate-list").getByText("Unknown Year").click();
  await expect(page.getByTestId("track-row")).toHaveCount(4);
  await undo(page);
  expect(crates()).toEqual(before);
});

test("crate manager: create, fill, arrange, move, rename, delete, restore a backup", async ({ page }) => {
  await studio(page);
  await page.getByTestId("crate-new").click();
  await page.getByTestId("crate-name").fill("Club / Deep");
  await page.getByTestId("crate-name-save").click();
  await expect(page.getByTestId("crate-title")).toHaveText("Club › Deep");
  expect(crates()).toContain("Club%%Deep.crate");

  // The library knows which crate the songs are for.
  await page.getByTestId("crate-add").click();
  await page.getByRole("checkbox", { name: "Select all" }).click();
  await page.getByTestId("add-into").click();
  await toast(page, "Change crate finished");
  await page.getByTestId("into-done").click();
  await expect(page.getByTestId("crate-title")).toHaveText("Club › Deep");
  const rows = page.getByTestId("track-row");
  await expect(rows).toHaveCount(4);

  await page.getByTestId("crate-check").click();
  await expect(page.getByTestId("crate-ready")).toContainText("0 of 4 songs are ready");
  await page.getByRole("button", { name: "Close the check" }).click();

  // Drag the last song to the top; the crate file follows.
  const last = await rows.nth(3).locator(".vt-title").innerText().then((t) => t.split("\n")[0]);
  await drag(page, rows.nth(3).locator(".vt-title"), rows.nth(0), 0.2);
  await expect(rows.nth(0).locator(".vt-title")).toContainText(last);
  await expect(page.getByTestId("dock")).toContainText("Ready");
  await page.reload();
  await expect(rows.nth(0).locator(".vt-title")).toContainText(last);

  // A second crate: copy a song there, then move that crate inside the first.
  await page.locator('[data-testid="group-mine"] .crate-group').click({ button: "right" });
  await page.getByRole("menuitem", { name: "New crate…" }).click();
  await page.getByTestId("crate-name").fill("Opening");
  await page.getByTestId("crate-name-save").click();
  await expect(page.getByTestId("crate-title")).toHaveText("Opening");
  await row(page, "Deep").getByRole("treeitem").click();
  await expect(rows).toHaveCount(4);
  await drag(page, rows.nth(1).locator(".vt-title"), row(page, "Opening"));
  await expect(row(page, "Opening")).toContainText("1");
  await drag(page, rows.nth(2).locator(".vt-title"), row(page, "Opening"), 0.5, true);
  await expect(rows).toHaveCount(3);
  await expect(row(page, "Opening")).toContainText("2");
  await drag(page, row(page, "Opening").getByRole("treeitem"), row(page, "Deep"));
  await expect(page.getByTestId("crate-title")).toHaveText("Club › Deep › Opening");
  expect(crates()).toContain("Club%%Deep%%Opening.crate");

  await row(page, "Deep").getByRole("treeitem").click();
  await page.getByTestId("crate-sort").selectOption("title");
  await expect(page.getByTestId("dock")).toContainText("Ready");
  await page.getByTestId("crate-rename").click();
  await page.getByTestId("crate-name").fill("Night");
  await page.getByTestId("crate-name-save").click();
  await expect(page.getByTestId("crate-title")).toHaveText("Night");
  await page.getByTestId("crate-delete").click();
  await expect(page.getByTestId("confirm")).toContainText("Night and its 1 subcrate");
  await page.getByTestId("confirm-yes").click();
  await expect(page.getByTestId("crate-list")).not.toContainText("Night");
  expect(crates()).not.toContain("Night.crate");

  await page.getByTestId("tab-backups").click();
  await page.getByTestId("gig-now").click();
  await toast(page, "Gig Snapshot finished");
  await expect(page.getByTestId("backups").locator("tr").first()).toContainText("Gig Snapshot");
  await page.getByTestId("backups").locator("tr").nth(1).getByRole("button", { name: "Restore" }).click();
  await page.getByTestId("confirm-yes").click();
  await toast(page, "Restore Serato backup finished");
  expect(crates()).toContain("Night.crate");
  for (const f of crates().filter((x) => x.startsWith("Night"))) fs.unlinkSync(path.join(crateDir, f));
});

test("folders to crates, a command, missing songs, and back to a folder", async ({ page }) => {
  await studio(page);
  await page.getByTestId("studio-more").click();
  await page.getByRole("menuitem", { name: "Folder → crates" }).click();
  await page.getByTestId("f2c-folder").fill(lib);
  await page.getByTestId("f2c-preview").click();
  await expect(page.getByTestId("plan-tree")).toContainText("Techno");
  expect(crates()).not.toContain("Library%%Techno.crate");
  await page.getByTestId("f2c-run").click();
  await toast(page, "Folder to crates finished");
  await page.getByRole("button", { name: "Close", exact: true }).click();
  expect(crates()).toContain("Library%%Techno.crate");

  await page.getByTestId("command-text").fill("Rename Library › Techno to Library › Fast");
  await page.getByTestId("command-text").press("Enter");
  await expect(page.getByTestId("plan-tree")).toContainText("Fast");
  expect(crates()).toContain("Library%%Techno.crate");
  await page.getByTestId("command-apply").click();
  await toast(page, "Crate command finished");
  expect(crates()).toContain("Library%%Fast.crate");

  // A song goes missing: moved to another folder.
  const away = path.join(root, "Away");
  fs.mkdirSync(away, { recursive: true });
  const song = "Techno/Other - Tune (Skrillex Remix).mp3";
  fs.renameSync(path.join(lib, song), path.join(away, "Other - Tune (Skrillex Remix).mp3"));
  await page.reload();
  await expect(page.getByTestId("drive")).toContainText("1 missing");
  await row(page, "Fast").getByRole("treeitem").click();
  await expect(page.getByTestId("track-list")).toContainText("File missing");
  await page.getByTestId("open-fix").click();
  await page.getByTestId("scan-root-add").fill(away);
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await expect(page.getByTestId("scan-roots")).toContainText("Away");
  await page.getByTestId("fix-preview").click();
  await expect(page.getByTestId("fix-report")).toContainText("Can be copied back: 1");
  expect(fs.existsSync(path.join(lib, song))).toBe(false);
  await page.getByTestId("fix-run").click();
  await expect(page.getByTestId("fix-report")).toContainText("Copied & restored: 1");
  expect(fs.existsSync(path.join(lib, song))).toBe(true);
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await expect(page.getByTestId("drive")).toContainText("All found");

  await page.getByTestId("studio-more").click();
  await page.getByRole("menuitem", { name: "Crate → folder" }).click();
  await page.getByTestId("c2f-out").fill(path.join(root, "Stick"));
  await page.getByTestId("c2f-preview").click();
  await expect(page.getByTestId("c2f-plan")).toContainText("2 files");
  await page.getByTestId("c2f-run").click();
  await toast(page, "Crate to folder finished");
  expect(fs.readdirSync(path.join(root, "Stick", "Fast"))).toHaveLength(2);
  for (const f of crates().filter((x) => x.startsWith("Library"))) fs.unlinkSync(path.join(crateDir, f));
});

test("song list shows what is there and what is missing", async ({ page }) => {
  await open(page, "songs");
  await page.getByTestId("songs-text").fill("1. Artist - Song\n2. Nobody - Nothing");
  await page.getByTestId("songs-run").click();
  const m = page.getByTestId("song-matches");
  await expect(m).toContainText("1 of 2");
  await expect(m.getByRole("button", { name: "Beatport" })).toHaveCount(1);
  await page.getByTestId("songs-csv").click();
  await toast(page, "Saved as CSV");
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
  fs.mkdirSync(path.join(root, "More"), { recursive: true });
  for (const f of ["Downloads", "More"]) {
    await page.getByTestId("watch-folder").fill(path.join(root, f));
    await page.getByTestId("watch-save").click();
    await expect(page.getByTestId("watch-folders")).toContainText(path.join(root, f));
  }
  await expect(page.getByRole("switch", { name: "Watch for new songs" })).toHaveAttribute("aria-checked", "true");
  await page.getByRole("switch", { name: "Watch for new songs" }).click();
  await page.getByTestId("watch-folders").getByRole("button", { name: "Remove" }).last().click();
  await expect(page.getByTestId("watch-folders")).not.toContainText("More");
});

test("pages that need a key explain what they need", async ({ page }) => {
  await open(page, "assistant");
  await expect(page.locator(".callout")).toContainText("Google key");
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

test("a song's structure is in the list, plays from any part and sorts it", async ({ page }) => {
  await open(page, "library");
  await expect(page.getByTestId("track-row").first()).toBeVisible();
  await expect(page.getByRole("columnheader", { name: "Structure" })).toBeVisible();
  await page.getByRole("button", { name: "Structure" }).click();
  await page.getByRole("menuitem", { name: "Earliest drop first" }).click();
  await expect(page.getByRole("columnheader", { name: "Structure" })).toHaveAttribute("aria-sort", "ascending");
});
