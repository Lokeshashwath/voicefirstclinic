"use client";

import { CheckCircle2, XCircle } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api, errorMessage, unwrap } from "@/lib/api/client";

function VerifyEmail() {
  const token = useSearchParams().get("token");
  const [state, setState] = useState<{ ok: boolean; message: string } | null>(null);
  const started = useRef(false);

  useEffect(() => {
    if (started.current || !token) return; // strict mode runs effects twice; tokens are single-use
    started.current = true;
    unwrap(api.POST("/api/v1/auth/verify-email", { body: { token } }))
      .then((r) => setState({ ok: true, message: r.message }))
      .catch((err: unknown) => setState({ ok: false, message: errorMessage(err) }));
  }, [token]);

  if (!token) return <p role="alert">This verification link is incomplete. Request a new one from the sign-in page.</p>;
  if (!state) return <CardDescription>Verifying your email…</CardDescription>;
  return (
    <div className="grid justify-items-center gap-3 text-center" role="status">
      {state.ok ? (
        <CheckCircle2 className="size-10 text-success" aria-hidden="true" />
      ) : (
        <XCircle className="size-10 text-destructive" aria-hidden="true" />
      )}
      <p>{state.message}</p>
      <Link href="/login" className="text-sm text-primary hover:underline">
        Go to sign in
      </Link>
    </div>
  );
}

export default function VerifyEmailPage() {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">Email verification</CardTitle>
      </CardHeader>
      <CardContent>
        <Suspense fallback={<CardDescription>Loading…</CardDescription>}>
          <VerifyEmail />
        </Suspense>
      </CardContent>
    </Card>
  );
}
