/**
 * HTTP client for the task tracker API.
 *
 * Design choices:
 * - `credentials: "include"` so Django session cookies flow on every request.
 * - CSRF token is read from the `csrftoken` cookie (seeded by `/api/auth/csrf/`)
 *   and attached to unsafe methods.
 * - Errors throw a typed `ApiError` so TanStack Query can surface them.
 * - Reads time out (`READ_TIMEOUT_MS`): a request that never settles would
 *   otherwise leave its query loading forever, with no error to show.
 */

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  status: number;
  payload: unknown;
  constructor(message: string, status: number, payload: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.payload = payload;
  }
}

function getCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.match(
    new RegExp("(?:^|;\\s*)" + name + "=([^;]*)"),
  );
  return match ? decodeURIComponent(match[1]) : null;
}

const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

/** Default timeout for GETs. Writes and uploads have none — they can be slow
 *  legitimately, and aborting one wouldn't undo it server-side. */
const READ_TIMEOUT_MS = 30_000;

type RequestOptions = Omit<RequestInit, "body"> & {
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined | null>;
  /** Abort after this many ms (0 = never). Defaults to `READ_TIMEOUT_MS`
   *  for GETs, none otherwise. */
  timeoutMs?: number;
};

export async function apiFetch<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const { body, query, headers, timeoutMs, signal, ...rest } = options;
  const method = (rest.method ?? "GET").toUpperCase();

  let url = API_URL + path;
  if (query) {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) {
      if (v !== undefined && v !== null && v !== "") {
        params.append(k, String(v));
      }
    }
    const qs = params.toString();
    if (qs) url += (url.includes("?") ? "&" : "?") + qs;
  }

  const mergedHeaders = new Headers(headers);
  const isFormData =
    typeof FormData !== "undefined" && body instanceof FormData;
  if (body !== undefined && !isFormData) {
    mergedHeaders.set("Content-Type", "application/json");
  }
  // Do NOT set Content-Type for FormData — the browser must set it so the
  // multipart boundary parameter is included.
  if (UNSAFE_METHODS.has(method)) {
    const csrf = getCookie("csrftoken");
    if (csrf) mergedHeaders.set("X-CSRFToken", csrf);
  }

  const timeout = timeoutMs ?? (method === "GET" ? READ_TIMEOUT_MS : 0);
  const controller = new AbortController();
  let timedOut = false;
  const timer = timeout
    ? setTimeout(() => {
        timedOut = true;
        controller.abort();
      }, timeout)
    : null;
  const forwardAbort = () => controller.abort(signal?.reason);
  if (signal?.aborted) forwardAbort();
  else signal?.addEventListener("abort", forwardAbort, { once: true });

  try {
    const response = await fetch(url, {
      ...rest,
      method,
      credentials: "include",
      headers: mergedHeaders,
      signal: controller.signal,
      body:
        body === undefined
          ? undefined
          : isFormData
            ? (body as FormData)
            : JSON.stringify(body),
    });

    if (!response.ok) {
      let payload: unknown = null;
      try {
        payload = await response.json();
      } catch {
        // body was not JSON
      }
      throw new ApiError(
        `API ${method} ${path} failed with ${response.status}`,
        response.status,
        payload,
      );
    }

    if (response.status === 204) return undefined as T;

    return (await response.json()) as T;
  } catch (e) {
    // The timer also covers the body: a stalled stream aborts the read.
    if (timedOut) {
      throw new ApiError(`API ${method} ${path} timed out`, 0, null);
    }
    throw e;
  } finally {
    if (timer) clearTimeout(timer);
    signal?.removeEventListener("abort", forwardAbort);
  }
}

/** Call once on boot to seed the csrftoken cookie. */
export async function ensureCsrfCookie(): Promise<void> {
  await apiFetch<{ csrfToken: string }>("/api/auth/csrf/");
}

export type UploadedFile = {
  url: string;
  name: string;
  size: number;
  content_type: string;
};

/** Upload a single file (any type) and get back its absolute URL. */
export async function uploadFile(file: File): Promise<UploadedFile> {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<UploadedFile>("/api/uploads/", {
    method: "POST",
    body: form,
  });
}
