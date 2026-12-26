// ---------------------------------------------------------------------------
// chatRuntime — 自研聊天运行时协议层（替代 @agentscope-ai/chat 外部依赖）
//
// 与原包同构的导出：类型、hooks、组件。业务代码只需把 import 路径
//   from "@agentscope-ai/chat"
// 改为
//   from "@/components/chatRuntime"
// 即可完全移除该外部依赖。
// ---------------------------------------------------------------------------

// 类型
export type {
  IAgentScopeRuntimeWebUIMessageCard,
  IAgentScopeRuntimeWebUIMessage,
  IAgentScopeRuntimeWebUISession,
  IAgentScopeRuntimeWebUISessionAPI,
  IAgentScopeRuntimeWebUIMessagesRef,
  IAgentScopeRuntimeWebUIRef,
  IAgentScopeRuntimeWebUIApiOptions,
  IAgentScopeRuntimeWebUISenderOptions,
  IAgentScopeRuntimeWebUIOptions,
} from "./types";

// hooks
export {
  useChatAnywhereSessions,
  useChatAnywhereSessionsState,
  useChatAnywhereInput,
  useSessionsStore,
  useInputStore,
} from "./sessionStore";

// 组件
export { AgentScopeRuntimeWebUI } from "./RuntimeWebUI";
export type { AgentScopeRuntimeWebUIProps } from "./RuntimeWebUI";
export { ChatInput, BeforeUIContainer } from "./ChatInput";
export type { ChatInputProps } from "./ChatInput";

// 兼容别名（原包同时导出 AgentScopeRuntimeWebUI 与 ChatAnywhere* 上下文）
export const ChatAnywhereSessionsContext = null;
export const ChatAnywhereInputContext = null;
