import { defineConfig, devices, type PlaywrightTestConfig } from "@playwright/test";

const PORT = 4173;
const isCI = process.env["CI"] !== undefined;

/**
 * Browser selection differs between here and CI, and the reason is a hard
 * platform limit rather than a preference.
 *
 * Playwright 1.62 ships no downloaded browser for macOS 12 -- `playwright
 * install` refuses chromium, webkit, and firefox alike on this machine. The
 * `chrome` channel launches the Google Chrome already installed on the system
 * instead, which works. CI runners are on supported platforms and use the
 * normal downloaded browsers, including WebKit, which is the engine the Tauri
 * shell actually renders in and the one ADR-002 flags as the risk.
 *
 * The consequence, stated plainly: the WebKit audit only ever runs in CI. This
 * machine can prove the audit passes in Chrome and nothing more.
 */
const projects: NonNullable<PlaywrightTestConfig["projects"]> = isCI
  ? [
      { name: "chromium", use: devices["Desktop Chrome"] },
      { name: "webkit", use: devices["Desktop Safari"] },
    ]
  : [
      {
        name: "chrome",
        use: { ...devices["Desktop Chrome"], channel: "chrome" },
      },
    ];

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: isCI,
  retries: isCI ? 1 : 0,
  // Spread rather than `workers: isCI ? 2 : undefined`: under
  // exactOptionalPropertyTypes an explicit undefined is not the same as absent,
  // and only absent means "use the default".
  ...(isCI ? { workers: 2 } : {}),
  reporter: isCI
    ? ([["github"], ["list"]] as const)
    : ([["list"]] as const),

  use: {
    baseURL: `http://127.0.0.1:${String(PORT)}`,
    trace: "on-first-retry",
    // Colours are audited where they settle, not mid-transition: a control
    // fading between states for 150 ms otherwise fails contrast at random.
    // The app honours reduced motion, so this ends transitions at once.
    contextOptions: { reducedMotion: "reduce" },
  },

  projects,

  webServer: {
    // Audits the production bundle, not the dev server. ADR-005 chose a route
    // over Storybook precisely so the audited artifact is the shipped one;
    // auditing a dev build would give that back.
    // Port and host come from vite.config.ts so there is one source of truth.
    command: "pnpm build && pnpm preview",
    url: `http://127.0.0.1:${String(PORT)}`,
    reuseExistingServer: !isCI,
    timeout: 180_000,
  },
});
