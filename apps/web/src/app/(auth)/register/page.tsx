"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { MailCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";

import { describedBy, Field } from "@/components/form/field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api, errorMessage, fieldErrors, unwrap } from "@/lib/api/client";
import { PASSWORD_MIN, registerSchema } from "@/lib/validation";
import { languageOptionLabel, LANGUAGES } from "@/lib/languages";

type Values = z.infer<typeof registerSchema>;

export default function RegisterPage() {
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const form = useForm<Values>({
    resolver: zodResolver(registerSchema),
    defaultValues: {
      full_name: "", email: "", password: "", organization_name: "", organization_type: "individual",
      preferred_language: "en", registration_number: "", specialization: "",
    },
  });
  const { errors, isSubmitting } = form.formState;

  async function onSubmit(values: Values) {
    setError(null);
    try {
      await unwrap(api.POST("/api/v1/auth/register", {
        body: {
          ...values,
          registration_number: values.registration_number || null,
          specialization: values.specialization || null,
        },
      }));
      setDone(values.email);
    } catch (err) {
      for (const [field, message] of Object.entries(fieldErrors(err))) {
        form.setError(field as keyof Values, { message });
      }
      setError(errorMessage(err));
    }
  }

  if (done) {
    return (
      <Card>
        <CardHeader className="items-center text-center">
          <MailCheck className="mx-auto size-10 text-primary" aria-hidden="true" />
          <CardTitle className="text-xl">Check your email</CardTitle>
          <CardDescription>
            If <strong>{done}</strong> can be registered, we sent a verification link to it. The link expires in 24
            hours.
          </CardDescription>
        </CardHeader>
        <CardContent className="text-center">
          <Link href="/login" className="text-sm text-primary hover:underline">
            Back to sign in
          </Link>
        </CardContent>
      </Card>
    );
  }

  const reg = (name: keyof Values) => ({
    id: name,
    "aria-invalid": !!errors[name],
    "aria-describedby": describedBy(name, errors[name]?.message),
    ...form.register(name),
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">Create your account</CardTitle>
        <CardDescription>
          Works on its own. No hospital software (EHR) is needed to get started.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={form.handleSubmit(onSubmit)} className="grid gap-4" noValidate>
          {error ? (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          ) : null}
          <Field id="full_name" label="Full name" required error={errors.full_name?.message}>
            <Input autoComplete="name" {...reg("full_name")} />
          </Field>
          <Field id="email" label="Work email" required error={errors.email?.message}>
            <Input type="email" autoComplete="email" {...reg("email")} />
          </Field>
          <Field id="password" label="Password" required error={errors.password?.message}
            hint={`At least ${PASSWORD_MIN} characters. A passphrase is easiest to remember.`}>
            <Input type="password" autoComplete="new-password" {...reg("password")} />
          </Field>
          <Field id="organization_name" label="Clinic or practice name" required
            error={errors.organization_name?.message}>
            <Input autoComplete="organization" {...reg("organization_name")} />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field id="organization_type" label="Type">
              <NativeSelect {...reg("organization_type")}>
                <option value="individual">Individual doctor</option>
                <option value="clinic">Clinic</option>
              </NativeSelect>
            </Field>
            <Field id="preferred_language" label="Your language">
              <NativeSelect {...reg("preferred_language")}>
                {LANGUAGES.map((l) => <option key={l.code} value={l.code}>{languageOptionLabel(l)}</option>)}
              </NativeSelect>
            </Field>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Field id="registration_number" label="Medical registration no." hint="Optional"
              error={errors.registration_number?.message}>
              <Input {...reg("registration_number")} />
            </Field>
            <Field id="specialization" label="Specialization" hint="Optional" error={errors.specialization?.message}>
              <Input {...reg("specialization")} />
            </Field>
          </div>
          <Button type="submit" size="lg" disabled={isSubmitting}>
            {isSubmitting ? "Creating account…" : "Create account"}
          </Button>
          <p className="text-center text-sm">
            Already registered?{" "}
            <Link href="/login" className="text-primary hover:underline">
              Sign in
            </Link>
          </p>
        </form>
      </CardContent>
    </Card>
  );
}
