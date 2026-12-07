/**
 * Client for dubbing projects and their segments.
 *
 * Same posture as the other clients: nothing throws, every call returns an
 * ApiResult. Subtitle export is the one exception in shape -- it returns text
 * rather than JSON, so it bypasses `call` and reads the body directly.
 */

import { apiUrl } from "./base";
import { call, jsonBody, type ApiResult } from "./http";

export interface SubtitleViolation {
  readonly code: string;
  readonly detail: string;
}

export interface DubSegment {
  readonly index: number;
  readonly start_seconds: number;
  readonly end_seconds: number;
  readonly source_text: string;
  readonly literal_text: string | null;
  /** Null when no endpoint was configured: unavailable, not empty. */
  readonly critique: string | null;
  readonly adapted_text: string | null;
  readonly speaker: string;
  readonly edited: boolean;
  /** What would be synthesized. Resolved by the backend. */
  readonly text: string;
  /** `text` wrapped for display. Computed server-side, never stored. */
  readonly lines: readonly string[];
  /** Netflix-rule violations of the wrapped text. */
  readonly violations: readonly SubtitleViolation[];
  /** The direction note as written (ADR-024). */
  readonly direction?: string | null;
  /** What the note compiled to, and which parts took effect. */
  readonly direction_compiled?: CompiledDirection | null;
  /** On the response to an edit: the re-dub that will apply it. */
  readonly redub_job_id?: string | null;
}

export interface CompiledDirection {
  readonly compiler: "rules" | "endpoint";
  readonly rate: number | null;
  readonly length_scale: number | null;
  readonly noise_scale: number | null;
  /** Reaches the translation only when an endpoint is configured. */
  readonly tone: string | null;
  /** Kept for engines that take instructions; unused before M11. */
  readonly instruct: string | null;
  readonly applied: readonly string[];
  readonly ignored: readonly string[];
}

export interface DubSpeaker {
  readonly speaker: string;
  /** Null: this speaker uses the dub's own voice. */
  readonly voice_profile_id: string | null;
  readonly line_count: number;
  /** Total length of their lines in the source (M8). */
  readonly speech_seconds?: number;
  /** Their longest line, where the sample comes from. Null with no lines. */
  readonly sample_start_seconds?: number | null;
  readonly sample_end_seconds?: number | null;
}

/** Only the fields sent are changed. */
export interface SegmentEdit {
  readonly adapted_text?: string;
  /** An empty string clears the note. */
  readonly direction?: string;
  readonly speaker?: string;
}

export interface DubSummary {
  readonly id: string;
  readonly source_label: string;
  readonly source_language: string | null;
  readonly target_language: string;
  readonly duration_seconds: number | null;
  readonly separate: boolean;
  readonly bed_level: number;
  readonly created_at: string;
  readonly segment_count: number;
  readonly voice_profile_id?: string | null;
  readonly output_path?: string | null;
  /** Bumped by every write to the voice track (ADR-023). */
  readonly track_version?: number;
  /** The download does not have the latest edits yet. */
  readonly export_stale?: boolean;
  /** "auto" or a count, as the dub was asked for (M8). */
  readonly speakers_requested?: string;
  /** What diarization found. Null when it has not run. */
  readonly speakers_found?: number | null;
}

export interface Dub extends DubSummary {
  readonly segments: readonly DubSegment[];
  readonly speakers?: readonly DubSpeaker[];
  /** A re-dub is queued or running. */
  readonly redub_pending?: boolean;
}

export interface DubCreated {
  readonly id: string;
  readonly job_id: string;
  readonly target_language: string;
}

export interface CreateDubRequest {
  readonly source_path: string;
  readonly target_language: string;
  readonly source_language?: string | null;
  readonly separate?: boolean;
  readonly bed_level?: number;
  readonly voice_profile_id?: string | null;
  /** "auto" to detect the speakers, or how many there are (M8). */
  readonly speakers?: "auto" | number;
  /** Voices handed to the speakers found, in order of first appearance. */
  readonly voice_pool?: readonly string[];
}

export type SubtitleFormat = "srt" | "vtt";

export const dubsApi = {
  list(): Promise<ApiResult<DubSummary[]>> {
    return call<DubSummary[]>("/v1/dubs");
  },

  get(id: string): Promise<ApiResult<Dub>> {
    return call<Dub>(`/v1/dubs/${encodeURIComponent(id)}`);
  },

  create(request: CreateDubRequest): Promise<ApiResult<DubCreated>> {
    return call<DubCreated>("/v1/dubs", jsonBody(request));
  },

  editSegment(id: string, index: number, edit: SegmentEdit): Promise<ApiResult<DubSegment>> {
    return call<DubSegment>(`/v1/dubs/${encodeURIComponent(id)}/segments/${String(index)}`, {
      ...jsonBody(edit),
      method: "PATCH",
    });
  },

  setSpeakerVoice(
    id: string,
    speaker: string,
    voiceProfileId: string | null,
  ): Promise<ApiResult<{ speaker: string; redub_job_id: string | null }>> {
    return call(`/v1/dubs/${encodeURIComponent(id)}/speakers/${encodeURIComponent(speaker)}`, {
      ...jsonBody({ voice_profile_id: voiceProfileId }),
      method: "PUT",
    });
  },

  /** Relabel every line of ``speaker`` as ``into`` (ADR-025). */
  mergeSpeaker(
    id: string,
    speaker: string,
    into: string,
  ): Promise<ApiResult<{ speaker: string; lines_moved: number; redub_job_id: string | null }>> {
    return call(
      `/v1/dubs/${encodeURIComponent(id)}/speakers/${encodeURIComponent(speaker)}/merge`,
      { ...jsonBody({ into }), method: "POST" },
    );
  },
};

/** A few seconds of one speaker from the original audio, to tell who they are. */
export async function speakerSampleUrl(id: string, speaker: string): Promise<string> {
  return await apiUrl(
    `/v1/dubs/${encodeURIComponent(id)}/speakers/${encodeURIComponent(speaker)}/sample`,
  );
}

/**
 * The voice track as the last re-dub left it, for the review player.
 *
 * The version is in the query so a patched track is fetched again rather
 * than served from the browser's cache.
 */
export async function previewUrl(id: string, version: number): Promise<string> {
  return await apiUrl(`/v1/dubs/${encodeURIComponent(id)}/preview?v=${String(version)}`);
}

/** Where the dubbed file downloads from. */
export async function outputUrl(id: string): Promise<string> {
  return await apiUrl(`/v1/dubs/${encodeURIComponent(id)}/output`);
}

/**
 * Where a project's subtitles can be downloaded.
 *
 * A URL rather than a fetch: the export is a file the user saves, and letting
 * the browser handle it means no blob is held in memory and the filename comes
 * from the response rather than from a guess here.
 */
export async function subtitlesUrl(
  id: string,
  format: SubtitleFormat,
  dual: boolean,
): Promise<string> {
  const query = new URLSearchParams({ format, dual: String(dual) });
  return await apiUrl(`/v1/dubs/${encodeURIComponent(id)}/subtitles?${query}`);
}
