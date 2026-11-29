import {
  BookOpen,
  Building2,
  ClipboardList,
  FileHeart,
  FileStack,
  FileText,
  Languages,
  LayoutDashboard,
  type LucideIcon,
  Mic,
  Network,
  Pill,
  Settings,
  ShieldCheck,
  Users,
} from "lucide-react";

export interface NavItem {
  key: string;
  label: string;
  href: string;
  icon: LucideIcon;
  /** Phase in which the feature ships. Items from later phases are shown disabled, never as fake screens. */
  phase: number;
  /** Only shown for these operating modes (undefined = all). */
  modes?: readonly ("standalone" | "integrated" | "hybrid")[];
  permission?: string;
  /** Plan feature the item needs (see /billing/entitlements). */
  feature?: string;
  /** Platform staff (no organization) only. */
  platformOnly?: boolean;
}

export const CURRENT_PHASE = 6;
/** Features of the current phase that are already built. Earlier phases are always available. */
export const BUILT_IN_CURRENT_PHASE: ReadonlySet<string> = new Set(["reports", "admin", "platform"]);

export function isAvailable(item: NavItem): boolean {
  return item.phase < CURRENT_PHASE || (item.phase === CURRENT_PHASE && BUILT_IN_CURRENT_PHASE.has(item.key));
}

export const NAV_ITEMS: readonly NavItem[] = [
  { key: "dashboard", label: "Dashboard", href: "/", icon: LayoutDashboard, phase: 1 },
  { key: "patients", label: "Patients", href: "/patients", icon: Users, phase: 1, permission: "patient:read" },
  { key: "consultations", label: "Consultations", href: "/consultations", icon: ClipboardList, phase: 3 },
  { key: "translator", label: "Live Translator", href: "/translator", icon: Languages, phase: 2 },
  { key: "glossary", label: "Glossary", href: "/glossary", icon: BookOpen, phase: 2, permission: "translation:use" },
  { key: "scribe", label: "Medical Scribe", href: "/scribe", icon: Mic, phase: 3 },
  { key: "prescriptions", label: "Prescriptions", href: "/prescriptions", icon: Pill, phase: 4 },
  { key: "discharge", label: "Discharge Summaries", href: "/discharge", icon: FileHeart, phase: 4, feature: "discharge_summaries" },
  { key: "documents", label: "Medical Documents", href: "/documents", icon: FileStack, phase: 3 },
  {
    key: "integrations", label: "EHR Integrations", href: "/integrations", icon: Network, phase: 5,
    modes: ["integrated", "hybrid"], permission: "integration:manage", feature: "ehr_integration",
  },
  { key: "reports", label: "Reports", href: "/reports", icon: FileText, phase: 6, permission: "org:manage", feature: "reports" },
  { key: "admin", label: "Administration", href: "/admin", icon: ShieldCheck, phase: 6, permission: "user:manage" },
  { key: "platform", label: "Platform", href: "/platform", icon: Building2, phase: 6, platformOnly: true },
  { key: "settings", label: "Settings", href: "/settings", icon: Settings, phase: 1 },
] as const;

export const ORG_ICON = Building2;

export function visibleNavItems(
  mode: string | undefined,
  can: (p: string) => boolean,
  options: { features?: Record<string, boolean>; platform?: boolean } = {},
): NavItem[] {
  if (options.platform) return NAV_ITEMS.filter((item) => item.platformOnly || item.key === "settings");
  return NAV_ITEMS.filter(
    (item) =>
      !item.platformOnly &&
      (!item.modes || (mode !== undefined && item.modes.includes(mode as "standalone"))) &&
      (!item.permission || can(item.permission)) &&
      (!item.feature || !options.features || options.features[item.feature] !== false),
  );
}
