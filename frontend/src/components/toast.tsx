"use client";

import Link from "next/link";
import {
  Button,
  UNSTABLE_Toast as Toast,
  UNSTABLE_ToastContent as ToastContent,
  UNSTABLE_ToastQueue as ToastQueue,
  UNSTABLE_ToastRegion as ToastRegion,
  Text,
} from "react-aria-components";

interface ToastPayload {
  title: string;
  tone?: "default" | "error" | "attention";
  description?: string;
  /** A link shown in the toast, e.g. to the application that needs the user. */
  link?: { href: string; label: string };
}

export const toastQueue = new ToastQueue<ToastPayload>({ maxVisibleToasts: 4 });

export function toast(title: string, tone: ToastPayload["tone"] = "default") {
  toastQueue.add({ title, tone }, { timeout: tone === "error" ? 8000 : 5000 });
}

/** A notification that something needs the user; it stays until dismissed or followed. */
export function notify(payload: Omit<ToastPayload, "tone">) {
  return toastQueue.add({ ...payload, tone: "attention" });
}

export function Toaster() {
  return (
    <ToastRegion queue={toastQueue} className="toast-region">
      {({ toast: t }) => (
        <Toast
          toast={t}
          className={`toast${t.content.tone === "error" ? " toast--error" : t.content.tone === "attention" ? " toast--attention" : ""}`}
        >
          <ToastContent>
            <Text slot="title">{t.content.title}</Text>
            {t.content.description && (
              <Text slot="description" className="toast-description">
                {t.content.description}
              </Text>
            )}
            {t.content.link && (
              <Link href={t.content.link.href} className="toast-link" onClick={() => toastQueue.close(t.key)}>
                {t.content.link.label}
              </Link>
            )}
          </ToastContent>
          <Button slot="close" className="toast-close" aria-label="Dismiss notification">
            ×
          </Button>
        </Toast>
      )}
    </ToastRegion>
  );
}
