"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, ShieldCheck } from "lucide-react";
import { useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorMessage, unwrap } from "@/lib/api/client";

function RecoveryCodes({ codes }: { codes: string[] }) {
  return (
    <Alert data-testid="recovery-codes">
      <AlertDescription className="grid gap-2">
        <span className="font-medium">Save these recovery codes now. Each works once, and they will not be shown again.</span>
        <ul className="grid grid-cols-2 gap-1 font-mono text-sm">{codes.map((c) => <li key={c}>{c}</li>)}</ul>
      </AlertDescription>
    </Alert>
  );
}

export function SecurityCard() {
  const qc = useQueryClient();
  const status = useQuery({ queryKey: ["mfa"], queryFn: () => unwrap(api.GET("/api/v1/auth/mfa")) });
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["mfa"] });
  const setup = useMutation({ mutationFn: () => unwrap(api.POST("/api/v1/auth/mfa/setup")) });
  const enable = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/mfa/enable", { body: { code: code.trim() } })),
    onSuccess: (r) => { setCodes(r.recovery_codes); setCode(""); setup.reset(); refresh(); },
  });
  const disable = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/mfa/disable", { body: { password, code: code.trim() } })),
    onSuccess: () => { setCode(""); setPassword(""); setCodes(null); refresh(); },
  });
  const regenerate = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/mfa/recovery-codes", { body: { code: code.trim() } })),
    onSuccess: (r) => { setCodes(r.recovery_codes); setCode(""); refresh(); },
  });
  const s = status.data;
  const err = setup.error ?? enable.error ?? disable.error ?? regenerate.error;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2"><ShieldCheck className="size-5 text-primary" aria-hidden="true" /> Two-factor authentication</CardTitle>
        <CardDescription>
          A code from an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password…) at sign-in, and again before approving or signing.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        {s ? (
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <Badge variant={s.enabled ? "default" : "outline"} data-testid="mfa-status">{s.enabled ? "On" : "Off"}</Badge>
            {s.enabled ? <span className="text-muted-foreground">{s.recovery_codes_left} recovery codes left</span> : null}
            {s.required_by_organization && !s.enabled ? <Badge variant="destructive">Required by your organization to approve or sign</Badge> : null}
          </div>
        ) : null}
        {err ? <Alert variant="destructive"><AlertDescription>{errorMessage(err)}</AlertDescription></Alert> : null}
        {codes ? <RecoveryCodes codes={codes} /> : null}
        {s && !s.enabled ? (
          setup.data ? (
            <div className="grid gap-2">
              <p className="text-sm">1. In your authenticator app, add an account with this setup key (time-based):</p>
              <code className="w-fit rounded bg-muted px-2 py-1 font-mono text-sm tracking-wider" data-testid="mfa-secret">{setup.data.secret}</code>
              <p className="text-xs text-muted-foreground break-all">Or open: {setup.data.otpauth_uri}</p>
              <Label htmlFor="mfa-enable-code">2. Enter the 6-digit code it shows</Label>
              <div className="flex gap-2">
                <Input id="mfa-enable-code" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} className="max-w-40" />
                <Button onClick={() => enable.mutate()} disabled={enable.isPending || code.trim().length < 6}>Turn on</Button>
              </div>
            </div>
          ) : (
            <Button className="w-fit" onClick={() => setup.mutate()} disabled={setup.isPending}><KeyRound aria-hidden="true" /> Set up two-factor authentication</Button>
          )
        ) : null}
        {s?.enabled ? (
          <div className="grid gap-2 sm:grid-cols-[1fr_1fr_auto_auto] sm:items-end">
            <div className="grid gap-1"><Label htmlFor="mfa-code">Current code</Label><Input id="mfa-code" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} /></div>
            <div className="grid gap-1"><Label htmlFor="mfa-password">Password (to turn off)</Label><Input id="mfa-password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></div>
            <Button variant="outline" onClick={() => regenerate.mutate()} disabled={code.trim().length < 6}>New recovery codes</Button>
            <Button variant="destructive" onClick={() => disable.mutate()} disabled={!password || code.trim().length < 6}>Turn off</Button>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
