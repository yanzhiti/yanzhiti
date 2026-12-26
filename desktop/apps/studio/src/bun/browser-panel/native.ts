/**
 * 面板浏览器用到的 Electrobun 原生绑定（按需加载）。
 *
 * 为什么不能静态 import：`electrobun/bun` 在模块加载阶段就会打开
 * `ElectrobunCore.dll` / `libNativeWrapper.dll`。单元测试跑在普通的 bun 运行时里，
 * 旁边没有这些原生库，静态 import 会让整棵模块树（agent-tools → agent-browser →
 * browser-panel）直接抛 "Electrobun FFI is unavailable"，页签注册表 / 导航门禁 /
 * 参数校验这些纯逻辑因此一条都测不到。
 *
 * 原生绑定只在真正要操作原生视图（创建 / 查询 / 卸载 BrowserView）或打开系统浏览器
 * 时才需要；测试路径不会执行到这些函数。所以这里收成按需获取：模块加载不碰原生库，
 * 调用点拿到的是同一个缓存实例。
 */
import type * as ElectrobunBun from "electrobun/bun";

type ElectrobunModule = typeof ElectrobunBun;

let cached: ElectrobunModule | null = null;

export function getElectrobunNative(): ElectrobunModule {
  if (!cached) {
    cached = require("electrobun/bun") as ElectrobunModule;
  }
  return cached;
}
