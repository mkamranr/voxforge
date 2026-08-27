/**
 * Arrow-key navigation maths.
 *
 * Exhaustive because it is a pure function shared by three widgets, and
 * because the RTL behaviour is the kind of thing that is wrong for months
 * before anyone who reads Arabic tries the app.
 */

import { describe, expect, it } from "vitest";

import { moveIndex, moveToEnabled } from "@/ui/keyboard";

const LTR_H = { orientation: "horizontal", dir: "ltr" } as const;
const RTL_H = { orientation: "horizontal", dir: "rtl" } as const;
const LTR_V = { orientation: "vertical", dir: "ltr" } as const;

describe("moveIndex, horizontal, left-to-right", () => {
  it.each([
    ["ArrowRight", 0, 1],
    ["ArrowRight", 1, 2],
    ["ArrowLeft", 2, 1],
    ["Home", 2, 0],
    ["End", 0, 2],
  ])("%s from %i goes to %i", (key, from, expected) => {
    expect(moveIndex(key, from, 3, LTR_H)).toBe(expected);
  });

  it("wraps forward past the end", () => {
    expect(moveIndex("ArrowRight", 2, 3, LTR_H)).toBe(0);
  });

  it("wraps backward past the start", () => {
    expect(moveIndex("ArrowLeft", 0, 3, LTR_H)).toBe(2);
  });

  it("does not wrap when looping is off", () => {
    expect(moveIndex("ArrowRight", 2, 3, { ...LTR_H, loop: false })).toBe(2);
    expect(moveIndex("ArrowLeft", 0, 3, { ...LTR_H, loop: false })).toBe(0);
  });

  it("ignores vertical keys", () => {
    expect(moveIndex("ArrowDown", 0, 3, LTR_H)).toBeNull();
    expect(moveIndex("ArrowUp", 0, 3, LTR_H)).toBeNull();
  });

  it.each(["a", "Enter", " ", "Escape", "Tab"])("ignores %s", (key) => {
    expect(moveIndex(key, 0, 3, LTR_H)).toBeNull();
  });
});

describe("moveIndex, horizontal, right-to-left", () => {
  /**
   * The behaviour this whole module exists for. WAI-ARIA specifies horizontal
   * arrow keys as following the reading direction, so in Arabic ArrowRight
   * moves towards the previous item -- the direction the reader's eye travels.
   * An implementation that treats ArrowRight as "next" everywhere feels
   * backwards to every RTL user and passes every English test.
   */
  it("ArrowLeft moves forward", () => {
    expect(moveIndex("ArrowLeft", 0, 3, RTL_H)).toBe(1);
  });

  it("ArrowRight moves backward", () => {
    expect(moveIndex("ArrowRight", 2, 3, RTL_H)).toBe(1);
  });

  it("wraps in the reading direction", () => {
    expect(moveIndex("ArrowLeft", 2, 3, RTL_H)).toBe(0);
    expect(moveIndex("ArrowRight", 0, 3, RTL_H)).toBe(2);
  });

  it("Home and End are unaffected by direction", () => {
    // Home is the first item in reading order in both directions, which is
    // already what index 0 means.
    expect(moveIndex("Home", 2, 3, RTL_H)).toBe(0);
    expect(moveIndex("End", 0, 3, RTL_H)).toBe(2);
  });
});

describe("moveIndex, vertical", () => {
  it("uses up and down", () => {
    expect(moveIndex("ArrowDown", 0, 3, LTR_V)).toBe(1);
    expect(moveIndex("ArrowUp", 1, 3, LTR_V)).toBe(0);
  });

  it("ignores horizontal keys", () => {
    expect(moveIndex("ArrowRight", 0, 3, LTR_V)).toBeNull();
  });

  it("is unaffected by direction", () => {
    expect(moveIndex("ArrowDown", 0, 3, { orientation: "vertical", dir: "rtl" })).toBe(1);
  });
});

describe("moveIndex edge cases", () => {
  it("returns null for an empty set", () => {
    expect(moveIndex("ArrowRight", 0, 0, LTR_H)).toBeNull();
  });

  it("stays put in a single-item set", () => {
    expect(moveIndex("ArrowRight", 0, 1, LTR_H)).toBe(0);
  });
});

describe("moveToEnabled", () => {
  it("skips a disabled neighbour", () => {
    expect(moveToEnabled("ArrowRight", 0, [false, true, false], LTR_H)).toBe(2);
  });

  it("skips several in a row", () => {
    expect(moveToEnabled("ArrowRight", 0, [false, true, true, false], LTR_H)).toBe(3);
  });

  it("skips backwards too", () => {
    expect(moveToEnabled("ArrowLeft", 3, [false, true, true, false], LTR_H)).toBe(0);
  });

  it("wraps past disabled entries at the end", () => {
    expect(moveToEnabled("ArrowRight", 1, [false, false, true], LTR_H)).toBe(0);
  });

  it("lands on the first enabled item for Home", () => {
    expect(moveToEnabled("Home", 2, [true, false, false], LTR_H)).toBe(1);
  });

  it("lands on the last enabled item for End", () => {
    expect(moveToEnabled("End", 0, [false, false, true], LTR_H)).toBe(1);
  });

  it("terminates when everything else is disabled", () => {
    /**
     * Without a bounded scan this spins forever. A list where every other
     * option is disabled is unusual but entirely reachable -- an engine list
     * where only one engine is installed, for instance.
     */
    expect(moveToEnabled("ArrowRight", 0, [false, true, true], LTR_H)).toBe(0);
  });

  it("terminates when everything is disabled", () => {
    expect(moveToEnabled("ArrowRight", 0, [true, true, true], LTR_H)).toBe(0);
  });

  it("passes non-navigation keys through as null", () => {
    expect(moveToEnabled("Enter", 0, [false, false], LTR_H)).toBeNull();
  });
});
