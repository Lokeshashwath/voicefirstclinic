import { Stethoscope } from "lucide-react";
import type { ReactNode } from "react";

export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-muted px-4 py-10">
      <div className="w-full max-w-md">
        <div className="mb-6 flex items-center justify-center gap-2 text-primary">
          <Stethoscope className="size-6" aria-hidden="true" />
          <span className="text-lg font-semibold tracking-tight text-foreground">AI Clinical Copilot</span>
        </div>
        {children}
        <p className="mt-6 text-center text-xs text-muted-foreground">
          AI output is a draft for clinician review. Use synthetic data only outside production.
        </p>
      </div>
    </main>
  );
}
