/**
 * Client for transcription, transcripts, and cleanup configuration.
 *
 * Same posture as the other clients: no exceptions escape, every call returns
 * a discriminated result.
 */

import { call, jsonBody, type ApiResult } from "@/api/http";

export type EndpointTier = "local" | "private" | "public";

export interface Transcript {
  readonly id: string;
  readonly source_label: string;
  readonly engine_id: string;
  readonly model_key: string;
  readonly language: string;
  readonly language_probability: number;
  readonly duration_seconds: number;
  readonly text: string;
  readonly cleaned_text: string | null;
  readonly cleanup_applied: string | null;
  readonly segment_count: number;
  /**
   * Segments whose confidence suggests the model was inventing text over
   * non-speech. Flagged rather than removed — dropping them would take real
   * quiet speech along with the noise.
   */
  readonly suspect_segments: number[];
  readonly created_at: string;
}

export interface CleanupConfig {
  readonly enabled: boolean;
  readonly base_url: string | null;
  readonly model: string | null;
  /** Whether a key is stored. The key itself is never returned. */
  readonly has_api_key: boolean;
  readonly tier: EndpointTier | null;
  /** Rendered server-side so the wording cannot drift between clients. */
  readonly tier_description: string | null;
  readonly remove_fillers: boolean;
  readonly replacements: Record<string, string>;
}

export interface DiscoveredServer {
  readonly name: string;
  readonly base_url: string;
  readonly models: string[];
}

export const transcriptionApi = {
  transcribe: (payload: {
    audio_path: string;
    model_key?: string;
    language?: string | undefined;
  }): Promise<ApiResult<Transcript>> =>
    call("/v1/transcribe", jsonBody(payload)),

  listTranscripts: (): Promise<ApiResult<Transcript[]>> => call("/v1/transcripts"),

  readCleanupConfig: (): Promise<ApiResult<CleanupConfig>> =>
    call("/v1/cleanup/config"),

  writeCleanupConfig: (payload: {
    enabled: boolean;
    base_url?: string | null;
    model?: string | null;
    api_key?: string | undefined;
    remove_fillers: boolean;
    replacements: Record<string, string>;
    acknowledged?: boolean;
  }): Promise<ApiResult<CleanupConfig>> =>
    call("/v1/cleanup/config", { ...jsonBody(payload), method: "PUT" }),

  discoverServers: (): Promise<ApiResult<DiscoveredServer[]>> =>
    call("/v1/cleanup/discover"),

  previewCleanup: (
    text: string,
  ): Promise<ApiResult<{ text: string; changed: boolean }>> =>
    call("/v1/cleanup/preview", jsonBody({ text })),
};

export function transcriptExportUrl(id: string, format: string): string {
  return `/v1/transcripts/${id}/export?format=${format}`;
}
