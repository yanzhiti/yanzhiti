// 必须最先导入：Windows 白屏自愈 —— 在 WebView2 环境创建之前把 `--disable-gpu`
// 写进进程环境（见该文件里的完整根因说明，含为何从 --in-process-gpu 升级）。
// 晚于任何 `new BrowserWindow()` 就无效了，所以它排在 electrobun/bun 之前。
import "./webview-gpu-fix";
// 必须最先导入：把 userData 目录写进 YANZHITI_DATA_DIR，供 ./db 定位数据库。
import "./user-data";
import "./canvas-polyfill";
import Electrobun, { Utils } from "electrobun/bun";
import { BrowserWindow, Updater, Screen } from "electrobun/bun";
import {
  setProcessAppUserModelId,
  registerAppUserModelId,
  ensureTaskbarShortcutIdentity,
  startTaskbarIdentityWatch,
  applyWindowIcon,
  resolveIconPath,
} from "./windows-identity";
import "./data-layout-boot";
import "./db";
import { adoptLegacyOrgData } from "./org-access";
import { startImageServer, onMediaServerStatusChange } from "./image-server";
import { startAllTriggers, stopAllTriggers } from "./agent-triggers";
import { startAllMountWatchers, stopAllMountWatchers } from "./kb-mount";
import { closeAllTerminals } from "./terminal-sessions";
import {
  setWindowRef,
  revealMainWindowOnce,
  startFirstPaintWatchdog,
  showMainWindow,
  registerDockReopenListener,
  markAppQuitting,
  isAppQuitting,
  markQuitRequested,
  getQuitRequestedBy,
} from "./window";
import {
  configureIslandWindow,
  applyIslandSettings,
  destroyIslandWindow,
  getIslandFrame,
} from "./island-window";
import { configurePetWindow } from "./pet-window";
import { startPetJournal } from "./pet-journal";
import { startIslandSolarLocationProbe } from "./island-location";
import { startIslandWeatherLoop } from "./island-weather";
import { islandSupportedOn } from "../shared/island-platform";
import { isSessionLocked } from "./island-native";
import { detachFromConsole, readConsoleHost } from "./console-host";
import { applyAutoLaunch } from "./autostart";
import { startWebviewBoundsWatchdog, windowMaximize } from "./window-controls";
import {
  appRPC,
  initTranslationBroadcast,
  initServerBroadcast,
  initModelDownloadBroadcast,
  initSolidcraftDownloadBroadcast,
  initCraftAnythingDownloadBroadcast,
  initReasonNetworkDownloadBroadcast,
  initTTSModelDownloadBroadcast,
  initGatewayBroadcast,
  initEngineDownloadBroadcast,
  initMlxInstallBroadcast,
  initMlxModelDownloadBroadcast,
  initDiffusersInstallBroadcast,
  initDiffusersModelDownloadBroadcast,
  initPixelleBroadcast,
  initMediaSetupBroadcast,
  initPpOcrBroadcast,
  initJevBroadcast,
  initTessInstallBroadcast,
  initVllmInstallBroadcast,
  initSglangInstallBroadcast,
  initSkillsBroadcast,
  initEvolutionBroadcast,
  initBackupBroadcast,
  initActivationBroadcast,
  initMountsBroadcast,
  broadcastCurrentStatus,
  registerBroadcastWindow,
  broadcastWindow,
} from "./rpc";
import { initActivation } from "./activation";
import { initBrowserPanel } from "./browser-panel";
import { seedIfNeeded } from "./prompt-library";
import { seedCraftAnythingMcpServer } from "./craftanything-mcp";
import { seedReasonNetworkMcpServer } from "./reasonnetwork-mcp";
import { initSkills, shutdownSkills } from "./skills";
import { reconcilePlanTasks } from "./agent-plan-tasks";
import { reconcileAutomationRuns } from "./automations";
import { APP_NAME } from "./config";
import {
  broadcastUpdateStatus,
  checkForUpdate,
  initUpdateStatusBridge,
  updateState,
} from "./updates";
import { reconcileHelperResults } from "./update-verify";
import { getDataDir } from "./paths";
import { isConfigured, getSetting } from "./db/settings";
import { recoverLegacyDeviceState } from "./db/legacy-device-recovery";
import * as ServerManager from "./server-manager";
import {
  startServedMemoryWatchdog,
  stopAllServed,
  stopServedMemoryWatchdog,
  startIdleUnloadCheck,
  stopIdleUnloadCheck,
  setActiveTurnChecker,
  setBusyInstanceChecker,
  getActiveServedId,
} from "./model-servers";
import { getActiveTurnCount } from "./chat";
import { createTray, destroyTray } from "./tray";
import * as Gateway from "./gateway";
import {
  autoStartYanzhiti07,
  stopYanzhiti07,
  stopYanzhiti07Sync,
} from "./yanzhiti07-sidecar";
import { stopAsr } from "./asr";
import { stopPpOcr } from "./ppocr";
import {
  startControlServer,
  stopControlServer,
  isAnotherInstanceRunning,
  activateExistingInstance,
} from "./control-server";
import {
  getAgentWorkspace,
  cleanupBrowser,
  recoverQueuedMessages,
  getActiveAgentTurnCount,
} from "./agent";
import { runMemoryMaintenance } from "./memory";
import { runKbMaintenance } from "./knowledge";
import { startEvolutionLoop, stopEvolutionLoop } from "./agent-evolve";
import { startDiskSpaceWatch, stopDiskSpaceWatch } from "./disk-space-watch";
import { startProActLoop, stopProActLoop } from "./agent-proact";
import {
  recoverDistillRuns,
  startDistillAutoTrigger,
  stopDistillAutoTrigger,
  stopAllDistillProcesses,
} from "./agent-distill-cascade";
import { notify } from "./notifications";
import { announceUpdateNotes } from "./release-notes-notice";
import { log, logEvent, mirrorConsole } from "./app-log";
import { describeGpuMode } from "./webview-gpu-fix";
import { asQuietProbe, installProxy } from "./proxy";
import { ensureWebView2RuntimeOrExit } from "./webview2-runtime";
import { cleanupDuplicateShortcuts } from "./shortcut-cleanup";
import { startCommandServer, stopCommandServer } from "./command-server";
import { startWatchdogBridge, stopWatchdogBridge } from "./watchdog-bridge";
import { stopDiffusersModel } from "./diffusers-gen";
import { stopAllMlxDownloads } from "./mlx-gen";
import { stopAllTTSClones } from "./tts-models";

// 统一日志最先装好：从这一行之后，主进程的 console.* 与关键失败都会落到
// `<数据目录>/logs/app.log`（排查入口见 `yanzhiti logs` / `yanzhiti diag`）。
mirrorConsole("app");

// 必须在建第一个窗口之前，且同步阻塞：WebView2 Runtime 缺失的机器上窗口全白且
// electrobun 只把 ERROR 写进 app.log，用户毫无感知。缺失时这里弹原生对话框引导
// 安装，无法满足则明确退出（见 webview2-runtime.ts 的根因说明）。装好即直接放行。
ensureWebView2RuntimeOrExit();

// 退出入口埋点：Electrobun 把 process.exit 接管成「先发 before-quit 再退」，
// 无人值守时应用自行退出后无法知道是谁调用的。这里包一层，先落带调用栈的日志；
// 再调用 Electrobun 的版本，退出语义保持不变。
{
  const originalExit = process.exit.bind(process);
  let exitLogged = false;
  process.exit = ((code?: number) => {
    if (!exitLogged) {
      exitLogged = true;
      markQuitRequested(`process.exit(${code ?? 0})`);
      try {
        const stack = (new Error("process.exit").stack ?? "").split("\n").slice(1, 6).join("\n");
        logEvent({
          level: "info",
          source: "app",
          event: "app.exit_called",
          message: `process.exit(${code ?? 0}) 被调用`,
          detail: { code: code ?? 0, stack },
        });
      } catch {
        // 埋点失败不能挡住退出
      }
    }
    return originalExit(code as never);
  }) as typeof process.exit;
}

// 启动链归属：把「谁在管这个控制台」写进日志。dev 包由 launcher.exe 拉起，
// launcher 会 AttachConsole 到调用方控制台，主进程与 watchdog 都继承它。
// 无人值守退出的实测链路是「watchdog 先 code=58 死 → 主进程原生 quit（origin=null）」，
// 与控制台宿主消失的特征一致，因此这里记录 pid / parent / consolePids 供下一轮对齐。
const consoleHostAtStart = readConsoleHost();
if (consoleHostAtStart) {
  logEvent({
    level: "info",
    source: "app",
    event: "app.console_state",
    message: consoleHostAtStart.attached
      ? `已附着控制台（console pids: ${consoleHostAtStart.consolePids.join(",")}）`
      : "未附着控制台（无控制台宿主可连坐）",
    detail: consoleHostAtStart,
  });
  // 主动脱离控制台：控制台宿主消失时系统会向所有附着进程发关闭事件，
  // 主进程会走 Electrobun 原生的 quit（日志里 origin=null），watchdog 被连坐强杀。
  // 业务流程不依赖控制台，日志走 app.log，因此启动即脱离，彻底切断这条退出路径。
  if (consoleHostAtStart.attached) {
    const detached = detachFromConsole();
    logEvent({
      level: "info",
      source: "app",
      event: "app.console_detached",
      message: detached ? "已脱离控制台，不再受控制台关闭事件影响" : "脱离控制台失败（继续运行）",
      detail: { ok: detached, pid: process.pid },
    });
    // 脱离之后 stdout/stderr 仍指向那个已经不属于我们的控制台：宿主进程真正消失时
    // 下一次 console 写入会失败。终端只是镜像，日志走 app.log —— 这个失败不能变成
    // 未捕获异常（uncaughtException 处理器会清理并退出，防护就白做了）。
    try {
      process.stdout?.on?.("error", () => {});
      process.stderr?.on?.("error", () => {});
    } catch {
      // 运行时没有 stream.on 时忽略
    }
  }
}

// 进程真正退出时落一条：这是唯一能区分「自己退出（code=X）」与「被外部强杀」
// 的证据（TerminateProcess 强杀时本回调不执行，日志会直接断在上一事件）。
process.on("exit", (code) => {
  try {
    logEvent({
      level: code === 0 ? "info" : "warn",
      source: "app",
      event: "app.process_exit",
      message: `主进程退出 code=${code}`,
      detail: {
        code,
        pid: process.pid,
        uptimeMs: Math.round(process.uptime() * 1000),
        quitting: isAppQuitting(),
        origin: getQuitRequestedBy()?.origin ?? null,
        sessionLocked: isSessionLocked(),
        consoleHost: readConsoleHost(),
      },
    });
  } catch {
    // 退出路径上不再抛
  }
});

// Electrobun runtime 在 import "electrobun/bun" 时注册了 uncaughtException handler，
// 对任何错误都调用 native forceExit(1) 杀进程。Bun 1.4.0 有 stream bug (#45721) —
// "Controller is already closed" — 会被该 handler 当作致命错误退出，导致窗口消失。
// 移除 Electrobun 的 handler，用下方我们自己的替代，它对该特定错误仅记录不退出。
// 升级到 Bun 1.4.4+ 后可移除此行。
process.removeAllListeners("uncaughtException");

// 单实例：同一数据目录只允许一个主进程。
// 旧实现只在 control socket 活着时打一行日志就继续启动 —— 第二个实例照样建窗口、
// 抢媒体端口（19782）、打开同一个 SQLite，表现成图片预览 404 / 数据库锁冲突。
// 这里在产生副作用之前退出，并让已在运行的实例把主窗口显示出来（用户双击图标的预期）。
if (await isAnotherInstanceRunning()) {
  logEvent({
    level: "warn",
    source: "app",
    event: "app.second_instance",
    message: "检测到同一数据目录已有实例在运行，本次启动退出",
    detail: { pid: process.pid, dataDir: getDataDir() },
  });
  await activateExistingInstance();
  process.exit(0);
}

// 代理（设置 → 偏好 → 通用）要在任何网络请求之前接上：这一行之后，云端模型、
// 模型/引擎下载、联网检索与子进程都会按设置走代理，回环与局域网直连。
installProxy();

// 清理快捷方式重复项：桌面短名已与 Electrobun 更新器同名（NSIS 编译期保证不重复），
// 这里只清旧版 NSIS 遗留的完整名桌面 lnk + 开始菜单根目录散装短名（更新器重建的）。
cleanupDuplicateShortcuts();

// Check if Vite dev server is running for HMR
async function getDevServerUrl(): Promise<string | null> {
  const channel = await Updater.localInfo.channel();
  if (channel === "dev") {
    // 与 vite.config.ts 的 server.port 保持一致（不用默认 5173 —— 本机其他项目
    // 常抢注该端口，webview 会指向别人的应用）。
    const DEV_SERVER_PORT = 5199;
    // 必须用 127.0.0.1 而不是 localhost：vite 默认只监听 [::1]（IPv6），而 Bun 的
    // fetch("http://localhost:…") 解析到 IPv4 127.0.0.1 —— 地址族错开时探测永远
    // 失败。更险的是反向情况：别的进程监听 127.0.0.1:5173 时 localhost 探测会命中
    // 它（本机就发生过：无关 Python 应用抢注 5173，webview 加载了别人的页面）。
    // 显式 IPv4 + vite.config.ts 显式 host: "127.0.0.1"，两边钉死同一地址族。
    const DEV_SERVER_URL = `http://127.0.0.1:${DEV_SERVER_PORT}`;
    try {
      // 必须校验响应本身，不能只看 fetch 有没有抛：系统/代理软件（Clash 等）会让
      // 未监听的端口也返回 502/代理错误页，fetch 照样 resolve。这里若误判成"HMR 可用"，
      // webview 就指向一个错误页，整个界面白屏。
      // 探测路径用 Vite 专属的 /@vite/client：探测 `/` 只要有服务返回 200 就会误判
      // （5173 上跑过一个无关 Python 应用，webview 因此加载了别人的页面）。
      // 探测必须带超时：端口被占住却不应答时，没有超时会把整个 dev 启动拖死。
      // 本机 vite 响应是毫秒级，1s 足够，也不会误伤正常 HMR。
      // asQuietProbe：dev server 没起是常态（build:dev 启动就没有），不该记 error。
      const res = await fetch(
        `${DEV_SERVER_URL}/@vite/client`,
        asQuietProbe({
          method: "HEAD",
          signal: AbortSignal.timeout(1000),
        }),
      );
      if (!res.ok) throw new Error(`status ${res.status}`);
      console.log(`HMR enabled: Using Vite dev server at ${DEV_SERVER_URL}`);
      return DEV_SERVER_URL;
    } catch {
      console.log("Vite dev server not running. Run 'bun run dev:hmr' for HMR support.");
    }
  }
  return null;
}

/** 主 UI 与灵动岛共用同一套 Vite 产物（assets），只是各自一个 HTML 入口。 */
async function getMainViewUrl(): Promise<string> {
  return (await getDevServerUrl()) ?? "views://mainview/index.html";
}

async function getIslandViewUrl(): Promise<string> {
  const base = await getDevServerUrl();
  return base ? `${base}/island.html` : "views://mainview/island.html";
}

/** 宠物窗（岛宠一体 B6）与岛同理：独立 HTML 入口，共用同一套 Vite 产物。 */
async function getPetViewUrl(): Promise<string> {
  const base = await getDevServerUrl();
  return base ? `${base}/pet.html` : "views://mainview/pet.html";
}

// 数据库连接在 ./db 打开时已跑过迁移；这里只做首次提示词种子灌入（幂等）。
seedIfNeeded();

// Craft Anything MCP 配置种子：只插一条默认关闭的占位行，不下载、不连、不启用。
// 用户装好 CLI 后在「设置 → MCP」页自行开启；失败不能拖垮启动。
try {
  seedCraftAnythingMcpServer();
} catch (e) {
  console.warn("[craftanything] seed failed:", e);
}

// Reason Network MCP 配置种子：同样只插一条默认关闭的占位行，
// 不下载、不连、不启用，也绝不自动创建/加入团队。
try {
  seedReasonNetworkMcpServer();
} catch (e) {
  console.warn("[reasonnetwork] seed failed:", e);
}

// 确保 Agent 的默认工作区存在（~/.yanzhiti-desk/workspace），用当前用户权限创建。
getAgentWorkspace();

// Skills 中央库（默认 ~/.agents/skills）：建目录、清安装残留、收编已有技能、启动监听。
initSkills();

// 网络激活（开发者模式）：加载本地激活态（三重校验 + 激活码复验），
// 已激活机器调度启动即查 + 每 24h 的撤销复查。失败不阻塞启动。
initActivation();

// 崩溃恢复：把上次中断时 status='running' 的派生规格任务标 error。
// reconcilePlanTasks 原只在 startQueuedTasks 内调，崩溃重启后若用户不再派生新任务，
// 僵尸任务会永远卡在 running（UI 显示"运行中"但无进程在跑）。
reconcilePlanTasks();
// 同上：崩溃时正在运行的自动化记录会永远卡在 running。
reconcileAutomationRuns();
// 同上：崩溃时还在排队（queue_state='queued'）的消息装回内存队列，等用户触发执行。
recoverQueuedMessages();

// MCP 服务器预热：后台连接已启用的服务器，首次 Agent 对话不用现场握手。
// SolidCraft 的 GUI 拉起不在这里做（solidcraftAllowLaunch: false）—— 打开应用
// 不等于要建模；回合开始（buildMcpAgentTools）也只连无头，窗口等 Agent 真正
// 调用 solidcraft 建模工具时再弹（mcp.ts 的 ensureSolidcraftGuiForCall）。
// 失败静默（设置页与 Agent 运行时会按需重连并展示错误）。
void import("./mcp")
  .then((m) => m.connectEnabledServers({ solidcraftAllowLaunch: false }))
  .catch(() => {});

// serve extracted images over HTTP for the webview
// 端口被占的情况由 startImageServer 自己处理（探身份 / 报状态 / 等对方退出后接管），
// 这里只兜住其它意外，不让一个可降级的服务把主进程启动搞崩。
//
// 监听要先挂上：绑定失败时探测结论是异步来的，晚挂会漏掉那次事件。
// 媒体服务被别的实例（另一个数据目录）挡着时，图片 / 音频预览会失败或串到对方的数据上：
// 顶栏会亮告警，这里再落一条通知，恢复时补一条，免得用户对着报错猜。
let mediaWasBlocked = false;

// ── Windows 任务栏身份 ────────────────────────────────────────────────────
// 必须在**任何窗口创建之前**设 AUMID：shell 在窗口诞生那一刻就把它归到当时的
// AUMID 组里，之后再改不生效。没有 AUMID 时任务栏会拿 exe 的文件名当组名，
// 打包产物叫 `bin/bun.exe` → 任务栏显示 "Bun"，图标也是 Bun 自带的吉祥物。
// 详见 ./windows-identity.ts 顶注。
if (process.platform === "win32") {
  const iconPath = resolveIconPath();
  registerAppUserModelId(iconPath ?? undefined);
  setProcessAppUserModelId();
  // 任务栏**名字**来自带同名 AUMID 的快捷方式，不是注册表/版本资源。
  // 启动幂等盖章（安装期已盖章，这里兜住更新器重建 / 手工替换）；
  // 再挂一个运行期低频复检，兜住应用运行期间快捷方式被删掉或重建。
  ensureTaskbarShortcutIdentity();
  startTaskbarIdentityWatch();
}

onMediaServerStatusChange((status) => {
  if (status.state === "blocked") {
    mediaWasBlocked = true;
    notify({
      kind: "error",
      title: "媒体服务未启动：端口被占用",
      body:
        "图片 / 音频预览可能加载失败。通常是同一个应用的另一个实例（dev / canary / 正式版之一）" +
        "正在运行且数据目录不同——关掉它，本窗口会在几秒内自动接管，无需重启。",
    });
    return;
  }
  if (mediaWasBlocked && status.state === "serving") {
    mediaWasBlocked = false;
    notify({ kind: "info", title: "媒体服务已恢复", body: "图片 / 音频预览恢复正常。" });
  }
});

// 存量组织数据自动认领：为没有 orgs 记录的 orgId 补建组织并把历史贡献者登记为 owner。
// 必须在 RPC 服务之前完成，否则首屏打开组织页会因"组织未登记"看到空列表。
try {
  const adoption = adoptLegacyOrgData();
  if (adoption.adopted > 0) {
    console.log(`[org] 已认领 ${adoption.adopted} 个存量组织`);
  }
  for (const error of adoption.errors) console.warn(`[org] 认领失败：${error}`);
} catch (e) {
  console.warn("Legacy org adoption failed", e);
}

try {
  startImageServer();
} catch (e) {
  console.warn("Image server failed to start", e);
}

// 外部事件触发源（webhook / file-watch / mail-idle）
try {
  startAllTriggers();
} catch (e) {
  console.warn("Trigger sources failed to start", e);
}

// 知识库文件夹挂载：恢复所有挂载的文件监听
try {
  startAllMountWatchers();
} catch (e) {
  console.warn("KB mount watchers failed to start", e);
}

// 蒸馏级联：恢复中断的训练运行
try {
  recoverDistillRuns();
} catch (e) {
  console.warn("Distill run recovery failed", e);
}
logEvent({
  level: "info",
  source: "app",
  event: "app.start",
  message: `${APP_NAME} 主进程启动`,
  detail: {
    version: updateState.currentVersion,
    dataDir: Utils.paths.userData,
    platform: `${process.platform}/${process.arch}`,
    pid: process.pid,
    bun: Bun.version,
  },
});

/**
 * 启动窗口初始尺寸（还原后的落点，不为最大化撑大）。
 * 居中于主显示器工作区：窗口虽以 hidden 创建，reveal 那一刻（首帧上报 / 800ms 兜底）
 * 用户第一眼看到的是居中窗口而非角落里的 (200,200)。Screen API 不可用时回退原位置。
 */
function centeredFrame(
  width: number,
  height: number,
): { width: number; height: number; x: number; y: number } {
  const fallback = { width, height, x: 200, y: 200 };
  try {
    const displays = Screen.getAllDisplays();
    const primary = displays.find((d) => d.isPrimary) ?? displays[0];
    if (!primary) return fallback;
    const wa = primary.workArea;
    if (wa.width <= 0 || wa.height <= 0) return fallback;
    const x = Math.round(wa.x + Math.max(0, (wa.width - width) / 2));
    const y = Math.round(wa.y + Math.max(0, (wa.height - height) / 2));
    return { width, height, x, y };
  } catch {
    return fallback;
  }
}

const mainWindow = new BrowserWindow({
  title: APP_NAME,
  url: await getMainViewUrl(),
  rpc: appRPC,
  titleBarStyle: "hiddenInset",
  // 启动防闪白：窗口先以隐藏状态创建，露出时机见 window.ts 的
  // revealMainWindowOnce——渲染层首帧上报（notifyUiFirstPaint）与 800ms 兜底
  // 定时器竞速。不能在 dom-ready 就 show：那只代表 DOM 加载完，WebView2 可能
  // 还没提交任何合成帧，露出的仍是它的默认白底。不用 hidden 的话，窗口立即可见
  // 而 WebView2 是异步创建的，用户会先看到一个 900×700 的白框（WebView2 默认
  // 背景 + 空 HTML），紧接着伪最大化把它撑成全屏白框，直到 React 首帧才结束。
  hidden: true,
  styleMask: {
    FullSizeContentView: true,
    Titled: true,
    Closable: true,
    Resizable: true,
    Miniaturizable: true,
  },
  frame: centeredFrame(900, 700),
});

// 任务栏按钮图标：Electrobun 注册窗口类时不带图标、也不发 WM_SETICON，
// shell 只能回退到 exe 资源里的 Bun 自带图标（米白圆脸吉祥物）。
// 这里显式给窗口塞图标，任务栏就会用我们的 brand 图标。
applyWindowIcon(mainWindow.ptr, resolveIconPath() ?? "");

setWindowRef(mainWindow);

// 白屏自愈：带着 --in-process-gpu 启动时，等渲染层首帧上报；8 秒还没到就记标记，
// 下次启动自动放弃这个参数（判据与原理见 window.ts 的 startFirstPaintWatchdog）。
{
  const gpu = describeGpuMode();
  logEvent({
    level: "info",
    source: "app",
    event: "webview.gpu_mode",
    message: gpu.inProcess
      ? "WebView2 渲染路径：--in-process-gpu（GPU 子进程崩溃型白屏的自愈参数）"
      : `WebView2 渲染路径：默认（${gpu.reason}）`,
    detail: gpu,
  });
}
startFirstPaintWatchdog();

// macOS Dock 图标点击：应用已运行时原生层触发 `reopen`，必须主动 show 主窗口
// （关闭被拦成隐藏、最小化后系统也不会替我们露出窗口）。注册放在 setWindowRef
// 之后，保证触发时窗口引用已就位。
registerDockReopenListener((event, handler) => {
  Electrobun.events.on(event as "reopen", handler);
});

// 面板浏览器宿主：必须在主 UI 的 WebView2 环境创建之后才注册（调试端口只在
// 首个 persist:panel 视图创建前临时写入进程环境，不能污染 persist:default）。
initBrowserPanel(mainWindow);

// WebView2 内容尺寸看门狗：任何绕过 setFrame 的窗口尺寸变化（拖边框 / Aero Snap /
// 外部改尺寸）都不会让内容层跟随，页面视口会大于可见区域、底部输入区被裁掉
// （用户报障"输出框显示不全"的根因，详见 webview-bounds.ts 顶注）。
// 启动爆发期另兜一次"初始最大化时内容尺寸就没对上"的情况。
startWebviewBoundsWatchdog();

registerBroadcastWindow(mainWindow);

initTranslationBroadcast(broadcastWindow);
initServerBroadcast(broadcastWindow);
initModelDownloadBroadcast(broadcastWindow);
initSolidcraftDownloadBroadcast(broadcastWindow);
initCraftAnythingDownloadBroadcast(broadcastWindow);
initReasonNetworkDownloadBroadcast(broadcastWindow);
initTTSModelDownloadBroadcast(broadcastWindow);
initGatewayBroadcast(broadcastWindow);
initEngineDownloadBroadcast(broadcastWindow);
initMlxInstallBroadcast(broadcastWindow);
initMlxModelDownloadBroadcast(broadcastWindow);
initDiffusersInstallBroadcast(broadcastWindow);
initDiffusersModelDownloadBroadcast(broadcastWindow);
initPixelleBroadcast(broadcastWindow);
initMediaSetupBroadcast(broadcastWindow);
initPpOcrBroadcast(broadcastWindow);
initJevBroadcast(broadcastWindow);
initTessInstallBroadcast(broadcastWindow);
initVllmInstallBroadcast(broadcastWindow);
initSglangInstallBroadcast(broadcastWindow);
initSkillsBroadcast(broadcastWindow);
initEvolutionBroadcast(broadcastWindow);
initBackupBroadcast(broadcastWindow);
initActivationBroadcast(broadcastWindow);
initMountsBroadcast(broadcastWindow);

// 灵动岛只在 Windows 提供。macOS 的窗口层级 / 光标采样链路与岛的交互模型冲突：
// 产品上整体隐藏 —— 不建岛窗 / 宠物窗，不跑位置天气，设置页与托盘也不给入口。
// 注意这里必须真的跳过启动链路，不能只靠 ISLAND_ENABLED=0 —— 设置一开还是会建窗。
if (islandSupportedOn(process.platform)) {
  // 灵动岛：独立 BrowserWindow + 独立 HTML 入口，复用同一套 Vite 产物。
  // 岛有**自己的一份 RPC**（见 island-window.ts 顶注：共用 appRPC 会顶掉主窗口
  // 的 transport），状态推送走 islandState 通道，不进主窗口的广播注册表。
  // 岛只在需要时创建（默认关闭）。
  // 岛昼夜的本机位置：离线推断先就位，Windows 系统定位作为后台精度升级（不联网、不落盘）。
  startIslandSolarLocationProbe();
  // 岛上真实天气：位置就位后拉 wttr.in（无 key；ISLAND_WEATHER 门禁，关=零网络请求）。
  startIslandWeatherLoop();
  configureIslandWindow({
    url: await getIslandViewUrl(),
  });
  applyIslandSettings();

  // 宠物窗（岛宠一体 B6 / B27）：岛启用期间预建隐藏窗（3D 模型提前就绪），拖出只显示。岛窗 frame 经 getter 注入
  // ——pet-window 不 import island-window（避免 island-state ↔ pet-window 成环）。
  configurePetWindow({
    url: await getPetViewUrl(),
    getIslandFrame: () => getIslandFrame(),
  });

  // 白泽的周记（岛宠一体 B7）：到点写一篇真实统计的复盘，落通知中心（不弹岛）。
  startPetJournal();
}

/**
 * 默认最大化启动。
 *
 * **必须等 webview 就绪之后再调**，不能紧跟 `new BrowserWindow(...)`：
 * Electrobun 建窗后立刻 `initWebview()`，而 Windows 上的 WebView2 是**异步创建**的，
 * 那一刻子视图还不存在 —— 此时 maximize() 产生的尺寸变化被丢掉，WebView2 最终按建窗
 * 时的 900×700 落地，于是最大化后的窗口右侧 / 底部留白（内容挤在左上角），
 * 直到下一次真实的窗口尺寸变化才跟上（拖动边缘就会自己恢复）。
 * 放到 dom-ready（= WebView2 已挂载且页面已加载）里做，这一次 resize 才会被它接住。
 *
 * `frame` 保持 900×700：它是「还原（unmaximize）后」的尺寸，不该为最大化去撑大。
 * dom-ready 在 webview 重载（HMR / 刷新）时会再触发，重复 maximize() 是安全的空操作。
 */
function maximizeOnReady() {
  try {
    // 用「工作区伪最大化」而不是原生 maximize()：原生路径会盖住任务栏，
    // 不是 Windows 原生应用的行为（见 window-controls.ts 顶部说明）。
    // dom-ready 可能多次触发（刷新 / HMR），这里只做「最大化」不做切换。
    windowMaximize();
  } catch {
    // 最大化失败不该挡住后续的广播（窗口仍是可用的 900×700）
  }
}

mainWindow.webview.on("dom-ready", () => {
  maximizeOnReady();
  // 这里不 show：dom-ready 只代表 DOM 加载完，WebView2 可能还没提交任何合成帧。
  // 露出时机交给「渲染层首帧上报（notifyUiFirstPaint）vs 800ms 兜底」竞速，
  // 见 window.ts 的 revealMainWindowOnce。
  broadcastUpdateStatus();
  // 刷新 / HMR 后 store 会重置，这里补推一次服务器与网关的当前状态。
  broadcastCurrentStatus(mainWindow);
});

// 系统托盘（FUT-01）：快速显示窗口 + 灵动岛开关 + 退出入口。
createTray(mainWindow);

// 每次启动都对齐一次开机自启的注册表路径：升级 / 挪动安装目录后命令会变，
// 只在拨开关那一刻写入的话，下一次开机就会指向旧路径。
applyAutoLaunch();

/**
 * 兜底定时器：dom-ready 在极少数情况下可能不触发（webview 加载异常、事件在处理器
 * 注册前已发出等），不能把「启动即最大化」押在单一事件上。这里用一次性定时器确保窗口
 * 最终仍被最大化。`windowMaximize` 本身是幂等的（已铺满工作区时是空操作），所以即便
 * dom-ready 已成功，这里也只是一次安全的空操作；若 dom-ready 真的漏了，这里补上。
 */
setTimeout(() => {
  maximizeOnReady();
  // fail-closed：窗口是 hidden 创建的，若渲染层首帧上报（notifyUiFirstPaint）
  // 漏发 / 通道失败，这里保证窗口最迟 800ms 必现（HTML 已带深色背景，不闪白）。
  revealMainWindowOnce();
}, 800);

// CLI 控制通道（Unix socket），供 `yanzhiti` 命令唤醒/导航/管理。
void startControlServer();

// CommandCenter + Work2Skill 信令服务器（127.0.0.1:19784）。
// 失败只记日志，不阻断主进程启动。
void startCommandServer();

// 方案 B 最小 PoC：YANZHITI07 侧车仅在 YANZHITI07_SIDECAR_MODE=enabled 时异步拉起；
// 默认 disabled 时不 spawn / 不探活 / 不建 pidfile，任何失败只降级不阻断壳启动。
void autoStartYanzhiti07().catch((err) => {
  logEvent({
    level: "warn",
    source: "app",
    event: "yanzhiti07.sidecar.autostart_failed",
    message: "YANZHITI07 侧车自动启动失败（已降级）",
    detail: { error: err instanceof Error ? err.message : String(err) },
  });
});

// 安装阶段 / 上次更新失败的状态经此流入 updateState（横幅展示 + 错误翻译）。
initUpdateStatusBridge();

// 对账上次更新 helper 的结果文件：helper 独立进程运行，成功失败只写 JSON，
// 应用侧不读就是静默（2026-10-30 的「退出后不再打开」就是这么藏住的）。
// 失败时除落日志外，再进通知中心给用户一个可操作的提示。
{
  const helperFailures = reconcileHelperResults(getDataDir());
  // reconcileHelperResults 已按 mtime 倒序返回，首项才是最新失败。
  const lastFailure = helperFailures[0];
  if (lastFailure) {
    notify({
      kind: "error",
      title: "上次更新未能完成",
      body: `应用更新阶段失败（${lastFailure.result.phase ?? "未知阶段"}：${lastFailure.result.message ?? "未知原因"}），当前仍是旧版本，可正常使用。重新检查更新或重新运行安装包即可重试。`,
    });
  }
}

// 一次性恢复被 0.2.0.x 设备库拆分窗口孤儿化的设备级配置（云服务商行 / 云对话
// 选中状态 / 推理服务器等 device 作用域设置键）。必须在 AUTO_UPDATE / 自动起服等
// 读 device 作用域设置的启动逻辑之前执行，恢复值才能影响本次启动行为。
// 幂等（done 标记）+ fail-open，详见 db/legacy-device-recovery.ts。
recoverLegacyDeviceState();

// 升级后首次启动：往通知中心推一条「本次更新了什么」（点开是更新内容弹窗）。
// 必须在设备级设置可读之后（recoverLegacyDeviceState 之前读会拿到旧库的值），
// 且与自动更新检查互不依赖 —— 离线安装、关掉 AUTO_UPDATE 的用户同样要看到。
announceUpdateNotes();

// Check for updates on startup（"关于我们 → 自动更新" 开关可关闭，仅手动检查）
if (getSetting("AUTO_UPDATE") !== "0") {
  checkForUpdate();
}

// Auto-start local server if configured and enabled
if (
  isConfigured() &&
  getSetting("SERVER_MODE") === "local" &&
  getSetting("AUTO_START_SERVER") !== "0"
) {
  ServerManager.startServer()
    .then((result) => {
      // 成功也要落日志：这台机器出现过「有时自动拉起、有时静默失败」，
      // 只有成败都有据可查才能事后区分（失败若走 rejection，下面 catch 记）。
      log.info({
        source: "server",
        event: "server.auto_start",
        message: result.ok ? "推理服务器已随应用自动启动" : `推理服务器自动启动失败：${result.error ?? "unknown"}`,
        detail: { trigger: "auto_start", engine: getSetting("INFERENCE_ENGINE"), ok: result.ok },
      });
      if (result.ok) {
        console.log("Inference server started successfully");
      } else {
        log.error({
          source: "server",
          event: "server.start.failed",
          message: result.error ?? "推理服务器启动失败",
          detail: { trigger: "auto_start", engine: getSetting("INFERENCE_ENGINE") },
        });
        console.error("Failed to start inference server:", result.error);
      }
    })
    .catch((e) => {
      // startServer 内部（buildCommandLine 等）抛 rejection 时原来没有 catch，
      // 变成静默 unhandled rejection —— 界面「服务器 stopped」却查无任何日志。
      log.error({
        source: "server",
        event: "server.auto_start.rejected",
        message: `推理服务器自动启动抛出异常：${e instanceof Error ? (e.stack ?? e.message) : String(e)}`,
        detail: { trigger: "auto_start", engine: getSetting("INFERENCE_ENGINE"), error: e },
      });
    });
}

// API 网关默认随应用启动（本地/云端都起）：统一对外提供 OpenAI / Anthropic / Responses
// 协议，按模型 ID 把请求路由到本地推理服务器或云端 API，供集成 CLI 与客户端使用。
if (Gateway.isGatewayEnabled()) {
  Gateway.startGateway()
    .then((result) => {
      log.info({
        source: "gateway",
        event: "gateway.auto_start",
        message: result.ok ? "API 网关已随应用自动启动" : `API 网关自动启动失败：${result.error ?? "unknown"}`,
        detail: { trigger: "auto_start", ok: result.ok },
      });
      if (result.ok) {
        console.log("API gateway started successfully");
      } else {
        log.error({
          source: "gateway",
          event: "gateway.start.failed",
          message: result.error ?? "API 网关启动失败",
          detail: { trigger: "auto_start" },
        });
        console.error("Failed to start API gateway:", result.error);
      }
    })
    .catch((e) => {
      log.error({
        source: "gateway",
        event: "gateway.auto_start.rejected",
        message: `API 网关自动启动抛出异常：${e instanceof Error ? (e.stack ?? e.message) : String(e)}`,
        detail: { trigger: "auto_start", error: e },
      });
    });
}

// 记忆库维护（启动后台跑一次）：补内容哈希、归档过期/长期未用的低价值记忆、补向量。
// 知识库维护：恢复上次进程遗留的摄取作业、对账分块计数、修剪审计流水。
// 都不阻塞窗口显示，也不影响首屏；失败只记日志。
void runMemoryMaintenance().catch((e) => {
  log.warn({
    source: "memory",
    event: "memory.maintenance.failed",
    message: e instanceof Error ? e.message : String(e),
    detail: { error: e },
  });
  console.error("Memory maintenance failed:", e instanceof Error ? e.message : String(e));
});

// 记忆库维护周期化：桌面端经常一开好几天，只靠启动跑一次会让衰减 / 固化 /
// 近似重复合并在整个开机期间停摆（长时记忆"长不大也不清理"）。
// 每 6 小时补一轮；unref 保证不阻止进程退出。
const MEMORY_MAINTENANCE_INTERVAL_MS = 6 * 60 * 60 * 1000;
const memoryMaintenanceTimer = setInterval(() => {
  void runMemoryMaintenance().catch((e) => {
    log.warn({
      source: "memory",
      event: "memory.maintenance.failed",
      message: e instanceof Error ? e.message : String(e),
      detail: { trigger: "periodic", error: e },
    });
  });
}, MEMORY_MAINTENANCE_INTERVAL_MS);
(memoryMaintenanceTimer as unknown as { unref?: () => void }).unref?.();
void Promise.resolve()
  .then(() => runKbMaintenance())
  .catch((e) => {
    log.warn({
      source: "kb",
      event: "kb.maintenance.failed",
      message: e instanceof Error ? e.message : String(e),
      detail: { error: e },
    });
    console.error("Knowledge base maintenance failed:", e instanceof Error ? e.message : String(e));
  });

// 闲时自进化巡检（RSI）：只在用户开启后生效（默认 off），且仅用本地模型；
// 本地模型没起时自动降级为纯规则模式。定时器已 unref，不阻塞退出。
startEvolutionLoop();

// 磁盘空间巡检：低于 2GB 警告 / 500MB 严重时白泽开口 + 通知中心各提醒一次
// （只在等级升级时喊，恢复不出声）。数据盘写满会让数据库/日志/更新全挂 ——
// 2026-11 客户现场就是写失败才被动发现的。
startDiskSpaceWatch();

// ProAct 闲置预计算：用户闲置时预热推理缓存/预读文件，下次首 token 更快。
// 只在用户开启后生效（默认 off）。与自进化互斥，不抢算力。
startProActLoop();

// 蒸馏级联自动触发：兜底对达到阈值时自动触发训练（默认 10 分钟检查一次）。
// 定时器已 unref，不阻塞退出。
startDistillAutoTrigger();

// 独立 Watchdog 进程：监督主进程心跳，崩溃时独立存活记录现场。
// 必须在所有服务启动之后、close handler 注册之前启动，确保心跳能反映"已就绪"状态。
startWatchdogBridge(updateState.currentVersion);

// 活跃回合计数（chat + Agent）：内存看门狗与空闲卸载共用，有回合在跑时不
// 从中间抽走正在使用的模型（极低水位除外）。必须先注入再启动两个定时器。
setActiveTurnChecker(() => getActiveTurnCount() + getActiveAgentTurnCount());

// 防卡死看门狗：系统空闲内存连续触底时自动卸载最近启动的模型实例 ——
// 本地模型加载/运行把内存吃穿的末端兜底（预检在 startServedModel 里拦第一种）。
// 定时器已 unref；无驻留实例时只采样不动作。
startServedMemoryWatchdog();

  // 空闲自动卸载（PERF-01）：空闲 N 分钟后释放显存 / 内存。
  // 在途任务感知（内存看门狗 + 空闲卸载共用一份口径）：
  // - activeTurnChecker：chat 流 + Agent 回合的总数，>0 时 idle 卸载整体跳过；
  // - busyInstanceChecker：Agent / chat 走的是"当前活动实例"，把它标记成 busy，
  //   让内存看门狗优先卸载空闲实例，而不是把正跑着的模型拦腰斩断。
  // 两个 checker 都只是读计数 / 读 id，没有副作用，也不会引入模块循环依赖。
  const activeTurnCount = () => getActiveTurnCount() + getActiveAgentTurnCount();
  setActiveTurnChecker(activeTurnCount);
  setBusyInstanceChecker((id) => {
    if (activeTurnCount() === 0) return false;
    return getActiveServedId() === id;
  });
startIdleUnloadCheck();

// Handle window close
mainWindow.on("close", async () => {
  // 停掉**全部**已启动模型：推理进程是 detached 的，漏一个就留下占显存的孤儿。
  await Promise.all([
    stopAllServed(),
    stopAsr(),
    Gateway.stopGateway(),
    stopPpOcr(),
    cleanupBrowser(),
    stopDiffusersModel(),
    stopYanzhiti07(),
  ]);
  // 侧边面板里的终端 shell：跟着窗口一起收掉，别留下没人管的会话。
  closeAllTerminals();
  shutdownSkills();
  stopEvolutionLoop();
  stopDiskSpaceWatch();
  stopServedMemoryWatchdog();
  stopIdleUnloadCheck();
  destroyTray();
  stopControlServer();
  stopCommandServer();
  stopWatchdogBridge();
  stopAllTriggers();
  stopAllMountWatchers();
  stopProActLoop();
  stopDistillAutoTrigger();
  stopAllDistillProcesses();

  Utils.quit();
});

// Cleanup on quit
Electrobun.events.on("before-quit", async () => {
  // 退出链此前没有入口日志：无人值守时应用自行退出（实测锁屏期间发生过一次），
  // app.log 里只剩「岛销毁 + 各服务停止」，无法判断是托盘、更新让位还是系统会话结束。
  //
  // 这条必须**在任何 await 之前同步写完**：Electrobun 的 `quitGracefully` 触发本事件
  // 后只在原生侧留 5s，而 `process.exit()` 路径（更新收敛）在事件返回后立刻消失，
  // handler 里 await 之后的代码可能一行都不执行 —— 实测那条路径只留下
  // `app.exit_called`，`app.before_quit` 反而丢了。
  const initial = getQuitRequestedBy();
  logEvent({
    level: "info",
    source: "app",
    event: "app.before_quit",
    message: initial
      ? `收到退出事件（${initial.origin}）`
      : "收到退出事件（来源未记录：原生层/OS 会话/窗口关闭）",
    detail: {
      pid: process.pid,
      uptimeMs: Math.round(process.uptime() * 1000),
      origin: initial?.origin ?? null,
      requestedAgoMs: initial ? Date.now() - initial.at : null,
      // 锁屏中的退出 vs 会话/电源事件：锁屏时无前台窗口，原生层若因此认为
      // 「无窗口 = 该退出」会在这里留下 sessionLocked=true 的证据。
      sessionLocked: isSessionLocked(),
      consoleHost: readConsoleHost(),
      quitting: isAppQuitting(),
    },
  });
  // 先置退出标记：否则退出链上的窗口关闭会被 will-close 拦成「隐藏」。
  markAppQuitting();
  destroyIslandWindow("app-quit");
  // Watchdog 必须**同步**停：Electrobun 的原生退出不等 JS 的 await，进程一消失
  // Windows 就把 watchdog 子进程一起带走（实测 app.log 里没有任何 watchdog.stop /
  // watchdog.exit，主进程侧只看到 `watchdog.exited_unexpected`）。放在后面的
  // await 队列里等于永远不执行 —— 这也是那条「code=58」的来源：它是被连坐杀掉的，
  // 不是 watchdog 自己退出。
  stopWatchdogBridge();

  // 来源补记：Electrobun 自己先监听 SIGINT/SIGTERM（注册早于我们）并直接触发
  // before-quit，我们挂在信号上的来源标记要到下一个 tick 才写 —— 上一条日志
  // 此时仍是「未记录」。这里补一条，事后能对上是谁发的信号。
  void (async () => {
    await new Promise((r) => setTimeout(r, 0));
    const late = getQuitRequestedBy();
    if (!late || late === initial) return;
    logEvent({
      level: "info",
      source: "app",
      event: "app.before_quit_origin",
      message: `退出来源补记（${late.origin}）`,
      detail: {
        origin: late.origin,
        requestedAgoMs: Date.now() - late.at,
        sessionLocked: isSessionLocked(),
      },
    });
  })();

  await Promise.all([
    stopAllServed(),
    stopAsr(),
    Gateway.stopGateway(),
    stopPpOcr(),
    cleanupBrowser(),
    stopDiffusersModel(),
    stopYanzhiti07(),
  ]);
  stopAllMlxDownloads();
  stopAllTTSClones();
  closeAllTerminals();
  shutdownSkills();
  // 两个出口是并列的、都会执行：stop 是幂等的，重复调无害。
  stopEvolutionLoop();
  stopDiskSpaceWatch();
  stopServedMemoryWatchdog();
  stopIdleUnloadCheck();
  destroyTray();
  stopControlServer();
  stopCommandServer();
  stopAllTriggers();
  stopAllMountWatchers();
  stopProActLoop();
  stopDistillAutoTrigger();
  stopAllDistillProcesses();
});

// Safety net for unexpected termination
// SIGINT：Electrobun 自己会监听并直接走 before-quit（控制台 Ctrl+C / 会话结束时可能收到）。
// 我们的监听排在它后面，before-quit 日志此时已经写过一次 —— 这条日志用于事后归因。
process.on("SIGINT", () => {
  markQuitRequested("sigint");
  logEvent({
    level: "warn",
    source: "app",
    event: "app.sigint",
    message: "收到 SIGINT",
    detail: { pid: process.pid },
  });
});

process.on("SIGTERM", () => {
  // 退出标记：别再让 will-close 把关闭拦成隐藏。
  markQuitRequested("sigterm");
  markAppQuitting();
  logEvent({
    level: "warn",
    source: "app",
    event: "app.sigterm",
    message: "收到 SIGTERM，正在停止推理服务与子进程",
  });
  ServerManager.forceKill();
  void Gateway.stopGateway();
  stopControlServer();
  stopCommandServer();
  stopYanzhiti07Sync();
  stopAllDistillProcesses();
  void stopDiffusersModel();
  stopAllMlxDownloads();
  stopAllTTSClones();
});

process.on("uncaughtException", (err) => {
  // Bun 1.4.0 stream bug (#45721): "Controller is already closed" 来自
  // endReadableNT，是 RPC stream 关闭与 GC 竞争的误报，不影响功能。
  // Electrobun 的 handler 已在文件顶部移除，这里接管：对该错误仅记录，
  // 不杀服务、不退出。其他错误仍走原有"落盘 → 清理 → 退出"流程。
  if (err instanceof Error && err.message?.includes("Controller is already closed")) {
    logEvent({
      level: "warn",
      source: "app",
      event: "app.bun_stream_bug_ignored",
      message: "忽略 Bun 1.4.0 Controller is already closed stream bug (#45721)",
      detail: { stack: err.stack },
    });
    return;
  }
  // 现场先落盘再退出：崩溃前最后一条 app.log 往往就是根因。
  logEvent({
    level: "error",
    source: "app",
    event: "app.uncaught_exception",
    message: err instanceof Error ? err.message : String(err),
    detail: { error: err, name: err instanceof Error ? err.name : undefined },
  });
  console.error("Uncaught exception:", err);
  markAppQuitting();
  ServerManager.forceKill();
  void Gateway.stopGateway();
  stopControlServer();
  stopCommandServer();
  stopYanzhiti07Sync();
  stopAllDistillProcesses();
  void stopDiffusersModel();
  stopAllMlxDownloads();
  stopAllTTSClones();
  process.exit(1);
});

// Bun 默认把未处理的 rejection 视为致命（打印后以非 0 退出）；这里显式接管，
// 保持同样的退出语义，但先把现场写进统一日志 —— 否则打包应用里什么都看不到。
process.on("unhandledRejection", (reason) => {
  logEvent({
    level: "error",
    source: "app",
    event: "app.unhandled_rejection",
    message: reason instanceof Error ? reason.message : String(reason),
    detail: { reason },
  });
  console.error("Unhandled rejection:", reason);
  ServerManager.forceKill();
  void Gateway.stopGateway();
  stopControlServer();
  stopCommandServer();
  stopYanzhiti07Sync();
  stopAllDistillProcesses();
  void stopDiffusersModel();
  stopAllMlxDownloads();
  stopAllTTSClones();
  process.exit(1);
});

log.info({
  source: "app",
  event: "app.ready",
  message: `${APP_NAME} 已就绪（窗口与后台服务已启动）`,
});
console.log(`${APP_NAME} started!`);
