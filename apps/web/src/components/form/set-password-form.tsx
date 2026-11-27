"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useState } from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";

import { describedBy, Field } from "@/components/form/field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { errorMessage } from "@/lib/api/client";
import { newPasswordSchema, PASSWORD_MIN } from "@/lib/validation";

type Values = z.infer<typeof newPasswordSchema>;

interface Props {
  token: string | null;
  submitLabel: string;
  onSubmit: (token: string, password: string) => Promise<string>;
}

/** Shared by reset-password and accept-invite: token from the emailed link + new password. */
export function SetPasswordForm({ token, submitLabel, onSubmit }: Props) {
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const form = useForm<Values>({ resolver: zodResolver(newPasswordSchema), defaultValues: { password: "", confirm: "" } });
  const { errors, isSubmitting } = form.formState;

  if (!token) {
    return (
      <Alert variant="destructive">
        <AlertDescription>This link is incomplete. Request a new one.</AlertDescription>
      </Alert>
    );
  }
  if (done) {
    return (
      <div className="grid gap-3 text-center" role="status">
        <p>{done}</p>
        <Link href="/login" className="text-sm text-primary hover:underline">
          Go to sign in
        </Link>
      </div>
    );
  }

  async function submit(values: Values) {
    setError(null);
    try {
      setDone(await onSubmit(token as string, values.password));
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  return (
    <form onSubmit={form.handleSubmit(submit)} className="grid gap-4" noValidate>
      {error ? (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
      <Field id="password" label="New password" error={errors.password?.message}
        hint={`At least ${PASSWORD_MIN} characters.`}>
        <Input id="password" type="password" autoComplete="new-password" aria-invalid={!!errors.password}
          aria-describedby={describedBy("password", errors.password?.message)} {...form.register("password")} />
      </Field>
      <Field id="confirm" label="Confirm password" error={errors.confirm?.message}>
        <Input id="confirm" type="password" autoComplete="new-password" aria-invalid={!!errors.confirm}
          aria-describedby={describedBy("confirm", errors.confirm?.message)} {...form.register("confirm")} />
      </Field>
      <Button type="submit" size="lg" disabled={isSubmitting}>
        {isSubmitting ? "Saving…" : submitLabel}
      </Button>
    </form>
  );
}
