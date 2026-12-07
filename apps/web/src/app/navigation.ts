import type { Locale } from "@/i18n/locales";

/**
 * The sections of the app, and which milestone fills each one.
 *
 * Kept as data rather than as JSX so the navigation, the route table, and the
 * Playwright audit all iterate the same list. Adding a section in one place and
 * forgetting the other two is the failure this prevents.
 */
export interface Section {
  readonly id: string;
  readonly path: string;
  /** Catalog key for the label, under `nav.`. */
  readonly labelKey: string;
  /** Catalog key for the empty-state body, under `empty.`. */
  readonly descriptionKey: string;
  /** Milestone that replaces the empty state with real content. */
  readonly milestone: string;
}

export const SECTIONS: readonly Section[] = [
  { id: "voices", path: "/voices", labelKey: "voices", descriptionKey: "voices", milestone: "M2" },
  { id: "synthesize", path: "/synthesize", labelKey: "synthesize", descriptionKey: "synthesize", milestone: "M2" },
  { id: "transcribe", path: "/transcribe", labelKey: "transcribe", descriptionKey: "transcribe", milestone: "M3" },
  { id: "jobs", path: "/jobs", labelKey: "jobs", descriptionKey: "jobs", milestone: "M4" },
  { id: "dub", path: "/dub", labelKey: "dub", descriptionKey: "dub", milestone: "M6" },
  { id: "narrate", path: "/narrate", labelKey: "narrate", descriptionKey: "narrate", milestone: "M9" },
  { id: "settings", path: "/settings", labelKey: "settings", descriptionKey: "settings", milestone: "M2" },
];

/**
 * Every route the accessibility audit must visit.
 *
 * Includes the gallery and the dictation overlay. The overlay renders outside
 * the shell in its own Tauri window, so it would otherwise be the one screen
 * nothing audits -- and it is the one that can open a microphone.
 */
export const AUDITED_PATHS: readonly string[] = [
  ...SECTIONS.map((section) => section.path),
  "/gallery",
  "/dictate",
];

export const DEFAULT_PATH = SECTIONS[0]?.path ?? "/voices";

/** Locales the switcher offers, in a stable order. */
export const SWITCHABLE_LOCALES: readonly Locale[] = ["en", "ar", "de"];
