"use client";

/**
 * Applications waiting for the user, polled site-wide. Feeds the Applications nav badge and
 * shows an in-site notification whenever an application newly needs the user (e.g. the AI
 * stopped at a sign-in, or a tailored resume is ready to review).
 */

import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

import { notify } from "@/components/toast";
import { api } from "@/lib/api-client";
import { ACTION_LABELS } from "@/lib/application-labels";
import type { AttentionItem } from "@/lib/types";

const POLL_MS = 15_000;
// Notifications already shown in this tab, so a reload doesn't repeat them.
const SEEN_KEY = "applywise:attention-seen";
// More new items than this at once are summed up in one notification.
const MAX_SEPARATE = 3;

const AttentionContext = createContext<AttentionItem[]>([]);

export function useAttention(): AttentionItem[] {
  return useContext(AttentionContext);
}

const keyOf = (i: AttentionItem) => `${i.application_id}:${i.action}`;

function loadSeen(): Set<string> {
  try {
    return new Set(JSON.parse(sessionStorage.getItem(SEEN_KEY) ?? "[]") as string[]);
  } catch {
    return new Set();
  }
}

function saveSeen(keys: Set<string>) {
  try {
    sessionStorage.setItem(SEEN_KEY, JSON.stringify([...keys]));
  } catch {
    /* notifications may repeat after a reload; nothing else depends on it */
  }
}

export function AttentionProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = useState<AttentionItem[]>([]);
  const pathname = usePathname();
  const router = useRouter();
  const seen = useRef<Set<string> | null>(null);
  const current = useRef<string | null>(null);
  const path = useRef(pathname);
  useEffect(() => {
    path.current = pathname;
  }, [pathname]);

  const poll = useCallback(async () => {
    let next: AttentionItem[];
    try {
      next = await api<AttentionItem[]>("/applications/attention");
    } catch {
      return; // signed out or offline: the next poll retries
    }
    setItems(next);
    seen.current ??= loadSeen();
    const keys = new Set(next.map(keyOf));
    const fresh = next.filter((i) => !seen.current!.has(keyOf(i)));
    // Notify about what's new, except the application the user is looking at.
    const shown = fresh.filter((i) => path.current !== `/applications/${i.application_id}`);
    if (shown.length > MAX_SEPARATE) {
      notify({
        title: `${shown.length} applications need you`,
        link: { href: "/applications", label: "Open applications" },
      });
    } else {
      for (const i of shown) {
        notify({
          title: `${ACTION_LABELS[i.action].label}: ${i.job_title}${i.company ? ` at ${i.company}` : ""}`,
          description: ACTION_LABELS[i.action].detail,
          link: { href: `/applications/${i.application_id}`, label: "Open application" },
        });
      }
    }
    // Forget what's resolved, so it notifies again if it comes back.
    seen.current = keys;
    saveSeen(keys);
    const signature = [...keys].sort().join(",");
    if (signature !== current.current) {
      const changed = current.current !== null; // the first poll only records the state
      current.current = signature;
      if (changed && (path.current === "/applications" || path.current === "/dashboard")) {
        router.refresh(); // these pages show what needs attention
      }
    }
  }, [router]);

  useEffect(() => {
    void poll();
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void poll();
    }, POLL_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") void poll();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [poll]);

  return <AttentionContext.Provider value={items}>{children}</AttentionContext.Provider>;
}
