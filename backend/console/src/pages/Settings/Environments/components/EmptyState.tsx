import { useTranslation } from "react-i18next";
import { EmptyState as PageEmptyState } from "@/components/PageState";

interface EmptyStateProps {
  className?: string;
}

/** 复用全局统一 EmptyState，避免局部重复实现。 */
export function EmptyState({ className }: EmptyStateProps) {
  const { t } = useTranslation();
  return <PageEmptyState message={t("environments.noVariables")} className={className} />;
}
