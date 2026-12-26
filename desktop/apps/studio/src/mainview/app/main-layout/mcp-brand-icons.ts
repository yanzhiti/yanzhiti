import {
  siAnthropic,
  siBaidu,
  siBrave,
  siBytedance,
  siCloudflare,
  siDuckduckgo,
  siFigma,
  siGit,
  siGithub,
  siGooglechrome,
  siHuggingface,
  siJira,
  siKubernetes,
  siLinear,
  siModelcontextprotocol,
  siMongodb,
  siNeon,
  siNetlify,
  siNotion,
  siPaypal,
  siPostgresql,
  siPostman,
  siPrisma,
  siPuppeteer,
  siRedis,
  siSentry,
  siSqlite,
  siStripe,
  siSupabase,
  siTodoist,
  siUpstash,
  siVercel,
  siZapier,
} from "simple-icons";

/**
 * 连接器 → 品牌图标（simple-icons 数据，打包内置，离线可渲染；不发网络请求）。
 *
 * 目录里没有品牌图标的服务（飞书 / 语雀 / 高德 / 腾讯系 / Playwright / Excel 等
 * simple-icons 未收录）回退到分类色字母头像 —— 见 mcp-market-tab 的 EntryAvatar。
 * simple-icons 随版本增删图标，升级后这里可能多出 / 少掉个别条目，少掉即回退字母，
 * 不会崩。
 */
const BRAND_ICONS: Record<string, { path: string; hex: string }> = {
  github: siGithub,
  linear: siLinear,
  vercel: siVercel,
  atlassian: siJira,
  notion: siNotion,
  figma: siFigma,
  sentry: siSentry,
  postgresql: siPostgresql,
  neon: siNeon,
  "brave-search": siBrave,
  fetch: siModelcontextprotocol,
  "sequential-thinking": siModelcontextprotocol,
  memory: siAnthropic,
  filesystem: siModelcontextprotocol,
  time: siModelcontextprotocol,
  "chrome-devtools": siGooglechrome,
  "baidu-map": siBaidu,
  context7: siUpstash,
  "ark-docs": siBytedance,
  stripe: siStripe,
  paypal: siPaypal,
  supabase: siSupabase,
  prisma: siPrisma,
  "cloudflare-api": siCloudflare,
  "cloudflare-docs": siCloudflare,
  netlify: siNetlify,
  postman: siPostman,
  zapier: siZapier,
  huggingface: siHuggingface,
  todoist: siTodoist,
  git: siGit,
  sqlite: siSqlite,
  mongodb: siMongodb,
  redis: siRedis,
  kubernetes: siKubernetes,
  duckduckgo: siDuckduckgo,
  puppeteer: siPuppeteer,
};

/** 品牌色过暗时深色主题下不可见（GitHub 黑、Notion 黑等），用反相变成浅色。 */
function isDarkBrand(hex: string): boolean {
  const r = Number.parseInt(hex.slice(0, 2), 16);
  const g = Number.parseInt(hex.slice(2, 4), 16);
  const b = Number.parseInt(hex.slice(4, 6), 16);
  return (0.299 * r + 0.587 * g + 0.114 * b) / 255 < 0.25;
}

export function brandIconFor(id: string): { path: string; hex: string; dark: boolean } | null {
  const icon = BRAND_ICONS[id];
  return icon ? { path: icon.path, hex: icon.hex, dark: isDarkBrand(icon.hex) } : null;
}
