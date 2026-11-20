"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

// Sections are added here as their milestones land.
const NAV = [
  { href: "/dashboard", label: "Dashboard" },
  { href: "/jobs", label: "Discover Jobs" },
  { href: "/applications", label: "Applications" },
  { href: "/profile", label: "Resume & Profile" },
  { href: "/preferences", label: "Job Preferences" },
  { href: "/answers", label: "Application Answers" },
  { href: "/settings", label: "Settings" },
];

export function NavLinks() {
  const pathname = usePathname();
  return (
    <>
      {NAV.map((item) => {
        const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
        return (
          <Link
            key={item.href}
            href={item.href}
            className="nav-link focus-ring"
            aria-current={active ? "page" : undefined}
          >
            {item.label}
          </Link>
        );
      })}
    </>
  );
}
