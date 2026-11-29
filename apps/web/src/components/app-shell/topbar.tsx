"use client";

import { LogOut, Menu, Search, Settings, Sparkles } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { useAiCapabilities } from "@/components/app-shell/mock-banner";
import { AiNote, Brand, isActive, SidebarNav } from "@/components/app-shell/sidebar";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useT } from "@/i18n";
import { useAuth } from "@/lib/auth/auth-provider";
import { NAV_ITEMS, type NavItem } from "@/lib/navigation";
import { cn } from "@/lib/utils";

const MODE_LABEL: Record<string, string> = {
  standalone: "Standalone",
  integrated: "EHR-integrated",
  hybrid: "Hybrid",
};

function initials(name: string | undefined): string {
  const words = (name ?? "").replace(/^(dr|mr|mrs|ms)\.?\s+/i, "").split(/\s+/).filter(Boolean);
  return ((words[0]?.[0] ?? "") + (words.at(-1)?.[0] ?? "")).toUpperCase() || "?";
}

/** Live AI (green) or Mock AI (amber): which kind of AI the drafts come from, always in view. */
function AiChip() {
  const t = useT("shell");
  const { data } = useAiCapabilities();
  if (!data) return null;
  const mock = !!data.mock_notice;
  return (
    <span
      className={cn(
        "hidden items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold whitespace-nowrap sm:inline-flex",
        mock ? "border-warning/40 bg-warning/10 text-warning-ink" : "border-patient/30 bg-patient-soft text-patient-ink",
      )}
      title={mock ? t("mockAiNote") : t("liveAiNote")}
    >
      {mock ? <span className="size-1.5 rounded-full bg-warning" aria-hidden="true" />
        : <Sparkles className="size-3" aria-hidden="true" />}
      {mock ? t("mockAi") : t("liveAi")}
    </span>
  );
}

export function Topbar({ items = [] }: { items?: NavItem[] }) {
  const t = useT("shell");
  const tn = useT("nav");
  const { user, logout, can } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const [q, setQ] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);

  // "/" focuses global patient search (UI guide shortcut), unless typing in a field.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const target = e.target as HTMLElement | null;
      if (e.key === "/" && target && !["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) {
        e.preventDefault();
        searchRef.current?.focus();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const org = user?.organization;
  const current = [...NAV_ITEMS].reverse().find((item) => isActive(pathname, item.href));
  const title = current ? tn(current.key as "dashboard") || current.label : org?.name;
  return (
    <header className="flex h-16 items-center gap-3 border-b bg-background/95 px-4 backdrop-blur md:px-6">
      <Button variant="ghost" size="icon" className="md:hidden" aria-label="Open menu" onClick={() => setMenuOpen(true)}>
        <Menu aria-hidden="true" />
      </Button>
      <Dialog open={menuOpen} onOpenChange={setMenuOpen}>
        <DialogContent
          className="top-0 left-0 flex h-full max-w-72 translate-x-0 translate-y-0 flex-col gap-0 rounded-none p-0 sm:max-w-72"
        >
          <DialogTitle className="sr-only">Menu</DialogTitle>
          <div className="px-5 pt-5 pb-6"><Brand /></div>
          <nav className="flex-1 overflow-y-auto px-3" aria-label={tn("main")}>
            <SidebarNav items={items} onNavigate={() => setMenuOpen(false)} />
          </nav>
          <div className="p-4"><AiNote /></div>
        </DialogContent>
      </Dialog>

      <div className="min-w-0">
        <p className="truncate text-[15px] font-semibold text-foreground">{title}</p>
        {org ? (
          <p className="hidden truncate text-xs text-muted-foreground sm:block">
            {org.name} · <span>{MODE_LABEL[org.operating_mode] ?? org.operating_mode}</span>
          </p>
        ) : null}
      </div>

      {can("patient:read") ? (
        <form
          role="search"
          className="ml-auto hidden w-full max-w-xs md:block"
          onSubmit={(e) => {
            e.preventDefault();
            router.push(`/patients?q=${encodeURIComponent(q.trim())}`);
          }}
        >
          <label htmlFor="global-search" className="sr-only">
            Search patients by name, MRN or phone
          </label>
          <div className="relative">
            <Search className="pointer-events-none absolute top-2 left-2.5 size-4 text-muted-foreground" aria-hidden="true" />
            <Input
              id="global-search"
              ref={searchRef}
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder={t("searchPatients")}
              className="bg-muted/60 pl-8"
            />
          </div>
        </form>
      ) : (
        <div className="ml-auto" />
      )}
      <div className={cn("flex items-center gap-1.5", !can("patient:read") && "ml-auto", "max-md:ml-auto")}>
        <AiChip />
        <Link href="/settings" aria-label={tn("settings")} title={tn("settings")}
          className="grid size-9 place-items-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none">
          <Settings className="size-[18px]" aria-hidden="true" />
        </Link>
        <div className="ml-1 flex items-center gap-2 border-l pl-3">
          <span className="grid size-8 shrink-0 place-items-center rounded-full bg-secondary text-xs font-bold text-secondary-foreground"
            aria-hidden="true">
            {initials(user?.full_name)}
          </span>
          <div className="hidden leading-tight lg:block">
            <div className="text-sm font-semibold">{user?.full_name}</div>
            <div className="text-xs text-muted-foreground">{user?.roles.join(", ").replaceAll("_", " ")}</div>
          </div>
          <Button
            variant="ghost"
            size="icon"
            aria-label={t("signOut")}
            title={t("signOut")}
            onClick={async () => {
              await logout();
              router.replace("/login");
            }}
          >
            <LogOut aria-hidden="true" />
          </Button>
        </div>
      </div>
    </header>
  );
}
