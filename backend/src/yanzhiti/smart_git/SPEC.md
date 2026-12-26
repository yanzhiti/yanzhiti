# Smart Git Assistant — 行为规范 (Behavioral Specification)

> 本文件是 `smart_git` 子项目的唯一真实来源（Single Source of Truth）。
> 测试实现本规范，代码通过测试。任何功能变更必须先更新本规范。

## 1. 概述

`smart_git` 是衍智体编程模式下的"智能 Git 提交与分支管理助手"子项目，提供：
- AI 生成符合 Conventional Commits 规范的提交信息
- 智能解析合并冲突并一键提供解决代码
- 通过 `git router` / CLI 暴露给编程模式前端调用

## 2. 模块划分

```
src/yanzhiti/smart_git/
├── core/
│   ├── git_engine.py        # Git 数据提取与状态操作层
│   ├── branch_manager.py    # 分支管理、合并与冲突解决层
│   ├── prompt_builder.py    # Prompt 动态构建层
│   └── llm_client.py        # LLM 交互层
├── utils/
│   ├── config.py            # 配置加载与校验
│   └── token_counter.py     # Token 估算与截断策略
└── service.py               # 高层服务编排（供 router/CLI 调用）
```

## 3. 行为规范

### 3.1 `utils/token_counter.py` — Token 估算与截断

**SPEC-TC-01** `estimate_tokens(text: str) -> int`
- 输入任意字符串，返回估算 token 数。
- 估算规则：`max(1, len(text) // 4)`（近似 1 token ≈ 4 字符，中文按字符计）。
- 空字符串返回 0。

**SPEC-TC-02** `truncate_to_tokens(text: str, max_tokens: int) -> str`
- 当 `max_tokens <= 0` 时，原样返回 `text`。
- 否则按 `max_tokens * 4` 字符截断，并追加 `"\n...[truncated]"` 标记。
- 若原文未超限，原样返回（不加标记）。

### 3.2 `utils/config.py` — 配置加载

**SPEC-CFG-01** `SmartGitConfig` 数据类
- 字段：
  - `api_base: str = ""`（LLM API 基址，空表示使用全局 provider）
  - `api_key: str = ""`
  - `model: str = ""`（空表示使用默认模型）
  - `max_diff_chars: int = 20000`（单文件 diff 截断阈值）
  - `commit_prompt_template: str = ""`（空表示使用内置默认）
  - `conflict_prompt_template: str = ""`
- 通过 `load_config(config_path: Path | None = None) -> SmartGitConfig` 加载。
- 当指定路径不存在时，返回全默认值的实例（不抛异常）。
- 支持 TOML 格式，节区为 `[smart_git]`。

### 3.3 `core/git_engine.py` — Git 数据提取

**SPEC-GE-01** `GitEngine` 初始化
- `GitEngine(cwd: Path)` 保存工作目录。
- 不在初始化时执行任何 git 命令（惰性）。

**SPEC-GE-02** `get_staged_diff() -> str`
- 执行 `git diff --staged`，返回 stdout。
- 无暂存变更时返回空字符串。
- 自动过滤二进制文件 diff（含 "Binary files" 行被移除）。

**SPEC-GE-03** `safe_diff(path: str | None = None, staged: bool = False) -> str`
- `path` 为 None 时取整体 diff；否则取单文件 diff。
- `staged=True` 时附加 `--staged`。
- 二进制文件 diff 行被过滤。
- 输出按 `max_diff_chars`（默认 20000）截断，超限时追加 `"\n...[truncated]"`。
- 通过 `max_chars` 参数可覆盖默认阈值。

**SPEC-GE-04** `list_conflicted_files() -> list[str]`
- 执行 `git diff --name-only --diff-filter=U`。
- 返回冲突文件相对路径列表（去空白、去重，保持顺序）。
- 无冲突时返回 `[]`。

**SPEC-GE-05** `read_file(path: str) -> str`
- 读取工作区内文件内容（UTF-8，errors="replace"）。
- 路径通过 `safe_join` 校验，禁止逃逸工作区。

### 3.4 `core/prompt_builder.py` — Prompt 构建

**SPEC-PB-01** `build_commit_prompt(diff: str) -> str`
- 输入 diff 文本，返回用于生成 commit message 的 user prompt。
- 内容包含 diff 全文，并要求 AI 输出 Conventional Commits 规范信息。
- 输出格式：纯文本，无多余空白行。

**SPEC-PB-02** `build_conflict_prompt(file_path: str, conflict_text: str) -> str`
- 输入文件路径与含冲突标记的文本，返回冲突解决 user prompt。
- 要求 AI 分析 Ours/Theirs 意图，输出合并后的最终代码片段（仅代码，无解释性前言）。
- prompt 中需明确标注 `<<<<<<<` / `=======` / `>>>>>>>` 标记的语义。

**SPEC-PB-03** `DEFAULT_COMMIT_SYSTEM_PROMPT` 常量
- 非空字符串，约束 AI 为高级工程师，仅输出 commit message。

**SPEC-PB-04** `DEFAULT_CONFLICT_SYSTEM_PROMPT` 常量
- 非空字符串，约束 AI 为代码审查员，输出合并后代码。

**SPEC-PB-05** 自定义模板
- `PromptBuilder(config: SmartGitConfig)` 接受配置。
- 当 `config.commit_prompt_template` 非空时，`build_commit_prompt` 使用自定义模板（支持 `{diff}` 占位符）。
- 否则使用内置默认模板。

### 3.5 `core/llm_client.py` — LLM 交互

**SPEC-LLM-01** `LLMClient` 初始化
- `LLMClient(config: SmartGitConfig)` 保存配置。
- 不在初始化时建立网络连接。

**SPEC-LLM-02** `chat(system: str, user: str) -> str`
- 同步调用 LLM，返回完整响应文本。
- 当 `config.api_base` 与 `config.api_key` 均非空时，使用 openai SDK 直连。
- 否则抛出 `SmartGitError("LLM not configured")`。
- 网络异常时重试最多 3 次（指数退避：1s, 2s, 4s），仍失败则抛出最后一次异常。

**SPEC-LLM-03** `stream_chat(system: str, user: str) -> Iterator[str]`
- 生成器，逐块产出响应文本。
- 当未配置直连时，退化为一次性 `chat` 调用并单次 yield。
- 重试机制同 `chat`。

**SPEC-LLM-04** 可注入回调
- `LLMClient` 接受可选 `provider_call` 回调（`Callable[[str, str], str]`）。
- 当 `provider_call` 提供时，`chat` 与 `stream_chat` 直接调用它，跳过 openai SDK。
- 用于集成衍智体全局 provider 与单元测试注入。

### 3.6 `core/branch_manager.py` — 分支与冲突管理

**SPEC-BM-01** `parse_conflicts(text: str) -> list[ConflictBlock]`
- `ConflictBlock` 字段：`start: int`（行号，0-based）、`ours: str`、`theirs: str`、`raw: str`。
- 正则匹配 `<<<<<<< ... ======= ... >>>>>>>` 块。
- 无冲突时返回 `[]`。
- 支持自定义冲突标记标签（`<<<<<<< HEAD` / `<<<<<<< feature` 等）。

**SPEC-BM-02** `apply_resolution(text: str, block: ConflictBlock, resolution: str) -> str`
- 将指定冲突块替换为 `resolution` 文本，返回新全文。
- 不修改其他冲突块。
- `resolution` 为空字符串时等价于删除该冲突块。

**SPEC-BM-03** `BranchManager` 编排
- `BranchManager(git_engine: GitEngine, prompt_builder: PromptBuilder, llm_client: LLMClient)`。
- `resolve_file(path: str) -> ResolutionResult`：
  1. 读取文件 → 解析冲突块。
  2. 对每个块构建 prompt → 调用 LLM → 收集建议。
  3. 返回 `ResolutionResult(file_path, blocks, suggestions: list[str])`。
- `apply_resolutions(path: str, resolutions: list[str]) -> str`：
  - 按顺序应用建议到对应冲突块，返回写入磁盘后的文件内容。
- 无冲突文件时 `resolve_file` 返回空 `suggestions`。

### 3.7 `service.py` — 高层服务

**SPEC-SVC-01** `SmartGitService` 单例式服务
- `SmartGitService(config: SmartGitConfig | None = None, provider_call=None)`。
- 惰性构建内部 `GitEngine` / `PromptBuilder` / `LLMClient` / `BranchManager`。
- `set_workspace(cwd: Path)` 切换工作区（重建 GitEngine）。

**SPEC-SVC-02** `generate_commit_message(staged: bool = True) -> str`
- 取 diff → 构建 prompt → 调用 LLM → 返回 commit message。
- diff 为空时返回空字符串（不调用 LLM）。

**SPEC-SVC-03** `analyze_conflicts() -> list[ResolutionResult]`
- 列出冲突文件 → 对每个文件 `resolve_file` → 返回结果列表。
- 无冲突时返回 `[]`。

**SPEC-SVC-04** `apply_conflict_resolution(file_path: str, resolutions: list[str]) -> str`
- 委托 `BranchManager.apply_resolutions`，写回磁盘并返回新内容。

### 3.8 异常

**SPEC-ERR-01** `SmartGitError(Exception)`
- 所有 smart_git 模块内部异常的基类。
- 携带 `message: str`。

## 4. 集成点

### 4.1 Git Router（编程模式后端）
- 在 `src/yanzhiti/app/routers/git.py` 新增端点：
  - `POST /workspace/git/ai-commit` → 调用 `SmartGitService.generate_commit_message`
  - `GET /workspace/git/conflicts` → 调用 `SmartGitService.analyze_conflicts`
  - `POST /workspace/git/resolve-conflict` → 调用 `apply_conflict_resolution`

### 4.2 CLI
- 在 `src/yanzhiti/cli/` 新增 `smart_git_cmd.py`，注册 `sgc` 子命令组：
  - `yanzhiti sgc commit` — 生成并（可选）提交
  - `yanzhiti sgc resolve` — 智能解决冲突

## 5. 非功能约束

- 不引入新的第三方依赖（复用已有 `openai`、`pydantic`、`tomllib`/`tomli`）。
- 所有文件 IO 走 `safe_join` 防止路径逃逸。
- 所有 git 命令通过 `run_command_async`（与现有 git router 一致）。
- 中文路径兼容（Windows 优先 UTF-8）。
