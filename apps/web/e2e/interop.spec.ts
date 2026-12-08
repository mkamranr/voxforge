import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { visit } from "./support";

/**
 * M10's screens -- Sharing, Agents, and Open project with an imported voice --
 * audited in each theme and direction.
 *
 * The route audit sees Settings with no backend, which hides the parts that
 * can fail: the PIN, the agents table and its selects. The API is answered
 * here with sharing on, an agent seen, and a voice that came in a project.
 */

const WCAG_AA = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

const VOICES = [
  {
    id: "v1",
    name: "Lessac",
    engine_id: "piper",
    engine_voice_id: "en_US-lessac-medium",
    consent_class: "licensed",
    consent_reference: "Blizzard 2011",
    settings: {},
    imported_from: "talk.voxproj (project d1)",
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
  },
];

const AGENTS = [
  {
    client_name: "claude-code",
    profile_id: "v1",
    profile_name: "Lessac",
    last_seen_at: "2026-12-08T09:00:00Z",
  },
  { client_name: "cursor", profile_id: null, profile_name: null, last_seen_at: null },
];

async function answerTheApi(page: Page): Promise<void> {
  let enabled = false;
  await page.route("**/v1/**", async (route) => {
    const request = route.request();
    const url = request.url();
    if (url.includes("/v1/health")) {
      await route.fallback();
      return;
    }
    if (url.includes("/v1/sharing")) {
      if (request.method() === "POST") {
        enabled = true;
        await route.fulfill({ status: 201, json: { pin: "482913" } });
        return;
      }
      await route.fulfill({ json: { exposed: true, enabled } });
      return;
    }
    let body: unknown = [];
    if (url.includes("/v1/voices")) body = VOICES;
    else if (url.includes("/v1/agents")) body = AGENTS;
    else if (url.includes("/v1/models/disk")) body = { per_engine: {}, total_bytes: 0 };
    await route.fulfill({ json: body });
  });
}

function violations(results: Awaited<ReturnType<AxeBuilder["analyze"]>>): unknown {
  return results.violations.map((violation) => ({
    id: violation.id,
    nodes: violation.nodes.map((node) => node.target.join(" ")),
  }));
}

const VARIANTS = [
  { theme: "dark", locale: "en", turnOn: "Turn on sharing", turnOff: "Turn off sharing" },
  { theme: "light", locale: "de", turnOn: "Freigabe einschalten", turnOff: "Freigabe ausschalten" },
  { theme: "dark", locale: "ar", turnOn: "تشغيل المشاركة",
    turnOff: "إيقاف المشاركة",
  },
] as const;

for (const variant of VARIANTS) {
  test(`Settings with a PIN shown and agents seen passes axe (${variant.theme} / ${variant.locale})`, async ({
    page,
  }) => {
    await answerTheApi(page);
    await visit(page, "/settings", { theme: variant.theme, locale: variant.locale });
    await page.locator("table select").first().waitFor();
    await page.getByRole("button", { name: variant.turnOn }).click();
    await page.getByTestId("share-pin").waitFor();
    // The PIN lands before the state is read again; audit once the buttons
    // have settled, with the pointer off them so no hover state is measured.
    await page.getByRole("button", { name: variant.turnOff }).waitFor();
    await page.mouse.move(0, 0);

    const results = await new AxeBuilder({ page }).withTags(WCAG_AA).analyze();
    expect(violations(results)).toEqual([]);
  });

  test(`Voices with an imported voice passes axe (${variant.theme} / ${variant.locale})`, async ({
    page,
  }) => {
    await answerTheApi(page);
    await visit(page, "/voices", { theme: variant.theme, locale: variant.locale });
    await page.getByText(/talk\.voxproj/).first().waitFor();

    const results = await new AxeBuilder({ page }).withTags(WCAG_AA).analyze();
    expect(violations(results)).toEqual([]);
  });
}

test("sharing is turned on and an agent bound from the keyboard", async ({ page }) => {
  await answerTheApi(page);
  await visit(page, "/settings");

  await page.getByRole("button", { name: "Turn on sharing" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("share-pin")).toHaveText("482913");

  const binding = page.waitForRequest(
    (request) => request.method() === "PUT" && request.url().includes("/v1/agents/cursor"),
  );
  await page.getByLabel("Agent name").focus();
  await page.keyboard.type("cursor");
  await page.getByLabel("Voice", { exact: true }).selectOption("v1");
  await page.getByRole("button", { name: "Bind" }).focus();
  await page.keyboard.press("Enter");
  await binding;
});

test("Open project is a labelled file field on Dub and Narrate", async ({ page }) => {
  await answerTheApi(page);
  for (const path of ["/dub", "/narrate"]) {
    await visit(page, path);
    const field = page.getByLabel("Open project");
    await expect(field).toHaveAttribute("type", "file");
    await expect(field).toHaveAttribute("accept", ".voxproj");
  }
});
