"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";

import { ErrorState } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage, unwrap } from "@/lib/api/client";

const when = (v: string | null | undefined) => (v ? new Date(v).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "—");

// --- departments ----------------------------------------------------------------------------------------

export function Departments() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["departments"], queryFn: () => unwrap(api.GET("/api/v1/departments")) });
  const [name, setName] = useState("");
  const [parent, setParent] = useState("");
  const done = () => void qc.invalidateQueries({ queryKey: ["departments"] });
  const create = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/departments", { body: { name, parent_id: parent || null } })),
    onSuccess: () => { setName(""); setParent(""); done(); },
  });
  const remove = useMutation({
    mutationFn: (id: string) => unwrap(api.DELETE("/api/v1/departments/{dept_id}", { params: { path: { dept_id: id } } })),
    onSuccess: done,
  });
  if (q.isPending) return <Skeleton className="h-24" />;
  if (q.isError) return <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />;
  const names = Object.fromEntries(q.data.map((d) => [d.id, d.name]));
  return (
    <div className="grid gap-3">
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); create.mutate(); }} aria-label="New department">
        <div className="grid gap-1"><Label htmlFor="dept-name">Department</Label><Input id="dept-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Cardiology" /></div>
        <div className="grid gap-1">
          <Label htmlFor="dept-parent">Part of</Label>
          <NativeSelect id="dept-parent" value={parent} onChange={(e) => setParent(e.target.value)}>
            <option value="">—</option>
            {q.data.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </NativeSelect>
        </div>
        <Button type="submit" disabled={name.trim().length < 2 || create.isPending}><Plus aria-hidden="true" /> Add</Button>
      </form>
      {create.isError || remove.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(create.error ?? remove.error)}</AlertDescription></Alert> : null}
      {q.data.length === 0 ? <p className="text-sm text-muted-foreground">No departments yet.</p> : (
        <Table>
          <TableHeader><TableRow><TableHead>Department</TableHead><TableHead>Part of</TableHead><TableHead>Staff</TableHead><TableHead /></TableRow></TableHeader>
          <TableBody>
            {q.data.map((d) => (
              <TableRow key={d.id}>
                <TableCell>{d.name}{d.code ? <span className="ml-1 text-xs text-muted-foreground">{d.code}</span> : null}</TableCell>
                <TableCell>{d.parent_id ? names[d.parent_id] : "—"}</TableCell>
                <TableCell>{d.members}</TableCell>
                <TableCell><Button size="icon-xs" variant="ghost" aria-label={`Remove ${d.name}`} onClick={() => remove.mutate(d.id)}><Trash2 aria-hidden="true" /></Button></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  );
}

// --- staff: departments and sessions ----------------------------------------------------------------------

export function StaffAccess() {
  const qc = useQueryClient();
  const users = useQuery({ queryKey: ["users"], queryFn: () => unwrap(api.GET("/api/v1/users")) });
  const depts = useQuery({ queryKey: ["departments"], queryFn: () => unwrap(api.GET("/api/v1/departments")) });
  const roles = useQuery({ queryKey: ["assignable-roles"], queryFn: () => unwrap(api.GET("/api/v1/roles")) });
  const [message, setMessage] = useState<string | null>(null);
  const update = useMutation({
    mutationFn: (v: { id: string; body: { roles?: string[]; department_id?: string | null; clear_department?: boolean } }) =>
      unwrap(api.PUT("/api/v1/users/{user_id}", { params: { path: { user_id: v.id } }, body: { clear_department: false, ...v.body } })),
    onSuccess: () => { setMessage("Saved. The person signs in again to use the change."); void qc.invalidateQueries({ queryKey: ["users"] }); },
  });
  const signOut = useMutation({
    mutationFn: (id: string) => unwrap(api.POST("/api/v1/admin/users/{user_id}/sessions/revoke", { params: { path: { user_id: id } } })),
    onSuccess: () => setMessage("Signed out on every device."),
  });
  if (users.isPending) return <Skeleton className="h-24" />;
  if (users.isError) return <ErrorState message={errorMessage(users.error)} />;
  const roleNames = Object.fromEntries((roles.data ?? []).map((r) => [r.key, r.name]));
  return (
    <div className="grid gap-3">
      {message ? <p role="status" className="text-sm text-muted-foreground">{message}</p> : null}
      {update.isError || signOut.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(update.error ?? signOut.error)}</AlertDescription></Alert> : null}
      <Table>
        <TableHeader><TableRow><TableHead>Name</TableHead><TableHead>Roles</TableHead><TableHead>Department</TableHead><TableHead>Status</TableHead><TableHead /></TableRow></TableHeader>
        <TableBody>
          {users.data.map((u) => (
            <TableRow key={u.id}>
              <TableCell>{u.full_name}<div className="text-xs text-muted-foreground">{u.email}</div></TableCell>
              <TableCell>
                <NativeSelect aria-label={`Role of ${u.full_name}`} value={u.roles[0] ?? ""}
                  onChange={(e) => update.mutate({ id: u.id, body: { roles: [e.target.value, ...u.roles.slice(1).filter((r) => r !== e.target.value)] } })}>
                  {(roles.data ?? []).map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}
                </NativeSelect>
                {u.roles.length > 1 ? <div className="text-xs text-muted-foreground">+ {u.roles.slice(1).map((r) => roleNames[r] ?? r).join(", ")}</div> : null}
              </TableCell>
              <TableCell>
                <NativeSelect aria-label={`Department of ${u.full_name}`} value={u.department_id ?? ""}
                  onChange={(e) => update.mutate({ id: u.id, body: e.target.value ? { department_id: e.target.value } : { clear_department: true } })}>
                  <option value="">—</option>
                  {(depts.data ?? []).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                </NativeSelect>
              </TableCell>
              <TableCell><Badge variant={u.status === "active" ? "secondary" : "outline"}>{u.status}</Badge></TableCell>
              <TableCell><Button size="xs" variant="outline" onClick={() => signOut.mutate(u.id)}>Sign out everywhere</Button></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

// --- custom roles -------------------------------------------------------------------------------------------

export function CustomRoles() {
  const qc = useQueryClient();
  const roles = useQuery({ queryKey: ["org-roles"], queryFn: () => unwrap(api.GET("/api/v1/admin/roles")) });
  const perms = useQuery({ queryKey: ["permissions"], queryFn: () => unwrap(api.GET("/api/v1/permissions")) });
  const [name, setName] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const create = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/admin/roles", { body: { name, permissions: [...picked] } })),
    onSuccess: () => { setName(""); setPicked(new Set()); void qc.invalidateQueries({ queryKey: ["org-roles"] }); void qc.invalidateQueries({ queryKey: ["assignable-roles"] }); },
  });
  const remove = useMutation({
    mutationFn: (id: string) => unwrap(api.DELETE("/api/v1/admin/roles/{role_id}", { params: { path: { role_id: id } } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["org-roles"] }),
  });
  if (roles.isPending || perms.isPending) return <Skeleton className="h-24" />;
  if (roles.isError) return <ErrorState message={errorMessage(roles.error)} />;
  return (
    <div className="grid gap-4">
      <Table>
        <TableHeader><TableRow><TableHead>Role</TableHead><TableHead>Permissions</TableHead><TableHead>People</TableHead><TableHead /></TableRow></TableHeader>
        <TableBody>
          {roles.data.map((r) => (
            <TableRow key={r.id}>
              <TableCell>{r.name} {r.is_system ? <Badge variant="outline" className="ml-1">System</Badge> : null}</TableCell>
              <TableCell className="max-w-md text-xs text-muted-foreground">{r.permissions.join(", ")}</TableCell>
              <TableCell>{r.members}</TableCell>
              <TableCell>{!r.is_system ? <Button size="icon-xs" variant="ghost" aria-label={`Delete ${r.name}`} onClick={() => remove.mutate(r.id)}><Trash2 aria-hidden="true" /></Button> : null}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <form className="grid gap-2 rounded-md border p-3" onSubmit={(e) => { e.preventDefault(); create.mutate(); }} aria-label="New custom role">
        <Label htmlFor="role-name">New custom role</Label>
        <Input id="role-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Records clerk" className="max-w-sm" />
        <fieldset className="grid gap-1 sm:grid-cols-2">
          <legend className="mb-1 text-xs text-muted-foreground">You can grant only permissions you hold yourself.</legend>
          {(perms.data ?? []).map((p) => (
            <label key={p.key} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={picked.has(p.key)} onChange={(e) => {
                const n = new Set(picked);
                if (e.target.checked) n.add(p.key); else n.delete(p.key);
                setPicked(n);
              }} />
              {p.description} <span className="text-xs text-muted-foreground">({p.key})</span>
            </label>
          ))}
        </fieldset>
        {create.isError || remove.isError ? <Alert variant="destructive"><AlertDescription>{errorMessage(create.error ?? remove.error)}</AlertDescription></Alert> : null}
        <div><Button type="submit" disabled={name.trim().length < 2 || picked.size === 0 || create.isPending}>Create role</Button></div>
      </form>
    </div>
  );
}

// --- audit log ----------------------------------------------------------------------------------------------

export function AuditLog() {
  const [action, setAction] = useState("");
  const [outcome, setOutcome] = useState("");
  const [before, setBefore] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["audit", action, outcome, before],
    queryFn: () => unwrap(api.GET("/api/v1/admin/audit", {
      params: { query: { action: action || null, outcome: outcome || null, before, limit: 100 } },
    })),
  });
  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-end gap-2">
        <div className="grid gap-1"><Label htmlFor="audit-action">Action starts with</Label><Input id="audit-action" value={action} onChange={(e) => { setAction(e.target.value.trim().toLowerCase()); setBefore(null); }} placeholder="prescription." /></div>
        <div className="grid gap-1">
          <Label htmlFor="audit-outcome">Outcome</Label>
          <NativeSelect id="audit-outcome" value={outcome} onChange={(e) => { setOutcome(e.target.value); setBefore(null); }}>
            <option value="">All</option><option value="success">Success</option><option value="denied">Denied</option><option value="error">Error</option>
          </NativeSelect>
        </div>
      </div>
      {q.isPending ? <Skeleton className="h-24" /> : q.isError ? <ErrorState message={errorMessage(q.error)} /> : (
        <>
          <Table data-testid="audit-table">
            <TableHeader><TableRow><TableHead>When</TableHead><TableHead>Action</TableHead><TableHead>By</TableHead><TableHead>Resource</TableHead><TableHead>Outcome</TableHead></TableRow></TableHeader>
            <TableBody>
              {q.data.map((a) => (
                <TableRow key={a.id}>
                  <TableCell className="whitespace-nowrap">{when(a.created_at)}</TableCell>
                  <TableCell className="font-mono text-xs">{a.action}</TableCell>
                  <TableCell>{a.actor_name ?? a.actor_type}</TableCell>
                  <TableCell className="text-xs">{a.resource_type ?? "—"}{a.patient_id ? " · patient record" : ""}</TableCell>
                  <TableCell><Badge variant={a.outcome === "success" ? "secondary" : "destructive"}>{a.outcome}</Badge></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {q.data.length === 100 ? <Button variant="outline" className="w-fit" onClick={() => setBefore(q.data[q.data.length - 1]?.created_at ?? null)}>Older entries</Button> : null}
          <p className="text-xs text-muted-foreground">The audit log records who did what and when, with ids only. Reading it is also recorded.</p>
        </>
      )}
    </div>
  );
}
