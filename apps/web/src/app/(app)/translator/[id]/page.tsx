"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";

import { LiveSession } from "@/features/translator/live-session";
import { ConversationPatientLink } from "@/features/translator/patient-conversations";

export default function TranslatorSessionPage() {
  const { id } = useParams<{ id: string }>();
  return (
    <div className="mx-auto grid max-w-5xl gap-3">
      <div className="flex items-center gap-2">
        <Link href="/translator" className="inline-flex items-center gap-1 text-sm text-primary hover:underline">
          <ArrowLeft className="size-4" aria-hidden="true" /> All conversations
        </Link>
        <h1 className="ml-2 text-lg font-semibold">Live translation</h1>
        <ConversationPatientLink sessionId={id} />
      </div>
      <LiveSession sessionId={id} />
    </div>
  );
}
