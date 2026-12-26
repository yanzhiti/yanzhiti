import {
  useCallback,
  useDeferredValue,
  useEffect,
  useMemo,
  useState,
} from "react";
import { Button, Input, Select } from "@/components/ui";
import { PlusOutlined, SearchOutlined, SyncOutlined } from "@/components/ui/icons";
import { useProviders } from "./useProviders";
import {
  ProviderCard,
  CustomProviderModal,
  ModelsSection,
  EvolutionModelSection,
  ProviderConfigModal,
  ModelManageModal,
} from "./components";
import { PageHeader } from "@/components/PageHeader";
import { PageContainer } from "@/components/PageContainer";
import { ErrorState, SkeletonState } from "@/components/PageState";
import { useTranslation } from "react-i18next";
import type { ProviderInfo } from "../../../api/types/provider";
import { getIsConfigured } from "./utils";
import styles from "./index.module.less";

/* ------------------------------------------------------------------ */
/* Main Page                                                           */
/* ------------------------------------------------------------------ */

function ModelsPage() {
  const { t } = useTranslation();
  const { providers, activeModels, loading, error, fetchAll, refreshWithDiscovery } = useProviders();
  const [addProviderOpen, setAddProviderOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [localSelectVal, setLocalSelectVal] = useState<string | undefined>(undefined);
  const [remoteSelectVal, setRemoteSelectVal] = useState<string | undefined>(undefined);

  // Shared Modal state — only one instance each instead of N per card
  const [configModalProvider, setConfigModalProvider] =
    useState<ProviderInfo | null>(null);
  const [modelsModalProvider, setModelsModalProvider] =
    useState<ProviderInfo | null>(null);

  const refreshProvidersSilently = useCallback(() => {
    void fetchAll(false);
  }, [fetchAll]);

  // Keep modal provider states in sync with the latest providers data
  useEffect(() => {
    if (modelsModalProvider) {
      const fresh = providers.find((p) => p.id === modelsModalProvider.id);
      if (fresh && fresh !== modelsModalProvider) {
        setModelsModalProvider(fresh);
      }
    }
  }, [providers, modelsModalProvider]);

  useEffect(() => {
    if (configModalProvider) {
      const fresh = providers.find((p) => p.id === configModalProvider.id);
      if (fresh && fresh !== configModalProvider) {
        setConfigModalProvider(fresh);
      }
    }
  }, [providers, configModalProvider]);

  const handleOpenConfig = useCallback((provider: ProviderInfo) => {
    setConfigModalProvider(provider);
  }, []);

  const handleOpenModels = useCallback((provider: ProviderInfo) => {
    setModelsModalProvider(provider);
  }, []);

  // P1: Defer search filtering to avoid blocking input responsiveness
  const deferredSearchQuery = useDeferredValue(searchQuery);

  const {
    configuredRegular,
    unconfiguredRegular,
    configuredLocal,
    unconfiguredLocal,
  } = useMemo(() => {
    const regular: ProviderInfo[] = [];
    const local: ProviderInfo[] = [];
    for (const p of providers) {
      if (p.is_local) local.push(p);
      else regular.push(p);
    }

    // Sort providers: custom/available first, then configured, then the rest.
    const sortPriority = (provider: ProviderInfo): number => {
      const isConfigured = getIsConfigured(provider);
      const hasModels =
        provider.models.length + provider.extra_models.length > 0;
      const isAvailable = isConfigured && hasModels;

      if (isAvailable && provider.is_custom) return 0;
      if (isAvailable) return 1;
      if (provider.is_custom) return 2;
      if (isConfigured) return 3;
      return 4;
    };

    regular.sort((a: any, b: any) => sortPriority(a) - sortPriority(b));
    local.sort((a: any, b: any) => sortPriority(a) - sortPriority(b));

    // Fuzzy search filter: match provider name (case-insensitive)
    const query = deferredSearchQuery.trim().toLowerCase();
    const filterFn = (p: ProviderInfo) =>
      !query || p.name.toLowerCase().includes(query);

    // Split into configured (show as cards) vs unconfigured (show in dropdown)
    const splitByConfig = (list: ProviderInfo[]) => {
      const configured: ProviderInfo[] = [];
      const unconfigured: ProviderInfo[] = [];
      for (const p of list) {
        if (!filterFn(p)) continue;
        if (getIsConfigured(p)) configured.push(p);
        else unconfigured.push(p);
      }
      return { configured, unconfigured };
    };

    const regSplit = splitByConfig(regular);
    const locSplit = splitByConfig(local);

    return {
      configuredRegular: regSplit.configured,
      unconfiguredRegular: regSplit.unconfigured,
      configuredLocal: locSplit.configured,
      unconfiguredLocal: locSplit.unconfigured,
    };
  }, [providers, deferredSearchQuery]);

  const renderProviderCards = (list: ProviderInfo[]) =>
    list.map((provider) => (
      <ProviderCard
        key={provider.id}
        provider={provider}
        activeModels={activeModels}
        onSaved={refreshProvidersSilently}
        onOpenConfig={handleOpenConfig}
        onOpenModels={handleOpenModels}
      />
    ));

  return (
    <PageContainer
      bounded
      bodyClassName={styles.modelsBody}
      header={
        <PageHeader
          parent={t("nav.settings")}
          current={t("models.llmTitle")}
          extra={
            <div className={styles.headerRight}>
              <div className={styles.searchRow}>
                <Input
                  placeholder={t("models.searchPlaceholder")}
                  value={searchQuery}
                  onChange={(e: any) => setSearchQuery(e.target.value)}
                  className={styles.searchInput}
                  prefix={<SearchOutlined />}
                  allowClear
                />
                <Button
                  icon={<SyncOutlined />}
                  onClick={() => refreshWithDiscovery()}
                  className={styles.searchBtn}
                  title={t("common.refresh")}
                />
              </div>
              <Button
                type="primary"
                icon={<PlusOutlined />}
                onClick={() => setAddProviderOpen(true)}
                className={styles.addProviderBtn}
              >
                {t("models.addProvider")}
              </Button>
            </div>
          }
        />
      }
    >
      {loading ? (
        <SkeletonState rows={4} />
      ) : error ? (
        <ErrorState message={error} onRetry={refreshWithDiscovery} />
      ) : (
        <>
          <ModelsSection
            providers={providers}
            activeModels={activeModels}
            onSaved={fetchAll}
          />
          {/* ---- 进化用模型（与全局默认模型解耦的独立槽） ---- */}
          {/* 用静默刷新而非 fetchAll(showLoading=true)，避免整页切到加载骨架导致本卡片重挂载、已选值被清空 */}
          <EvolutionModelSection
            providers={providers}
            onSaved={refreshProvidersSilently}
          />
          {/* ---- Providers Section ---- */}
          <div className={styles.providersBlock}>
            <div className={styles.sectionHeaderRow}>
              <PageHeader
                current={t("models.providersTitle")}
                className={styles.providersPageHeader}
              />
            </div>

            {/* ---- Local providers: configured cards ---- */}
            {configuredLocal.length > 0 && (
              <div className={styles.providerGroup}>
                <div className={styles.providerCards}>
                  {renderProviderCards(configuredLocal)}
                </div>
              </div>
            )}

            {/* ---- Local providers: unconfigured dropdown ---- */}
            {unconfiguredLocal.length > 0 && (
              <div className={styles.unconfiguredRow}>
                <span className={styles.unconfiguredLabel}>
                  {t("models.addLocalProvider")}
                </span>
                <Select
                  className={styles.unconfiguredSelect}
                  placeholder={t("models.selectProvider")}
                  onChange={(value: string) => {
                    setLocalSelectVal(value);
                    const p = unconfiguredLocal.find((x) => x.id === value);
                    if (p) {
                      handleOpenConfig(p);
                      /* 选中后重置回placeholder */
                      requestAnimationFrame(() => setLocalSelectVal(undefined));
                    }
                  }}
                  options={unconfiguredLocal.map((p) => ({
                    value: p.id,
                    label: p.name,
                  }))}
                  value={localSelectVal}
                  allowClear
                />
              </div>
            )}

            {/* ---- Remote providers: configured cards ---- */}
            {configuredRegular.length > 0 && (
              <div className={styles.providerGroup}>
                <div className={styles.providerCards}>
                  {renderProviderCards(configuredRegular)}
                </div>
              </div>
            )}

            {/* ---- Remote providers: unconfigured dropdown ---- */}
            {unconfiguredRegular.length > 0 && (
              <div className={styles.unconfiguredRow}>
                <span className={styles.unconfiguredLabel}>
                  {t("models.addRemoteProvider")}
                </span>
                <Select
                  className={styles.unconfiguredSelect}
                  placeholder={t("models.selectProvider")}
                  onChange={(value: string) => {
                    setRemoteSelectVal(value);
                    const p = unconfiguredRegular.find((x) => x.id === value);
                    if (p) {
                      handleOpenConfig(p);
                      /* 选中后重置回placeholder */
                      requestAnimationFrame(() => setRemoteSelectVal(undefined));
                    }
                  }}
                  options={unconfiguredRegular.map((p) => ({
                    value: p.id,
                    label: p.name,
                  }))}
                  value={remoteSelectVal}
                  allowClear
                />
              </div>
            )}
          </div>

          <CustomProviderModal
            open={addProviderOpen}
            onClose={() => setAddProviderOpen(false)}
            onSaved={fetchAll}
          />

          {/* Shared Modal instances — one each for the entire page */}
          {configModalProvider && (
            <ProviderConfigModal
              provider={configModalProvider}
              activeModels={activeModels}
              open={!!configModalProvider}
              onClose={() => setConfigModalProvider(null)}
              onSaved={refreshProvidersSilently}
            />
          )}
          {modelsModalProvider && (
            <ModelManageModal
              provider={modelsModalProvider}
              open={!!modelsModalProvider}
              onClose={() => setModelsModalProvider(null)}
              onSaved={refreshProvidersSilently}
            />
          )}
        </>
      )}
    </PageContainer>
  );
}

export default ModelsPage;
