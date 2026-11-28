"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ErrorState, PageHeader } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage, unwrap } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";

function Plans() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["admin-plans"], queryFn: () => unwrap(api.GET("/api/v1/admin/plans")) });
  const [prices, setPrices] = useState<Record<string, string>>({});
  const save = useMutation({
    mutationFn: (v: { id: string; price: string }) => unwrap(api.PATCH("/api/v1/admin/plans/{plan_id}", {
      params: { path: { plan_id: v.id } }, body: { price_amount: v.price.trim() === "" ? null : v.price.trim() },
    })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["admin-plans"] }),
  });
  if (q.isPending) return <Skeleton className="h-24" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} />;
  return (
    <div className="grid gap-2">
      <p className="text-sm text-muted-foreground">Prices are entered here by platform staff; none are built in. A plan without a price cannot be invoiced.</p>
      {save.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(save.error)}</AlertDescription></Alert> : null}
      <Table>
        <TableHeader><TableRow><TableHead>Plan</TableHead><TableHead>Limits</TableHead><TableHead>Price</TableHead><TableHead /></TableRow></TableHeader>
        <TableBody>
          {q.data.map((p) => (
            <TableRow key={p.id}>
              <TableCell>{p.name}<div className="text-xs text-muted-foreground">{p.features.length} features</div></TableCell>
              <TableCell className="max-w-sm text-xs">{Object.entries(p.limits).map(([k, v]) => `${k.replaceAll("_", " ")}: ${v ?? "∞"}`).join(" · ") || "No limits"}</TableCell>
              <TableCell>
                <div className="flex items-center gap-1">
                  <Input aria-label={`Price of ${p.name}`} className="max-w-32" inputMode="decimal" placeholder="not set"
                    value={prices[p.id] ?? p.price_amount ?? ""} onChange={(e) => setPrices({ ...prices, [p.id]: e.target.value })} />
                  <span className="text-xs text-muted-foreground">{p.currency}/{p.billing_interval}</span>
                </div>
              </TableCell>
              <TableCell><Button size="xs" variant="outline" disabled={prices[p.id] === undefined} onClick={() => save.mutate({ id: p.id, price: prices[p.id] ?? "" })}>Save</Button></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function Organizations() {
  const qc = useQueryClient();
  const orgs = useQuery({ queryKey: ["admin-orgs"], queryFn: () => unwrap(api.GET("/api/v1/admin/organizations")) });
  const plans = useQuery({ queryKey: ["admin-plans"], queryFn: () => unwrap(api.GET("/api/v1/admin/plans")) });
  const refresh = () => void qc.invalidateQueries({ queryKey: ["admin-orgs"] });
  const setPlan = useMutation({
    mutationFn: (v: { id: string; plan: string }) => unwrap(api.PUT("/api/v1/admin/organizations/{org_id}/subscription", {
      params: { path: { org_id: v.id } }, body: { plan_key: v.plan, status: "active", limit_overrides: {} },
    })),
    onSuccess: refresh,
  });
  const suspend = useMutation({
    mutationFn: (v: { id: string; on: boolean }) => v.on
      ? unwrap(api.POST("/api/v1/admin/organizations/{org_id}/suspend", { params: { path: { org_id: v.id } }, body: { reason: "Suspended by platform staff" } }))
      : unwrap(api.POST("/api/v1/admin/organizations/{org_id}/reactivate", { params: { path: { org_id: v.id } } })),
    onSuccess: refresh,
  });
  if (orgs.isPending) return <Skeleton className="h-24" />;
  if (orgs.isError) return <ErrorState message={errorMessage(orgs.error)} />;
  return (
    <div className="grid gap-2">
      {setPlan.isError || suspend.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(setPlan.error ?? suspend.error)}</AlertDescription></Alert> : null}
      <Table>
        <TableHeader><TableRow><TableHead>Organization</TableHead><TableHead>Mode</TableHead><TableHead>Plan</TableHead><TableHead>Status</TableHead><TableHead /></TableRow></TableHeader>
        <TableBody>
          {orgs.data.map((o) => (
            <TableRow key={o.id}>
              <TableCell>{o.name}<div className="text-xs text-muted-foreground">since {new Date(o.created_at).toLocaleDateString("en-IN")}</div></TableCell>
              <TableCell>{o.operating_mode}</TableCell>
              <TableCell>
                <NativeSelect aria-label={`Plan of ${o.name}`} value={o.plan_key ?? ""} onChange={(e) => setPlan.mutate({ id: o.id, plan: e.target.value })}>
                  {!o.plan_key ? <option value="">—</option> : null}
                  {(plans.data ?? []).map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}
                </NativeSelect>
              </TableCell>
              <TableCell><Badge variant={o.status === "suspended" ? "destructive" : "secondary"}>{o.status}</Badge></TableCell>
              <TableCell>
                {o.status === "suspended"
                  ? <Button size="xs" variant="outline" onClick={() => suspend.mutate({ id: o.id, on: false })}>Reactivate</Button>
                  : <Button size="xs" variant="outline" onClick={() => suspend.mutate({ id: o.id, on: true })}>Suspend</Button>}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <p className="text-xs text-muted-foreground">Suspending signs everyone out and blocks sign-in. Nothing is deleted. Every action is audited.</p>
    </div>
  );
}

export default function PlatformPage() {
  const { user } = useAuth();
  if (user?.organization) return <ErrorState message="The platform console is for platform staff only." />;
  return (
    <div className="grid max-w-6xl gap-4">
      <PageHeader title="Platform" description="Tenants, plans and prices. For platform staff only." />
      <Card><CardHeader><CardTitle className="text-sm">Organizations</CardTitle></CardHeader><CardContent><Organizations /></CardContent></Card>
      <Card><CardHeader><CardTitle className="text-sm">Plans</CardTitle></CardHeader><CardContent><Plans /></CardContent></Card>
    </div>
  );
}
