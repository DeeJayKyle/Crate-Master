import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Tauri serves the built files from dist/ in the app; during development the
// Tauri window (or a browser + scripts/dev-bridge.mjs) loads the dev server.
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    proxy: { "/bridge": `http://127.0.0.1:${process.env.BRIDGE_PORT ?? 1421}` },
  },
  build: { target: "es2022", chunkSizeWarningLimit: 1000 },
});
