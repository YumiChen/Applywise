import "server-only";

/**
 * Server-only runtime configuration. Read from process.env at request time so the same image
 * works in every environment. Nothing here is ever sent to the browser — never prefix these
 * with NEXT_PUBLIC_.
 */
export function backendInternalUrl(): string {
  const url = process.env.BACKEND_INTERNAL_URL;
  if (!url) throw new Error("BACKEND_INTERNAL_URL is not configured");
  return url.replace(/\/$/, "");
}
