/**
 * 运行时 GPU 监控快照（与 `GpuStatus` 的区别：后者是启动时一次性后端探测，
 * 这里是周期性采样的利用率 / VRAM / 温度 / 功耗，供仪表盘实时展示）。
 *
 * 主进程与 webview 共用这个形状（RPC `getServerStats` 带上），UI 只读。
 */
export type GpuDeviceInfo = {
  /** GPU 索引（nvidia-smi 的 index，wmic 按枚举顺序）。 */
  index: number;
  /** 设备名（如 "NVIDIA GeForce RTX 4090" / "Intel(R) Arc(TM) 130V Graphics"）。 */
  name: string;
  /** 显存总量（字节）；wmic 对 ≥4GB 的卡因 uint32 溢出不可靠，置 0 由 UI 显示 "—"。 */
  vramTotal: number;
  /** 已用显存（字节）；wmic 无此字段，置 0。 */
  vramUsed: number;
  /** GPU 核心利用率（0-100）；wmic 无此字段。 */
  utilization: number | null;
  /** 温度（摄氏度）；wmic 无此字段。 */
  temperature: number | null;
  /** 当前功耗（瓦）；仅 nvidia-smi。 */
  powerDraw: number | null;
  /** 功耗上限（瓦）；仅 nvidia-smi。 */
  powerLimit: number | null;
  /** 数据来源。 */
  source: "nvidia-smi" | "wmic";
};
