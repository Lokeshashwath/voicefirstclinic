import type * as React from "react";

import { cn } from "@/lib/utils";

/** A keyboard key, e.g. <Kbd>L</Kbd>. Hidden from screen readers: buttons carry aria-keyshortcuts instead. */
export function Kbd({ className, ...props }: React.ComponentProps<"kbd">) {
  return (
    <kbd
      aria-hidden="true"
      className={cn(
        "ml-1 hidden h-5 min-w-5 items-center justify-center rounded border border-border bg-muted px-1 sm:inline-flex",
        "font-mono text-[10px] font-medium text-muted-foreground",
        className,
      )}
      {...props}
    />
  );
}
