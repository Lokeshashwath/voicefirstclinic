"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { SetPasswordForm } from "@/components/form/set-password-form";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api, unwrap } from "@/lib/api/client";

function ResetForm() {
  const token = useSearchParams().get("token");
  return (
    <SetPasswordForm
      token={token}
      submitLabel="Update password"
      onSubmit={async (t, password) =>
        (await unwrap(api.POST("/api/v1/auth/reset-password", { body: { token: t, new_password: password } })))
          .message
      }
    />
  );
}

export default function ResetPasswordPage() {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">Choose a new password</CardTitle>
        <CardDescription>You will be signed out on all devices.</CardDescription>
      </CardHeader>
      <CardContent>
        <Suspense fallback={<CardDescription>Loading…</CardDescription>}>
          <ResetForm />
        </Suspense>
      </CardContent>
    </Card>
  );
}
