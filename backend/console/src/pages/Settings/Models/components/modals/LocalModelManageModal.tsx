import {
  Button,
  InputNumber,
  Modal,
  Tooltip,
} from "@/components/ui";
import {
  CloseOutlined,
  DownOutlined,
  SaveOutlined,
} from "@/components/ui/icons";
import { Progress } from "@/components/ui";
import type {
  ProviderInfo,
  LocalDownloadSource,
} from "../../../../../api/types";
import styles from "../../index.module.less";
import { JsonConfigEditor } from "./JsonConfigEditor.tsx";
import { LocalModelRow } from "./local-models/LocalModelRow";
import { LocalRuntimePanel } from "./local-models/LocalRuntimePanel";
import { CustomModelDownloadBlock } from "./local-models/CustomModelDownloadBlock";
import {
  formatProgressText,
  DEFAULT_LOCAL_MAX_CONTEXT_LENGTH,
  MIN_LOCAL_MAX_CONTEXT_LENGTH,
  MIN_LOCAL_SERVER_PORT,
  MAX_LOCAL_SERVER_PORT,
} from "./local-models/shared";
import { useLocalModelHandlers } from "./local-models/useLocalModelHandlers";
import { useTheme } from "@/contexts/ThemeContext";

// ── 本地上下文长度预设 ──
const LOCAL_CONTEXT_PRESETS = [
  { label: "16K", value: 16384 },
  { label: "32K", value: 32768 },
  { label: "48K", value: 49152 },
  { label: "64K", value: 65536 },
  { label: "128K", value: 131072 },
];

interface LocalModelManageModalProps {
  provider: ProviderInfo;
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
}

export function LocalModelManageModal({
  provider,
  open,
  onClose,
  onSaved,
}: LocalModelManageModalProps) {
  const { isDark } = useTheme();
  const {
    t,
    localModels,
    customModelRepoId,
    customModelSource,
    loadingLocal,
    loadingStatus,
    loadingLocalConfig,
    serverStatus,
    serverUpdateStatus,
    llamacppDownload,
    modelDownload,
    startingModelName,
    deletingModelName,
    stoppingServer,
    advancedOpen,
    advancedSaving,
    maxContextLength,
    savedMaxContextLength,
    serverPort,
    savedServerPort,
    generateKwargsText,
    savedGenerateKwargsText,
    generateKwargsError,
    setCustomModelRepoId,
    setCustomModelSource,
    setAdvancedOpen,
    setMaxContextLength,
    setServerPort,
    setGenerateKwargsText,
    handleClose,
    handleStartLlamacppDownload,
    handleCancelLlamacppDownload,
    handleStopServer,
    handleStartModelDownload,
    handleStartServer,
    handleDeleteModel,
    handleStartCustomModelDownload,
    handleCancelModelDownload,
    handleSaveMaxContextLength,
    handleSaveServerPort,
    handleSaveGenerateKwargs,
    isModelDownloading,
    isServerBusy,
    isRuntimeInstallable,
    isRuntimeInstalled,
    runtimeLockedMessage,
    isCustomDownloadDisabled,
    downloadedModelCount,
    currentRunningModelName,
    currentRunningModelDisplayName,
    currentModelDownloadName,
    currentModelDownloadPercent,
  } = useLocalModelHandlers({ provider, open, onClose, onSaved });

  return (
    <Modal
      title={t("models.localModelsTitle", { provider: provider.name })}
      open={open}
      onCancel={handleClose}
      footer={null}
      width={800}
      destroyOnHidden
    >
      {(loadingLocal || loadingStatus || loadingLocalConfig) &&
      localModels.length === 0 ? (
        <div className={styles.modelListEmpty}>{t("common.loading")}</div>
      ) : null}

      <section className={styles.localSection}>
        <LocalRuntimePanel
          serverStatus={serverStatus}
          hasUpdate={Boolean(serverUpdateStatus?.has_update)}
          progress={llamacppDownload}
          onStart={handleStartLlamacppDownload}
          onCancel={handleCancelLlamacppDownload}
          onStop={handleStopServer}
          stopping={stoppingServer}
        />
        {!isRuntimeInstalled ? (
          <div className={styles.localLockedPanel}>
            <div className={styles.localLockedPanelTitle}>
              {isRuntimeInstallable
                ? t("models.localRuntimeMissing")
                : t("models.localRuntimeUnsupported")}
            </div>
            <div className={styles.localLockedPanelDescription}>
              <div>{runtimeLockedMessage}</div>
              {!isRuntimeInstallable ? (
                <div>{t("models.localAlternativeRuntimeHint")}</div>
              ) : null}
            </div>
          </div>
        ) : null}
      </section>

      {isRuntimeInstalled ? (
        <section className={styles.localSection}>
          <div className={styles.localSectionHeader}>
            <div>
              <div className={styles.localSectionTitle}>
                {t("models.localModelsSectionTitle")}
              </div>
            </div>
          </div>

          {isRuntimeInstalled && isModelDownloading ? (
            <div className={styles.localSectionInfoRow}>
              <div className={styles.localSectionInfoContent}>
                <span className={styles.localSectionInfoLabel}>
                  {t("models.localCurrentDownloadTitle")}
                </span>
                <span className={styles.localSectionInfoValue}>
                  {currentModelDownloadName}
                </span>
                <div className={styles.localRuntimeDownloadRow}>
                  <div className={styles.localRuntimeProgressBlock}>
                    <div className={styles.localRuntimeProgressBarRow}>
                      <Progress
                        className={styles.localRuntimeProgress}
                        percent={currentModelDownloadPercent ?? 0}
                        showInfo={false}
                        status="active"
                        strokeColor="#0064fd"
                        strokeWidth={10}
                      />
                      <Tooltip title={t("models.localCancelDownloadAction")}>
                        <Button
                          danger
                          size="small"
                          icon={<CloseOutlined />}
                          onClick={() =>
                            handleCancelModelDownload(currentModelDownloadName)
                          }
                        />
                      </Tooltip>
                    </div>
                    <span className={styles.localRuntimeProgressMeta}>
                      {formatProgressText(modelDownload)}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          ) : null}

          {isRuntimeInstalled && currentRunningModelName ? (
            <div className={styles.localSectionInfoRow}>
              <span className={styles.localSectionInfoLabel}>
                {t("models.localEngineCurrentModelLabel")}
              </span>
              <span className={styles.localSectionInfoValue}>
                {currentRunningModelDisplayName}
              </span>
            </div>
          ) : null}

          {isRuntimeInstalled && downloadedModelCount === 0 ? (
            <div className={styles.localSectionNotice}>
              {t("models.localNoDownloadedModelsHint")}
            </div>
          ) : null}

          <div className={styles.modelList}>
            {serverStatus?.installed && loadingLocal ? (
              <div className={styles.modelListEmpty}>{t("common.loading")}</div>
            ) : serverStatus?.installed && localModels.length === 0 ? (
              <div className={styles.modelListEmpty}>
                {t("models.localNoRecommendedModels")}
              </div>
            ) : null}

            {serverStatus?.installed
              ? localModels.map((model) => (
                  <LocalModelRow
                    key={model.id}
                    model={model}
                    currentRunningModelName={currentRunningModelName}
                    isModelDownloading={isModelDownloading}
                    isServerBusy={isServerBusy}
                    startingModelName={startingModelName}
                    stoppingServer={stoppingServer}
                    deletingModelName={deletingModelName}
                    onStartDownload={handleStartModelDownload}
                    onStartServer={handleStartServer}
                    onStopServer={handleStopServer}
                    onDeleteModel={handleDeleteModel}
                  />
                ))
              : null}

            {serverStatus?.installed ? (
              <CustomModelDownloadBlock
                repoId={customModelRepoId}
                onRepoIdChange={setCustomModelRepoId}
                source={customModelSource}
                onSourceChange={(value: any) =>
                  setCustomModelSource(value as LocalDownloadSource)
                }
                onDownload={() => {
                  void handleStartCustomModelDownload();
                }}
                disabled={isCustomDownloadDisabled}
              />
            ) : null}
          </div>
        </section>
      ) : null}

      {/* ── 上下文长度设置（从高级配置中提升，独立醒目展示） ── */}
      <section
        className={styles.localSection}
        style={{
          border: isDark
            ? "1px solid rgba(24,144,255,0.25)"
            : "1px solid #91d5ff",
          borderRadius: 8,
          padding: "12px 16px",
          marginBottom: 12,
          background: isDark
            ? "rgba(24,144,255,0.04)"
            : "#f0f8ff",
        }}
      >
        <div style={{
          fontSize: 14,
          fontWeight: 600,
          color: isDark ? "rgba(255,255,255,0.9)" : "#1a1a1a",
          marginBottom: 4,
        }}>
          {t("models.localMaxContextLengthLabel")}
        </div>
        <div style={{
          fontSize: 12,
          color: isDark ? "rgba(255,255,255,0.45)" : "#888",
          marginBottom: 8,
        }}>
          {t(
            "models.localMaxContextLengthDesc",
            "设置本地模型的上下文窗口大小。此值必须不超过模型实际支持的上下文上限，否则会超出上下文无法继续。修改后下次启动本地服务时生效。",
          )}
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <InputNumber
            min={MIN_LOCAL_MAX_CONTEXT_LENGTH}
            step={1024}
            precision={0}
            value={maxContextLength}
            onChange={(value: any) =>
              setMaxContextLength(
                typeof value === "number"
                  ? Math.trunc(value)
                  : DEFAULT_LOCAL_MAX_CONTEXT_LENGTH,
              )
            }
            style={{ flex: 1 }}
            placeholder={t("models.localMaxContextLengthPlaceholder")}
          />
          <Button
            type="primary"
            size="small"
            icon={<SaveOutlined />}
            loading={advancedSaving}
            disabled={maxContextLength === savedMaxContextLength}
            onClick={() => {
              if (maxContextLength !== savedMaxContextLength) {
                void handleSaveMaxContextLength();
              }
            }}
          >
            {t("models.save")}
          </Button>
        </div>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
          {LOCAL_CONTEXT_PRESETS.map((preset) => {
            const isActive = maxContextLength === preset.value;
            return (
              <Button
                key={preset.value}
                size="small"
                type={isActive ? "primary" : "default"}
                style={{
                  fontSize: 12,
                  height: 26,
                  padding: "0 10px",
                  borderRadius: 4,
                  lineHeight: 1,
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
                onClick={() => setMaxContextLength(preset.value)}
              >
                {preset.label}
              </Button>
            );
          })}
        </div>
        <div style={{
          fontSize: 11,
          color: isDark ? "rgba(255,255,255,0.35)" : "#999",
          marginTop: 6,
        }}>
          {t("models.localMaxContextLengthHint")}
        </div>
      </section>

      <section className={styles.localAdvancedConfigSection}>
        <div className={styles.localAdvancedConfigHeader}>
          <button
            type="button"
            className={styles.advancedConfigToggle}
            onClick={() => setAdvancedOpen((prev) => !prev)}
          >
            <span className={styles.advancedConfigToggleLabel}>
              {t("models.localAdvancedConfigTitle")}
            </span>
            <DownOutlined
              className={
                advancedOpen
                  ? styles.localAdvancedConfigChevronOpen
                  : styles.localAdvancedConfigChevronClosed
              }
            />
          </button>
        </div>

        {advancedOpen ? (
          <div className={styles.localAdvancedConfigFields}>
            {/* 上下文长度已提升到上方独立区块 */}

            <div
              className={`${styles.localAdvancedConfigField} ${styles.localAdvancedConfigFieldRow}`}
            >
              <div
                className={`${styles.localAdvancedConfigLabel} ${styles.localAdvancedConfigLabelRow}`}
              >
                <span>{t("models.localServerPortLabel")}</span>
                <Button
                  type="primary"
                  size="small"
                  icon={<SaveOutlined />}
                  loading={advancedSaving}
                  disabled={serverPort === savedServerPort}
                  onClick={() => {
                    if (serverPort !== savedServerPort) {
                      void handleSaveServerPort();
                    }
                  }}
                >
                  {t("models.save")}
                </Button>
              </div>
              <InputNumber
                min={MIN_LOCAL_SERVER_PORT}
                max={MAX_LOCAL_SERVER_PORT}
                step={1}
                precision={0}
                value={serverPort}
                onChange={(value: any) =>
                  setServerPort(
                    typeof value === "number" ? Math.trunc(value) : null,
                  )
                }
                className={styles.localAdvancedConfigInput}
                placeholder={t("models.localServerPortPlaceholder")}
              />
              <div className={styles.localAdvancedConfigHint}>
                {t("models.localServerPortHint")}
              </div>
            </div>

            <div className={styles.localAdvancedConfigField}>
              <div
                className={`${styles.localAdvancedConfigLabel} ${styles.localAdvancedConfigLabelRow}`}
              >
                <span>{t("models.modelGenerateConfig")}</span>
                <Button
                  type="primary"
                  size="small"
                  icon={<SaveOutlined />}
                  loading={advancedSaving}
                  disabled={
                    generateKwargsText === savedGenerateKwargsText ||
                    Boolean(generateKwargsError)
                  }
                  onClick={() => {
                    if (
                      generateKwargsText !== savedGenerateKwargsText &&
                      !generateKwargsError
                    ) {
                      void handleSaveGenerateKwargs();
                    }
                  }}
                >
                  {t("models.save")}
                </Button>
              </div>
              <JsonConfigEditor
                value={generateKwargsText}
                onChange={setGenerateKwargsText}
                placeholder={`Example:\n{\n  "temperature": 0.7,\n  "top_p": 0.95\n}`}
                variant="expanded"
              />
              {generateKwargsError ? (
                <div className={styles.localAdvancedConfigError}>
                  {generateKwargsError}
                </div>
              ) : null}
              <div className={styles.localAdvancedConfigHint}>
                {t("models.localGenerateConfigHint")}
              </div>
            </div>
          </div>
        ) : null}
      </section>
    </Modal>
  );
}
