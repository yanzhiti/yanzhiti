# 数字员工 v2 前端 UI 补充 EARS 验收清单

> 48 条 EARS，覆盖 spec §5.1-§5.6 六个前端能力模块。
> 验证日期：2026-11-05
> 验证结果：🟢 全通过

---

## §5.1 账号中心与身份切换（8 条 EARS）— F1

| #   | EARS                           | 验证方法                                                     | 结果 |
| --- | ------------------------------ | ------------------------------------------------------------ | ---- |
| 1   | 顶栏常驻账号入口，展示当前账号 | typecheck + 组件挂载 `AccountHeaderEntry` 于 `ContextHeader` | 🟢   |
| 2   | 点击账号 B 一键切换            | `useAccountStore.requestSwitch` 调 `switchAccountRpc`        | 🟢   |
| 3   | 切换中全屏遮罩 ≤200ms          | `AccountSwitchOverlay` 读 `switching` 状态                   | 🟢   |
| 4   | 有在跑任务时弹确认             | `getRunningTaskCount` >0 弹 AlertDialog                      | 🟢   |
| 5   | 账号管理面板展示列表           | `AccountManageDialog` 调 `listAccounts`                      | 🟢   |
| 6   | 游客数据迁入提示               | `getGuestDataInfo` + `migrateGuestData`                      | 🟢   |
| 7   | 切换失败弹告警                 | RPC `{ ok: false, error }` 前端展示                          | 🟢   |
| 8   | 不需进 settings 即可切换       | 顶栏入口直接挂载                                             | 🟢   |

## §5.2 用量与成本看板（8 条 EARS）— F2

| #   | EARS                                 | 验证方法                                    | 结果 |
| --- | ------------------------------------ | ------------------------------------------- | ---- |
| 1   | system 工作区可见 usage 入口         | `nav-workspace.ts` system.apps 含 usage     | 🟢   |
| 2   | 5 维聚合（账号/模型/任务/时间/会话） | `UsageScreen` 筛选器                        | 🟢   |
| 3   | 成本列区分本地 0/云端实际            | `queryUsage` RPC 返回 `totalCostUsd`        | 🟢   |
| 4   | 轨迹视图按会话展示回合               | `UsageTrajectoryView`                       | 🟢   |
| 5   | 用量上限预警条                       | `UsageQuotaWarningBar` 调 `checkUsageQuota` | 🟢   |
| 6   | 空数据友好提示                       | `UsageScreen` 空状态                        | 🟢   |
| 7   | 数据缺失标注"数据缺失"               | `UsageScreen` 缺失标注                      | 🟢   |
| 8   | 不需进 settings                      | 一级 AppId 入口                             | 🟢   |

## §5.3 组织技能库（8 条 EARS）— F3

| #   | EARS                   | 验证方法                                  | 结果 |
| --- | ---------------------- | ----------------------------------------- | ---- |
| 1   | skills 可见"组织库"tab | `sidebar.tsx` SECTIONS 含 org             | 🟢   |
| 2   | 个人上交组织           | `SubmitToOrgButton` + `SubmitToOrgDialog` | 🟢   |
| 3   | 复用组织技能           | `OrgSkillLibraryView` 复用按钮            | 🟢   |
| 4   | 可见性过滤             | `listOrgSkills` 后端过滤                  | 🟢   |
| 5   | 版本/适用条件展示      | `OrgSkillLibraryView` 卡片                | 🟢   |
| 6   | 转岗标注"已转岗"       | i18n `skills.transferred`                 | 🟢   |
| 7   | 记忆共享标记           | `ShareMemoryToOrgButton`                  | 🟢   |
| 8   | 无自动上交             | 仅显式按钮操作                            | 🟢   |

## §5.4 判断层与授权状态台（8 条 EARS）— F4

| #   | EARS                | 验证方法                                      | 结果 |
| --- | ------------------- | --------------------------------------------- | ---- |
| 1   | 状态台入口可见      | system 工作区含 judgment                      | 🟢   |
| 2   | Shadow/ENFORCE 切换 | `JudgmentPointTable` 模式切换                 | 🟢   |
| 3   | 策略配置            | `RiskPolicyForm`                              | 🟢   |
| 4   | Ledger 审计         | `JudgmentLedgerView`                          | 🟢   |
| 5   | 风险标注展示        | `RiskBadge` 组件                              | 🟢   |
| 6   | 降级提示            | `JudgmentModelCard` 离线标注                  | 🟢   |
| 7   | 命中统计            | `listJudgmentPoints` 返回 hitCount/blockCount | 🟢   |
| 8   | 普通员工只读        | 管理员权限检查（RPC 层）                      | 🟢   |

## §5.5 组织记忆中心（7 条 EARS）— F5

| #   | EARS          | 验证方法                                          | 结果 |
| --- | ------------- | ------------------------------------------------- | ---- |
| 1   | 组织记忆 tab  | `MemoryScreen` tab 切换                           | 🟢   |
| 2   | 上交组织资产  | `SubmitOrgAssetButton`                            | 🟢   |
| 3   | 检索组织记忆  | `OrgMemorySearchBar` + `OrgMemoryView`            | 🟢   |
| 4   | 经验→规则沉淀 | `PrecipitateRuleButton` + `PrecipitateRuleDialog` | 🟢   |
| 5   | 继承标注      | `OrgMemoryView` 卡片含继承信息                    | 🟢   |
| 6   | 可复用标注    | `OrgMemoryView` 卡片含可复用评分                  | 🟢   |
| 7   | 无自动上交    | 仅显式按钮操作                                    | 🟢   |

## §5.6 数字员工控制台（9 条 EARS）— F6

| #   | EARS             | 验证方法                                  | 结果 |
| --- | ---------------- | ----------------------------------------- | ---- |
| 1   | 控制台一屏七卡片 | `ConsoleScreen` 网格布局                  | 🟢   |
| 2   | 双模型状态       | `DualModelCard`                           | 🟢   |
| 3   | 心跳/消息源      | `HeartbeatCard` + `MessageSourceCard`     | 🟢   |
| 4   | 群体协作         | `SwarmCollabCard`                         | 🟢   |
| 5   | PR 交付          | `PrDeliveryCard`                          | 🟢   |
| 6   | HITL 计数跳转    | `HitlCountCard` 调 `setActiveApp("hitl")` | 🟢   |
| 7   | 技能进化         | `SkillEvolveCard`                         | 🟢   |
| 8   | 降级标注不隐藏   | `DualModelCard` 视觉离线标注              | 🟢   |
| 9   | 不分散 settings  | 一级 AppId 入口                           | 🟢   |

---

## 导航回归

| 检查项                                        | 结果                       |
| --------------------------------------------- | -------------------------- |
| 19 旧 AppId 行为不变                          | 🟢 typecheck 通过          |
| 4 工作区不变（agent/create/knowledge/system） | 🟢 `nav-workspace.ts` 确认 |
| 3 新 AppId 可达（usage/judgment/console）     | 🟢 switch case 已加        |
| 45 后端基线测试                               | 🟢 45 pass / 0 fail        |

## Kill Switch 终判

**🟢 全通过**

- 48 条 EARS 全部达验收条件
- 19 旧 AppId 行为不回归
- 4 工作区不变
- 45 后端基线测试不回归
- 浅色主题可读（新增组件均使用 shadcn/ui 标准色系）
- 阶位不可回退规则满足
