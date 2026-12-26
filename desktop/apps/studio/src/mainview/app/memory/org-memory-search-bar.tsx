import { useState } from "react";
import { useT } from "@stores/ui-lang";
import type { OrgMemorySearchParams } from "./org-memory-view";

export function OrgMemorySearchBar({
  onSearch,
}: {
  onSearch: (params: OrgMemorySearchParams) => void;
}) {
  const t = useT();
  const [query, setQuery] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [projectId, setProjectId] = useState("");
  const [timeRangeDays, setTimeRangeDays] = useState(30);

  const handleSearch = () => {
    onSearch({
      query: query || undefined,
      departmentId: departmentId || undefined,
      projectId: projectId || undefined,
      timeRangeDays,
    });
  };

  return (
    <div className="space-y-2 rounded-lg border p-3">
      <div className="flex gap-2">
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t("memory.orgSearch.query")}
          className="h-8 flex-1 rounded border bg-transparent px-2 text-xs"
        />
        <button onClick={handleSearch} className="h-8 rounded border px-3 text-xs hover:bg-muted">
          {t("memory.orgSearch.search")}
        </button>
      </div>
      <div className="flex gap-2">
        <input
          value={departmentId}
          onChange={(e) => setDepartmentId(e.target.value)}
          placeholder={t("memory.orgSearch.department")}
          className="h-8 flex-1 rounded border bg-transparent px-2 text-xs"
        />
        <input
          value={projectId}
          onChange={(e) => setProjectId(e.target.value)}
          placeholder={t("memory.orgSearch.project")}
          className="h-8 flex-1 rounded border bg-transparent px-2 text-xs"
        />
        <input
          type="number"
          value={timeRangeDays}
          onChange={(e) => setTimeRangeDays(Number(e.target.value) || 30)}
          className="h-8 w-20 rounded border bg-transparent px-2 text-xs"
        />
      </div>
    </div>
  );
}
