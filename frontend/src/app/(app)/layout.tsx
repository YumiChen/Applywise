import { redirect } from "next/navigation";

import { Brand } from "@/components/brand";
import { getCurrentUser } from "@/lib/api-server";

import { AttentionProvider } from "./attention";
import { LogoutButton } from "./logout-button";
import { NavLinks } from "./nav-links";

export default async function AppLayout({ children }: { children: React.ReactNode }) {
  const user = await getCurrentUser();
  if (!user) redirect("/login");

  return (
    <AttentionProvider>
      <div className="app">
        <a className="skip-link" href="#main">
          Skip to content
        </a>
        <nav className="sidebar" aria-label="Main">
          <Brand />
          <NavLinks />
          <div className="sidebar-footer">
            <div className="email" title={user.email}>
              {user.email}
            </div>
            <LogoutButton />
          </div>
        </nav>
        <main id="main" className="main" tabIndex={-1}>
          {children}
        </main>
      </div>
    </AttentionProvider>
  );
}
