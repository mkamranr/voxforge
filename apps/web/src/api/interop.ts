/**
 * Clients for M10's interop surfaces: sharing (ADR-029), agent voices
 * (ADR-028) and `.voxproj` export and import (ADR-030).
 *
 * Same posture as the other clients: nothing throws, every call returns an
 * ApiResult. The PIN is returned once, by `enable`, and never read back.
 */

import { apiUrl } from "./base";
import { call, jsonBody, type ApiResult } from "./http";

export interface SharingState {
  /** The backend listens beyond loopback (VOXFORGE_EXPOSE). */
  readonly exposed: boolean;
  /** A share PIN is set. */
  readonly enabled: boolean;
}

export interface Agent {
  readonly client_name: string;
  readonly profile_id: string | null;
  readonly profile_name: string | null;
  readonly last_seen_at: string | null;
}

export type ProjectKind = "dub" | "book";

export interface ProjectOpened {
  readonly kind: ProjectKind;
  readonly id: string;
  readonly voices_created: number;
  readonly voices_reused: number;
  readonly audio_files: number;
}

export const sharingApi = {
  get(): Promise<ApiResult<SharingState>> {
    return call<SharingState>("/v1/sharing");
  },
  enable(): Promise<ApiResult<{ readonly pin: string }>> {
    return call<{ readonly pin: string }>("/v1/sharing", { method: "POST" });
  },
  disable(): Promise<ApiResult<undefined>> {
    return call<undefined>("/v1/sharing", { method: "DELETE" });
  },
};

export const agentsApi = {
  list(): Promise<ApiResult<Agent[]>> {
    return call<Agent[]>("/v1/agents");
  },
  bind(name: string, voice: string): Promise<ApiResult<Agent>> {
    // After the spread: jsonBody says POST.
    return call<Agent>(`/v1/agents/${encodeURIComponent(name)}`, {
      ...jsonBody({ voice }),
      method: "PUT",
    });
  },
  unbind(name: string): Promise<ApiResult<undefined>> {
    return call<undefined>(`/v1/agents/${encodeURIComponent(name)}`, {
      method: "DELETE",
    });
  },
};

export const projectsApi = {
  open(file: File): Promise<ApiResult<ProjectOpened>> {
    const form = new FormData();
    form.append("file", file);
    return call<ProjectOpened>("/v1/projects/import", { method: "POST", body: form });
  },
};

/** Where a project's `.voxproj` downloads from. */
export async function projectExportUrl(
  kind: ProjectKind,
  id: string,
  lean: boolean,
): Promise<string> {
  const query = lean ? "?lean=true" : "";
  return await apiUrl(
    `/v1/projects/${kind}/${encodeURIComponent(id)}/export${query}`,
  );
}
