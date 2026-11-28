"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";

import { describedBy, Field } from "@/components/form/field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api, ApiError, errorMessage } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";
import { loginSchema } from "@/lib/validation";

type Values = z.infer<typeof loginSchema>;

function safeNext(): string {
  if (typeof window === "undefined") return "/";
  const next = new URLSearchParams(window.location.search).get("next");
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

export default function LoginPage() {
  const router = useRouter();
  const { login, completeMfa } = useAuth();
  const [challenge, setChallenge] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [verifying, setVerifying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unverified, setUnverified] = useState(false);
  const [resent, setResent] = useState(false);
  const form = useForm<Values>({ resolver: zodResolver(loginSchema), defaultValues: { email: "", password: "" } });
  const { errors, isSubmitting } = form.formState;

  async function onSubmit(values: Values) {
    setError(null);
    setUnverified(false);
    try {
      const result = await login(values.email, values.password);
      if ("challenge" in result) {
        setChallenge(result.challenge);
        return;
      }
      router.replace(safeNext());
    } catch (err) {
      if (err instanceof ApiError && err.code === "email_not_verified") setUnverified(true);
      setError(errorMessage(err));
    }
  }

  async function resend() {
    await api.POST("/api/v1/auth/resend-verification", { body: { email: form.getValues("email") } });
    setResent(true);
  }

  async function onCode(e: React.FormEvent) {
    e.preventDefault();
    if (!challenge) return;
    setError(null);
    setVerifying(true);
    try {
      await completeMfa(challenge, code);
      router.replace(safeNext());
    } catch (err) {
      setError(errorMessage(err));
      if (err instanceof ApiError && /expired|Too many/.test(err.problem.detail)) setChallenge(null);
    } finally {
      setVerifying(false);
    }
  }

  if (challenge) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-xl">Two-factor authentication</CardTitle>
          <CardDescription>Enter the 6-digit code from your authenticator app, or one of your recovery codes.</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={onCode} className="grid gap-4">
            {error ? <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert> : null}
            <Field id="mfa-code" label="Code">
              <Input id="mfa-code" inputMode="text" autoComplete="one-time-code" autoFocus value={code}
                onChange={(e) => setCode(e.target.value)} maxLength={20} />
            </Field>
            <Button type="submit" size="lg" disabled={verifying || code.trim().length < 6}>
              {verifying ? "Checking…" : "Verify"}
            </Button>
            <Button type="button" variant="link" className="h-auto px-0" onClick={() => { setChallenge(null); setCode(""); setError(null); }}>
              Use a different account
            </Button>
          </form>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">Sign in</CardTitle>
        <CardDescription>Use the email address you registered with.</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={form.handleSubmit(onSubmit)} className="grid gap-4" noValidate>
          {error ? (
            <Alert variant="destructive">
              <AlertDescription>
                {error}
                {unverified ? (
                  <Button type="button" variant="link" className="h-auto px-0" onClick={resend} disabled={resent}>
                    {resent ? "Verification email sent." : "Send a new verification link"}
                  </Button>
                ) : null}
              </AlertDescription>
            </Alert>
          ) : null}
          <Field id="email" label="Email" error={errors.email?.message}>
            <Input id="email" type="email" autoComplete="username" autoFocus
              aria-invalid={!!errors.email} aria-describedby={describedBy("email", errors.email?.message)}
              {...form.register("email")} />
          </Field>
          <Field id="password" label="Password" error={errors.password?.message}>
            <Input id="password" type="password" autoComplete="current-password"
              aria-invalid={!!errors.password} aria-describedby={describedBy("password", errors.password?.message)}
              {...form.register("password")} />
          </Field>
          <Button type="submit" size="lg" disabled={isSubmitting}>
            {isSubmitting ? "Signing in…" : "Sign in"}
          </Button>
          <div className="flex justify-between text-sm">
            <Link href="/forgot-password" className="text-primary hover:underline">
              Forgot password?
            </Link>
            <Link href="/register" className="text-primary hover:underline">
              Create an account
            </Link>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
