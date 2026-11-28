"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PenLine, Upload } from "lucide-react";
import { useEffect, useState } from "react";

import { Field } from "@/components/form/field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api, ApiError, authorizedFetch, errorMessage, unwrap } from "@/lib/api/client";

/** The signed-in doctor's registration number and signature: both are needed to sign prescriptions. */
export function DoctorProfileCard() {
  const qc = useQueryClient();
  const profile = useQuery({
    queryKey: ["doctor-profile"],
    queryFn: () => unwrap(api.GET("/api/v1/users/me/doctor-profile")),
    retry: false,
  });
  const [registration, setRegistration] = useState("");
  const [preview, setPreview] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (!profile.data?.has_signature) return;
    let url: string | null = null;
    void authorizedFetch("/api/v1/users/me/signature").then(async (res) => {
      if (res.ok) {
        url = URL.createObjectURL(await res.blob());
        setPreview(url);
      }
    });
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [profile.data?.has_signature]);

  const save = useMutation({
    mutationFn: () => unwrap(api.PUT("/api/v1/users/me/doctor-profile", { body: { registration_number: registration } })),
    onSuccess: (p) => { qc.setQueryData(["doctor-profile"], p); setSaved(true); setError(null); },
    onError: (e) => setError(errorMessage(e)),
  });
  const upload = useMutation({
    mutationFn: async (file: File) => {
      const form = new FormData();
      form.append("file", file);
      const res = await authorizedFetch("/api/v1/users/me/signature", { method: "PUT", body: form });
      if (!res.ok) throw new ApiError(await res.json());
      return res.json();
    },
    onSuccess: (p) => { qc.setQueryData(["doctor-profile"], p); void qc.invalidateQueries({ queryKey: ["prescription"] }); setError(null); },
    onError: (e) => setError(errorMessage(e)),
  });

  if (profile.isError) return null; // not a doctor
  const current = profile.data?.registration_number ?? "";

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2"><PenLine className="size-5 text-primary" aria-hidden="true" /> Prescribing</CardTitle>
        <CardDescription>Your registration number and signature are printed on prescriptions you sign. Both are required to sign.</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4 sm:grid-cols-2">
        <form className="grid gap-2" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <Field id="registration-number" label="Medical registration number" hint={current ? `Current: ${current}` : "Not set"}>
            <Input id="registration-number" value={registration} onChange={(e) => { setRegistration(e.target.value); setSaved(false); }}
              placeholder={current || "e.g. KMC 12345"} maxLength={64} />
          </Field>
          <Button type="submit" size="sm" className="w-fit" disabled={registration.trim().length < 3 || save.isPending}>
            Save registration number
          </Button>
          {saved ? <p className="text-xs text-primary" role="status">Saved.</p> : null}
        </form>
        <div className="grid content-start gap-2">
          <span className="text-sm font-medium">Signature</span>
          {preview ? (
            // eslint-disable-next-line @next/next/no-img-element -- a private blob URL; next/image cannot optimize it
            <img src={preview} alt="Your signature" className="h-16 w-fit rounded border bg-white object-contain p-1" />
          ) : <p className="text-xs text-muted-foreground">No signature uploaded yet.</p>}
          <label className="inline-flex w-fit cursor-pointer items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-sm hover:bg-muted">
            <Upload className="size-4" aria-hidden="true" /> Upload signature (PNG or JPEG)
            <input type="file" accept="image/png,image/jpeg" className="sr-only" aria-label="Signature image"
              onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f); e.target.value = ""; }} />
          </label>
          <p className="text-xs text-muted-foreground">Stored encrypted. Only printed on prescriptions you sign.</p>
        </div>
        {error ? <Alert variant="destructive" className="sm:col-span-2"><AlertDescription>{error}</AlertDescription></Alert> : null}
      </CardContent>
    </Card>
  );
}
