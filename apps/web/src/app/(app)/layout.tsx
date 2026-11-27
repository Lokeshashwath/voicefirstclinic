import { Suspense, type ReactNode } from "react";

import { AppShell } from "@/components/app-shell/app-shell";
import { Skeleton } from "@/components/ui/skeleton";

/**
 * The authenticated shell reads URL data (pathname, route params), so it renders inside a
 * Suspense boundary; the fallback is prerendered and the shell hydrates in the browser.
 */
// The shell waits for the browser-held session before rendering clinical data, so navigation into
// this segment is allowed to block on it (documented opt-out from instant-navigation validation).
export const instant = false;

export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center" aria-busy="true">
          <Skeleton className="h-8 w-48" />
        </div>
      }
    >
      <AppShell>{children}</AppShell>
    </Suspense>
  );
}
