import { useEffect, useState } from "react";
import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { HardDriveIcon, AlertTriangleIcon } from "lucide-react";

export function TrashConfigPanel() {
  const [maxGb, setMaxGb] = useState("5");
  const [retentionDays, setRetentionDays] = useState("30");
  const [saving, setSaving] = useState(false);
  const [diskFreeGb, setDiskFreeGb] = useState<number | null>(null);

  useEffect(() => {
    rpcClient
      .getSettings()
      .then((result: { settings: Record<string, string> }) => {
        setMaxGb(result.settings.TRASH_MAX_GB ?? "5");
        setRetentionDays(result.settings.TRASH_RETENTION_DAYS ?? "30");
      })
      .catch(() => {});
    try {
      const stats = require("node:fs").statfsSync(
        require("node:path").dirname(require("node:os").tmpdir()),
      );
      setDiskFreeGb((stats.bavail * stats.bsize) / 1024 ** 3);
    } catch {}
  }, []);

  const handleSave = async () => {
    setSaving(true);
    try {
      await rpcClient.updateSettings({
        settings: {
          TRASH_MAX_GB: maxGb,
          TRASH_RETENTION_DAYS: retentionDays,
        },
      });
    } finally {
      setSaving(false);
    }
  };

  const lowDisk = diskFreeGb !== null && diskFreeGb < 5;

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 text-sm font-medium text-gray-700">
        <HardDriveIcon className="h-4 w-4" />
        回收站配置
      </div>

      {lowDisk && (
        <div className="flex items-center gap-2 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
          <AlertTriangleIcon className="h-4 w-4" />
          磁盘剩余空间不足 {diskFreeGb?.toFixed(1)} GB，建议调低回收站容量上限
        </div>
      )}

      <div className="space-y-2">
        <label className="text-sm text-gray-600">容量上限 (GB，0 = 不限)</label>
        <Input
          type="number"
          value={maxGb}
          onChange={(e) => setMaxGb(e.target.value)}
          className="max-w-xs"
        />
      </div>

      <div className="space-y-2">
        <label className="text-sm text-gray-600">保留天数</label>
        <Input
          type="number"
          value={retentionDays}
          onChange={(e) => setRetentionDays(e.target.value)}
          className="max-w-xs"
        />
      </div>

      {diskFreeGb !== null && (
        <div className="text-xs text-gray-400">当前磁盘剩余 {diskFreeGb.toFixed(1)} GB</div>
      )}

      <Button onClick={handleSave} disabled={saving} className="gap-1">
        {saving ? "保存中..." : "保存"}
      </Button>
    </div>
  );
}
