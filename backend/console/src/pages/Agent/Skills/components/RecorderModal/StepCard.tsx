import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Input, Tooltip } from "@yanzhiti/design";
import {
  ApiOutlined,
  ArrowDownOutlined,
  ArrowUpOutlined,
  DeleteOutlined,
  EditOutlined,
  EyeInvisibleOutlined,
  EyeOutlined,
  SelectOutlined,
  UserOutlined,
} from "@ant-design/icons";

import type { DraftStep } from "@/api/modules/skillRecorder";

import styles from "./index.module.less";

export interface StepCardProps {
  step: DraftStep;
  index: number;
  isFirst: boolean;
  isLast: boolean;
  onChange: (patch: Partial<DraftStep>) => void;
  onMove: (direction: -1 | 1) => void;
  onDelete: () => void;
  onParamsChange: (params: Array<{ name: string; value?: string }>) => void;
}

const KIND_ICON = {
  api: <ApiOutlined />,
  browser: <SelectOutlined />,
  manual: <UserOutlined />,
} as const;

/**
 * Render one reviewable step.
 *
 * Steps are shown in plain language; the technical call is only revealed on
 * hover so non-technical users are never confronted with selectors.
 */
export function StepCard({
  step,
  index,
  isFirst,
  isLast,
  onChange,
  onMove,
  onDelete,
  onParamsChange,
}: StepCardProps) {
  const { t } = useTranslation();
  const [editing, setEditing] = useState(false);
  const [editingParam, setEditingParam] = useState<string | null>(null);

  const technical = step.tool
    ? `${step.tool}(${Object.entries(step.tool_args)
        .map(([key, value]) => `${key}=${JSON.stringify(value)}`)
        .join(", ")})`
    : t("skillRecorder.noTool");

  const kindLabel = t(`skillRecorder.kind.${step.kind}`);

  return (
    <div
      className={[
        styles.stepCard,
        step.enabled ? "" : styles.stepCardDisabled,
      ].join(" ")}
    >
      <span className={styles.stepIndex}>{index + 1}</span>

      <div className={styles.stepMain}>
        {editing ? (
          <Input
            autoFocus
            size="small"
            value={step.title}
            onChange={(event) => onChange({ title: event.target.value })}
            onBlur={() => setEditing(false)}
            onPressEnter={() => setEditing(false)}
          />
        ) : (
          <button
            type="button"
            className={styles.stepTitle}
            onClick={() => setEditing(true)}
          >
            {step.title || t("skillRecorder.untitledStep")}
            <EditOutlined className={styles.stepEditHint} />
          </button>
        )}

        <div className={styles.stepMeta}>
          <Tooltip title={technical}>
            <span className={styles.stepKind}>
              {KIND_ICON[step.kind]} {kindLabel}
            </span>
          </Tooltip>
          {step.params.length === 0 ? (
            <span className={styles.paramHint}>
              {t("skillRecorder.noParam")}
            </span>
          ) : (
            step.params.map((param) =>
              editingParam === param.name ? (
                <span key={param.name} className={styles.paramEditBox}>
                  <Input
                    autoFocus
                    size="small"
                    defaultValue={param.name}
                    placeholder={t("skillRecorder.paramNameLabel")}
                    onPressEnter={(event) => {
                      const value = (event.target as HTMLInputElement).value.trim();
                      if (value) {
                        onParamsChange(
                          step.params.map((p) =>
                            p.name === param.name ? { ...p, name: value } : p,
                          ),
                        );
                      }
                      setEditingParam(null);
                    }}
                    onBlur={(event) => {
                      const value = event.target.value.trim();
                      if (value) {
                        onParamsChange(
                          step.params.map((p) =>
                            p.name === param.name ? { ...p, name: value } : p,
                          ),
                        );
                      }
                      setEditingParam(null);
                    }}
                  />
                  <Input
                    size="small"
                    defaultValue={param.value}
                    placeholder={t("skillRecorder.paramExampleLabel")}
                    onBlur={(event) => {
                      const value = event.target.value.trim();
                      onParamsChange(
                        step.params.map((p) =>
                          p.name === param.name ? { ...p, value } : p,
                        ),
                      );
                      if (!value) setEditingParam(null);
                    }}
                  />
                </span>
              ) : (
                <button
                  key={param.name}
                  type="button"
                  className={styles.paramChip}
                  title={t("skillRecorder.paramEditTitle")}
                  onClick={() => setEditingParam(param.name)}
                >
                  {`{{${param.name}}}`}
                </button>
              ),
            )
          )}
        </div>
      </div>

      <div className={styles.stepActions}>
        <Tooltip
          title={
            step.enabled
              ? t("skillRecorder.disableStep")
              : t("skillRecorder.enableStep")
          }
        >
          <button
            type="button"
            className={styles.iconButton}
            onClick={() => onChange({ enabled: !step.enabled })}
          >
            {step.enabled ? <EyeOutlined /> : <EyeInvisibleOutlined />}
          </button>
        </Tooltip>
        <button
          type="button"
          className={styles.iconButton}
          disabled={isFirst}
          onClick={() => onMove(-1)}
        >
          <ArrowUpOutlined />
        </button>
        <button
          type="button"
          className={styles.iconButton}
          disabled={isLast}
          onClick={() => onMove(1)}
        >
          <ArrowDownOutlined />
        </button>
        <Tooltip title={t("skillRecorder.deleteStep")}>
          <button
            type="button"
            className={styles.iconButton}
            onClick={onDelete}
          >
            <DeleteOutlined />
          </button>
        </Tooltip>
      </div>
    </div>
  );
}

export default StepCard;
