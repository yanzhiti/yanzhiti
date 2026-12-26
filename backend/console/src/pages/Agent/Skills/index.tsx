import { useTranslation } from "react-i18next";
import { useState } from "react";
import { PlusOutlined } from "@/components/ui/icons";
import { Button } from "@/components/ui";
import { GitBranch } from "lucide-react";
import {
  SkillCard,
  SkillDrawer,
  PoolTransferModal,
  ImportHubModal,
  HeaderActions,
  SkillsToolbar,
  SkillListItem,
} from "./components";
import { SkillEvolutionDrawer } from "./components/SkillEvolutionDrawer";
import { ImportGithubModal } from "./components/ImportGithubModal";
import { PageHeader } from "@/components/PageHeader";
import { useSkillsPage } from "./useSkillsPage";
import { RecorderModal } from "./components/RecorderModal";
import styles from "./index.module.less";

function SkillsPage() {
  const { t } = useTranslation();
  const {
    skills,
    visibleSkills,
    hasMore,
    sentinelRef,
    poolSkills,
    allTags,
    sortedSkills,
    conflictRenameModal,
    loading,
    uploading,
    importing,
    drawerOpen,
    importModalOpen,
    setImportModalOpen,
    editingSkill,
    form,
    fileInputRef,
    poolModal,
    setPoolModal,
    selectedSkills,
    batchModeEnabled,
    viewMode,
    setViewMode,
    filterOpen,
    setFilterOpen,
    searchQuery,
    setSearchQuery,
    searchTags,
    setSearchTags,
    handleCreate,
    handleEdit,
    handleToggleEnabled,
    handleDelete,
    handleDrawerClose,
    handleSubmit,
    handleUploadToPool,
    handleDownloadFromPool,
    handleBatchEnable,
    recorderOpen,
    setRecorderOpen,
    handleRecordedSkill,
    handleBatchDisable,
    handleBatchDelete,
    handleUploadClick,
    handleFileChange,
    handleConfirmImport,
    closeImportModal,
    closePoolModal,
    toggleSelect,
    selectAll,
    clearSelection,
    toggleBatchMode,
    toggleEnabled,
    refreshSkills,
    hardRefresh,
    cancelImport,
  } = useSkillsPage();

  const [evolutionOpen, setEvolutionOpen] = useState(false);
  const [githubModalOpen, setGithubModalOpen] = useState(false);

  return (
    <div className={styles.skillsPage}>
      <PageHeader
        items={[{ title: t("nav.agent") }, { title: t("skills.title") }]}
        extra={
          <>
            <Button
              icon={<GitBranch size={14} />}
              onClick={() => setEvolutionOpen(true)}
              style={{ marginRight: 8 }}
            >
              技能演化
            </Button>
            <HeaderActions
              batchModeEnabled={batchModeEnabled}
              selectedSkills={selectedSkills}
              loading={loading}
              uploading={uploading}
              fileInputRef={fileInputRef}
              onSelectAll={selectAll}
              onClearSelection={clearSelection}
              onUploadToPool={handleUploadToPool}
              onBatchEnable={handleBatchEnable}
              onBatchDisable={handleBatchDisable}
              onBatchDelete={handleBatchDelete}
              onToggleBatchMode={toggleBatchMode}
              onHardRefresh={hardRefresh}
              onOpenDownloadPool={() => setPoolModal("download")}
              onOpenUploadPool={() => setPoolModal("upload")}
              onUploadClick={handleUploadClick}
              onImportHub={() => setImportModalOpen(true)}
              onImportGithub={() => setGithubModalOpen(true)}
              onCreate={handleCreate}
              onRecord={() => setRecorderOpen(true)}
              onFileChange={handleFileChange}
            />
          </>
        }
      />

      <ImportHubModal
        open={importModalOpen}
        importing={importing}
        onCancel={closeImportModal}
        onConfirm={handleConfirmImport}
        cancelImport={cancelImport}
        hint={t("skillPool.externalHubHint")}
      />

      <ImportGithubModal
        open={githubModalOpen}
        onCancel={() => setGithubModalOpen(false)}
        onImported={() => void refreshSkills()}
      />

      {!loading && skills.length > 0 && (
        <SkillsToolbar
          searchQuery={searchQuery}
          onSearchChange={setSearchQuery}
          searchTags={searchTags}
          onTagsChange={setSearchTags}
          allTags={allTags}
          filterOpen={filterOpen}
          onFilterOpenChange={setFilterOpen}
          viewMode={viewMode}
          onViewModeChange={setViewMode}
        />
      )}

      {loading ? (
        <div className={styles.loading}>
          <span className={styles.loadingText}>{t("common.loading")}</span>
        </div>
      ) : skills.length === 0 ? (
        <div className={styles.emptyState}>
          <div className={styles.emptyStateBadge}>
            {t("skills.emptyStateBadge")}
          </div>
          <h2 className={styles.emptyStateTitle}>
            {t("skills.emptyStateTitle")}
          </h2>
          <p className={styles.emptyStateText}>{t("skills.emptyStateText")}</p>
          <div className={styles.emptyStateActions}>
            <Button
              type="primary"
              className={styles.primaryActionButton}
              onClick={handleCreate}
              icon={<PlusOutlined />}
            >
              {t("skills.emptyStateCreate")}
            </Button>
          </div>
        </div>
      ) : sortedSkills.length === 0 ? (
        <div className={styles.noSearchResults}>
          <span className={styles.noSearchResultsIcon}>🔍</span>
          <span className={styles.noSearchResultsText}>
            {t("skills.noSearchResults")}
          </span>
        </div>
      ) : viewMode === "card" ? (
        <div className={styles.skillsGrid}>
          {visibleSkills.map((skill) => (
            <SkillCard
              key={skill.name}
              skill={skill}
              selected={
                batchModeEnabled ? selectedSkills.has(skill.name) : undefined
              }
              onSelect={() => toggleSelect(skill.name)}
              onClick={() => handleEdit(skill)}
              onMouseEnter={() => {}}
              onMouseLeave={() => {}}
              onToggleEnabled={(e: any) => handleToggleEnabled(skill, e)}
              onDelete={(e: any) => handleDelete(skill, e)}
            />
          ))}
          {hasMore && <div ref={sentinelRef} style={{ height: 1 }} />}
        </div>
      ) : (
        <div className={styles.skillsList}>
          {visibleSkills.map((skill) => (
            <SkillListItem
              key={skill.name}
              skill={skill}
              batchModeEnabled={batchModeEnabled}
              isSelected={selectedSkills.has(skill.name)}
              onSelect={() => toggleSelect(skill.name)}
              onClick={() => handleEdit(skill)}
              onToggleEnabled={async () => {
                await toggleEnabled(skill);
                await refreshSkills();
              }}
              onDelete={() => handleDelete(skill)}
            />
          ))}
          {hasMore && <div ref={sentinelRef} style={{ height: 1 }} />}
        </div>
      )}

      <PoolTransferModal
        mode={poolModal}
        skills={skills}
        poolSkills={poolSkills}
        onCancel={closePoolModal}
        onUpload={handleUploadToPool}
        onDownload={handleDownloadFromPool}
      />

      {conflictRenameModal}

      <SkillDrawer
        open={drawerOpen}
        editingSkill={editingSkill}
        form={form}
        availableTags={allTags}
        onClose={handleDrawerClose}
        onSubmit={handleSubmit}
      />

      <SkillEvolutionDrawer
        open={evolutionOpen}
        onClose={() => setEvolutionOpen(false)}
        skills={skills.map((s) => ({
          name: s.name,
          display_name: (s as { display_name?: string }).display_name,
        }))}
      />

      <RecorderModal
        open={recorderOpen}
        onClose={() => setRecorderOpen(false)}
        onGenerated={handleRecordedSkill}
      />
    </div>
  );
}

export default SkillsPage;
