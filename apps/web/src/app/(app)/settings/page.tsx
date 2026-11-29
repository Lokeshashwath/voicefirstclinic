"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";

import { LanguageOptions } from "@/components/language-options";
import { Field } from "@/components/form/field";
import { ErrorState, PageHeader } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { DoctorProfileCard } from "@/features/prescriptions/doctor-profile-card";
import { api, errorMessage, refreshSession, type Schemas, unwrap } from "@/lib/api/client";
import { PlanCard } from "@/features/settings/plan-card";
import { SecurityCard } from "@/features/settings/security-card";
import { UiLanguageCard } from "@/features/settings/ui-language-card";
import { useAuth } from "@/lib/auth/auth-provider";

const ROLE_OPTIONS = [
  { key: "doctor", label: "Doctor" },
  { key: "nurse", label: "Nurse" },
  { key: "receptionist", label: "Receptionist" },
  { key: "org_admin", label: "Administrator" },
] as const;
type RoleKey = (typeof ROLE_OPTIONS)[number]["key"];

function OrganizationSettings({ canEdit }: { canEdit: boolean }) {
  const qc = useQueryClient();
  const org = useQuery({ queryKey: ["organization"], queryFn: () => unwrap(api.GET("/api/v1/organizations/current")) });
  const [saved, setSaved] = useState(false);
  const update = useMutation({
    mutationFn: (body: Schemas["OrganizationUpdate"]) => unwrap(api.PUT("/api/v1/organizations/current", { body })),
    onSuccess: (data) => {
      qc.setQueryData(["organization"], data);
      setSaved(true);
      void refreshSession(); // the menu and features depend on the operating mode carried in the session
    },
  });
  useEffect(() => {
    if (!saved) return;
    const t = setTimeout(() => setSaved(false), 3000);
    return () => clearTimeout(t);
  }, [saved]);

  if (org.isPending) return <Skeleton className="h-48" />;
  if (org.isError) return <ErrorState message={errorMessage(org.error)} onRetry={() => void org.refetch()} />;
  const o = org.data;

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    update.mutate({
      name: String(f.get("name")),
      operating_mode: f.get("operating_mode") as Schemas["OrganizationUpdate"]["operating_mode"],
      default_language: f.get("default_language") as Schemas["OrganizationUpdate"]["default_language"],
      audio_retention_days: Number(f.get("audio_retention_days")),
    });
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Organization</CardTitle>
        <CardDescription>
          Operating mode changes which features are shown. It never changes how patient records are stored.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2">
          <fieldset disabled={!canEdit || update.isPending} className="contents">
            <Field id="org-name" label="Name">
              <Input id="org-name" name="name" defaultValue={o.name} required minLength={2} />
            </Field>
            <Field id="org-mode" label="Operating mode">
              <NativeSelect id="org-mode" name="operating_mode" defaultValue={o.operating_mode}>
                <option value="standalone">Standalone (no EHR)</option>
                <option value="hybrid">Hybrid (gradually connecting an EHR)</option>
                <option value="integrated">EHR-integrated</option>
              </NativeSelect>
            </Field>
            <Field id="org-lang" label="Default language">
              <NativeSelect id="org-lang" name="default_language" defaultValue={o.default_language}>
                <LanguageOptions />
              </NativeSelect>
            </Field>
            <Field id="org-audio" label="Audio retention (days)"
              hint="0 = audio is never stored after processing. Retention also requires patient consent.">
              <Input id="org-audio" name="audio_retention_days" type="number" min={0} max={3650}
                defaultValue={o.audio_retention_days} />
            </Field>
            {canEdit ? (
              <div className="flex items-center justify-end gap-3 sm:col-span-2">
                {update.isError ? <span className="text-sm text-destructive">{errorMessage(update.error)}</span> : null}
                {saved ? <span role="status" className="text-sm text-success">Saved</span> : null}
                <Button type="submit">{update.isPending ? "Saving…" : "Save"}</Button>
              </div>
            ) : (
              <p className="text-sm text-muted-foreground sm:col-span-2">Only administrators can change these settings.</p>
            )}
          </fieldset>
        </form>
      </CardContent>
    </Card>
  );
}

function Staff() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const users = useQuery({ queryKey: ["users"], queryFn: () => unwrap(api.GET("/api/v1/users")) });
  const [roles, setRoles] = useState<RoleKey[]>(["doctor"]);
  const [notice, setNotice] = useState<string | null>(null);
  const invite = useMutation({
    mutationFn: (body: Schemas["InviteRequest"]) => unwrap(api.POST("/api/v1/users", { body })),
    onSuccess: (u) => {
      void qc.invalidateQueries({ queryKey: ["users"] });
      setNotice(`Invitation sent to ${u.email}.`);
    },
  });
  const disable = useMutation({
    mutationFn: (id: string) => unwrap(api.DELETE("/api/v1/users/{user_id}", { params: { path: { user_id: id } } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["users"] }),
  });

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const f = new FormData(form);
    setNotice(null);
    invite.mutate(
      { email: String(f.get("email")), full_name: String(f.get("full_name")), roles },
      { onSuccess: () => form.reset() },
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Staff</CardTitle>
        <CardDescription>Invite doctors, nurses and receptionists. Each person signs in with their own account.</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        {users.isPending ? (
          <Skeleton className="h-24" />
        ) : users.isError ? (
          <ErrorState message={errorMessage(users.error)} onRetry={() => void users.refetch()} />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead><TableHead>Email</TableHead><TableHead>Roles</TableHead>
                <TableHead>Status</TableHead><TableHead><span className="sr-only">Actions</span></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {users.data.map((u) => (
                <TableRow key={u.id}>
                  <TableCell className="font-medium">{u.full_name}</TableCell>
                  <TableCell>{u.email}</TableCell>
                  <TableCell>{u.roles.map((r) => r.replace("_", " ")).join(", ")}</TableCell>
                  <TableCell>
                    <Badge variant={u.status === "active" ? "secondary" : "outline"}>{u.status}</Badge>
                  </TableCell>
                  <TableCell className="text-right">
                    {u.id !== user?.id && u.status !== "disabled" ? (
                      <Button variant="ghost" size="sm" disabled={disable.isPending}
                        onClick={() => {
                          if (window.confirm(`Disable ${u.full_name}? They will be signed out immediately.`)) {
                            disable.mutate(u.id);
                          }
                        }}>
                        Disable
                      </Button>
                    ) : null}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}

        <form onSubmit={submit} className="grid gap-3 rounded-lg border p-3 sm:grid-cols-2">
          <Field id="invite-name" label="Full name" required>
            <Input id="invite-name" name="full_name" required minLength={2} />
          </Field>
          <Field id="invite-email" label="Email" required>
            <Input id="invite-email" name="email" type="email" required />
          </Field>
          <fieldset className="sm:col-span-2">
            <legend className="mb-2 text-sm font-medium">Roles</legend>
            <div className="flex flex-wrap gap-4">
              {ROLE_OPTIONS.map((r) => (
                <div key={r.key} className="flex items-center gap-2">
                  <Checkbox id={`role-${r.key}`} checked={roles.includes(r.key)}
                    onCheckedChange={(checked) =>
                      setRoles((prev) => (checked ? [...prev, r.key] : prev.filter((x) => x !== r.key)))
                    } />
                  <Label htmlFor={`role-${r.key}`}>{r.label}</Label>
                </div>
              ))}
            </div>
          </fieldset>
          <div className="flex flex-wrap items-center justify-end gap-3 sm:col-span-2">
            {invite.isError ? (
              <Alert variant="destructive" className="flex-1 py-1.5">
                <AlertDescription>{errorMessage(invite.error)}</AlertDescription>
              </Alert>
            ) : null}
            {notice ? <span role="status" className="text-sm text-success">{notice}</span> : null}
            <Button type="submit" disabled={invite.isPending || roles.length === 0}>
              {invite.isPending ? "Sending…" : "Send invitation"}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

export default function SettingsPage() {
  const { can, user } = useAuth();
  const inOrg = !!user?.organization;
  return (
    <div className="grid max-w-5xl gap-4">
      <PageHeader title="Settings" />
      <UiLanguageCard />
      <SecurityCard />
      {inOrg && can("rx:sign") ? <DoctorProfileCard /> : null}
      {inOrg ? <OrganizationSettings canEdit={can("org:manage")} /> : null}
      {inOrg && can("billing:manage") ? <PlanCard /> : null}
      {inOrg && can("user:manage") ? <Staff /> : null}
    </div>
  );
}
