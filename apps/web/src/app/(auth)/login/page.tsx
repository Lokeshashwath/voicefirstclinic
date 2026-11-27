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
  const { login } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const [unverified, setUnverified] = useState(false);
  const [resent, setResent] = useState(false);
  const form = useForm<Values>({ resolver: zodResolver(loginSchema), defaultValues: { email: "", password: "" } });
  const { errors, isSubmitting } = form.formState;

  async function onSubmit(values: Values) {
    setError(null);
    setUnverified(false);
    try {
      await login(values.email, values.password);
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
