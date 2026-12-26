import { useState, useEffect, useMemo, useCallback } from "react";
import { Button, InputNumber } from "@/components/ui";
import type { ModelInfo } from "@/api/types";
import api from "@/api";
import { useTranslation } from "react-i18next";
import { useAppMessage } from "@/hooks/useAppMessage";
import { JsonConfigEditor } from "../JsonConfigEditor.tsx";

interface ModelConfigEditorProps {
  providerId: string;
  model: ModelInfo;
  onSaved: () => void | Promise<void>;
  onClose: () => void;
  isDark: boolean;
}

// ── 常见上下文长度预设 ──
const CONTEXT_PRESETS = [
  { label: "4K", value: 4096 },
  { label: "8K", value: 8192 },
  { label: "16K", value: 16384 },
  { label: "32K", value: 32768 },
  { label: "64K", value: 65536 },
  { label: "128K", value: 131072 },
  { label: "200K", value: 200000 },
];

// ── 常见最大输出 token 预设 ──
const MAX_TOKENS_PRESETS = [
  { label: "2K", value: 2048 },
  { label: "4K", value: 4096 },
  { label: "8K", value: 8192 },
  { label: "16K", value: 16384 },
];

export function ModelConfigEditor({
  providerId,
  model,
  onSaved,
  onClose,
  isDark,
}: ModelConfigEditorProps) {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const [saving, setSaving] = useState(false);

  const [maxTokens, setMaxTokens] = useState<number | null>(
    model.max_tokens ?? 8192,
  );
  const [maxInputLength, setMaxInputLength] = useState<number | null>(
    model.max_input_length ?? 131072,
  );

  const initialText = useMemo(
    () =>
      model.generate_kwargs && Object.keys(model.generate_kwargs).length > 0
        ? JSON.stringify(model.generate_kwargs, null, 2)
        : "",
    [model.generate_kwargs],
  );

  const [text, setText] = useState(initialText);
  const [dirty, setDirty] = useState(false);

  useEffect(() => {
    setText(initialText);
    setMaxTokens(model.max_tokens ?? 8192);
    setMaxInputLength(model.max_input_length ?? 131072);
    setDirty(false);
  }, [initialText, model.max_tokens, model.max_input_length]);

  const effectiveMaxTokens = maxTokens ?? 8192;
  const effectiveMaxInputLength = maxInputLength ?? 131072;

  // 估算可用对话轮数（粗略：假设每轮约 1000 tokens）
  const estimatedRounds = Math.floor(
    (effectiveMaxInputLength - effectiveMaxTokens) / 1000,
  );

  const handleChange = useCallback((val: string) => {
    setText(val);
    setDirty(true);
  }, []);

  const handleMaxTokensChange = useCallback((val: number | null) => {
    setMaxTokens(val);
    setDirty(true);
  }, []);

  const handleMaxInputLengthChange = useCallback((val: number | null) => {
    setMaxInputLength(val);
    setDirty(true);
  }, []);

  const handleSave = async () => {
    const trimmed = text.trim();
    let parsed: Record<string, unknown> = {};
    if (trimmed) {
      try {
        const obj = JSON.parse(trimmed);
        if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
          message.error(t("models.generateConfigMustBeObject"));
          return;
        }
        parsed = obj;
      } catch {
        message.error(t("models.generateConfigInvalidJson"));
        return;
      }
    }

    setSaving(true);
    try {
      await api.configureModel(providerId, model.id, {
        max_tokens: effectiveMaxTokens,
        max_input_length: effectiveMaxInputLength,
        generate_kwargs: parsed,
      });
      message.success(t("models.modelConfigSaved", { name: model.name }));
      setDirty(false);
      await onSaved();
      onClose();
    } catch (error) {
      const errMsg =
        error instanceof Error
          ? error.message
          : t("models.modelConfigSaveFailed");
      message.error(errMsg);
    } finally {
      setSaving(false);
    }
  };

  // ── 样式常量 ──
  const sectionTitleStyle: React.CSSProperties = {
    fontSize: 14,
    fontWeight: 600,
    color: isDark ? "rgba(255,255,255,0.9)" : "#1a1a1a",
    marginBottom: 6,
  };
  const labelStyle: React.CSSProperties = {
    fontSize: 13,
    color: isDark ? "rgba(255,255,255,0.85)" : "#333",
    marginBottom: 4,
  };
  const hintStyle: React.CSSProperties = {
    fontSize: 11,
    color: isDark ? "rgba(255,255,255,0.35)" : "#999",
    marginTop: 2,
  };
  const presetBtnBaseStyle: React.CSSProperties = {
    fontSize: 12,
    height: 26,
    padding: "0 10px",
    borderRadius: 4,
    lineHeight: 1,
  };

  return (
    <div style={{ padding: "8px 0 4px" }}>
      {/* ── 上下文长度（最重要，放在最上面） ── */}
      <div style={{ marginBottom: 16 }}>
        <div style={sectionTitleStyle}>
          {t("models.maxInputLengthSectionTitle", "上下文长度设置")}
        </div>
        <div
          style={{
            fontSize: 12,
            color: isDark ? "rgba(255,255,255,0.45)" : "#888",
            marginBottom: 8,
          }}
        >
          {t(
            "models.maxInputLengthDesc",
            "设置模型的最大上下文窗口。此值决定 YANZHITI 能携带多少历史对话，超过此值会自动压缩。请根据你实际模型的上下文窗口填写。",
          )}
        </div>
        <div style={labelStyle}>
          {t("models.maxInputLengthLabel", "最大上下文长度")}
        </div>
        <InputNumber
          style={{ width: "100%", marginBottom: 4 }}
          min={1000}
          step={1024}
          value={maxInputLength}
          placeholder="131072"
          onChange={handleMaxInputLengthChange}
        />
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
          {CONTEXT_PRESETS.map((preset) => {
            const isActive = maxInputLength === preset.value;
            return (
              <Button
                key={preset.value}
                size="small"
                type={isActive ? "primary" : "default"}
                style={{
                  ...presetBtnBaseStyle,
                  ...(isActive
                    ? {}
                    : {
                        background: isDark
                          ? "rgba(255,255,255,0.06)"
                          : "#f5f5f5",
                        borderColor: isDark
                          ? "rgba(255,255,255,0.1)"
                          : "#d9d9d9",
                      }),
                }}
                onClick={() => handleMaxInputLengthChange(preset.value)}
              >
                {preset.label}
              </Button>
            );
          })}
        </div>
        <div style={hintStyle}>
          {t(
            "models.maxInputLengthHint",
            "模型上下文窗口大小，控制上下文压缩阈值（≥1000）",
          )}
          {estimatedRounds > 0 && (
            <span style={{ marginLeft: 8 }}>
              ≈ {estimatedRounds}
              {t("models.estimatedRoundsSuffix", " 轮对话")}
            </span>
          )}
        </div>
      </div>

      {/* ── 最大输出 tokens ── */}
      <div style={{ marginBottom: 16 }}>
        <div style={labelStyle}>
          {t("models.maxTokensLabel", "最大输出 Tokens")}
        </div>
        <InputNumber
          style={{ width: "100%", marginBottom: 4 }}
          min={1}
          step={1024}
          value={maxTokens}
          placeholder="8192"
          onChange={handleMaxTokensChange}
        />
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
          {MAX_TOKENS_PRESETS.map((preset) => {
            const isActive = maxTokens === preset.value;
            return (
              <Button
                key={preset.value}
                size="small"
                type={isActive ? "primary" : "default"}
                style={{
                  ...presetBtnBaseStyle,
                  ...(isActive
                    ? {}
                    : {
                        background: isDark
                          ? "rgba(255,255,255,0.06)"
                          : "#f5f5f5",
                        borderColor: isDark
                          ? "rgba(255,255,255,0.1)"
                          : "#d9d9d9",
                      }),
                }}
                onClick={() => handleMaxTokensChange(preset.value)}
              >
                {preset.label}
              </Button>
            );
          })}
        </div>
        <div style={hintStyle}>
          {t("models.maxTokensHint", "每次响应的最大输出 token 数")}
        </div>
      </div>

      {/* ── 生成参数（高级） ── */}
      <div
        style={{
          fontSize: 12,
          color: isDark ? "rgba(255,255,255,0.45)" : "#888",
          marginBottom: 4,
        }}
      >
        {t("models.modelGenerateConfigHint")}
      </div>
      <JsonConfigEditor
        value={text}
        onChange={handleChange}
        placeholder={`Example:\n{\n  "extra_body": {\n    "enable_thinking": false\n  }\n}`}
      />
      <div
        style={{
          display: "flex",
          justifyContent: "flex-end",
          marginTop: 8,
          gap: 8,
        }}
      >
        <Button
          type="primary"
          size="small"
          loading={saving}
          disabled={!dirty}
          onClick={handleSave}
        >
          {t("models.save")}
        </Button>
      </div>
    </div>
  );
}
