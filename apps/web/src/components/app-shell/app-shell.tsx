"use client";

import { useQuery } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { MockBannerContainer } from "@/components/app-shell/mock-banner";
import { Sidebar } from "@/components/app-shell/sidebar";
import { Topbar } from "@/components/app-shell/topbar";
import { StepUpProvider } from "@/components/step-up";
import { Skeleton } from "@/components/ui/skeleton";
import { useT } from "@/i18n";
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

  const t = useT("shell");
  if (status !== "authenticated" || !user) {
    return (
      <div className="flex min-h-screen items-center justify-center" aria-busy="true">
        <Skeleton className="h-8 w-48" />
        <span className="sr-only">Loading your session…</span>
      </div>
    );
  }

  const items = visibleNavItems(user.organization?.operating_mode, can, {
    features: entitlements.data?.features,
    platform: !user.organization,
  });
  return (
    <StepUpProvider>
    <div className="flex min-h-screen flex-col">
      <div className="flex flex-1">
        <Sidebar items={items} />
        <div className="flex min-w-0 flex-1 flex-col">
          {/* Above the content (not the sidebar), so the pinned sidebar stays one screen tall */}
          <MockBannerContainer />
          <Topbar items={items} />
          <main id="main" className="flex-1 bg-background p-4 md:p-6 lg:p-8">
            {children}
          </main>
          <footer className="flex items-center justify-center gap-1.5 px-4 pb-4 text-center text-xs text-muted-foreground">
            <ShieldCheck className="size-3.5 shrink-0" aria-hidden="true" />
            {t("footer")}
          </footer>
        </div>
      </div>
    </div>
    </StepUpProvider>
  );
}
