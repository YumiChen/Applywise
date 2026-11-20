"use client";

import { Button } from "@/components/ui";

export default function AppError({ reset }: { error: Error; reset: () => void }) {
  return (
    <div className="card stack" role="alert">
      <h1>Something went wrong</h1>
      <p className="muted">We couldn&apos;t load this page. Please try again in a moment.</p>
      <div>
        <Button variant="primary" onPress={reset}>
          Try again
        </Button>
      </div>
    </div>
  );
}
