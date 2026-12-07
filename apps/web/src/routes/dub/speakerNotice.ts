import type { DubSummary } from "@/api/dubs";
import type { BadgeTone } from "@/ui/Badge";

export interface SpeakerNotice {
  readonly key: "dub.oneSpeakerNotice" | "dub.speakersFound" | "dub.speakersPending";
  readonly tone: BadgeTone;
}

/**
 * What the review screen says about speakers, before anyone listens (ADR-025).
 *
 * A dub asked to be one speaker is told how to split it. One whose speakers
 * were found is told to check them, since a count from clustering is a guess
 * worth a listen. One still running is told it is coming.
 */
export function speakerNotice(dub: DubSummary): SpeakerNotice {
  if (dub.speakers_requested === "1") return { key: "dub.oneSpeakerNotice", tone: "neutral" };
  if (dub.speakers_found != null) return { key: "dub.speakersFound", tone: "neutral" };
  return { key: "dub.speakersPending", tone: "neutral" };
}
