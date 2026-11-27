"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { SetPasswordForm } from "@/components/form/set-password-form";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api, unwrap } from "@/lib/api/client";

function InviteForm() {
  const token = useSearchParams().get("token");
  return (
    <SetPasswordForm
      token={token}
      submitLabel="Activate account"
      onSubmit={async (t, password) =>
        (await unwrap(api.POST("/api/v1/auth/accept-invite", { body: { token: t, password } }))).message
      }
    />
  );
}

export default function AcceptInvitePage() {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">Join your team</CardTitle>
        <CardDescription>Set a password to activate your invitation.</CardDescription>
      </CardHeader>
      <CardContent>
        <Suspense fallback={<CardDescription>Loading…</CardDescription>}>
          <InviteForm />
        </Suspense>
      </CardContent>
    </Card>
  );
}
