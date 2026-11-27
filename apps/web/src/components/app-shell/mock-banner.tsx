"use client";

import { useQuery } from "@tanstack/react-query";
import { FlaskConical } from "lucide-react";

import { api, unwrap } from "@/lib/api/client";

/** Always visible while any AI capability runs on a development-only mock provider. */
export function MockBanner({ notice }: { notice: string | null | undefined }) {
  if (!notice) return null;
  return (
    <div
      role="status"
      className="flex items-center justify-center gap-2 border-b border-warning/40 bg-warning/15 px-4 py-1.5 text-sm font-medium text-foreground"
    >
      <FlaskConical className="size-4 text-warning" aria-hidden="true" />
      {notice}
    </div>
  );
}

export function useAiCapabilities() {
  return useQuery({
    queryKey: ["ai-capabilities"],
    queryFn: () => unwrap(api.GET("/api/v1/ai/capabilities")),
    staleTime: 5 * 60_000,
  });
}

export function MockBannerContainer() {
  const { data } = useAiCapabilities();
  return <MockBanner notice={data?.mock_notice} />;
}
