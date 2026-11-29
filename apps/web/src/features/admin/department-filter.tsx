"use client";

import { useQuery } from "@tanstack/react-query";

import { NativeSelect } from "@/components/ui/native-select";
import { api, unwrap } from "@/lib/api/client";

/** "All departments" or one department. Renders nothing when the organization has none (or no plan access). */
export function DepartmentFilter({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  const q = useQuery({
    queryKey: ["departments"],
    queryFn: () => unwrap(api.GET("/api/v1/departments")),
    retry: false,
  });
  if (!q.data?.length) return null;
  return (
    <div className="flex items-center gap-2 text-sm">
      <label htmlFor="department-filter" className="text-muted-foreground">Department</label>
      <NativeSelect id="department-filter" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">All departments</option>
        {q.data.map((d) => (
          <option key={d.id} value={d.id}>{d.name}</option>
        ))}
      </NativeSelect>
    </div>
  );
}
