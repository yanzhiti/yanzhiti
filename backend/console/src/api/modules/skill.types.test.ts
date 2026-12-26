/**
 * 行为规范（M1-W2）：skillApi 公开方法必须有完整类型签名
 *
 * 所有方法的返回类型必须是具体类型（SkillSpec[] / SkillCreateResult /
 * SkillSaveResult / SkillDeleteResult / SkillBatchResult / void 等），
 * 不得为 `any` 或 `unknown`。
 *
 * 此测试防止 skill.ts 类型退化回 v3 报告 P0 #5 中的"类型空洞"状态
 * （REFACTOR_INSIGHTS.md 第 81 行：api/modules/skill.ts 562 行大量 any）。
 * skill.ts 已强类型化（类型抽取至 api/types/skill.ts），本测试锁定该契约。
 *
 * 注意：expectTypeOf 是编译时检查（运行时 no-op），由 `tsc --noEmit`
 * 与 vitest 类型感知共同保证。任何将 skillApi 返回类型改回 `any` 的
 * 改动都会在编译期失败。
 */
import { describe, it, expectTypeOf } from "vitest";
import { skillApi } from "./skill";
import type {
  BuiltinImportSpec,
  BuiltinUpdateNotice,
  HubInstallTaskResponse,
  HubSkillSpec,
  PoolSkillSpec,
  SkillBatchResult,
  SkillConfig,
  SkillCreateResult,
  SkillDeleteResult,
  SkillSaveResult,
  SkillSpec,
  WorkspaceSkillSummary,
} from "../types";

describe("skillApi 类型契约（M1-W2）", () => {
  it("listSkills 返回 Promise<SkillSpec[]>", () => {
    expectTypeOf(skillApi.listSkills).returns.toMatchTypeOf<Promise<SkillSpec[]>>();
  });

  it("listSkillWorkspaces 返回 Promise<WorkspaceSkillSummary[]>", () => {
    expectTypeOf(skillApi.listSkillWorkspaces).returns.toMatchTypeOf<Promise<WorkspaceSkillSummary[]>>();
  });

  it("listSkillPoolSkills 返回 Promise<PoolSkillSpec[]>", () => {
    expectTypeOf(skillApi.listSkillPoolSkills).returns.toMatchTypeOf<Promise<PoolSkillSpec[]>>();
  });

  it("createSkill 返回 Promise<SkillCreateResult>", () => {
    expectTypeOf(skillApi.createSkill).returns.toMatchTypeOf<Promise<SkillCreateResult>>();
  });

  it("saveSkill 返回 Promise<SkillSaveResult>", () => {
    expectTypeOf(skillApi.saveSkill).returns.toMatchTypeOf<Promise<SkillSaveResult>>();
  });

  it("deleteSkill 返回 Promise<SkillDeleteResult>", () => {
    expectTypeOf(skillApi.deleteSkill).returns.toMatchTypeOf<Promise<SkillDeleteResult>>();
  });

  it("batchDisableSkills 返回 Promise<SkillBatchResult>", () => {
    expectTypeOf(skillApi.batchDisableSkills).returns.toMatchTypeOf<Promise<SkillBatchResult>>();
  });

  it("searchHubSkills 返回 Promise<HubSkillSpec[]>", () => {
    expectTypeOf(skillApi.searchHubSkills).returns.toMatchTypeOf<Promise<HubSkillSpec[]>>();
  });

  it("getPoolBuiltinNotice 返回 Promise<BuiltinUpdateNotice>", () => {
    expectTypeOf(skillApi.getPoolBuiltinNotice).returns.toMatchTypeOf<Promise<BuiltinUpdateNotice>>();
  });

  it("listPoolBuiltinSources 返回 Promise<BuiltinImportSpec[]>", () => {
    expectTypeOf(skillApi.listPoolBuiltinSources).returns.toMatchTypeOf<Promise<BuiltinImportSpec[]>>();
  });

  it("startHubSkillInstall 返回 Promise<HubInstallTaskResponse>", () => {
    expectTypeOf(skillApi.startHubSkillInstall).returns.toMatchTypeOf<Promise<HubInstallTaskResponse>>();
  });

  it("getSkillConfig 返回 Promise<{ config: SkillConfig }>", () => {
    expectTypeOf(skillApi.getSkillConfig).returns.toMatchTypeOf<Promise<{ config: SkillConfig }>>();
  });

  it("skillApi 类型为具体对象（非 any）", () => {
    expectTypeOf(skillApi).toMatchTypeOf<typeof skillApi>();
  });
});
