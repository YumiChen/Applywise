"use client";

/** Browser-side API helper: same-origin, cookies included, CSRF header on unsafe methods. */

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public code?: string,
  ) {
    super(message);
  }
}

function readCookie(name: string): string | undefined {
  return document.cookie
    .split("; ")
    .find((c) => c.startsWith(`${name}=`))
    ?.slice(name.length + 1);
}

function csrfHeaders(method: string): Record<string, string> {
  if (["GET", "HEAD"].includes(method)) return {};
  const csrf = readCookie("aw_csrf");
  return csrf ? { "x-csrf-token": decodeURIComponent(csrf) } : {};
}

async function handle<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let message = "Something went wrong. Please try again.";
    let code: string | undefined;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") message = data.detail;
      else if (Array.isArray(data.detail) && data.detail[0]?.msg) {
        const loc = (data.detail[0].loc ?? []).filter((p: unknown) => p !== "body").join(" → ");
        message = loc ? `${loc}: ${data.detail[0].msg}` : data.detail[0].msg;
      }
      code = data.code;
    } catch {
      /* non-JSON error */
    }
    if (res.status === 401) message = "Your session has expired. Please sign in again.";
    throw new ApiError(res.status, message, code);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export async function api<T = unknown>(
  path: string,
  init: { method?: string; body?: unknown } = {},
): Promise<T> {
  const method = init.method ?? "GET";
  const headers: Record<string, string> = { accept: "application/json", ...csrfHeaders(method) };
  if (init.body !== undefined) headers["content-type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, {
      method,
      headers,
      body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
      credentials: "same-origin",
    });
  } catch {
    throw new ApiError(0, "Network error. Check your connection and try again.");
  }
  return handle<T>(res);
}

export async function apiUpload<T = unknown>(path: string, form: FormData): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, {
      method: "POST",
      headers: { accept: "application/json", ...csrfHeaders("POST") },
      body: form,
      credentials: "same-origin",
    });
  } catch {
    throw new ApiError(0, "Network error. Check your connection and try again.");
  }
  return handle<T>(res);
}
