/**
 * 意图守卫：危险动作强制确认，空动作 fail-closed（no_raise）。
 */
import { rsiConfig } from "./config";

/** 危险动作前缀（命中即需人工确认）。 */
const DANGEROUS = ["delete_", "remove_", "drop_", "send_", "exec_", "git_push", "shutdown"];

export class IntentGuard {
  evaluate(action: string, target: string): {
    requireConfirm: boolean;
    level: string;
    reason: string;
  } {
    const verb = typeof action === "string" ? action.trim().toLowerCase() : "";
    const rawTarget = typeof target === "string" ? target.trim() : "";
    if (!verb) {
      return { requireConfirm: true, level: "high", reason: "空动作：fail-closed，需人工确认" };
    }
    for (const prefix of DANGEROUS) {
      if (verb.startsWith(prefix)) {
        return { requireConfirm: true, level: "high", reason: `危险动作 ${prefix}*：需人工确认` };
      }
    }
    if (verb === "write_file" || verb.startsWith("write_file_")) {
      if (!rawTarget) {
        return { requireConfirm: true, level: "high", reason: "write_file 缺少目标：需确认" };
      }
      return this.checkWrite(rawTarget);
    }
    return { requireConfirm: false, level: "low", reason: `动作 ${verb} 不在危险清单` };
  }

  private checkWrite(target: string): {
    requireConfirm: boolean;
    level: string;
    reason: string;
  } {
    const norm = target.replace(/\\/g, "/");
    const roots = rsiConfig().sandboxRoots.map((r) => r.replace(/\\/g, "/").replace(/\/+$/, ""));
    const inside = roots.some((root) => norm === root || norm.startsWith(`${root}/`));
    if (inside) {
      return { requireConfirm: false, level: "low", reason: `write_file 位于沙箱内: ${norm}` };
    }
    return {
      requireConfirm: true,
      level: "medium",
      reason: `write_file 目标 ${norm} 不在沙箱：需确认`,
    };
  }
}
