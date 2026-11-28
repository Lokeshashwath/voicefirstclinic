"use client";

import { useQuery } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { MockBannerContainer } from "@/components/app-shell/mock-banner";
import { Sidebar } from "@/components/app-shell/sidebar";
import { Topbar } from "@/components/app-shell/topbar";
import { StepUpProvider } from "@/components/step-up";
import { Skeleton } from "@/components/ui/skeleton";
import { api, unwrap } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";
import { visibleNavItems } from "@/lib/navigation";

export function AppShell({ children }: { children: ReactNode }) {
  const { status, user, can } = useAuth();
  const entitlements = useQuery({
    queryKey: ["entitlements", user?.organization?.id ?? null],
    queryFn: () => unwrap(api.GET("/api/v1/billing/entitlements")),
    enabled: status === "authenticated",
    staleTime: 60_000,
  });
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (status === "anonymous") router.replace(`/login?next=${encodeURIComponent(pathname)}`);
  }, [status, router, pathname]);

  if (status !== "authenticated" || !user) {
    return (
      <div className="flex min-h-screen items-center justify-center" aria-busy="true">
        <Skeleton className="h-8 w-48" />
        <span className="sr-only">Loading your session…</span>
      </div>
    );
  }

  return (
    <StepUpProvider>
    <div className="flex min-h-screen flex-col">
      <MockBannerContainer />
      <div className="flex flex-1">
        <Sidebar
          items={visibleNavItems(user.organization?.operating_mode, can, {
            features: entitlements.data?.features,
            platform: !user.organization,
          })}
        />
        <div className="flex min-w-0 flex-1 flex-col">
          <Topbar />
          <main id="main" className="flex-1 bg-muted/40 p-4 md:p-6">
            {children}
          </main>
        </div>
      </div>
    </div>
    </StepUpProvider>
  );
}
