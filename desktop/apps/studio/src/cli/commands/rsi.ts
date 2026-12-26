/**
 * `yanzhiti rsi` — 驱动源码自进化引擎（L1 闭环 / L2 策略 / L3 架构 / APEX）。
 *
 * 默认写根限定在 apps/studio/src/bun/rsi/ 沙箱；验证门全过才自动落地，
 * 失败自动从检查点回滚。可用环境变量见 src/bun/rsi/config.ts。
 */
import { optBool, optString, type ParsedArgs } from "../args";

function pretty(value: unknown): void {
  console.log(JSON.stringify(value, null, 2));
}

export async function cmdRsi(parsed: ParsedArgs): Promise<void> {
  // main() 传给命令处理器的 positionals 已去掉命令名本身，首项就是子命令。
  const sub = parsed.positionals[0] ?? "status";
  const { getEngine } = await import("../../bun/rsi/orchestrator");
  const engine = getEngine();

  switch (sub) {
    case "probe": {
      pretty(await engine.probe());
      return;
    }
    case "status": {
      pretty(engine.flywheel());
      return;
    }
    case "governor": {
      pretty(engine.flywheel().governor);
      return;
    }
    case "contracts": {
      pretty(engine.flywheel().editContract);
      return;
    }
    case "feature": {
      const { runOnce } = await import("../../bun/rsi/feature-foundry");
      pretty(await runOnce({ round: engine.loop.currentRound }));
      return;
    }
    case "audit": {
      const { auditRejections, formatAuditReport } = await import("../../bun/rsi/replay-audit");
      const { effectiveGateParams } = await import("../../bun/rsi/gate-governor");
      const report = auditRejections(engine.archive.all(), effectiveGateParams());
      console.log(formatAuditReport(report));
      if (optBool(parsed.options, "json")) pretty(report);
      return;
    }
    case "anchors": {
      const { EvolutionAnchors } = await import("../../bun/rsi/evolution-anchors");
      pretty(new EvolutionAnchors().all());
      return;
    }
    case "tasks": {
      const { RealTaskQueue } = await import("../../bun/rsi/real-task-queue");
      const queue = new RealTaskQueue();
      pretty({ stats: queue.stats(), tasks: queue.loadAll() });
      return;
    }
    case "baseline": {
      const { rsiConfig } = await import("../../bun/rsi/config");
      const { runCommand, failureSummary } = await import("../../bun/rsi/util");
      const { saveJson } = await import("../../bun/rsi/store");
      const cfg = rsiConfig();
      const failures = new Set<string>();
      for (const [name, argv] of [
        ["typecheck", cfg.verify.typecheck],
        ["test", cfg.verify.test],
        ["lint", cfg.verify.lint],
      ] as Array<[string, string[]]>) {
        const result = await runCommand(argv, cfg.repoRoot, cfg.verifyTimeoutMs);
        const lines = failureSummary(result.output, 500);
        for (const line of lines) failures.add(line);
        console.log(`[RSI] baseline ${name}: exit ${result.code}, ${lines.length} 条失败摘要`);
      }
      saveJson("verify-baseline.json", [...failures]);
      console.log(`[RSI] 已保存验证基线（${failures.size} 条），后续门只拒绝「新增失败」`);
      return;
    }
    case "cycle": {
      const rounds = Number.parseInt(optString(parsed.options, "rounds") ?? "1", 10) || 1;
      for (let i = 0; i < rounds; i += 1) {
        const result = await engine.cycle();
        console.log(
          `[RSI] round=${result.round} ${result.ok ? "OK" : "SKIP"} ${result.reason} ` +
            `(adopted=${result.adopted.length} candidates=${result.candidates.length} rejected=${result.rejected.length} ${result.elapsedMs}ms)`,
        );
        if (result.adopted.length > 0) pretty(result.adopted.map((a) => ({ file: a.file, gates: a.gates.length, score: a.score })));
        if (result.candidates.length > 0)
          console.log(`[RSI] 候选补丁（未落地）: ${result.candidates.map((c) => c.file).join(", ")}`);
      }
      return;
    }
    case "start": {
      const interval = Number.parseInt(optString(parsed.options, "interval") ?? "60000", 10) || 60000;
      engine.start(interval);
      console.log(`[RSI] 后台循环已启动（每 ${interval}ms 一轮），Ctrl+C 停止`);
      await new Promise<void>((done) => {
        process.once("SIGINT", () => done());
      });
      engine.stop();
      console.log("[RSI] 已停止");
      return;
    }
    case "archive": {
      const limit = Number.parseInt(optString(parsed.options, "limit") ?? "20", 10) || 20;
      pretty(engine.archive.recent(limit));
      return;
    }
    case "rollback": {
      const { Checkpoint } = await import("../../bun/rsi/checkpoint");
      const ok = new Checkpoint().restore();
      console.log(ok ? "[RSI] 已回滚到最近检查点" : "[RSI] 无可用检查点");
      return;
    }
    case "architecture": {
      pretty(engine.architectureCycle());
      return;
    }
    case "intent": {
      const action = parsed.positionals[1] ?? "modify_source_diff";
      const target = parsed.positionals[2] ?? "";
      pretty(engine.auditIntent(action, target));
      return;
    }
    default: {
      console.error(
        `未知 rsi 子命令：${sub}\n可用：probe | status | governor | contracts | feature | audit | anchors | tasks | baseline | cycle | start | archive | rollback | architecture | intent`,
      );
    }
  }
}
