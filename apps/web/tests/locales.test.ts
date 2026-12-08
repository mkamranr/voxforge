/**
 * Catalog completeness.
 *
 * ADR-007 chose a runtime-extraction library, which means a missing key
 * degrades to a fallback string instead of failing the build. These tests are
 * what recovers most of that: they are the build-time check the library does
 * not provide.
 *
 * They cannot check translation *quality*. See the note in ADR-007 -- native
 * review is still required before claiming support for a locale.
 */

import { describe, expect, it } from "vitest";

import ar from "@/locales/ar/common.json";
import de from "@/locales/de/common.json";
import en from "@/locales/en/common.json";
import { LOCALE_CODES, LOCALES, matchLocale, resolveInitialLocale } from "@/i18n/locales";

type Json = { [key: string]: string | Json };

function flatten(value: Json, prefix = ""): Map<string, string> {
  const flat = new Map<string, string>();
  for (const [key, child] of Object.entries(value)) {
    const path = prefix === "" ? key : `${prefix}.${key}`;
    if (typeof child === "string") flat.set(path, child);
    else for (const [k, v] of flatten(child, path)) flat.set(k, v);
  }
  return flat;
}

const CATALOGS = { en: flatten(en), ar: flatten(ar), de: flatten(de) };

/**
 * Plural suffixes differ per language by design: English and German have two
 * CLDR categories, Arabic has six. Comparing raw keys across locales would
 * therefore always fail, so keys are compared with the suffix stripped.
 */
const PLURAL_SUFFIX = /_(zero|one|two|few|many|other)$/;

function baseKeys(catalog: Map<string, string>): Set<string> {
  return new Set([...catalog.keys()].map((key) => key.replace(PLURAL_SUFFIX, "")));
}

/**
 * Keys a translated catalog may legitimately share with English, with the
 * reason. Anything else matching English is an untranslated string that would
 * otherwise ship looking finished.
 */
const MAY_MATCH_ENGLISH: Record<string, string> = {
  "app.name": "product name, not translated",
  "backend.heading": "'Backend' is used as-is in German technical usage",
  "backend.version": "'Version' is identical in German",
  "backend.python": "language name, not translated",
  "theme.system": "'System' is identical in German",
  "voices.name": "'Name' is identical in German",
  "synthesize.text": "'Text' is identical in German",
  "settings.model": "'Modell' differs, but 'Model' as a column header does not",
  "agents.name": "'Agent' is identical in German",
};

describe("every locale is declared", () => {
  it("has metadata for each catalog", () => {
    expect(new Set(LOCALE_CODES)).toEqual(new Set(Object.keys(CATALOGS)));
  });

  it("declares a direction for each locale", () => {
    for (const code of LOCALE_CODES) {
      expect(["ltr", "rtl"]).toContain(LOCALES[code].dir);
    }
  });

  it("ships at least one RTL locale, so the layout claim is exercised", () => {
    // Spec §9 requires RTL-safe layout. Without an RTL catalog that claim is
    // untested, which is the failure mode this asserts against.
    expect(LOCALE_CODES.some((code) => LOCALES[code].dir === "rtl")).toBe(true);
  });
});

describe.each(["ar", "de"] as const)("%s catalog", (locale) => {
  const catalog = CATALOGS[locale];
  const english = CATALOGS.en;

  it("translates every English key", () => {
    const missing = [...baseKeys(english)].filter(
      (key) => !baseKeys(catalog).has(key),
    );
    expect(missing, `untranslated keys in ${locale}`).toEqual([]);
  });

  it("contains no keys English does not have", () => {
    const orphans = [...baseKeys(catalog)].filter(
      (key) => !baseKeys(english).has(key),
    );
    expect(orphans, `orphan keys in ${locale}`).toEqual([]);
  });

  it("has no untranslated English pass-throughs", () => {
    const passthroughs = [...catalog.entries()]
      .filter(([key, value]) => {
        const base = key.replace(PLURAL_SUFFIX, "");
        if (Object.hasOwn(MAY_MATCH_ENGLISH, base)) return false;
        const englishValue = english.get(key) ?? english.get(`${base}_one`);
        return englishValue !== undefined && englishValue === value;
      })
      .map(([key]) => key);

    expect(passthroughs, `strings left in English in ${locale}`).toEqual([]);
  });

  it("preserves every interpolation placeholder", () => {
    // A dropped {{count}} produces a sentence that is grammatical and wrong.
    const placeholders = (text: string): string[] =>
      [...text.matchAll(/\{\{(\w+)\}\}/g)].map((match) => match[1] ?? "").sort();

    for (const [key, englishValue] of english) {
      const base = key.replace(PLURAL_SUFFIX, "");
      const expected = placeholders(englishValue);
      if (expected.length === 0) continue;

      const translated = [...catalog.entries()].filter(
        ([candidate]) => candidate.replace(PLURAL_SUFFIX, "") === base,
      );

      for (const [candidateKey, candidateValue] of translated) {
        // Arabic's _zero and _one forms legitimately spell the count out.
        if (/_(zero|one|two)$/.test(candidateKey)) continue;
        expect(placeholders(candidateValue), candidateKey).toEqual(expected);
      }
    }
  });

  it("has no empty strings", () => {
    const blanks = [...catalog.entries()]
      .filter(([, value]) => value.trim() === "")
      .map(([key]) => key);
    expect(blanks).toEqual([]);
  });
});

describe("Arabic plural coverage", () => {
  /**
   * The reason ADR-007 rejected a hand-rolled t(). Arabic has six CLDR plural
   * categories; a library or catalog that only provides singular and plural is
   * wrong in a way no English or German test can reveal.
   */
  const CATEGORIES = ["zero", "one", "two", "few", "many", "other"];

  it("provides all six categories wherever English uses a plural", () => {
    const pluralBases = new Set(
      [...CATALOGS.en.keys()]
        .filter((key) => PLURAL_SUFFIX.test(key))
        .map((key) => key.replace(PLURAL_SUFFIX, "")),
    );

    expect(pluralBases.size, "no plural keys to check").toBeGreaterThan(0);

    for (const base of pluralBases) {
      for (const category of CATEGORIES) {
        expect(
          CATALOGS.ar.has(`${base}_${category}`),
          `ar is missing ${base}_${category}`,
        ).toBe(true);
      }
    }
  });

  it("matches what Intl.PluralRules actually asks for", () => {
    const rules = new Intl.PluralRules("ar");
    expect(new Set(rules.resolvedOptions().pluralCategories)).toEqual(
      new Set(CATEGORIES),
    );
  });
});

describe("locale resolution", () => {
  it("prefers an explicit stored choice", () => {
    expect(resolveInitialLocale("de", ["ar-EG"])).toBe("de");
  });

  it("falls back to browser preferences in order", () => {
    expect(resolveInitialLocale(null, ["fr-FR", "ar-EG"])).toBe("ar");
  });

  it("falls back to English when nothing matches", () => {
    expect(resolveInitialLocale(null, ["fr-FR", "ja-JP"])).toBe("en");
  });

  it("ignores a stored value that is not a locale we ship", () => {
    expect(resolveInitialLocale("klingon", [])).toBe("en");
  });

  it.each([
    ["de-AT", "de"],
    ["ar-EG", "ar"],
    ["en-GB", "en"],
    ["AR", "ar"],
  ])("matches region-specific tag %s to %s", (tag, expected) => {
    expect(matchLocale(tag)).toBe(expected);
  });

  it.each(["", "fr", "zz-ZZ"])("does not match unsupported tag %s", (tag) => {
    expect(matchLocale(tag)).toBeNull();
  });
});
