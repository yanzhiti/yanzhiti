/**
 * Global stub for @yanzhiti/icons in tests.
 * The real index.js does `import "./src/index.css"` which Node/vitest cannot handle.
 * All icons return a simple <span> stub so tests can find them via data-icon attribute.
 */
import React from "react";

const makeIcon = (name: string) =>
  function MockIcon(props: Record<string, unknown>) {
    return React.createElement("span", { "data-icon": name, ...props });
  };

// Export every icon used across the console source files
export const SparkDownLine = makeIcon("SparkDownLine");
export const SparkUpLine = makeIcon("SparkUpLine");
export const SparkCopyLine = makeIcon("SparkCopyLine");
export const SparkAttachmentLine = makeIcon("SparkAttachmentLine");
export const SparkMagicWandLine = makeIcon("SparkMagicWandLine");
export const SparkNewChatFill = makeIcon("SparkNewChatFill");
export const SparkHistoryLine = makeIcon("SparkHistoryLine");
export const SparkOperateRightLine = makeIcon("SparkOperateRightLine");
export const SparkEditLine = makeIcon("SparkEditLine");
export const SparkDeleteLine = makeIcon("SparkDeleteLine");
export const SparkMarkLine = makeIcon("SparkMarkLine");
export const SparkMarkFill = makeIcon("SparkMarkFill");
export const SparkSearchLine = makeIcon("SparkSearchLine");
export const SparkPlusLine = makeIcon("SparkPlusLine");
// Language switcher icons
export const SparkChinese02Line = makeIcon("SparkChinese02Line");
export const SparkEnglish02Line = makeIcon("SparkEnglish02Line");
export const SparkRusLine = makeIcon("SparkRusLine");
// Theme toggle icons
export const SparkMoonLine = makeIcon("SparkMoonLine");
export const SparkSunLine = makeIcon("SparkSunLine");
export const SparkComputerLine = makeIcon("SparkComputerLine");
// Sidebar nav icons
export const SparkChatTabFill = makeIcon("SparkChatTabFill");
export const SparkWifiLine = makeIcon("SparkWifiLine");
export const SparkUserGroupLine = makeIcon("SparkUserGroupLine");
export const SparkDateLine = makeIcon("SparkDateLine");
export const SparkVoiceChat01Line = makeIcon("SparkVoiceChat01Line");
export const SparkLocalFileLine = makeIcon("SparkLocalFileLine");
export const SparkModePlazaLine = makeIcon("SparkModePlazaLine");
export const SparkInternetLine = makeIcon("SparkInternetLine");
export const SparkModifyLine = makeIcon("SparkModifyLine");
export const SparkBrowseLine = makeIcon("SparkBrowseLine");
export const SparkMcpMcpLine = makeIcon("SparkMcpMcpLine");
export const SparkScanLine = makeIcon("SparkScanLine");
export const SparkToolLine = makeIcon("SparkToolLine");
export const SparkDataLine = makeIcon("SparkDataLine");
export const SparkMicLine = makeIcon("SparkMicLine");
export const SparkAgentLine = makeIcon("SparkAgentLine");
export const SparkExitFullscreenLine = makeIcon("SparkExitFullscreenLine");
export const SparkSearchUserLine = makeIcon("SparkSearchUserLine");
export const SparkMenuExpandLine = makeIcon("SparkMenuExpandLine");
export const SparkMenuFoldLine = makeIcon("SparkMenuFoldLine");
export const SparkOtherLine = makeIcon("SparkOtherLine");
export const SparkBarChartLine = makeIcon("SparkBarChartLine");
export const SparkDebugLine = makeIcon("SparkDebugLine");
export const SparkSaveLine = makeIcon("SparkSaveLine");
export const SparkEmailLine = makeIcon("SparkEmailLine");
export const SparkCardLine = makeIcon("SparkCardLine");
