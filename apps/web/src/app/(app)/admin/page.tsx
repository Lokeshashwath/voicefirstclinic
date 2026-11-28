"use client";

import { useQuery } from "@tanstack/react-query";

import { PageHeader } from "@/components/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { AiProviders, ApiClients, BrandingAdmin, PrivacyAdmin } from "@/features/admin/enterprise-admin";
import { AuditLog, CustomRoles, Departments, StaffAccess } from "@/features/admin/org-admin";
import { api, unwrap } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";

export default function AdminPage() {
  const { can } = useAuth();
  const ent = useQuery({ queryKey: ["entitlements"], queryFn: () => unwrap(api.GET("/api/v1/billing/entitlements")) });
  const f = ent.data?.features ?? {};
  const tabs = [
    { key: "staff", label: "Staff", show: can("user:manage"), el: <StaffAccess /> },
    { key: "departments", label: "Departments", show: can("org:manage") && f.departments !== false, el: <Departments /> },
    { key: "roles", label: "Roles", show: can("user:manage") && f.custom_roles !== false, el: <CustomRoles /> },
    { key: "audit", label: "Audit log", show: can("audit:read"), el: <AuditLog /> },
    { key: "privacy", label: "Privacy", show: can("org:manage"), el: <PrivacyAdmin /> },
    { key: "branding", label: "Branding", show: can("org:manage") && f.white_label !== false, el: <BrandingAdmin /> },
    { key: "api", label: "API access", show: can("org:manage") && f.api_access !== false, el: <ApiClients /> },
    { key: "ai", label: "AI providers", show: can("org:manage") && f.ai_provider_overrides !== false, el: <AiProviders /> },
  ].filter((t) => t.show);
  return (
    <div className="grid max-w-6xl gap-4">
      <PageHeader title="Administration" description="Staff, departments, roles, the audit log, privacy, branding and partner access. Every change is recorded in the audit log." />
      {tabs.length === 0 ? <p className="text-sm text-muted-foreground">You do not have administration permissions.</p> : (
        <Tabs defaultValue={tabs[0]?.key}>
          <TabsList className="max-w-full justify-start overflow-x-auto">{tabs.map((t) => <TabsTrigger key={t.key} value={t.key}>{t.label}</TabsTrigger>)}</TabsList>
          {tabs.map((t) => <TabsContent key={t.key} value={t.key}><Card><CardContent>{t.el}</CardContent></Card></TabsContent>)}
        </Tabs>
      )}
    </div>
  );
}
