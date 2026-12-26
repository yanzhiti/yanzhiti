/**
 * 只读命令安全判定：技能可执行验证（verifyByExecution）与可执行世界模型预测
 * （predictEffect）在临时目录真跑命令前的**唯一**闸门。
 *
 * 历史漏洞：两条链路各自复制了一份「前缀白名单 + 注入字符」检查，`find` 在白名单里，
 * 于是 `find /tmp -maxdepth 0 -exec rm -rf ... {} +` 通过了检查并被 execSync 真跑；
 * 多行 bash 块也能靠换行顺序执行第二条命令。两者都能在用户机器上执行任意命令。
 *
 * 因此这里同时做三件事：
 * 1. 禁止任何换行 / shell 注入元字符（强制单行、单条命令）；
 * 2. 管道链每一段都必须以白名单只读命令开头；
 * 3. 对 `find` / `git` 这类「前缀只读但参数可写/可执行」的命令，检查规范化后的
 *    参数里有没有执行/删除/输出选项 —— 引号和反斜杠拼接（`--exe"c"`）也算。
 *
 * 该模块是 shared 纯函数，主进程与 webview 都能用，不依赖 electrobun / db。
 */

/** 只读命令白名单：只跑这些无副作用命令。 */
const READONLY_CMD_WHITELIST =
  /^(grep|cat|ls|test|echo|head|tail|wc|find|pwd|which|file|stat|git status|git log|git diff)\b/;

/**
 * Shell 注入字符：`;` `&&` `||` 分隔多条命令，`` ` ``/`$(`/`${` 做命令替换，
 * `>`/`<` 重定向可写文件，`&` 后台执行，换行可顺序执行第二条命令。
 */
const SHELL_INJECTION_RE = /[;`<>&\r\n]|\|\||\$\(|\$\{/;

/** find 的写/执行动作：POSIX `find -exec … +` 可执行任意命令，`-delete` 可删文件。 */
const DANGEROUS_FIND_RE = /exec|delete|fprint|fls|(?<!\w)ok\b|(?<!\w)ls\b/i;

/** git 的配置/输出选项：`-c` 可改配置，`--output` 可写文件。 */
const DANGEROUS_GIT_RE = /--output|--upload-pack|(?:^|\s)-c(?:=|\s|$)/i;

/** 判断一条命令是否能安全地在临时目录执行。 */
export function isSafeReadOnlyCommand(cmd: string): boolean {
  const trimmed = cmd.trim();
  if (!trimmed || SHELL_INJECTION_RE.test(trimmed)) return false;

  const parts = trimmed
    .split("|")
    .map((p) => p.trim())
    .filter(Boolean);
  if (!parts.every((p) => READONLY_CMD_WHITELIST.test(p))) return false;

  for (const part of parts) {
    // 去掉引号与反斜杠后再匹配：`-exe"c"` / `-exe\`c` 都是 `-exec` 的伪装。
    const normalized = part.replace(/["'\\]/g, "");
    if (/\bfind\b/i.test(normalized) && DANGEROUS_FIND_RE.test(normalized)) return false;
    if (/\bgit\b/i.test(normalized) && DANGEROUS_GIT_RE.test(normalized)) return false;
  }
  return true;
}
