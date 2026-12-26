/**
 * Computer Use 系统输入工具 —— 真能力（真实键鼠控制）。
 *
 * 为什么单独一个工具：GUI 自动化的核心是"看（screenshot）→ 操作（键鼠）→ 验（再截图）"。
 * 截图和看图已有 screenshot/view_image 工具，但**键鼠输入**此前只在 CommandCenter
 * 远程控制链路（WebRTC data channel）里，Agent 自己调不到——这是"通用自主
 * Computer Use"缺失的根因。本工具把 command-center/input/simulator 的跨平台实现
 * （Windows SendInput / macOS osascript / Linux xdotool）直接暴露给 Agent。
 *
 * 安全：走 desktop 权限类别（gated，默认询问）——控制用户键鼠是高影响操作。
 */
import { Type } from "typebox";

import { logEvent } from "./app-log";
import { errorResult, textResult, type BuiltTool, type ToolContext } from "./agent-tools";
import { simulateInput, type InputEvent } from "./command-center/input/simulator";

function num(v: unknown): number | null {
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

function buildComputerControlTool(_ctx: ToolContext): BuiltTool {
  return {
    name: "computer_control",
    label: "控制键鼠",
    description:
      "Control the user's mouse and keyboard (real GUI automation). " +
      "Actions: click (x,y[,button,double]), type (text), key (key[,modifiers]), scroll (x,y,deltaY), move (x,y). " +
      "Coordinate space = primary screen pixels (same as screenshot output). " +
      "Workflow: screenshot → computer_control → screenshot to verify the effect.",
    parameters: Type.Object({
      action: Type.String({
        description: "One of: click | type | key | scroll | move",
      }),
      x: Type.Optional(Type.Number({ description: "Screen X pixel (click/scroll/move)." })),
      y: Type.Optional(Type.Number({ description: "Screen Y pixel (click/scroll/move)." })),
      button: Type.Optional(
        Type.String({ description: "Mouse button: left (default) | right | middle (click only)." }),
      ),
      double: Type.Optional(Type.Boolean({ description: "Double click (click only)." })),
      text: Type.Optional(Type.String({ description: "Text to type (type only)." })),
      key: Type.Optional(
        Type.String({
          description:
            "Key name (key only): Enter, Tab, Escape, Backspace, Delete, Home, End, ArrowUp/Down/Left/Right, or a character.",
        }),
      ),
      modifiers: Type.Optional(
        Type.Array(Type.String(), {
          description: 'Modifier keys, e.g. ["ctrl"],["shift","cmd"] (key only).',
        }),
      ),
      deltaY: Type.Optional(
        Type.Number({
          description: "Scroll amount (scroll only): positive = up, negative = down.",
        }),
      ),
    }),
    execute: async (
      id,
      p: {
        action: string;
        x?: number;
        y?: number;
        button?: string;
        double?: boolean;
        text?: string;
        key?: string;
        modifiers?: string[];
        deltaY?: number;
      },
    ) => {
      const action = (p.action ?? "").trim().toLowerCase();
      if (!action) return errorResult("需要 action 参数（click/type/key/scroll/move）。");

      const button = (["left", "right", "middle"].includes(p.button ?? "") ? p.button : "left") as
        | "left"
        | "right"
        | "middle";

      let event: InputEvent;
      switch (action) {
        case "click": {
          const x = num(p.x);
          const y = num(p.y);
          if (x === null || y === null) return errorResult("click 需要 x/y 屏幕坐标。");
          event = { type: "mouse-click", x, y, button, doubleClick: p.double === true };
          break;
        }
        case "move": {
          const x = num(p.x);
          const y = num(p.y);
          if (x === null || y === null) return errorResult("move 需要 x/y 屏幕坐标。");
          event = { type: "mouse-move", x, y };
          break;
        }
        case "type": {
          const text = p.text ?? "";
          if (!text) return errorResult("type 需要 text 参数（要键入的文本）。");
          if (text.length > 2000) return errorResult("text 过长（>2000 字符），请分段键入。");
          event = { type: "key-type", text };
          break;
        }
        case "key": {
          const key = (p.key ?? "").trim();
          if (!key) return errorResult("key 需要 key 参数（键名，如 Enter/Escape/ArrowDown）。");
          const modifiers = (p.modifiers ?? []).filter((m) => typeof m === "string" && m.trim());
          event = { type: "key-press", key, modifiers: modifiers.length ? modifiers : undefined };
          break;
        }
        case "scroll": {
          const deltaY = num(p.deltaY);
          if (deltaY === null) return errorResult("scroll 需要 deltaY 参数（正=向上，负=向下）。");
          const x = num(p.x);
          const y = num(p.y);
          event = {
            type: "mouse-scroll",
            x: x ?? 0,
            y: y ?? 0,
            deltaX: 0,
            deltaY,
          };
          break;
        }
        default:
          return errorResult(`未知 action：${action}。可用：click / type / key / scroll / move`);
      }

      const r = await simulateInput(event);
      logEvent({
        level: "info",
        source: "agent",
        event: "computer_control.action",
        message: `computer_control: ${action}`,
        detail: { ok: r.ok, error: r.error ?? null },
      });
      if (!r.ok) return errorResult(`输入模拟失败：${r.error ?? "未知错误"}`);
      return textResult(
        `已执行 ${action}` +
          (action === "click" ? ` @ (${p.x}, ${p.y})${p.double ? " 双击" : ""}` : "") +
          (action === "move" ? ` @ (${p.x}, ${p.y})` : "") +
          (action === "type" ? `：${p.text!.slice(0, 80)}${p.text!.length > 80 ? "…" : ""}` : "") +
          (action === "key"
            ? `：${(p.modifiers?.length ? p.modifiers.join("+") + "+" : "") + p.key}`
            : "") +
          (action === "scroll" ? `：deltaY=${p.deltaY}` : "") +
          "。建议截图确认效果。",
      );
    },
  };
}

export function buildComputerControlTools(ctx: ToolContext): BuiltTool[] {
  return [buildComputerControlTool(ctx)];
}
