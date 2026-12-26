import * as Yanzhiti07Sidecar from "./yanzhiti07-sidecar";

/** RPC 层只读探针：委托给 sidecar 调 GET /api/rsi/status（不写账本/不调模型）。 */
export async function rpcYanzhiti07Probe() {
  return Yanzhiti07Sidecar.probeYanzhiti07RsiStatus();
}
