import { defineConfig } from "@playwright/test";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

// A throw-away library + settings folder so tests never touch real music.
// The config is loaded again in each test worker: reuse the folder the main
// process made (workers inherit its environment) instead of making another.
const fresh = !process.env.CRATEMATE_TEST_ROOT;
const root = process.env.CRATEMATE_TEST_ROOT ?? fs.mkdtempSync(path.join(os.tmpdir(), "cratemate-ui-"));
process.env.CRATEMATE_TEST_ROOT = root;
const frame = Buffer.concat([Buffer.from([0xff, 0xfb, 0x90, 0x64]), Buffer.alloc(413)]);
const mp3 = Buffer.concat(Array(40).fill(frame));
const lib = path.join(root, "Library");
for (const f of fresh ? [
  "House/Artist - Song.mp3",
  "Artist - Song.mp3",
  "Techno/Other - Tune (Original Mix).mp3",
  "Techno/Other - Tune (Skrillex Remix).mp3",
] : []) {
  fs.mkdirSync(path.dirname(path.join(lib, f)), { recursive: true });
  fs.writeFileSync(path.join(lib, f), mp3);
}
if (fresh) {
  fs.mkdirSync(path.join(root, "Downloads"), { recursive: true });
  fs.writeFileSync(path.join(root, "Downloads", "New Artist - Fresh Track (Extended Mix).mp3"), mp3);
  fs.mkdirSync(path.join(root, "config"), { recursive: true });
  fs.mkdirSync(path.join(root, "_Serato_", "Subcrates"), { recursive: true });
  // Upkeep starts by itself after a minute: its repairs would be what "undo latest" takes back.
  fs.writeFileSync(path.join(root, "config", "config.json"), JSON.stringify({ look_after: false, djay_library: path.join(root, "djay"), library_dir: lib, serato_dir: path.join(root, "_Serato_") }));
}

// Other ports let two test files run side by side.
const port = Number(process.env.UI_PORT ?? 1420);
const bridge = Number(process.env.BRIDGE_PORT ?? 1421);
const chromium = "/opt/pw-browsers/chromium";

export default defineConfig({
  testDir: "tests",
  timeout: 60_000,
  workers: 1,
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    viewport: { width: 1360, height: 860 },
    trace: "off",
    launchOptions: fs.existsSync(chromium) ? { executablePath: chromium } : {},
  },
  webServer: [
    {
      command: "node scripts/dev-bridge.mjs",
      port: bridge,
      env: { CRATEMATE_OFFLINE: "1", CRATEMATE_CONFIG_DIR: path.join(root, "config"), CRATEMATE_MODELS: path.join(root, "no-models"), BRIDGE_PORT: String(bridge) },
      reuseExistingServer: false,
    },
    { command: `npx vite --host 127.0.0.1 --port ${port}${process.env.UI_PORT ? " --bypass-lock" : ""}`, env: { BRIDGE_PORT: String(bridge) }, port, reuseExistingServer: false },
  ],
});
