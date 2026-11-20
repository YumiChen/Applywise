import type { Metadata } from "next";

import { Brand } from "@/components/brand";

import { VerifyClient } from "./verify-client";

export const metadata: Metadata = { title: "Finish signing in", referrer: "no-referrer" };

export default function VerifyPage() {
  return (
    <main className="auth-wrap">
      <div className="card auth-card">
        <Brand />
        <VerifyClient />
      </div>
    </main>
  );
}
