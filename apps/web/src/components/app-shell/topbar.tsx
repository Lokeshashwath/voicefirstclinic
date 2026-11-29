"use client";

import { LogOut, Search } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useT } from "@/i18n";
import { useAuth } from "@/lib/auth/auth-provider";
import { ORG_ICON } from "@/lib/navigation";

const MODE_LABEL: Record<string, string> = {
  standalone: "Standalone",
  integrated: "EHR-integrated",
  hybrid: "Hybrid",
};

export function Topbar() {
  const t = useT("shell");
  const { user, logout, can } = useAuth();
  const router = useRouter();
  const [q, setQ] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);
  const OrgIcon = ORG_ICON;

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
  return (
    <header className="flex h-14 items-center gap-3 border-b bg-background px-4">
      <div className="flex min-w-0 items-center gap-2">
        <OrgIcon className="size-4 text-muted-foreground" aria-hidden="true" />
        <span className="truncate text-sm font-medium">{org?.name}</span>
        {org ? (
          <Badge variant="secondary" className="hidden sm:inline-flex">
            {MODE_LABEL[org.operating_mode] ?? org.operating_mode}
          </Badge>
        ) : null}
      </div>
      {can("patient:read") ? (
        <form
          role="search"
          className="ml-auto w-full max-w-sm"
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
              className="pl-8"
            />
          </div>
        </form>
      ) : (
        <div className="ml-auto" />
      )}
      <div className="flex items-center gap-2">
        <div className="hidden text-right leading-tight lg:block">
          <div className="text-sm font-medium">{user?.full_name}</div>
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
    </header>
  );
}
