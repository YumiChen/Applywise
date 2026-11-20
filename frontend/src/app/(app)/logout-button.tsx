"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { toast } from "@/components/toast";
import { Button } from "@/components/ui";
import { api } from "@/lib/api-client";

export function LogoutButton() {
  const router = useRouter();
  const [pending, setPending] = useState(false);

  async function logout() {
    setPending(true);
    try {
      await api("/auth/logout", { method: "POST" });
    } catch {
      toast("Could not reach the server; your session may still be active.", "error");
    }
    router.replace("/login");
    router.refresh();
  }

  return (
    <Button size="sm" isDisabled={pending} disabledReason="Signing you out." onPress={logout}>
      {pending ? "Signing out…" : "Sign out"}
    </Button>
  );
}
