import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

import { initI18n } from "@/i18n";

/**
 * Initialise i18n once for every component test.
 *
 * Components call `t()` unconditionally, so tests assert against real catalog
 * strings rather than keys or mocks. That means a test also fails if a key is
 * removed from the catalog, which is the behaviour we want -- a mock would let
 * the component and the catalog drift apart silently.
 */
await initI18n("en");

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
