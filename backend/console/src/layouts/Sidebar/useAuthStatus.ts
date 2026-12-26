/**
 * useAuthStatus — 挂载时调用 authApi.getStatus()，将 enabled 写入 authEnabled。
 * 失败时保持 false（不抛错）。
 */
import { useState, useEffect } from "react";
import { authApi } from "../../api/modules/auth";

export interface UseAuthStatusResult {
  authEnabled: boolean;
}

export function useAuthStatus(): UseAuthStatusResult {
  const [authEnabled, setAuthEnabled] = useState(false);

  useEffect(() => {
    authApi
      .getStatus()
      .then((res: any) => setAuthEnabled(res.enabled))
      .catch(() => {});
  }, []);

  return { authEnabled };
}
