"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { Search, UserPlus } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { ErrorState, PageHeader } from "@/components/page-header";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EhrSearchPanel } from "@/features/integrations/staged";
import { ageSex, LANGUAGE_LABEL } from "@/features/patients/mapping";
import { api, errorMessage, unwrap } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";

/** Remounted (via key) whenever the URL query changes, so its input always starts from the URL. */
function SearchForm({ initial, onSearch }: { initial: string; onSearch: (q: string) => void }) {
  const [input, setInput] = useState(initial);
  return (
    <form
      role="search"
      className="mb-4 flex max-w-xl gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        onSearch(input.trim());
      }}
    >
      <label htmlFor="patient-search" className="sr-only">
        Search by name, MRN or phone
      </label>
      <Input id="patient-search" value={input} onChange={(e) => setInput(e.target.value)}
        placeholder="Name, MRN (P000123) or phone" />
      <Button type="submit" variant="outline">
        <Search aria-hidden="true" /> Search
      </Button>
    </form>
  );
}

function PatientList() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const q = params.get("q") ?? "";

  const query = useInfiniteQuery({
    queryKey: ["patients", q],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/patients", {
          params: { query: { q: q || undefined, limit: 25, cursor: pageParam ?? undefined } },
        }),
      ),
    getNextPageParam: (last) => last.next_cursor,
  });
  const items = query.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <>
      <SearchForm
        key={q}
        initial={q}
        onSearch={(next) => router.replace(next ? `${pathname}?q=${encodeURIComponent(next)}` : pathname)}
      />

      {query.isError ? (
        <ErrorState message={errorMessage(query.error)} onRetry={() => void query.refetch()} />
      ) : (
        <Card className="py-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Patient</TableHead>
                <TableHead>MRN</TableHead>
                <TableHead>Age · Sex</TableHead>
                <TableHead>Phone</TableHead>
                <TableHead>Language</TableHead>
                <TableHead>Registered</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {query.isPending
                ? Array.from({ length: 5 }, (_, i) => (
                    <TableRow key={i}>
                      <TableCell colSpan={6}>
                        <Skeleton className="h-5" />
                      </TableCell>
                    </TableRow>
                  ))
                : items.map((p) => (
                    <TableRow key={p.id}>
                      <TableCell>
                        <Link href={`/patients/${p.id}`} className="font-medium text-primary hover:underline">
                          {p.full_name}
                        </Link>
                      </TableCell>
                      <TableCell className="font-mono text-xs">{p.mrn}</TableCell>
                      <TableCell>{ageSex(p)}</TableCell>
                      <TableCell>{p.phone_last4 ? `…${p.phone_last4}` : "—"}</TableCell>
                      <TableCell>{LANGUAGE_LABEL[p.preferred_language] ?? p.preferred_language}</TableCell>
                      <TableCell>{new Date(p.created_at).toLocaleDateString("en-IN")}</TableCell>
                    </TableRow>
                  ))}
              {!query.isPending && items.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={6} className="py-10 text-center text-muted-foreground">
                    {q ? `No patients match "${q}".` : "No patients yet. Register your first patient."}
                  </TableCell>
                </TableRow>
              ) : null}
            </TableBody>
          </Table>
        </Card>
      )}
      <EhrSearchPanel q={q} />
      {query.hasNextPage ? (
        <div className="mt-3 flex justify-center">
          <Button variant="outline" onClick={() => void query.fetchNextPage()} disabled={query.isFetchingNextPage}>
            {query.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        </div>
      ) : null}
    </>
  );
}

export default function PatientsPage() {
  const { can } = useAuth();
  return (
    <>
      <PageHeader
        title="Patients"
        description="Every view of a patient record is logged in the audit trail."
        actions={
          can("patient:write") ? (
            <Link href="/patients/new" className={buttonVariants()}>
              <UserPlus aria-hidden="true" /> New patient
            </Link>
          ) : null
        }
      />
      <Suspense fallback={<Skeleton className="h-64" />}>
        <PatientList />
      </Suspense>
    </>
  );
}
