import { TriangleAlert } from "lucide-react";
import Link from "next/link";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import type { Schemas } from "@/lib/api/client";

interface Props {
  candidates: Schemas["DuplicateCandidate"][];
  likely: boolean;
  children?: React.ReactNode;
}

/** Shown while typing (pre-check) and when the server refuses a likely duplicate (409). */
export function DuplicateWarning({ candidates, likely, children }: Props) {
  if (candidates.length === 0) return null;
  return (
    <Alert className={likely ? "border-warning/60 bg-warning/10" : undefined} data-testid="duplicate-warning">
      <TriangleAlert className="text-warning" aria-hidden="true" />
      <AlertTitle>{likely ? "This patient may already be registered" : "Similar patients found"}</AlertTitle>
      <AlertDescription>
        <p className="mb-2">Check these records before creating a new one.</p>
        <ul className="grid gap-1.5">
          {candidates.map((c) => (
            <li key={c.id} className="flex flex-wrap items-center gap-2">
              <Link href={`/patients/${c.id}`} className="font-medium text-primary hover:underline" target="_blank">
                {c.full_name}
              </Link>
              <span className="text-muted-foreground">
                {c.mrn}
                {c.date_of_birth ? ` · DOB ${c.date_of_birth}` : ""}
                {c.phone_last4 ? ` · phone …${c.phone_last4}` : ""}
              </span>
              <Badge variant="outline">{c.reasons.join(", ") || "similar"}</Badge>
            </li>
          ))}
        </ul>
        {children}
      </AlertDescription>
    </Alert>
  );
}
