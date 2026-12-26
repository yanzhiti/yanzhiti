import { memo } from "react";
import { Button, Tooltip, Tag } from "@/components/ui";
import {
  ExperimentOutlined,
  SettingOutlined,
  DeleteOutlined,
  ThunderboltOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
} from "@/components/ui/icons";
import { useTranslation } from "react-i18next";
import type { ModelInfo } from "@/api/types";
import type { TagColorSet } from "./shared";
import type { TestResultEntry } from "./useRemoteModelHandlers";
import { CapabilityTags } from "./CapabilityTags";
import { ModelConfigEditor } from "./ModelConfigEditor";
import styles from "../../../index.module.less";

interface RemoteModelRowProps {
  model: ModelInfo;
  providerId: string;
  isDark: boolean;
  isDeletable: boolean;
  isConfigOpen: boolean;
  probing: boolean;
  testing: boolean;
  colors: TagColorSet;
  testResult?: TestResultEntry | null;
  onSaved: () => void | Promise<void>;
  onProbe: (modelId: string) => Promise<void>;
  onTest: (modelId: string) => Promise<void>;
  onToggleConfig: (modelId: string | null) => void;
  onRemove: (modelId: string, modelName: string) => void;
}

/**
 * 远程模型列表中的单行条目
 * 渲染模型名称/ID、能力标签、来源/免费标签与操作按钮
 */
export const RemoteModelRow = memo(function RemoteModelRow({
  model,
  providerId,
  isDark,
  isDeletable,
  isConfigOpen,
  probing,
  testing,
  colors,
  testResult,
  onSaved,
  onProbe,
  onTest,
  onToggleConfig,
  onRemove,
}: RemoteModelRowProps) {
  const { t } = useTranslation();

  return (
    <>
      <div className={styles.modelListItem}>
        <div className={styles.modelListItemInfo}>
          <span className={styles.modelListItemName}>
            {model.name || model.id}
            {testResult && (
              <span
                style={{
                  marginLeft: 6,
                  fontSize: 11,
                  fontWeight: 600,
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 3,
                  color: testResult.success
                    ? "var(--yz-color-success, #00b42a)"
                    : "var(--yz-color-error, #f53f3f)",
                }}
              >
                {testResult.success ? (
                  <CheckCircleOutlined style={{ fontSize: 13 }} />
                ) : (
                  <CloseCircleOutlined style={{ fontSize: 13 }} />
                )}
                {testResult.success
                  ? t("models.testConnectionSuccess", "连接成功")
                  : t("models.testConnectionFailed", "连接失败")}
              </span>
            )}
          </span>
          <div className={styles.modelListItemTags}>
            <span className={styles.modelListItemId}>{model.id}</span>
            <CapabilityTags model={model} isDark={isDark} />
            {model.is_free && (
              <Tag style={{ fontSize: 11, marginRight: 4, ...colors.free }}>
                {t("models.tagFree", "免费")}
              </Tag>
            )}
          </div>
        </div>
        <div className={styles.modelListItemActions}>
          {/* 探测多模态能力 */}
          <Tooltip title={t("models.probeMultimodal", "探测多模态能力")}>
            <Button
              type="text"
              size="small"
              icon={<ThunderboltOutlined />}
              loading={probing}
              onClick={() => onProbe(model.id)}
            >
              {t("models.probe", "探测")}
            </Button>
          </Tooltip>

          {/* 测试连接 */}
          <Tooltip title={t("models.testConnection", "测试连接")}>
            <Button
              type="text"
              size="small"
              icon={<ExperimentOutlined />}
              loading={testing}
              onClick={() => onTest(model.id)}
            >
              {t("models.test", "测试")}
            </Button>
          </Tooltip>

          {/* 配置 */}
          <Tooltip title={t("models.configureModel", "配置模型参数")}>
            <Button
              type="text"
              size="small"
              icon={<SettingOutlined />}
              onClick={() => onToggleConfig(isConfigOpen ? null : model.id)}
            >
              {t("models.config", "配置")}
            </Button>
          </Tooltip>

          {/* 删除（仅自定义/额外模型可删） */}
          {isDeletable && (
            <Tooltip title={t("models.removeModel", "移除模型")}>
              <Button
                type="text"
                size="small"
                danger
                icon={<DeleteOutlined />}
                onClick={() => onRemove(model.id, model.name || model.id)}
              >
                {t("models.remove", "删除")}
              </Button>
            </Tooltip>
          )}
        </div>
      </div>

      {/* 内联配置编辑器 */}
      {isConfigOpen && (
        <ModelConfigEditor
          providerId={providerId}
          model={model}
          onSaved={onSaved}
          onClose={() => onToggleConfig(null)}
          isDark={isDark}
        />
      )}
    </>
  );
});