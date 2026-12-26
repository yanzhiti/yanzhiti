export * from "./types";

export { request, upload, stream } from "./request";

import { getApiUrl, getApiToken } from "./config";

export { getApiUrl, getApiToken };

import { rootApi } from "./modules/root";
import { acpApi } from "./modules/acp";
import { channelApi } from "./modules/channel";
import { heartbeatApi } from "./modules/heartbeat";
import { cronJobApi } from "./modules/cronjob";
import { chatApi, sessionApi } from "./modules/chat";
import { envApi } from "./modules/env";
import { providerApi } from "./modules/provider";
import { marketApi } from "./modules/market";
import { skillApi } from "./modules/skill";
import { agentApi } from "./modules/agent";
import { agentsApi } from "./modules/agents";
import { workspaceApi } from "./modules/workspace";
import { localModelApi } from "./modules/localModel";
import { mcpApi } from "./modules/mcp";
import { tokenUsageApi } from "./modules/tokenUsage";
import { agentStatsApi } from "./modules/agentStats";
import { orgIntelligenceApi } from "./modules/orgIntelligence";
import { toolsApi } from "./modules/tools";
import { securityApi } from "./modules/security";
import { userTimezoneApi } from "./modules/userTimezone";
import { languageApi } from "./modules/language";
import { backupApi } from "./modules/backup";
import { consoleApi } from "./modules/console";
import { statsApi } from "./modules/stats";
import { kbImportApi } from "./modules/kbImport";
import { accessControlApi } from "./modules/accessControl";
import { memoryApi } from "./modules/memory";
import { skillEvolutionApi } from "./modules/skillEvolution";
import { rsiApi } from "./modules/rsi";
import { pipelineApi } from "./modules/pipeline";
import { recipeApi } from "./modules/recipe";
import { trainTaskApi } from "./modules/trainTask";
import { embodimentApi } from "./modules/embodiment";

export const api = {
  // API base helpers
  getApiUrl,
  getApiToken,

  // Root
  ...rootApi,

  // ACP
  ...acpApi,

  // Channels
  ...channelApi,

  // Heartbeat
  ...heartbeatApi,

  // Cron Jobs
  ...cronJobApi,

  // Pipelines（pm-skills 移植）
  ...pipelineApi,

  // Recipes（配方）
  ...recipeApi,

  // Train Tasks / Captioning
  ...trainTaskApi,

  // Chats
  ...chatApi,

  // Sessions（Legacy aliases）
  ...sessionApi,

  // Environment Variables
  ...envApi,

  // Providers
  ...providerApi,

  // Agent
  ...agentApi,

  // Skills
  ...skillApi,

  // Skill Market
  ...marketApi,

  // Workspace
  ...workspaceApi,

  // Local Models
  ...localModelApi,

  // MCP Clients
  ...mcpApi,

  // Token Usage
  ...tokenUsageApi,
  // Agent Statistics
  ...agentStatsApi,
  // Org Intelligence
  ...orgIntelligenceApi,
  // Tools
  ...toolsApi,

  // Security
  ...securityApi,

  // User Timezone
  ...userTimezoneApi,

  // Language
  ...languageApi,

  // Backups
  ...backupApi,

  // Console
  ...consoleApi,

  // Reply Approval Statistics
  ...statsApi,

  // Knowledge Import Wizard
  ...kbImportApi,

  // Access Control
  ...accessControlApi,

  // MindMemOS-style memory + skill evolution
  ...memoryApi,
  ...skillEvolutionApi,
  ...rsiApi,

  // Embodiment（具身感知）
  embodiment: embodimentApi,
};

export default api;

// Export individual APIs for direct access
export { agentsApi, localModelApi };

export type {
  WatcherStatus,
  MemoryStats,
  EmbodimentStatusResponse,
  CognitionStats,
  CognitionResponse,
  EmbodimentRecord,
  MemoriesResponse,
  WatchStartPayload,
  SnapResponse,
  ReflectResponse,
  SurpriseResult,
  SurpriseResponse,
} from "./modules/embodiment";
