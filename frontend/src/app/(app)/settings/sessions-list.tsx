"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Dialog, DialogTrigger, Heading, Modal, ModalOverlay } from "react-aria-components";

import { toast } from "@/components/toast";
import { Button } from "@/components/ui";
import { api } from "@/lib/api-client";
import type { SessionInfo } from "@/lib/types";

function describeDevice(ua: string | null): string {
  if (!ua) return "Unknown device";
  const browser = /Edg\//.test(ua)
    ? "Edge"
    : /Firefox\//.test(ua)
      ? "Firefox"
      : /Chrome\//.test(ua)
        ? "Chrome"
        : /Safari\//.test(ua)
          ? "Safari"
          : "Browser";
  const os = /Windows/.test(ua)
    ? "Windows"
    : /Mac OS X/.test(ua)
      ? "macOS"
      : /Android/.test(ua)
        ? "Android"
        : /iPhone|iPad/.test(ua)
          ? "iOS"
          : /Linux/.test(ua)
            ? "Linux"
            : "";
  return os ? `${browser} on ${os}` : browser;
}

const fmt = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

export function SessionsList({ sessions }: { sessions: SessionInfo[] }) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const others = sessions.filter((s) => !s.current).length;

  async function revoke(session: SessionInfo) {
    setBusy(session.id);
    try {
      await api(`/auth/sessions/${session.id}`, { method: "DELETE" });
      if (session.current) {
        router.replace("/login");
      } else {
        toast("Session signed out");
      }
      router.refresh();
    } catch (e) {
      toast(e instanceof Error ? e.message : "Could not sign out that session", "error");
    } finally {
      setBusy(null);
    }
  }

  async function revokeOthers(close: () => void) {
    setBusy("others");
    try {
      const { revoked } = await api<{ revoked: number }>("/auth/sessions/revoke-others", {
        method: "POST",
      });
      toast(`Signed out ${revoked} other session${revoked === 1 ? "" : "s"}`);
      close();
      router.refresh();
    } catch (e) {
      toast(e instanceof Error ? e.message : "Could not sign out other sessions", "error");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="stack">
      <ul className="list">
        {sessions.map((s) => (
          <li key={s.id}>
            <div>
              <div className="row">
                <strong>{describeDevice(s.user_agent)}</strong>
                {s.current && <span className="badge">This device</span>}
              </div>
              <div className="muted" style={{ fontSize: "0.85rem" }}>
                Signed in {fmt.format(new Date(s.created_at))} · Last active{" "}
                {fmt.format(new Date(s.last_seen_at))}
                {s.ip_address ? ` · ${s.ip_address}` : ""}
              </div>
            </div>
            <span className="spacer" />
            <Button
              size="sm"
              variant="danger"
              isDisabled={busy !== null}
              disabledReason="Another sign-out is in progress."
              onPress={() => revoke(s)}
              aria-label={`Sign out ${s.current ? "this device" : describeDevice(s.user_agent)}`}
            >
              Sign out
            </Button>
          </li>
        ))}
      </ul>

      {others > 0 && (
        <DialogTrigger>
          <Button variant="danger" className="self-start">
            Sign out all other sessions
          </Button>
          <ModalOverlay className="modal-overlay" isDismissable>
            <Modal className="modal">
              <Dialog role="alertdialog">
                {({ close }) => (
                  <div className="stack">
                    <Heading slot="title">Sign out other sessions?</Heading>
                    <p className="muted">
                      {others} other session{others === 1 ? "" : "s"} will be signed out
                      immediately. This device stays signed in.
                    </p>
                    <div className="row" style={{ justifyContent: "flex-end" }}>
                      <Button onPress={close}>Cancel</Button>
                      <Button
                        variant="primary"
                        isDisabled={busy !== null}
                        disabledReason="Signing out your other devices."
                        onPress={() => revokeOthers(close)}
                      >
                        Sign out others
                      </Button>
                    </div>
                  </div>
                )}
              </Dialog>
            </Modal>
          </ModalOverlay>
        </DialogTrigger>
      )}
    </div>
  );
}
