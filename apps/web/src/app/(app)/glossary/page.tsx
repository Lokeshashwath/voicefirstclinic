"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Plus, Trash2 } from "lucide-react";
import { useState } from "react";

import { Field } from "@/components/form/field";
import { LanguageOptions } from "@/components/language-options";
import { ErrorState, PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, errorMessage, unwrap, type Schemas } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";
import { type LanguageCode, languageName } from "@/lib/languages";

type Entry = Schemas["GlossaryOut"];
type Category = Schemas["GlossaryIn"]["category"];
const CATEGORIES: { value: NonNullable<Category>; label: string }[] = [
  { value: "phrase", label: "Phrase" },
  { value: "anatomy", label: "Anatomy" },
  { value: "procedure", label: "Procedure" },
  { value: "unit", label: "Unit" },
  { value: "drug", label: "Medicine" },
  { value: "other", label: "Other" },
];

/** The organization's translation glossary: anyone who translates proposes, an administrator approves. */
export default function GlossaryPage() {
  const { can, user } = useAuth();
  const admin = can("org:manage");
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["glossary"], queryFn: () => unwrap(api.GET("/api/v1/translation/glossary")) });
  const [term, setTerm] = useState("");
  const [translation, setTranslation] = useState("");
  const [source, setSource] = useState<LanguageCode>("en");
  const [target, setTarget] = useState<LanguageCode>("kn");
  const [category, setCategory] = useState<NonNullable<Category>>("phrase");
  const done = () => void qc.invalidateQueries({ queryKey: ["glossary"] });
  const propose = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/translation/glossary", {
          body: { term, preferred_translation: translation, source_language: source, target_language: target, category },
        }),
      ),
    onSuccess: () => { setTerm(""); setTranslation(""); done(); },
  });
  const approve = useMutation({
    mutationFn: (id: string) => unwrap(api.POST("/api/v1/translation/glossary/{entry_id}/approve", { params: { path: { entry_id: id } } })),
    onSuccess: done,
  });
  const remove = useMutation({
    mutationFn: (id: string) => unwrap(api.DELETE("/api/v1/translation/glossary/{entry_id}", { params: { path: { entry_id: id } } })),
    onSuccess: done,
  });
  const mayRemove = (e: Entry) => admin || (e.status === "proposed" && e.proposed_by === user?.id);

  return (
    <div className="grid max-w-5xl gap-4">
      <PageHeader
        title="Translation glossary"
        description="Preferred translations for your clinic. Approved terms are used in every live translation in their language direction; medicine names always keep their original spelling."
      />
      <Card>
        <CardHeader>
          <CardTitle>Propose a term</CardTitle>
          <CardDescription>{admin ? "Terms you add are proposed; approve them below to use them." : "An administrator approves a term before it is used."}</CardDescription>
        </CardHeader>
        <CardContent>
          <form
            className="grid gap-3 sm:grid-cols-2"
            onSubmit={(e) => { e.preventDefault(); propose.mutate(); }}
          >
            <Field id="g-source" label="From">
              <NativeSelect id="g-source" value={source} onChange={(e) => setSource(e.target.value as LanguageCode)}>
                <LanguageOptions native={false} />
              </NativeSelect>
            </Field>
            <Field id="g-target" label="To">
              <NativeSelect id="g-target" value={target} onChange={(e) => setTarget(e.target.value as LanguageCode)}>
                <LanguageOptions />
              </NativeSelect>
            </Field>
            <Field id="g-term" label="Term">
              <Input id="g-term" value={term} maxLength={200} onChange={(e) => setTerm(e.target.value)} required minLength={2} />
            </Field>
            <Field id="g-translation" label="Preferred translation">
              <Input id="g-translation" value={translation} maxLength={300} onChange={(e) => setTranslation(e.target.value)} required />
            </Field>
            <Field id="g-category" label="Category">
              <NativeSelect id="g-category" value={category} onChange={(e) => setCategory(e.target.value as NonNullable<Category>)}>
                {CATEGORIES.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
              </NativeSelect>
            </Field>
            <div className="flex items-end">
              <Button type="submit" disabled={propose.isPending || source === target}>
                <Plus aria-hidden="true" /> Propose
              </Button>
            </div>
            {source === target ? <p className="text-sm text-destructive sm:col-span-2">Choose two different languages.</p> : null}
            {propose.isError ? <p role="alert" className="text-sm text-destructive sm:col-span-2">{errorMessage(propose.error)}</p> : null}
          </form>
        </CardContent>
      </Card>
      <Card>
        <CardContent>
          {q.isPending ? <Skeleton className="h-24" /> : q.isError ? (
            <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />
          ) : q.data.length === 0 ? (
            <p className="text-sm text-muted-foreground">No terms yet.</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Term</TableHead>
                  <TableHead>Translation</TableHead>
                  <TableHead>Languages</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead><span className="sr-only">Actions</span></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {q.data.map((e) => (
                  <TableRow key={e.id}>
                    <TableCell className="font-medium">{e.term}</TableCell>
                    <TableCell lang={e.target_language}>{e.preferred_translation}</TableCell>
                    <TableCell className="text-muted-foreground">{languageName(e.source_language)} → {languageName(e.target_language)}</TableCell>
                    <TableCell>
                      <Badge variant={e.status === "approved" ? "default" : "outline"}>{e.status === "approved" ? "Approved" : "Proposed"}</Badge>
                    </TableCell>
                    <TableCell className="flex justify-end gap-1">
                      {admin && e.status === "proposed" ? (
                        <Button size="sm" variant="outline" onClick={() => approve.mutate(e.id)} disabled={approve.isPending}>
                          <Check aria-hidden="true" /> Approve
                        </Button>
                      ) : null}
                      {mayRemove(e) ? (
                        <Button size="sm" variant="ghost" aria-label={`Delete ${e.term}`} onClick={() => remove.mutate(e.id)} disabled={remove.isPending}>
                          <Trash2 aria-hidden="true" />
                        </Button>
                      ) : null}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          {approve.isError || remove.isError ? (
            <p role="alert" className="mt-2 text-sm text-destructive">{errorMessage(approve.error ?? remove.error)}</p>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
