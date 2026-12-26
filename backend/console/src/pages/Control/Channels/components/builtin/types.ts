import type { FormInstance } from "@/components/ui";

export interface ProviderFieldsProps {
  form: FormInstance<Record<string, unknown>>;
  defaultMediaDir: string;
}
