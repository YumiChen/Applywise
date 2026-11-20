import type { Metadata } from "next";
import { redirect } from "next/navigation";

import { Brand } from "@/components/brand";
import { getCurrentUser } from "@/lib/api-server";

import { LoginForm } from "./login-form";

export const metadata: Metadata = { title: "Sign in" };

export default async function LoginPage() {
  if (await getCurrentUser()) redirect("/dashboard");
  return (
    <main className="auth-wrap">
      <div className="card auth-card">
        <Brand />
        <LoginForm />
      </div>
    </main>
  );
}
