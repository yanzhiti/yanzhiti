import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon, PencilIcon, PlusIcon, Trash2Icon, XIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Textarea } from "@ui/textarea";
import { useT } from "@stores/ui-lang";
import { SettingsSection } from "./setting-ui";
import type { AgentPersona } from "../../../bun/agent-personas";

/**
 * 角色设定设置区（对齐 WORKBUDDY）：用户可选择 / 新建 / 编辑 Agent 角色，
 * 启用的角色指令会注入系统提示。内置预设只读，自定义角色可增删改。
 */
export function PersonaSection() {
  const t = useT();
  const queryClient = useQueryClient();

  const personasQuery = useQuery({
    queryKey: ["agent-personas"],
    queryFn: () => rpcClient.getAgentPersonas(undefined),
  });
  const personas = personasQuery.data?.personas ?? [];
  const activeId = personasQuery.data?.activeId ?? "";

  const [editingId, setEditingId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ name: "", description: "", instructions: "" });

  const activateMutation = useMutation({
    mutationFn: (id: string) => rpcClient.setActivePersona({ id }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-personas"] }),
  });
  const savePersonasMutation = useMutation({
    mutationFn: (list: AgentPersona[]) => rpcClient.setAgentPersonas({ personas: list }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["agent-personas"] });
      setEditingId(null);
      setCreating(false);
    },
  });

  const isBuiltIn = (p: AgentPersona) => !!p.builtIn || p.id.startsWith("builtin-");

  const startEdit = (p: AgentPersona) => {
    setEditingId(p.id);
    setCreating(false);
    setForm({ name: p.name, description: p.description, instructions: p.instructions });
  };
  const startCreate = () => {
    setCreating(true);
    setEditingId(null);
    setForm({ name: "", description: "", instructions: "" });
  };
  const cancelEdit = () => {
    setEditingId(null);
    setCreating(false);
  };

  const saveEdit = () => {
    const name = form.name.trim();
    if (!name) return;
    const updated = personas.map((p) =>
      p.id === editingId
        ? {
            ...p,
            name,
            description: form.description.trim(),
            instructions: form.instructions.trim(),
          }
        : p,
    );
    savePersonasMutation.mutate(updated);
  };
  const saveCreate = () => {
    const name = form.name.trim();
    if (!name) return;
    const newPersona: AgentPersona = {
      id: `user-${Date.now()}`,
      name,
      description: form.description.trim(),
      instructions: form.instructions.trim(),
    };
    savePersonasMutation.mutate([...personas, newPersona]);
  };
  const deletePersona = (p: AgentPersona) => {
    if (!confirm(t("settings.agentCaps.persona.deleteConfirm"))) return;
    const updated = personas.filter((x) => x.id !== p.id);
    savePersonasMutation.mutate(updated);
    if (activeId === p.id) activateMutation.mutate("");
  };

  const showForm = creating || editingId !== null;

  return (
    <SettingsSection
      title={t("settings.agentCaps.persona.title")}
      description={t("settings.agentCaps.persona.desc")}
    >
      {/* 不启用：用默认衍智体身份 */}
      <label className="flex cursor-pointer items-center gap-3 border-b px-4 py-3 hover:bg-muted/40">
        <input
          type="radio"
          className="size-4 accent-primary"
          checked={activeId === ""}
          onChange={() => activateMutation.mutate("")}
        />
        <div className="min-w-0 flex-1">
          <div className="text-sm font-medium">{t("settings.agentCaps.persona.none")}</div>
          <div className="text-xs text-muted-foreground">
            {t("settings.agentCaps.persona.noneHint")}
          </div>
        </div>
      </label>

      {personas.map((p) => {
        const builtIn = isBuiltIn(p);
        const isEditing = editingId === p.id;
        return (
          <div key={p.id}>
            <label className="flex cursor-pointer items-center gap-3 border-b px-4 py-3 hover:bg-muted/40">
              <input
                type="radio"
                className="size-4 accent-primary"
                checked={activeId === p.id}
                onChange={() => activateMutation.mutate(p.id)}
              />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-medium">{p.name}</span>
                  <span
                    className={
                      builtIn
                        ? "rounded bg-muted px-1 text-[10px] text-muted-foreground"
                        : "rounded bg-info-emphasis/10 px-1 text-[10px] text-info-intense dark:text-info-strong"
                    }
                  >
                    {t(
                      builtIn
                        ? "settings.agentCaps.persona.builtin"
                        : "settings.agentCaps.persona.custom",
                    )}
                  </span>
                </div>
                <div className="text-xs text-muted-foreground">{p.description}</div>
              </div>
              {!builtIn && (
                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
                    title={t("settings.agentCaps.persona.edit")}
                    onClick={(e) => {
                      e.preventDefault();
                      startEdit(p);
                    }}
                  >
                    <PencilIcon className="size-3.5" />
                  </button>
                  <button
                    type="button"
                    className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-error-emphasis"
                    title={t("settings.agentCaps.persona.delete")}
                    onClick={(e) => {
                      e.preventDefault();
                      deletePersona(p);
                    }}
                  >
                    <Trash2Icon className="size-3.5" />
                  </button>
                </div>
              )}
            </label>
            {isEditing && (
              <PersonaForm
                form={form}
                setForm={setForm}
                onSave={saveEdit}
                onCancel={cancelEdit}
                saving={savePersonasMutation.isPending}
                t={t}
              />
            )}
          </div>
        );
      })}

      {showForm && creating && (
        <PersonaForm
          form={form}
          setForm={setForm}
          onSave={saveCreate}
          onCancel={cancelEdit}
          saving={savePersonasMutation.isPending}
          t={t}
        />
      )}

      {!showForm && (
        <div className="px-4 py-3">
          <Button variant="outline" size="sm" onClick={startCreate}>
            <PlusIcon className="mr-1 size-3.5" />
            {t("settings.agentCaps.persona.new")}
          </Button>
        </div>
      )}
    </SettingsSection>
  );
}

function PersonaForm({
  form,
  setForm,
  onSave,
  onCancel,
  saving,
  t,
}: {
  form: { name: string; description: string; instructions: string };
  setForm: (f: { name: string; description: string; instructions: string }) => void;
  onSave: () => void;
  onCancel: () => void;
  saving: boolean;
  t: (key: string) => string;
}) {
  return (
    <div className="flex flex-col gap-3 border-b bg-muted/30 px-4 py-4">
      <div>
        <label className="mb-1 block text-xs font-medium text-muted-foreground">
          {t("settings.agentCaps.persona.name")}
        </label>
        <Input
          className="h-8"
          value={form.name}
          onChange={(e) => setForm({ ...form, name: e.target.value })}
          placeholder={t("settings.agentCaps.persona.namePlaceholder")}
        />
      </div>
      <div>
        <label className="mb-1 block text-xs font-medium text-muted-foreground">
          {t("settings.agentCaps.persona.description")}
        </label>
        <Input
          className="h-8"
          value={form.description}
          onChange={(e) => setForm({ ...form, description: e.target.value })}
          placeholder={t("settings.agentCaps.persona.descriptionPlaceholder")}
        />
      </div>
      <div>
        <label className="mb-1 block text-xs font-medium text-muted-foreground">
          {t("settings.agentCaps.persona.instructions")}
        </label>
        <p className="mb-1.5 text-[11px] text-muted-foreground">
          {t("settings.agentCaps.persona.instructionsHint")}
        </p>
        <Textarea
          className="min-h-[80px] resize-y text-xs"
          rows={4}
          value={form.instructions}
          onChange={(e) => setForm({ ...form, instructions: e.target.value })}
          placeholder={t("settings.agentCaps.persona.instructionsPlaceholder")}
        />
      </div>
      <div className="flex items-center gap-2">
        <Button variant="default" size="sm" disabled={saving || !form.name.trim()} onClick={onSave}>
          {saving ? <CheckIcon className="mr-1 size-3.5 animate-spin" /> : null}
          {t("settings.agentCaps.persona.save")}
        </Button>
        <Button variant="ghost" size="sm" onClick={onCancel}>
          <XIcon className="mr-1 size-3.5" />
          {t("settings.agentCaps.persona.cancel")}
        </Button>
      </div>
    </div>
  );
}
