"use client";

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
  tone?: "default" | "error";
}

export const toastQueue = new ToastQueue<ToastPayload>({ maxVisibleToasts: 4 });

export function toast(title: string, tone: ToastPayload["tone"] = "default") {
  toastQueue.add({ title, tone }, { timeout: tone === "error" ? 8000 : 5000 });
}

export function Toaster() {
  return (
    <ToastRegion queue={toastQueue} className="toast-region">
      {({ toast: t }) => (
        <Toast toast={t} className={`toast${t.content.tone === "error" ? " toast--error" : ""}`}>
          <ToastContent>
            <Text slot="title">{t.content.title}</Text>
          </ToastContent>
          <Button slot="close" className="toast-close" aria-label="Dismiss notification">
            ×
          </Button>
        </Toast>
      )}
    </ToastRegion>
  );
}
