// ---------------------------------------------------------------------------
// chatRuntime — 自研聊天运行时协议层类型
//
// 这些是 @agentscope-ai/chat 等价类型的内置实现，用于移除外部依赖。
// 结构保持与原库契约一致（宽松，允许扩展字段），确保现有业务代码
// （sessionApi / useChatOptions / ChatPage 等）无需改动即可编译运行。
// ---------------------------------------------------------------------------

/** 一条消息卡片（UserCard / ResponseCard 等）。 */
export interface IAgentScopeRuntimeWebUIMessageCard {
  code: string;
  data: Record<string, any>;
  [key: string]: any;
}

/** 单条聊天消息。 */
export interface IAgentScopeRuntimeWebUIMessage {
  id: string;
  role: string;
  cards?: IAgentScopeRuntimeWebUIMessageCard[];
  msgStatus?: string;
  [key: string]: any;
}

/** 会话（聊天）实体。 */
export interface IAgentScopeRuntimeWebUISession {
  id: string;
  name?: string;
  sessionId?: string;
  userId?: string;
  channel?: string;
  messages?: IAgentScopeRuntimeWebUIMessage[];
  meta?: Record<string, any>;
  realId?: string;
  generating?: boolean;
  status?: string;
  createdAt?: string | null;
  pinned?: boolean;
  [key: string]: any;
}

/** 会话管理 API（由 SessionApi 实现）。 */
export interface IAgentScopeRuntimeWebUISessionAPI {
  getSessionList(): Promise<IAgentScopeRuntimeWebUISession[]>;
  getSession(sessionId: string): Promise<IAgentScopeRuntimeWebUISession>;
  updateSession(
    session: Partial<IAgentScopeRuntimeWebUISession>,
  ): Promise<IAgentScopeRuntimeWebUISession[]>;
  createSession(
    session: Partial<IAgentScopeRuntimeWebUISession>,
  ): Promise<IAgentScopeRuntimeWebUISession[]>;
  removeSession(
    session: Partial<IAgentScopeRuntimeWebUISession>,
  ): Promise<IAgentScopeRuntimeWebUISession[]>;
  [key: string]: any;
}

/** 运行时 ref.messages 暴露的 API。 */
export interface IAgentScopeRuntimeWebUIMessagesRef {
  getMessages(): IAgentScopeRuntimeWebUIMessage[];
  removeAllMessages(): void;
  [key: string]: any;
}

/** 顶层组件 ref。 */
export interface IAgentScopeRuntimeWebUIRef {
  messages: IAgentScopeRuntimeWebUIMessagesRef;
  /** 终止当前生成并复位 UI（切换会话前调用，避免输入区被上一轮的流锁死）。 */
  cancelGeneration?: () => void;
  [key: string]: any;
}

/** 传输层 API（fetch / reconnect / cancel 等）。 */
export interface IAgentScopeRuntimeWebUIApiOptions {
  fetch: (data: {
    input?: Array<Record<string, unknown>>;
    biz_params?: Record<string, unknown>;
    signal?: AbortSignal;
  }) => Promise<Response>;
  responseParser?: (chunk: string) => Record<string, any>;
  reconnect?: (data: {
    session_id: string;
    signal?: AbortSignal;
  }) => Promise<Response>;
  cancel?: (data: { session_id: string }) => void;
  /** 加载更早的历史消息（下拉刷新）。返回历史消息数组，prepend 到列表头部。 */
  loadHistory?: (data: {
    session_id: string;
    before?: string | number;
  }) => Promise<Array<Record<string, any>>>;
  replaceMediaURL?: (url: string) => string;
  onFileCardClick?: (fileInfo: {
    name?: string;
    size?: number;
    url?: string;
  }) => void;
  [key: string]: any;
}

/** Sender（输入框）配置。 */
export interface IAgentScopeRuntimeWebUISenderOptions {
  beforeSubmit?: () => boolean | Promise<boolean>;
  allowSpeech?: boolean;
  /** 草稿存储 key（localStorage），用于输入框内容自动保存/恢复。 */
  draftKey?: string;
  beforeUI?: React.ReactNode;
  prefix?: React.ReactNode;
  attachments?: Record<string, any>;
  placeholder?: string;
  suggestions?: Array<{ label: React.ReactNode; value: string }>;
  [key: string]: any;
}

/** 组件顶层 options。 */
export interface IAgentScopeRuntimeWebUIOptions {
  theme?: Record<string, any>;
  welcome?: Record<string, any>;
  sender?: IAgentScopeRuntimeWebUISenderOptions;
  session?: {
    multiple?: boolean;
    hideBuiltInSessionList?: boolean;
    api: IAgentScopeRuntimeWebUISessionAPI;
    [key: string]: any;
  };
  api?: IAgentScopeRuntimeWebUIApiOptions;
  customToolRenderConfig?: Record<string, any>;
  actions?: { list?: Array<Record<string, any>>; replace?: boolean };
  requestActions?: { list?: Array<Record<string, any>> };
  [key: string]: any;
}
