"use client";

import { useQuery } from "@tanstack/react-query";
import { Gauge } from "lucide-react";

import { ErrorState } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { api, errorMessage, unwrap } from "@/lib/api/client";

const FEATURE_LABEL: Record<string, string> = {
  translator: "Live translator", scribe: "Medical scribe", prescriptions: "Prescriptions",
  discharge_summaries: "Discharge summaries", patient_history: "Patient history", ehr_integration: "EHR integrations",
  departments: "Departments", custom_roles: "Custom roles", ai_provider_overrides: "AI provider settings",
  white_label: "Branding", api_access: "Partner API", reports: "Reports",
};

const STATUS_LABEL: Record<string, string> = {
  trialing: "Trial", active: "Active", past_due: "Payment due", cancelled: "Cancelled", expired: "Trial ended",
};

export function PlanCard() {
  const q = useQuery({ queryKey: ["billing-usage"], queryFn: () => unwrap(api.GET("/api/v1/billing/usage")) });
  if (q.isPending) return <Skeleton className="h-48" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  const { plan, usage, period_start } = q.data;
  return (
    <Card data-testid="plan-card">
      <CardHeader>
        <CardTitle className="flex items-center gap-2"><Gauge className="size-5 text-primary" aria-hidden="true" /> Plan and usage</CardTitle>
        <CardDescription>
          {plan.plan_name ?? "No plan"} · <Badge variant={plan.in_good_standing ? "secondary" : "destructive"}>{STATUS_LABEL[plan.status] ?? plan.status}</Badge>
          {plan.period_end ? ` · until ${new Date(plan.period_end).toLocaleDateString("en-IN")}` : ""}
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        {!plan.in_good_standing ? (
          <p className="text-sm text-destructive">Records stay readable, but new AI work and new staff are paused until the subscription is renewed.</p>
        ) : null}
        <ul className="grid gap-3">
          {usage.map((u) => {
            const pct = u.limit ? Math.min(100, Math.round((u.used / u.limit) * 100)) : 0;
            return (
              <li key={u.metric} className="grid gap-1">
                <div className="flex justify-between text-sm">
                  <span>{u.label}</span>
                  <span className="text-muted-foreground">{u.used.toLocaleString("en-IN")} {u.limit != null ? `of ${u.limit.toLocaleString("en-IN")}` : "(no limit)"}</span>
                </div>
                {u.limit != null ? (
                  <div className="h-2 rounded bg-muted" role="progressbar" aria-label={u.label} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
                    <div className={pct >= 90 ? "h-2 rounded bg-destructive" : "h-2 rounded bg-primary"} style={{ width: `${pct}%` }} />
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
        <p className="text-xs text-muted-foreground">Monthly figures are for the month starting {new Date(period_start).toLocaleDateString("en-IN")}.</p>
        <div className="flex flex-wrap gap-1.5">
          {Object.entries(plan.features).map(([f, on]) => (
            <Badge key={f} variant={on ? "secondary" : "outline"} className={on ? "" : "text-muted-foreground line-through"}>{FEATURE_LABEL[f] ?? f}</Badge>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}
