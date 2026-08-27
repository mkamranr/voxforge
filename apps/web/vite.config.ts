import { fileURLToPath, URL } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

/**
 * The backend is loopback-only (spec §7), so the dev server proxies API calls
 * rather than the browser talking to it cross-origin. That keeps the dev setup
 * identical in shape to the packaged app, where the UI is served from the Tauri
 * bundle and there is no cross-origin request at all.
 */
const BACKEND_PORT = process.env["VOXFORGE_PORT"] ?? "8756";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/healthz": `http://127.0.0.1:${BACKEND_PORT}`,
      "/v1": {
        target: `http://127.0.0.1:${BACKEND_PORT}`,
        // The synthesis stream is a WebSocket, and without this the upgrade
        // request is proxied as plain HTTP and fails with a 400 that says
        // nothing useful.
        ws: true,
      },
    },
  },
  preview: {
    // Explicitly 127.0.0.1. The default binds "localhost", which on this
    // machine resolves to ::1 first, so a client dialling 127.0.0.1 -- which
    // Playwright's baseURL does, matching the backend's loopback address --
    // gets connection refused.
    host: "127.0.0.1",
    port: 4173,
    strictPort: true,
  },
  build: {
    outDir: "dist",
    // Matches tsconfig's ES2022. The floor is the oldest WebView we support:
    // WebKitGTK on Ubuntu 22.04, which is the real constraint, not Chrome.
    target: "es2022",
    sourcemap: true,
  },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: ["./tests/setup.ts"],
    include: ["tests/**/*.test.{ts,tsx}"],
  },
});
