import { useMemo, useState } from "react";
import { SKILL_TAG_FILTER_PREFIX } from "@/constants/skill";

interface Filterable {
  name: string;
  description?: string;
  tags?: string[];
}

export function useSkillFilter<T extends Filterable>(skills: T[]) {
  const safeSkills = Array.isArray(skills) ? skills : [];
  const [searchQuery, setSearchQuery] = useState("");
  const [searchTags, setSearchTags] = useState<string[]>([]);

  const allTags = useMemo(
    () => Array.from(new Set(safeSkills.flatMap((s) => s.tags || []))).sort(),
    [safeSkills],
  );

  const selectedTags = useMemo(
    () =>
      searchTags
        .filter((t) => t.startsWith(SKILL_TAG_FILTER_PREFIX))
        .map((t) => t.slice(SKILL_TAG_FILTER_PREFIX.length)),
    [searchTags],
  );

  const filteredSkills = useMemo(() => {
    const q = searchQuery.toLowerCase();
    return safeSkills.filter((skill) => {
      const matchesText =
        !q ||
        skill.name.toLowerCase().includes(q) ||
        (skill.description || "").toLowerCase().includes(q);
      const matchesTag =
        selectedTags.length === 0 ||
        selectedTags.some((tag) => skill.tags?.includes(tag));
      return matchesText && matchesTag;
    });
  }, [safeSkills, searchQuery, selectedTags]);

  return {
    searchQuery,
    setSearchQuery,
    searchTags,
    setSearchTags,
    allTags,
    filteredSkills,
  };
}
