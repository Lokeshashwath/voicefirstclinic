"use client";

import { useQuery } from "@tanstack/react-query";
import { CloudOff, CloudUpload, RefreshCw } from "lucide-react";
import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { api, unwrap } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-provider";

import { when } from "./labels";

type DocType = "clinical_note" | "prescription" | "discharge_summary";

/**
 * EHR sync state of one approved document: "Synced to <EHR> · <time>", "Queued" or "Failed: action needed".
 * Renders nothing in standalone mode or when no sync was ever queued.
 */
export function SyncBadge({ resourceType, resourceId }: { resourceType: DocType; resourceId: string }) {
  const { user, can } = useAuth();
  const mode = user?.organization?.operating_mode;
  const enabled = mode === "integrated" || mode === "hybrid";
  const q = useQuery({
    queryKey: ["sync-status", resourceType, resourceId],
    queryFn: () => unwrap(api.GET("/api/v1/integrations/sync-status", {
      params: { query: { resource_type: resourceType, resource_id: resourceId } },
    })),
    enabled,
    refetchInterval: (query) =>
      query.state.data?.jobs.some((j) => ["pending", "in_progress", "failed_retryable"].includes(j.status)) ? 5000 : false,
  });
  if (!enabled || !q.data || q.data.jobs.length === 0) return null;
  const manage = can("integration:manage");
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5" data-testid="sync-badge">
      {q.data.jobs.map((j) => {
        const label =
          j.status === "succeeded" ? `Synced to ${j.connection_name} · ${when(j.completed_at)}`
          : j.status === "failed_permanent" ? `${j.connection_name}: failed, action needed`
          : j.status === "cancelled" ? `${j.connection_name}: cancelled`
          : j.status === "failed_retryable" ? `${j.connection_name}: queued, retrying`
          : `${j.connection_name}: queued`;
        const Icon = j.status === "succeeded" ? CloudUpload : j.status === "failed_permanent" ? CloudOff : RefreshCw;
        const badge = (
          <Badge
            variant={j.status === "succeeded" ? "secondary" : j.status === "failed_permanent" ? "destructive" : "outline"}
            title={j.last_error_message ?? undefined}
          >
            <Icon className="size-3" aria-hidden="true" /> {label}
          </Badge>
        );
        return manage ? <Link key={j.id} href={`/integrations?job=${j.id}`}>{badge}</Link> : <span key={j.id}>{badge}</span>;
      })}
    </span>
  );
}
