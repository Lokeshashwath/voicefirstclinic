"use client";

import { ChevronRight, FlaskConical, ShieldCheck, Stethoscope } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { useAiCapabilities } from "@/components/app-shell/mock-banner";
import { Badge } from "@/components/ui/badge";
import { useT } from "@/i18n";
import { isAvailable, NAV_GROUPS, type NavGroup, type NavItem } from "@/lib/navigation";
import { cn } from "@/lib/utils";

export function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

const GROUP_LABEL: Record<NavGroup, "groupWorkspace" | "groupRecords" | "groupClinic"> = {
  workspace: "groupWorkspace",
  records: "groupRecords",
  clinic: "groupClinic",
};

/** The brand: a blue tile with the product name and what it is. */
export function Brand() {
  const t = useT("shell");
  return (
    <div className="flex items-center gap-3">
      <span className="grid size-10 shrink-0 place-items-center rounded-[11px] bg-primary text-primary-foreground shadow-[0_3px_7px_rgb(37_99_235/0.22)]">
        <Stethoscope className="size-5" aria-hidden="true" />
      </span>
      <span className="grid leading-tight">
        <span className="font-semibold tracking-tight text-foreground">Clinical Copilot</span>
        <span className="text-xs text-muted-foreground">{t("subtitle")}</span>
      </span>
    </div>
  );
}

/** Whether the AI is real or a development mock, said plainly at the foot of the sidebar. */
export function AiNote() {
  const t = useT("shell");
  const { data } = useAiCapabilities();
  if (!data) return null;
  const mock = !!data.mock_notice;
  const Icon = mock ? FlaskConical : ShieldCheck;
  return (
    <div className={cn("flex gap-2 rounded-[10px] border p-3 text-xs",
      mock ? "border-warning/30 bg-warning/10" : "border-patient/20 bg-patient-soft")}>
      <Icon className={cn("mt-0.5 size-4 shrink-0", mock ? "text-warning" : "text-patient")} aria-hidden="true" />
      <span className="grid gap-0.5">
        <strong className="font-semibold text-foreground">{mock ? t("mockAi") : t("liveAi")}</strong>
        <span className="text-muted-foreground">{mock ? t("mockAiNote") : t("liveAiNote")}</span>
      </span>
    </div>
  );
}

/** The grouped navigation (sidebar on wide screens, the menu sheet on phones). */
export function SidebarNav({ items, onNavigate }: { items: NavItem[]; onNavigate?: () => void }) {
  const pathname = usePathname();
  const t = useT("nav");
  const label = (item: NavItem) => t(item.key as "dashboard") || item.label;
  return (
    <>
      {NAV_GROUPS.map((group) => {
        const inGroup = items.filter((item) => item.group === group);
        if (inGroup.length === 0) return null;
        return (
          <div key={group} className="mb-5">
            <p className="mb-2 px-3 text-[10px] font-bold tracking-[0.12em] text-sidebar-foreground uppercase">
              {t(GROUP_LABEL[group])}
            </p>
            <ul className="grid gap-1">
              {inGroup.map((item) => {
                const Icon = item.icon;
                const available = isAvailable(item);
                const active = available && isActive(pathname, item.href);
                if (!available) {
                  return (
                    <li key={item.key}>
                      <span
                        aria-disabled="true"
                        className="flex h-10 cursor-not-allowed items-center gap-3 rounded-lg px-3 text-sm text-muted-foreground/70"
                      >
                        <Icon className="size-[18px]" aria-hidden="true" />
                        <span className="flex-1">{label(item)}</span>
                        <Badge variant="outline" className="text-[10px] font-normal">
                          {t("soon")}
                        </Badge>
                        <span className="sr-only">(available from phase {item.phase})</span>
                      </span>
                    </li>
                  );
                }
                return (
                  <li key={item.key}>
                    <Link
                      href={item.href}
                      onClick={onNavigate}
                      aria-current={active ? "page" : undefined}
                      className={cn(
                        "flex h-10 items-center gap-3 rounded-lg px-3 text-sm font-medium text-sidebar-foreground transition-colors",
                        "hover:bg-muted hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none",
                        active && "bg-sidebar-accent font-semibold text-sidebar-accent-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground",
                      )}
                    >
                      <Icon className={cn("size-[18px] shrink-0", active && "text-primary")} aria-hidden="true" />
                      <span className="flex-1 truncate">{label(item)}</span>
                      {active ? <ChevronRight className="size-4 text-primary" aria-hidden="true" /> : null}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        );
      })}
    </>
  );
}

export function Sidebar({ items }: { items: NavItem[] }) {
  const t = useT("nav");
  return (
    <aside className="hidden w-64 shrink-0 border-r bg-sidebar md:sticky md:top-0 md:flex md:h-screen md:flex-col" aria-label={t("main")}>
      <div className="px-5 pt-5 pb-6">
        <Brand />
      </div>
      <nav className="flex-1 overflow-y-auto px-3">
        <SidebarNav items={items} />
      </nav>
      <div className="p-4">
        <AiNote />
      </div>
    </aside>
  );
}
