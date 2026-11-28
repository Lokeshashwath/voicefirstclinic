"use client";

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorMessage, setStepUpHandler, unwrap } from "@/lib/api/client";

/**
 * When an approve/sign request needs a fresh second factor, the API client calls the handler registered here:
 * this dialog asks for a code, confirms it with /auth/step-up, and the original request is retried once.
 */
export function StepUpProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef<((ok: boolean) => void) | null>(null);

  useEffect(() => {
    setStepUpHandler(
      () =>
        new Promise<boolean>((resolve) => {
          pending.current = resolve;
          setCode("");
          setError(null);
          setOpen(true);
        }),
    );
    return () => setStepUpHandler(null);
  }, []);

  function finish(ok: boolean) {
    pending.current?.(ok);
    pending.current = null;
    setOpen(false);
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await unwrap(api.POST("/api/v1/auth/step-up", { body: { code: code.trim() } }));
      finish(true);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {children}
      <Dialog open={open} onOpenChange={(o) => { if (!o) finish(false); }}>
        <DialogContent>
          <form onSubmit={submit} className="grid gap-3">
            <DialogHeader>
              <DialogTitle>Confirm it is you</DialogTitle>
              <DialogDescription>
                Approving or signing needs a code from your authenticator app. It stays valid for a few minutes.
              </DialogDescription>
            </DialogHeader>
            {error ? <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert> : null}
            <div className="grid gap-1">
              <Label htmlFor="step-up-code">Code</Label>
              <Input id="step-up-code" autoComplete="one-time-code" autoFocus value={code} maxLength={20}
                onChange={(e) => setCode(e.target.value)} />
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => finish(false)}>Cancel</Button>
              <Button type="submit" disabled={busy || code.trim().length < 6}>{busy ? "Checking…" : "Confirm"}</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
