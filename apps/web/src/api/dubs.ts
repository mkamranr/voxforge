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
}

export interface Dub extends DubSummary {
  readonly segments: readonly DubSegment[];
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

  editSegment(
    id: string,
    index: number,
    adaptedText: string,
  ): Promise<ApiResult<DubSegment>> {
    return call<DubSegment>(`/v1/dubs/${encodeURIComponent(id)}/segments/${String(index)}`, {
      ...jsonBody({ adapted_text: adaptedText }),
      method: "PATCH",
    });
  },
};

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
