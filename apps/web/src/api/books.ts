/**
 * Client for books: long-form narration (ADR-026).
 *
 * Same posture as the other clients: nothing throws, every call returns an
 * ApiResult. A script that does not parse comes back as a 422 whose body
 * names the line; `saveScript` keeps that line so the editor can point at it.
 */

import { apiUrl } from "./base";
import { call, jsonBody, type ApiResult } from "./http";

export interface ChapterSummary {
  readonly title: string;
  readonly paragraphs: number;
  readonly speakers: readonly string[];
}

export interface BookSummary {
  readonly id: string;
  readonly title: string;
  readonly author: string;
  readonly source_kind: string;
  readonly source_label: string;
  readonly chapter_count: number;
  readonly paragraph_count: number;
  /** Narrator first, then in order of first appearance. */
  readonly speakers: readonly string[];
  /** Speaker → voice profile id. */
  readonly cast: Readonly<Record<string, string>>;
  /** Speakers with no voice: a render is refused until this is empty. */
  readonly missing_cast: readonly string[];
  /** What the import had to guess or leave out. */
  readonly notes: readonly string[];
  readonly has_cover: boolean;
  readonly export_ready: boolean;
  readonly watermark: boolean;
  readonly last_job_id: string | null;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface Book extends BookSummary {
  readonly script: string;
  readonly chapters: readonly ChapterSummary[];
}

export interface ChapterMark {
  readonly title: string;
  readonly start_seconds: number;
}

/** A save that failed, and the script line it failed on, when it has one. */
export interface ScriptRejection {
  readonly message: string;
  readonly line: number | null;
}

export const booksApi = {
  list(): Promise<ApiResult<BookSummary[]>> {
    return call<BookSummary[]>("/v1/books");
  },

  get(id: string): Promise<ApiResult<Book>> {
    return call<Book>(`/v1/books/${encodeURIComponent(id)}`);
  },

  upload(file: File): Promise<ApiResult<Book>> {
    const form = new FormData();
    form.append("file", file);
    return call<Book>("/v1/books/upload", { method: "POST", body: form });
  },

  setCast(id: string, cast: Record<string, string>): Promise<ApiResult<Book>> {
    return call<Book>(`/v1/books/${encodeURIComponent(id)}/cast`, {
      ...jsonBody({ cast }),
      method: "PUT",
    });
  },

  render(id: string): Promise<ApiResult<{ job_id: string }>> {
    return call(`/v1/books/${encodeURIComponent(id)}/render`, { method: "POST" });
  },

  chapters(id: string): Promise<ApiResult<ChapterMark[]>> {
    return call<ChapterMark[]>(`/v1/books/${encodeURIComponent(id)}/export/chapters`);
  },

  remove(id: string): Promise<ApiResult<undefined>> {
    return call(`/v1/books/${encodeURIComponent(id)}`, { method: "DELETE" });
  },
};

/**
 * Save a new script. Read directly rather than through `call`: the error body
 * carries the line number, which `call` flattens away.
 */
export async function saveScript(
  id: string,
  script: string,
): Promise<{ ok: true; book: Book } | { ok: false; rejection: ScriptRejection }> {
  let response: Response;
  try {
    response = await fetch(await apiUrl(`/v1/books/${encodeURIComponent(id)}/script`), {
      ...jsonBody({ script }),
      method: "PUT",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : "network error";
    return { ok: false, rejection: { message, line: null } };
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    // An empty or malformed body is reported below as a plain failure.
  }
  if (response.ok) return { ok: true, book: body as Book };
  const shaped = (body ?? {}) as { detail?: unknown; line?: unknown; message?: unknown };
  return {
    ok: false,
    rejection: {
      message:
        typeof shaped.message === "string"
          ? shaped.message
          : typeof shaped.detail === "string"
            ? shaped.detail
            : "request failed",
      line: typeof shaped.line === "number" ? shaped.line : null,
    },
  };
}

/**
 * Where the audiobook downloads from, and plays from.
 *
 * `stamp` is the book's `updated_at`, so a new export is fetched rather than
 * served from the browser's cache.
 */
export async function exportUrl(id: string, stamp: string): Promise<string> {
  return await apiUrl(
    `/v1/books/${encodeURIComponent(id)}/export?v=${encodeURIComponent(stamp)}`,
  );
}

/** The line of `script` where each chapter's `# Title` heading sits, 0-based. */
export function chapterLines(script: string): number[] {
  const lines = script.split("\n");
  const found: number[] = [];
  lines.forEach((line, index) => {
    if (/^# \S/.test(line)) found.push(index);
  });
  return found;
}
