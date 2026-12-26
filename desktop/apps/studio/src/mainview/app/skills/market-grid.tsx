// 技能市场主区：WorkBuddy 风格的来源切换 + 分类筛选 + 卡片网格。
// 只做前端展示与筛选，安装/应用仍走原有 RPC，不改数据协议。
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckIcon,
  ExternalLinkIcon,
  Loader2Icon,
  PlusIcon,
  SparklesIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Spinner } from "@ui/spinner";
import { useSkillsStore, type SkillsMarketSource } from "@stores/skills";
import { useT } from "@stores/ui-lang";
import {
  curatedInstallRef,
  type CuratedSkill,
  type PresetView,
  type SkillsLeaderboard,
  type SkillsShSkill,
} from "@/shared/skills";
import { cn } from "@/mainview/lib/utils";
import { InstallState, SkillGrid, SkillIcon } from "./parts";
import { MarketSkillDetailDialog } from "./market-detail-dialog";

type MarketCategory =
  | "all"
  | "office"
  | "dev"
  | "content"
  | "data"
  | "learning"
  | "research"
  | "business"
  | "other";
type MarketSort = "default" | "installs" | "name";

const SOURCE_VIEWS: { value: SkillsMarketSource; labelKey: string }[] = [
  { value: "recommended", labelKey: "skills.market.source.recommended" },
  { value: "skillhub", labelKey: "skills.market.source.skillhub" },
  { value: "suites", labelKey: "skills.market.source.suites" },
];

const CATEGORIES: { value: MarketCategory; labelKey: string }[] = [
  { value: "all", labelKey: "skills.market.category.all" },
  { value: "office", labelKey: "skills.market.category.office" },
  { value: "dev", labelKey: "skills.market.category.dev" },
  { value: "content", labelKey: "skills.market.category.content" },
  { value: "data", labelKey: "skills.market.category.data" },
  { value: "learning", labelKey: "skills.market.category.learning" },
  { value: "research", labelKey: "skills.market.category.research" },
  { value: "business", labelKey: "skills.market.category.business" },
  { value: "other", labelKey: "skills.market.category.other" },
];

const BOARDS: { value: SkillsLeaderboard; labelKey: string }[] = [
  { value: "alltime", labelKey: "skills.board.alltime" },
  { value: "trending", labelKey: "skills.board.trending" },
  { value: "hot", labelKey: "skills.board.hot" },
];

const SORTS: { value: MarketSort; labelKey: string }[] = [
  { value: "default", labelKey: "skills.market.sort.default" },
  { value: "installs", labelKey: "skills.market.sort.installs" },
  { value: "name", labelKey: "skills.market.sort.name" },
];

/**
 * 数据里没有分类字段，用名称/简介的关键词做确定性归类。
 * 这不是后端语义，只用于把卡片收进可读的分组，避免展示假指标。
 */
const CATEGORY_RULES: { value: Exclude<MarketCategory, "all" | "other">; words: string[] }[] = [
  {
    value: "dev",
    words: [
      "code",
      "git",
      "test",
      "debug",
      "api",
      "frontend",
      "backend",
      "review",
      "开发",
      "代码",
      "测试",
      "调试",
      "前端",
      "后端",
      "编程",
      "接口",
      "提交",
    ],
  },
  {
    value: "office",
    words: [
      "word",
      "excel",
      "ppt",
      "pdf",
      "office",
      "doc",
      "meeting",
      "note",
      "文档",
      "表格",
      "演示",
      "会议",
      "笔记",
      "邮件",
    ],
  },
  {
    value: "content",
    words: [
      "write",
      "article",
      "blog",
      "image",
      "video",
      "design",
      "translate",
      "写作",
      "文案",
      "图片",
      "视频",
      "翻译",
      "美化",
      "创作",
    ],
  },
  {
    value: "data",
    words: ["data", "sql", "chart", "analysis", "数据", "分析", "报表", "图表", "统计"],
  },
  {
    value: "learning",
    words: ["learn", "study", "course", "tutor", "教学", "学习", "培训", "教育", "课程"],
  },
  {
    value: "research",
    words: [
      "search",
      "research",
      "patent",
      "paper",
      "检索",
      "研究",
      "专利",
      "论文",
      "调研",
      "搜索",
    ],
  },
  {
    value: "business",
    words: [" business", "sales", "finance", "运营", "商业", "销售", "财务", "理财", "健康", "生活"],
  },
];

function categoryOf(text: string): MarketCategory {
  const lower = text.toLowerCase();
  for (const rule of CATEGORY_RULES) {
    if (rule.words.some((word) => lower.includes(word))) return rule.value;
  }
  return "other";
}

function applySort<T>(
  items: T[],
  sort: MarketSort,
  installs: (item: T) => number,
  name: (item: T) => string,
): T[] {
  const copy = [...items];
  if (sort === "installs") return copy.sort((a, b) => installs(b) - installs(a));
  if (sort === "name") return copy.sort((a, b) => name(a).localeCompare(name(b)));
  return copy;
}

function formatCount(value: number): string {
  if (value >= 10000) return `${(value / 10000).toFixed(1)}w`;
  if (value >= 1000) return `${(value / 1000).toFixed(1)}k`;
  return String(value);
}

function InstallButton({
  installed,
  busy,
  label,
  onClick,
}: {
  installed: boolean;
  busy: boolean;
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      disabled={busy}
      onClick={onClick}
      className={cn(
        "grid size-7 shrink-0 place-items-center rounded-lg border transition-colors",
        installed
          ? "border-success-emphasis/30 bg-success-emphasis/10 text-success-intense"
          : "border-transparent bg-primary text-primary-foreground hover:bg-primary/90",
        busy && "cursor-not-allowed opacity-60",
      )}
    >
      {busy ? (
        <Loader2Icon className="size-3.5 animate-spin" />
      ) : installed ? (
        <CheckIcon className="size-3.5" />
      ) : (
        <PlusIcon className="size-3.5" />
      )}
    </button>
  );
}

function CardFrame({
  name,
  source,
  description,
  meta,
  badge,
  installed,
  installRef,
  busy,
  installLabel,
  onInstall,
  href,
  sourceLabel,
  onOpenDetail,
}: {
  name: string;
  source: string;
  description: string;
  meta: string;
  badge?: string;
  installed: boolean;
  installRef: string;
  busy: boolean;
  installLabel: string;
  onInstall: () => void;
  href?: string;
  sourceLabel: string;
  onOpenDetail: () => void;
}) {
  const t = useT();
  return (
    <article
      role="button"
      tabIndex={0}
      aria-label={t("skills.market.detail.title")}
      onClick={onOpenDetail}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onOpenDetail();
        }
      }}
      className="group flex min-h-[164px] cursor-pointer flex-col rounded-xl border bg-card p-3 transition-colors hover:border-primary/40"
    >
      <div className="flex items-start gap-2.5">
        <SkillIcon name={name} />
        <div className="min-w-0 flex-1">
          {/* 徽章下移到副标题行：标题这一行只留图标和安装按钮，尽量把名字显示全。 */}
          <div className="flex items-start gap-1.5">
            <h3 className="min-w-0 flex-1 truncate text-[13px] leading-5 font-semibold" title={name}>
              {name}
            </h3>
            <div onClick={(event) => event.stopPropagation()}>
              <InstallButton
                installed={installed}
                busy={busy}
                label={installLabel}
                onClick={onInstall}
              />
            </div>
          </div>
          <div className="mt-0.5 flex min-w-0 items-center gap-1.5">
            {badge ? (
              <span className="shrink-0 rounded-md bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:bg-amber-950/50 dark:text-amber-300">
                {badge}
              </span>
            ) : null}
            <span className="min-w-0 truncate text-[10px] text-muted-foreground" title={source}>
              {source}
            </span>
          </div>
        </div>
      </div>
      <p className="mt-2 line-clamp-3 min-h-[51px] text-[11px] leading-[1.6] text-muted-foreground">
        {description}
      </p>
      <div className="mt-auto flex items-end justify-between gap-2 pt-3">
        <div className="min-w-0 text-[10px] text-muted-foreground">
          <span className="block truncate">{meta}</span>
          <InstallState ref={installRef} />
        </div>
        {href ? (
          <a
            href={href}
            target="_blank"
            rel="noreferrer"
            title={t("skills.market.card.open")}
            aria-label={t("skills.market.card.open")}
            onClick={(event) => event.stopPropagation()}
            className="shrink-0 rounded-md p-1 text-muted-foreground/70 transition-colors hover:bg-muted hover:text-foreground"
          >
            <ExternalLinkIcon className="size-3.5" />
          </a>
        ) : (
          <span className="shrink-0 text-[10px] text-muted-foreground/70">{sourceLabel}</span>
        )}
      </div>
    </article>
  );
}

function CuratedSkillCard({ skill }: { skill: CuratedSkill }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [detailOpen, setDetailOpen] = useState(false);
  const install = useMutation({
    mutationFn: () => rpcClient.skillsInstallCurated({ id: skill.id }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["skills"] });
      queryClient.invalidateQueries({ queryKey: ["skills-curated"] });
    },
  });
  const installLabel = skill.installed ? t("skills.reinstall") : t("skills.install");
  return (
    <>
      <CardFrame
        name={skill.name}
        source={skill.repo}
        description={skill.description}
        meta={skill.license}
        badge={t("skills.market.featured")}
        installed={skill.installed}
        installRef={curatedInstallRef(skill.repo, skill.subpath)}
        busy={install.isPending}
        installLabel={installLabel}
        onInstall={() => install.mutate()}
        href={`https://github.com/${skill.repo}/tree/HEAD/${skill.subpath}`}
        sourceLabel={t("skills.market.source.recommended")}
        onOpenDetail={() => setDetailOpen(true)}
      />
      {detailOpen && (
        <MarketSkillDetailDialog
          target={{
            name: skill.name,
            source: skill.repo,
            skillId: skill.name,
            description: skill.description,
            meta: skill.license,
            href: `https://github.com/${skill.repo}/tree/HEAD/${skill.subpath}`,
            installLabel,
            busy: install.isPending,
            onInstall: () => install.mutate(),
          }}
          onClose={() => setDetailOpen(false)}
        />
      )}
    </>
  );
}

function MarketSkillCard({ skill, installed }: { skill: SkillsShSkill; installed: boolean }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [detailOpen, setDetailOpen] = useState(false);
  const install = useMutation({
    mutationFn: () =>
      rpcClient.skillsInstallFromMarket({ source: skill.source, skillId: skill.skillId }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["skills"] }),
  });
  const installLabel = installed ? t("skills.reinstall") : t("skills.install");
  const meta = `${formatCount(skill.installs)} ${t("skills.installs")}`;
  return (
    <>
      <CardFrame
        name={skill.name}
        source={skill.source}
        description={t("skills.market.source.skillhub")}
        meta={meta}
        installed={installed}
        installRef={`${skill.source}/${skill.skillId}`}
        busy={install.isPending}
        installLabel={installLabel}
        onInstall={() => install.mutate()}
        href={`https://skills.sh/${skill.source}/${skill.skillId}`}
        sourceLabel={t("skills.market.source.skillhub")}
        onOpenDetail={() => setDetailOpen(true)}
      />
      {detailOpen && (
        <MarketSkillDetailDialog
          target={{
            name: skill.name,
            source: skill.source,
            skillId: skill.skillId,
            description: `${skill.source} · ${meta}`,
            meta,
            href: `https://skills.sh/${skill.source}/${skill.skillId}`,
            installLabel,
            busy: install.isPending,
            onInstall: () => install.mutate(),
          }}
          onClose={() => setDetailOpen(false)}
        />
      )}
    </>
  );
}

function SuiteCard({ preset }: { preset: PresetView }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [detailOpen, setDetailOpen] = useState(false);
  const apply = useMutation({
    mutationFn: () => rpcClient.skillsApplyPreset({ presetId: preset.id }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["skills"] });
      queryClient.invalidateQueries({ queryKey: ["skills-presets"] });
    },
  });
  const meta = `${preset.skillCount} ${t("skills.unit.skills")}`;
  return (
    <>
      <CardFrame
        name={preset.name}
        source={t("skills.market.source.suites")}
        description={preset.description ?? t("skills.market.suitesHint")}
        meta={meta}
        badge={preset.isActive ? t("skills.market.suite.applied") : undefined}
        installed={preset.isActive}
        installRef={`preset:${preset.id}`}
        busy={apply.isPending}
        installLabel={t("skills.market.suite.apply")}
        onInstall={() => apply.mutate()}
        sourceLabel={t("skills.market.source.suites")}
        onOpenDetail={() => setDetailOpen(true)}
      />
      {detailOpen && (
        <MarketSkillDetailDialog
          target={{
            name: preset.name,
            source: t("skills.market.source.suites"),
            skillId: preset.id,
            description: preset.description ?? t("skills.market.suitesHint"),
            meta,
            installLabel: t("skills.market.suite.apply"),
            busy: apply.isPending,
            onInstall: () => apply.mutate(),
            noRemoteDoc: true,
          }}
          onClose={() => setDetailOpen(false)}
        />
      )}
    </>
  );
}

function SourceTabs({
  value,
  onChange,
}: {
  value: SkillsMarketSource;
  onChange: (source: SkillsMarketSource) => void;
}) {
  const t = useT();
  return (
    <div className="flex shrink-0 gap-1 overflow-x-auto sm:gap-1.5 md:gap-2 lg:gap-3">
      {SOURCE_VIEWS.map((item) => (
        <button
          key={item.value}
          type="button"
          aria-pressed={value === item.value}
          onClick={() => onChange(item.value)}
          className={cn(
            "shrink-0 rounded-lg px-2.5 py-1 text-[11px] font-medium transition-colors",
            value === item.value
              ? "bg-primary/10 text-primary"
              : "text-muted-foreground hover:bg-muted hover:text-foreground",
          )}
        >
          {t(item.labelKey)}
        </button>
      ))}
    </div>
  );
}

function SelectControl<T extends string>({
  value,
  onChange,
  options,
  label,
  disabled,
}: {
  value: T;
  onChange: (value: T) => void;
  options: readonly { value: T; labelKey: string }[];
  label: string;
  disabled?: boolean;
}) {
  const t = useT();
  return (
    <select
      aria-label={label}
      title={label}
      value={value}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value as T)}
      className="h-7 rounded-lg border bg-background px-2 text-[11px] text-muted-foreground outline-none transition-colors hover:text-foreground focus:ring-1 focus:ring-ring disabled:opacity-50"
    >
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {t(option.labelKey)}
        </option>
      ))}
    </select>
  );
}

function FilterBar({
  category,
  setCategory,
  sort,
  setSort,
  board,
  setBoard,
  showBoard,
}: {
  category: MarketCategory;
  setCategory: (category: MarketCategory) => void;
  sort: MarketSort;
  setSort: (sort: MarketSort) => void;
  board: SkillsLeaderboard;
  setBoard: (board: SkillsLeaderboard) => void;
  showBoard: boolean;
}) {
  const t = useT();
  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
      <div className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto pb-1">
        {CATEGORIES.map((item) => (
          <button
            key={item.value}
            type="button"
            aria-pressed={category === item.value}
            onClick={() => setCategory(item.value)}
            className={cn(
              "shrink-0 rounded-lg px-2.5 py-1 text-[11px] font-medium transition-colors",
              category === item.value
                ? "bg-primary/10 text-primary"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            {t(item.labelKey)}
          </button>
        ))}
      </div>
      {showBoard ? (
        <SelectControl
          label={t("skills.market.boardLabel")}
          value={board}
          onChange={setBoard}
          options={BOARDS}
        />
      ) : null}
      <SelectControl
        label={t("skills.market.sortLabel")}
        value={sort}
        onChange={setSort}
        options={SORTS}
      />
    </div>
  );
}

function SectionHeader({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="flex items-baseline gap-1.5">
      <SparklesIcon className="size-3.5 shrink-0 text-amber-500" />
      <h2 className="text-xs font-semibold">{title}</h2>
      {hint ? <span className="truncate text-[11px] text-muted-foreground/70">{hint}</span> : null}
    </div>
  );
}

function Placeholder({
  busy,
  error,
  empty,
  onReset,
}: {
  busy: boolean;
  error?: unknown;
  empty: boolean;
  onReset: () => void;
}) {
  const t = useT();
  if (busy) {
    return (
      <div className="flex justify-center py-16">
        <Spinner className="size-5" />
      </div>
    );
  }
  if (error) {
    return (
      <div className="rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-xs text-destructive">
        {t("skills.loadFailed")}: {String(error)}
      </div>
    );
  }
  if (empty) {
    return (
      <div className="flex flex-col items-center justify-center gap-3 py-16 text-center">
        <p className="text-xs text-muted-foreground">{t("skills.market.emptyCategory")}</p>
        <button
          type="button"
          onClick={onReset}
          className="rounded-lg border px-3 py-1 text-[11px] text-muted-foreground transition-colors hover:text-foreground"
        >
          {t("skills.market.category.all")}
        </button>
      </div>
    );
  }
  return null;
}

export function MarketplacePane({ search }: { search: string }) {
  const t = useT();
  const source = useSkillsStore((s) => s.marketSource);
  const setSource = useSkillsStore((s) => s.setMarketSource);
  const board = useSkillsStore((s) => s.marketBoard);
  const setBoard = useSkillsStore((s) => s.setMarketBoard);
  const [category, setCategory] = useState<MarketCategory>("all");
  const [sort, setSort] = useState<MarketSort>("default");

  const query = search.trim();
  const curated = useQuery({
    queryKey: ["skills-curated"],
    queryFn: () => rpcClient.skillsCuratedList(undefined),
    staleTime: 60 * 1000,
    enabled: source === "recommended" && query.length === 0,
  });
  const leaderboard = useQuery({
    queryKey: ["skills-market-board", board],
    queryFn: () => rpcClient.skillsMarketLeaderboard({ board }),
    staleTime: 5 * 60 * 1000,
    enabled: source !== "suites" && query.length === 0,
  });
  const searchQuery = useQuery({
    queryKey: ["skills-market-search", query],
    queryFn: () => rpcClient.skillsMarketSearch({ query, limit: 60 }),
    enabled: source !== "suites" && query.length > 0,
    staleTime: 2 * 60 * 1000,
  });
  const presets = useQuery({
    queryKey: ["skills-presets"],
    queryFn: () => rpcClient.skillsListPresets(undefined),
    enabled: source === "suites",
  });
  const installed = useQuery({
    queryKey: ["skills"],
    queryFn: () => rpcClient.skillsList(undefined),
  });
  const installedRefs = new Set(
    (installed.data?.skills ?? [])
      .filter((s) => s.sourceType === "skillssh")
      .map((s) => s.sourceRef),
  );

  const curatedItems = useMemo(() => {
    const items = curated.data?.skills ?? [];
    const filtered = items.filter(
      (item) => category === "all" || categoryOf(`${item.name} ${item.description}`) === category,
    );
    return applySort(
      filtered,
      sort,
      () => 0,
      (item) => item.name,
    );
  }, [curated.data, category, sort]);

  const marketItems = useMemo(() => {
    const active = query.length > 0 ? searchQuery : leaderboard;
    const items = active.data?.skills ?? [];
    const filtered = items.filter(
      (item) =>
        category === "all" || categoryOf(`${item.name} ${item.skillId} ${item.source}`) === category,
    );
    return applySort(
      filtered,
      sort,
      (item) => item.installs,
      (item) => item.name,
    );
  }, [query, searchQuery, leaderboard, category, sort]);

  const presetItems = useMemo(() => {
    const items = (presets.data?.presets ?? []).filter((item) => {
      const text = `${item.name} ${item.description ?? ""}`;
      const matchesSearch = query.length === 0 || text.toLowerCase().includes(query.toLowerCase());
      const matchesCategory = category === "all" || categoryOf(text) === category;
      return matchesSearch && matchesCategory;
    });
    return applySort(
      items,
      sort,
      (item) => item.skillCount,
      (item) => item.name,
    );
  }, [presets.data, query, category, sort]);

  const active = query.length > 0 ? searchQuery : leaderboard;
  const resetCategory = () => setCategory("all");

  return (
    <div className="flex flex-col gap-3 p-4">
      {/* 来源与分类筛选同一行；分类 chips 在窄屏内部横向滚动，不把下拉挤下去。 */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <SourceTabs value={source} onChange={setSource} />
        <FilterBar
          category={category}
          setCategory={setCategory}
          sort={sort}
          setSort={setSort}
          board={board}
          setBoard={setBoard}
          showBoard={source !== "suites" && query.length === 0}
        />
      </div>

      {source === "suites" ? (
        <>
          <SectionHeader title={t("skills.market.source.suites")} hint={t("skills.market.suitesHint")} />
          <Placeholder
            busy={presets.isLoading}
            error={presets.error}
            empty={presetItems.length === 0}
            onReset={resetCategory}
          />
          {presetItems.length > 0 ? (
            <SkillGrid>
              {presetItems.map((preset) => (
                <SuiteCard key={preset.id} preset={preset} />
              ))}
            </SkillGrid>
          ) : null}
        </>
      ) : source === "recommended" && query.length === 0 ? (
        <>
          <SectionHeader title={t("skills.market.featured")} />
          <Placeholder
            busy={curated.isLoading}
            error={curated.error}
            empty={curatedItems.length === 0}
            onReset={resetCategory}
          />
          {curatedItems.length > 0 ? (
            <SkillGrid>
              {curatedItems.map((skill) => (
                <CuratedSkillCard key={skill.id} skill={skill} />
              ))}
            </SkillGrid>
          ) : null}

          <SectionHeader title={t("skills.market.popular")} />
          <Placeholder
            busy={leaderboard.isLoading}
            error={leaderboard.error}
            empty={marketItems.length === 0}
            onReset={resetCategory}
          />
          {marketItems.length > 0 ? (
            <SkillGrid>
              {marketItems.map((skill) => (
                <MarketSkillCard
                  key={skill.id}
                  skill={skill}
                  installed={installedRefs.has(skill.id)}
                />
              ))}
            </SkillGrid>
          ) : null}
        </>
      ) : (
        <>
          <Placeholder
            busy={active.isLoading}
            error={active.error}
            empty={marketItems.length === 0}
            onReset={resetCategory}
          />
          {marketItems.length > 0 ? (
            <SkillGrid>
              {marketItems.map((skill) => (
                <MarketSkillCard
                  key={skill.id}
                  skill={skill}
                  installed={installedRefs.has(skill.id)}
                />
              ))}
            </SkillGrid>
          ) : null}
        </>
      )}
    </div>
  );
}
