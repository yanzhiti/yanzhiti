/**
 * Windows 应用身份的**单一事实来源**（Single Source of Truth）。
 *
 * ── 为什么必须有这个文件 ────────────────────────────────────────────────
 * 「任务栏显示 Bun 而不是 YANZHITI」反复出现过几次，其中一个结构性原因是
 * 身份常量散落在四处、彼此没有任何校验：
 *
 *   electrobun.config.ts 的 app.identifier
 *   src/bun/windows-identity.ts 的 AUMID
 *   scripts/installer/windows.nsi 的 -DIDENTIFIER（编译期注入）
 *   scripts/build-installer.mjs 里从配置文本抠 identifier 的正则
 *
 * 改一处忘一处 → 快捷方式里写的 AUMID 与进程设置的不一致 → shell 找不到
 * 关联快捷方式 → 回退到窗口宿主 `bin/bun.exe` 的文件名 → 又显示 "Bun"。
 * 现在构建配置直接 import 本文件，其余各处由 `scripts/verify-brand-identity.ts`
 * 在 CI / 发布前门禁里逐一校验一致，漂移会在提交前报错而不是等用户截图。
 *
 * ── 任务栏名字的真相（已被证伪过一次，别再走弯路）─────────────────────
 * 名字来自「**带同名 AppUserModelID 属性的开始菜单/桌面快捷方式**」，
 * 与 exe 的 VERSIONINFO ProductName/FileDescription、窗口标题、以及注册表
 * `HKCU\Software\Classes\AppUserModelId\<AUMID>\DisplayName` **全都无关**。
 * 实测：给 .lnk 写入 AUMID 后任务栏立刻变成 YANZHITI；改 ProductName 毫无变化。
 * 完整取证见 src/bun/windows-identity.ts 顶注与
 * scripts/verify-brand-identity.ts 的一致性门禁。
 *
 * 注意：`src/shared/*` 会被主进程与 webview 同时引用，这里只能放纯常量，
 * 不得 import electrobun 或任何平台相关模块。
 */

/** 反向域名应用标识 —— 同时用作 AppUserModelID、数据目录名、Updater manifest 校验值。 */
export const APP_ID = "com.xze.yanzhitidesk";

/** Windows 任务栏分组用的 AppUserModelID，必须与 APP_ID 相同。 */
export const APP_AUMID = APP_ID;

/**
 * 打包载荷 / 快捷方式用的短名。
 * 不能改成完整品牌名：Zig std.tar 的 ustar 条目名只有 100 字节，
 * 见 src/shared/brand.ts 开头的完整推导。
 */
export const APP_BUNDLE_NAME = "YANZHITI";

/** 安装目录 = `%LOCALAPPDATA%\\<APP_ID>\\<channel>\\app`。 */
export const APP_INSTALL_FOLDER = APP_ID;

/** 快捷方式文件名允许的前缀（中文名也算，避免将来改名后自愈漏掉）。 */
export const APP_SHORTCUT_STEMS = ["YANZHITI", "衍智体"] as const;
