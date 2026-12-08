/**
 * Client for the voice, take, model, and synthesis endpoints.
 *
 * Same posture as `health.ts`: no exceptions escape. Every call returns a
 * discriminated result, so a component renders a state instead of a component
 * higher up catching something.
 */

import { call, jsonBody, type ApiResult } from "@/api/http";

export const CONSENT_CLASSES = [
  "own_voice",
  "documented_consent",
  "synthetic",
  "licensed",
] as const;

export type ConsentClass = (typeof CONSENT_CLASSES)[number];

/**
 * Which consent classes point at an external document.
 *
 * Mirrors `voxforge_core.consent.requires_reference`. Duplicated deliberately:
 * the UI needs it before a request is made, to show the field and validate
 * locally. The backend and the database remain the enforcement — this is only
 * how the user finds out before submitting.
 */
export function requiresReference(consent: ConsentClass): boolean {
  return consent === "documented_consent" || consent === "licensed";
}

export interface VoiceProfile {
  readonly id: string;
  readonly name: string;
  readonly engine_id: string;
  readonly engine_voice_id: string;
  readonly consent_class: ConsentClass;
  readonly consent_reference: string | null;
  readonly settings: Record<string, number>;
  /** The `.voxproj` it came from (ADR-030); its consent is the exporter's. */
  readonly imported_from?: string | null;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface Take {
  readonly id: string;
  readonly profile_id: string;
  readonly text: string;
  readonly duration_seconds: number;
  readonly sample_rate: number;
  readonly watermark_scheme: string | null;
  readonly watermark_disabled_reason: string | null;
  readonly starred: boolean;
  readonly created_at: string;
}

export interface ModelEntry {
  readonly engine_id: string;
  readonly key: string;
  readonly display_name: string;
  readonly languages: readonly string[];
  readonly license: string;
  readonly size_bytes: number;
  readonly installed: boolean;
}

export interface DetectionResult {
  readonly detected: boolean;
  readonly confidence: number;
  readonly threshold: number;
  readonly scheme: string;
  readonly frames_analysed: number;
  readonly inconclusive: boolean;
}

export const api = {
  listVoices: (): Promise<ApiResult<VoiceProfile[]>> => call("/v1/voices"),

  createVoice: (payload: {
    name: string;
    engine_id: string;
    engine_voice_id: string;
    consent_class: ConsentClass;
    consent_reference?: string | undefined;
  }): Promise<ApiResult<VoiceProfile>> => call("/v1/voices", jsonBody(payload)),

  deleteVoice: (id: string): Promise<ApiResult<void>> =>
    call(`/v1/voices/${id}`, { method: "DELETE" }),

  listTakes: (profileId?: string): Promise<ApiResult<Take[]>> =>
    call(profileId === undefined ? "/v1/takes" : `/v1/takes?profile_id=${profileId}`),

  starTake: (id: string, starred: boolean): Promise<ApiResult<Take>> =>
    call(`/v1/takes/${id}/star?starred=${String(starred)}`, { method: "POST" }),

  synthesize: (payload: {
    profile_id: string;
    text: string;
  }): Promise<ApiResult<Take>> => call("/v1/synthesize", jsonBody(payload)),

  listModels: (): Promise<ApiResult<ModelEntry[]>> => call("/v1/models"),

  diskUsage: (): Promise<
    ApiResult<{ per_engine: Record<string, number>; total_bytes: number }>
  > => call("/v1/models/disk"),

  detect: (file: File): Promise<ApiResult<DetectionResult>> => {
    const form = new FormData();
    form.append("file", file);
    return call("/v1/detect", { method: "POST", body: form });
  },
};

export function takeAudioUrl(takeId: string): string {
  return `/v1/takes/${takeId}/audio`;
}
