"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { ErrorState, PageHeader } from "@/components/page-header";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage, unwrap } from "@/lib/api/client";

const DOC: Record<string, string> = { clinical_note: "Consultation notes", prescription: "Prescriptions", discharge_summary: "Discharge summaries" };
const PERIODS = [{ days: 7, label: "Last 7 days" }, { days: 30, label: "Last 30 days" }, { days: 90, label: "Last 90 days" }];

function minutes(v: number | null | undefined): string {
  if (v == null) return "—";
  return v < 120 ? `${Math.round(v)} min` : `${(v / 60).toFixed(1)} h`;
}

export default function ReportsPage() {
  const [days, setDays] = useState(30);
  const [dept, setDept] = useState("");
  const depts = useQuery({ queryKey: ["departments"], queryFn: () => unwrap(api.GET("/api/v1/departments")) });
  const q = useQuery({
    queryKey: ["report", days, dept],
    queryFn: () => unwrap(api.GET("/api/v1/reports/summary", {
      params: { query: { since: new Date(Date.now() - days * 86_400_000).toISOString(), department_id: dept || null } },
    })),
  });
  return (
    <div className="grid max-w-6xl gap-4">
      <PageHeader title="Reports" description="Activity, approval turnaround, AI usage and sync health. Counts only: no clinical content." />
      <div className="flex flex-wrap items-end gap-3">
        <div className="grid gap-1">
          <Label htmlFor="r-period">Period</Label>
          <NativeSelect id="r-period" value={days} onChange={(e) => setDays(Number(e.target.value))}>{PERIODS.map((p) => <option key={p.days} value={p.days}>{p.label}</option>)}</NativeSelect>
        </div>
        <div className="grid gap-1">
          <Label htmlFor="r-dept">Department</Label>
          <NativeSelect id="r-dept" value={dept} onChange={(e) => setDept(e.target.value)}>
            <option value="">All</option>{(depts.data ?? []).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </NativeSelect>
        </div>
      </div>
      {q.isPending ? <Skeleton className="h-64" /> : q.isError ? <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} /> : (
        <div className="grid gap-4 lg:grid-cols-2" data-testid="report">
          <Card size="sm" className="lg:col-span-2">
            <CardHeader><CardTitle className="text-sm">Doctors</CardTitle></CardHeader>
            <CardContent>
              {q.data.doctors.length === 0 ? <p className="text-sm text-muted-foreground">No consultations in this period.</p> : (
                <Table>
                  <TableHeader><TableRow><TableHead>Doctor</TableHead><TableHead>Department</TableHead><TableHead>Consultations</TableHead><TableHead>Notes approved</TableHead><TableHead>Prescriptions signed</TableHead></TableRow></TableHeader>
                  <TableBody>{q.data.doctors.map((d) => <TableRow key={d.user_id}><TableCell>{d.name}</TableCell><TableCell>{d.department ?? "—"}</TableCell><TableCell>{d.consultations}</TableCell><TableCell>{d.notes_approved}</TableCell><TableCell>{d.prescriptions_signed}</TableCell></TableRow>)}</TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
          <Card size="sm">
            <CardHeader><CardTitle className="text-sm">Time from draft to approval</CardTitle></CardHeader>
            <CardContent>
              <Table>
                <TableHeader><TableRow><TableHead>Document</TableHead><TableHead>Approved</TableHead><TableHead>Median</TableHead><TableHead>90th percentile</TableHead></TableRow></TableHeader>
                <TableBody>{q.data.turnaround.map((t) => <TableRow key={t.document}><TableCell>{DOC[t.document] ?? t.document}</TableCell><TableCell>{t.approved}</TableCell><TableCell>{minutes(t.median_minutes)}</TableCell><TableCell>{minutes(t.p90_minutes)}</TableCell></TableRow>)}</TableBody>
              </Table>
            </CardContent>
          </Card>
          <Card size="sm">
            <CardHeader><CardTitle className="text-sm">Translation quality</CardTitle></CardHeader>
            <CardContent className="grid gap-1 text-sm">
              <p>{q.data.translation.translations} translations</p>
              <p>{q.data.translation.with_warnings} with warnings{q.data.translation.warning_rate != null ? ` (${(q.data.translation.warning_rate * 100).toFixed(1)}%)` : ""}</p>
              <p>{q.data.translation.low_confidence} low confidence · {q.data.translation.corrected} corrected by staff</p>
            </CardContent>
          </Card>
          <Card size="sm">
            <CardHeader><CardTitle className="text-sm">AI usage and estimated cost</CardTitle></CardHeader>
            <CardContent>
              {q.data.ai_usage.length === 0 ? <p className="text-sm text-muted-foreground">No AI usage.</p> : (
                <Table>
                  <TableHeader><TableRow><TableHead>Capability</TableHead><TableHead>Provider</TableHead><TableHead>Calls</TableHead><TableHead>Errors</TableHead><TableHead>Units</TableHead><TableHead>Est. cost</TableHead></TableRow></TableHeader>
                  <TableBody>{q.data.ai_usage.map((u) => (
                    <TableRow key={`${u.capability}-${u.provider}`}>
                      <TableCell>{u.capability}</TableCell><TableCell>{u.provider}{u.mock_calls ? " (mock)" : ""}</TableCell><TableCell>{u.calls}</TableCell><TableCell>{u.errors}</TableCell>
                      <TableCell>{u.units.toLocaleString("en-IN")} {u.unit_type}</TableCell><TableCell>{u.estimated_cost != null ? `${u.estimated_cost} ${u.currency ?? ""}` : "no price set"}</TableCell>
                    </TableRow>
                  ))}</TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
          <Card size="sm">
            <CardHeader><CardTitle className="text-sm">EHR sync</CardTitle></CardHeader>
            <CardContent className="text-sm">
              {Object.keys(q.data.sync.by_status).length === 0 ? <p className="text-muted-foreground">No sync jobs.</p> : (
                <ul>{Object.entries(q.data.sync.by_status).map(([s, n]) => <li key={s}>{s.replaceAll("_", " ")}: {n}</li>)}</ul>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}
