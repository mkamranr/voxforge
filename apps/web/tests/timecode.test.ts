/** Segment timecodes, as shown beside every line in the review. */

import { describe, expect, it } from "vitest";

import { timecode } from "@/routes/dub/timecode";

describe("timecode", () => {
  it("formats seconds under a minute", () => {
    expect(timecode(2.5)).toBe("0:02.5");
  });

  it("carries into minutes", () => {
    expect(timecode(75)).toBe("1:15.0");
  });

  it("pads the seconds so columns line up", () => {
    expect(timecode(61)).toBe("1:01.0");
  });

  it("clamps a negative to zero rather than printing a minus", () => {
    expect(timecode(-3)).toBe("0:00.0");
  });

  it("handles long recordings without wrapping the minutes", () => {
    expect(timecode(3661)).toBe("61:01.0");
  });
});
