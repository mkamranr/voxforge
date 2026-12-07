import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { visit } from "./support";

/**
 * The Narrate screen with a book open, audited in each theme and direction.
 *
 * The route audit sees the screen with no backend: an empty list. The parts
 * that can fail an audit -- the script editor, the cast table's selects, the
 * chapter marks and the player -- only render with a book, so the API is
 * answered here with one that has been exported.
 */

const WCAG_AA = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

const BOOK = {
  id: "b1",
  title: "The Hall",
  author: "Ann",
  source_kind: "epub",
  source_label: "hall.epub",
  chapter_count: 2,
  paragraph_count: 3,
  speakers: ["narrator", "bo"],
  cast: { narrator: "v1" },
  missing_cast: ["bo"],
  notes: ["chapter 2 had no title; it was named from its first line"],
  has_cover: false,
  export_ready: true,
  watermark: true,
  last_job_id: null,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
  script:
    "---\ntitle: The Hall\nauthor: Ann\n---\n\n# One\n\nIt was dark.\n\n@bo: Hello?\n\n# Two\n\nNo one answered.\n",
  chapters: [
    { title: "One", paragraphs: 2, speakers: ["bo", "narrator"] },
    { title: "Two", paragraphs: 1, speakers: ["narrator"] },
  ],
};

const VOICES = [
  {
    id: "v1",
    name: "Lessac",
    engine_id: "piper",
    engine_voice_id: "en_US-lessac-medium",
    consent_class: "synthetic",
    consent_reference: null,
    settings: {},
    created_at: "2026-12-01T00:00:00Z",
  },
];

async function answerTheApi(page: Page): Promise<void> {
  await page.route("**/v1/**", async (route) => {
    const url = route.request().url();
    let body: unknown = [];
    if (url.includes("/v1/voices")) body = VOICES;
    else if (url.includes("/export/chapters")) {
      body = [
        { title: "One", start_seconds: 0 },
        { title: "Two", start_seconds: 75 },
      ];
    } else if (url.includes("/export")) {
      await route.fulfill({ status: 404, body: "" });
      return;
    } else if (url.includes("/v1/books/b1")) body = BOOK;
    else if (url.includes("/v1/books")) body = [BOOK];
    else if (url.includes("/v1/health")) {
      await route.fallback();
      return;
    }
    await route.fulfill({ json: body });
  });
}

const VARIANTS = [
  { theme: "dark", locale: "en", book: "The Hall" },
  { theme: "light", locale: "de", book: "The Hall" },
  { theme: "dark", locale: "ar", book: "The Hall" },
] as const;

for (const variant of VARIANTS) {
  test(`Narrate with a book open passes axe (${variant.theme} / ${variant.locale})`, async ({
    page,
  }) => {
    await answerTheApi(page);
    await visit(page, "/narrate", { theme: variant.theme, locale: variant.locale });
    await page.getByRole("button", { name: new RegExp(variant.book) }).click();
    await page.getByRole("heading", { name: variant.book, level: 2 }).waitFor();
    await page.locator("audio").waitFor({ state: "attached" });

    const results = await new AxeBuilder({ page }).withTags(WCAG_AA).analyze();
    expect(
      results.violations.map((violation) => ({
        id: violation.id,
        nodes: violation.nodes.map((node) => node.target.join(" ")),
      })),
    ).toEqual([]);
  });
}

test("the script editor and chapter tree work from the keyboard", async ({ page }) => {
  await answerTheApi(page);
  await visit(page, "/narrate");
  await page.getByRole("button", { name: /The Hall/ }).focus();
  await page.keyboard.press("Enter");
  const chapters = page.getByRole("navigation", { name: "Chapters" });
  await chapters.getByRole("button", { name: /Two/ }).focus();
  await page.keyboard.press("Enter");

  const editor = page.getByLabel("Script");
  await expect(editor).toBeFocused();
  const caret = await editor.evaluate((node) => (node as HTMLTextAreaElement).selectionStart);
  expect(BOOK.script.slice(caret).startsWith("# Two")).toBe(true);
});
