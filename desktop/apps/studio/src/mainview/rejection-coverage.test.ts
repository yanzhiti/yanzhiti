import { describe, it, expect } from "bun:test";
import { readFileSync, readdirSync, statSync } from "fs";
import { join } from "path";

const mainviewDir = join(import.meta.dir);

function findSourceFiles(dir: string, acc: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      findSourceFiles(full, acc);
    } else if ((full.endsWith(".ts") || full.endsWith(".tsx")) && !full.includes(".test.")) {
      acc.push(full);
    }
  }
  return acc;
}

describe("rpcClient Promise rejection 覆盖率", () => {
  const files = findSourceFiles(mainviewDir);
  const thenViolations: string[] = [];
  const onClickViolations: string[] = [];
  const fireForgetViolations: string[] = [];

  for (const f of files) {
    const content = readFileSync(f, "utf-8");
    const lines = content.split("\n");

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (!line || !line.includes("rpcClient.")) continue;
      const commentIdx = line.indexOf("//");
      const rpcIdx = line.indexOf("rpcClient.");
      if (commentIdx !== -1 && commentIdx < rpcIdx) continue;

      const thenIdx = line.indexOf(".then(");
      if (thenIdx !== -1 && rpcIdx < thenIdx && !line.includes(".catch")) {
        const nearby = lines.slice(i, Math.min(i + 10, lines.length)).join("\n");
        const hasCatch = nearby.includes(".catch");
        const isMultiLine = line.trim().endsWith(".then(") || !line.includes(");");
        const arrowCount = (nearby.match(/=>/g) || []).length;
        const hasTwoArgRejection = isMultiLine && arrowCount >= 2;
        const hasEmptyRejection = nearby.includes("() => {}") || nearby.includes("() =>{}");
        if (!hasCatch && !hasTwoArgRejection && !hasEmptyRejection) {
          thenViolations.push(
            `${f.replace(mainviewDir, "")}:${i + 1}: ${line.trim().slice(0, 120)}`,
          );
        }
      }

      if (
        line.includes("void rpcClient.") &&
        !line.includes(".catch") &&
        !line.includes(".then") &&
        !line.includes("await ")
      ) {
        const isMultiLineStart = line.trim().endsWith("{") || line.trim().endsWith("({");
        if (isMultiLineStart) {
          const nearby = lines.slice(i, Math.min(i + 8, lines.length)).join("\n");
          if (!nearby.includes(".catch")) {
            fireForgetViolations.push(
              `${f.replace(mainviewDir, "")}:${i + 1}: ${line.trim().slice(0, 120)}`,
            );
          }
        } else {
          fireForgetViolations.push(
            `${f.replace(mainviewDir, "")}:${i + 1}: ${line.trim().slice(0, 120)}`,
          );
        }
      }

      if (
        line.includes("onClick=") &&
        rpcIdx !== -1 &&
        !line.includes("void ") &&
        !line.includes(".catch") &&
        !line.includes(".then") &&
        !line.includes("await ")
      ) {
        onClickViolations.push(
          `${f.replace(mainviewDir, "")}:${i + 1}: ${line.trim().slice(0, 120)}`,
        );
      }
    }
  }

  it("所有 rpcClient().then() 链都有 .catch() 或两参数 rejection handler", () => {
    expect(thenViolations).toEqual([]);
  });

  it("onClick 里的 rpcClient 调用都有 void + .catch", () => {
    expect(onClickViolations).toEqual([]);
  });

  it("void rpcClient fire-and-forget 调用都有 .catch", () => {
    expect(fireForgetViolations).toEqual([]);
  });
});
