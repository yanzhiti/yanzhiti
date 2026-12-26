import { Button, Form, Input, Modal } from "@/components/ui";
import { AutoComplete } from "@/components/ui";
import { PlusOutlined, SearchOutlined } from "@/components/ui/icons";
import { OpenRouterFilterSection } from "./OpenRouterFilterSection";
import styles from "../../index.module.less";
import { RemoteModelRow } from "./remote-models/RemoteModelRow";
import {
  useRemoteModelHandlers,
  type RemoteModelManageModalProps,
} from "./remote-models/useRemoteModelHandlers";

export function RemoteModelManageModal({
  provider,
  open,
  onClose,
  onSaved,
}: RemoteModelManageModalProps) {
  const {
    t,
    isDark,
    colors,
    isOpenRouter,
    supportsAutoDiscover,
    form,
    adding,
    saving,
    discoveringModels,
    testingModelId,
    probingModelId,
    configOpenModelId,
    testResults,
    modelSearchQuery,
    showFilters,
    availableSeries,
    discoveredModels,
    selectedSeries,
    selectedInputModalities,
    showFreeOnly,
    loadingFilters,
    loadingDiscoveredModels,
    extraModelIds,
    filteredModels,
    setAdding,
    setModelSearchQuery,
    setShowFilters,
    setSelectedSeries,
    setSelectedInputModalities,
    setShowFreeOnly,
    setConfigOpenModelId,
    handleAddModel,
    handleTestModel,
    handleProbeMultimodal,
    handleRemoveModel,
    handleClose,
    handleFetchModels,
    handleAddFilteredModel,
    handleAutoDiscoverModels,
  } = useRemoteModelHandlers({ provider, open, onClose, onSaved });

  return (
    <Modal
      title={t("models.manageModelsTitle", { provider: provider.name })}
      open={open}
      onCancel={handleClose}
      footer={null}
      width={800}
      destroyOnHidden
    >
      <Input
        placeholder={t("models.searchModelPlaceholder", "搜索模型...")}
        value={modelSearchQuery}
        onChange={(e: any) => setModelSearchQuery(e.target.value)}
        prefix={<SearchOutlined />}
        allowClear
      />

      {/* Model list */}
      <div className={styles.modelList}>
        {filteredModels.length === 0 ? (
          <div className={styles.modelListEmpty}>{t("models.noModels")}</div>
        ) : (
          filteredModels.map((m) => {
            const isDeletable = provider.is_custom || extraModelIds.has(m.id);
            const isConfigOpen = configOpenModelId === m.id;
            return (
              <RemoteModelRow
                key={m.id}
                model={m}
                providerId={provider.id}
                isDark={isDark}
                isDeletable={isDeletable}
                isConfigOpen={isConfigOpen}
                probing={probingModelId === m.id}
                testing={testingModelId === m.id}
                colors={colors}
                testResult={testResults[m.id] ?? null}
                onSaved={onSaved}
                onProbe={handleProbeMultimodal}
                onTest={handleTestModel}
                onToggleConfig={setConfigOpenModelId}
                onRemove={handleRemoveModel}
              />
            );
          })
        )}
      </div>

      {isOpenRouter && (
        <OpenRouterFilterSection
          showFilters={showFilters}
          availableSeries={availableSeries}
          selectedSeries={selectedSeries}
          selectedInputModalities={selectedInputModalities}
          showFreeOnly={showFreeOnly}
          loadingFilters={loadingFilters}
          discoveredModels={discoveredModels}
          saving={saving}
          isDark={isDark}
          freeTagStyle={colors.free}
          onToggleFilters={() => setShowFilters(!showFilters)}
          onSelectedSeriesChange={setSelectedSeries}
          onSelectedInputModalitiesChange={setSelectedInputModalities}
          onShowFreeOnlyChange={setShowFreeOnly}
          onFetchModels={handleFetchModels}
          onAddModel={handleAddFilteredModel}
        />
      )}

      {/* Add model section */}
      {!isOpenRouter &&
        (adding ? (
          <div className={styles.modelAddForm}>
            <Form form={form} layout="vertical" style={{ marginBottom: 0 }}>
              <Form.Item
                name="id"
                label={t("models.modelIdLabel")}
                rules={[{ required: true, message: t("models.modelIdLabel") }]}
                style={{ marginBottom: 12 }}
              >
                <AutoComplete
                  placeholder={t("models.modelIdPlaceholder")}
                  options={discoveredModels.map((model) => ({
                    value: model.id,
                    label: model.id,
                  }))}
                  filterOption={(
                    inputValue: string,
                    option?: { value?: string },
                  ) =>
                    option?.value
                      ?.toLowerCase()
                      .includes(inputValue.toLowerCase()) ?? false
                  }
                  notFoundContent={
                    loadingDiscoveredModels
                      ? t("common.loading")
                      : t("models.modelDiscoveryUnavailableHint")
                  }
                >
                  <Input />
                </AutoComplete>
              </Form.Item>
              <Form.Item
                name="name"
                label={t("models.modelNameLabel")}
                style={{ marginBottom: 12 }}
              >
                <Input placeholder={t("models.modelNamePlaceholder")} />
              </Form.Item>
              <div
                style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}
              >
                <Button
                  size="small"
                  onClick={() => {
                    setAdding(false);
                    form.resetFields();
                  }}
                >
                  {t("models.cancel")}
                </Button>
                <Button
                  type="primary"
                  size="small"
                  loading={saving}
                  onClick={handleAddModel}
                >
                  {t("models.addModel")}
                </Button>
              </div>
            </Form>
          </div>
        ) : (
          <div className={styles.modalActionRow}>
            {supportsAutoDiscover && (
              <Button
                icon={<SearchOutlined />}
                loading={discoveringModels}
                onClick={handleAutoDiscoverModels}
                style={{ flex: 1 }}
              >
                {t("models.autoDiscoverModels")}
              </Button>
            )}
            <Button
              type="dashed"
              icon={<PlusOutlined />}
              onClick={() => setAdding(true)}
              style={{ flex: 1 }}
            >
              {t("models.addModel")}
            </Button>
          </div>
        ))}
    </Modal>
  );
}
