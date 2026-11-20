import type { Metadata } from "next";

import { Toaster } from "@/components/toast";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "ApplyWise", template: "%s · ApplyWise" },
  description: "AI-assisted, review-first job discovery and application preparation.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        {children}
        <Toaster />
      </body>
    </html>
  );
}
