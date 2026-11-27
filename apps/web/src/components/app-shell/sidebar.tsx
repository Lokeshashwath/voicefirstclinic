"use client";

import { Stethoscope } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { Badge } from "@/components/ui/badge";
import { CURRENT_PHASE, type NavItem } from "@/lib/navigation";
import { cn } from "@/lib/utils";

export function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

export function Sidebar({ items }: { items: NavItem[] }) {
  const pathname = usePathname();
  return (
    <aside className="hidden w-60 shrink-0 border-r bg-sidebar md:flex md:flex-col" aria-label="Main navigation">
      <div className="flex h-14 items-center gap-2 border-b px-4">
        <Stethoscope className="size-5 text-primary" aria-hidden="true" />
        <span className="font-semibold tracking-tight">Clinical Copilot</span>
      </div>
      <nav className="flex-1 overflow-y-auto p-2">
        <ul className="grid gap-0.5">
          {items.map((item) => {
            const Icon = item.icon;
            const available = item.phase <= CURRENT_PHASE;
            const active = available && isActive(pathname, item.href);
            if (!available) {
              return (
                <li key={item.key}>
                  <span
                    aria-disabled="true"
                    className="flex h-9 cursor-not-allowed items-center gap-2.5 rounded-md px-2.5 text-sm text-muted-foreground/70"
                  >
                    <Icon className="size-4" aria-hidden="true" />
                    <span className="flex-1">{item.label}</span>
                    <Badge variant="outline" className="text-[10px] font-normal">
                      Soon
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
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "flex h-9 items-center gap-2.5 rounded-md px-2.5 text-sm transition-colors",
                    "hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none",
                    active && "bg-sidebar-accent font-medium text-sidebar-accent-foreground",
                  )}
                >
                  <Icon className={cn("size-4", active && "text-primary")} aria-hidden="true" />
                  {item.label}
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>
    </aside>
  );
}
