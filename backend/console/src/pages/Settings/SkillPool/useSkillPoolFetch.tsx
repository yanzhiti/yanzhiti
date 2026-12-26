import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import api from "../../../api";
import { invalidateSkillCache } from "../../../api/modules/skill";
import type {
  BuiltinUpdateNotice,
  PoolSkillSpec,
  WorkspaceSkillSummary,
} from "../../../api/types";
import type { useAppMessage } from "../../../hooks/useAppMessage";

type MessageInstance = ReturnType<typeof useAppMessage>["message"];

const BUILTIN_NOTICE_ACK_STORAGE_KEY = "yanzhiti.skill-pool.builtin-notice.ack";

function readBuiltinNoticeAcknowledgement(): string {
  if (typeof window === "undefined") return "";
  try {
    return localStorage.getItem(BUILTIN_NOTICE_ACK_STORAGE_KEY) || "";
  } catch {
    return "";
  }
}

function writeBuiltinNoticeAcknowledgement(fingerprint: string): void {
  if (typeof window === "undefined" || !fingerprint) return;
  try {
    localStorage.setItem(BUILTIN_NOTICE_ACK_STORAGE_KEY, fingerprint);
  } catch {
    // Ignore storage failures and fall back to in-memory state.
  }
}

export interface UseSkillPoolFetchParams {
  message: MessageInstance;
}

export function useSkillPoolFetch({ message }: UseSkillPoolFetchParams) {
  const [skills, setSkills] = useState<PoolSkillSpec[]>([]);
  const [workspaces, setWorkspaces] = useState<WorkspaceSkillSummary[]>([]);
  const [builtinNotice, setBuiltinNotice] =
    useState<BuiltinUpdateNotice | null>(null);
  const [builtinNoticeAck, setBuiltinNoticeAck] = useState<string>(() =>
    readBuiltinNoticeAcknowledgement(),
  );
  const [loading, setLoading] = useState(false);
  const dataLoadedRef = useRef(false);

  const hasUnseenBuiltinNotice = useMemo(
    () =>
      Boolean(
        builtinNotice?.has_updates &&
          builtinNotice.fingerprint &&
          builtinNotice.fingerprint !== builtinNoticeAck,
      ),
    [builtinNotice, builtinNoticeAck],
  );
  const builtinNoticeTotal = builtinNotice?.total_changes || 0;

  const markBuiltinNoticeSeen = useCallback(
    (fingerprint?: string) => {
      const nextFingerprint = String(
        fingerprint || builtinNotice?.fingerprint || "",
      ).trim();
      if (!nextFingerprint) return;
      writeBuiltinNoticeAcknowledgement(nextFingerprint);
      setBuiltinNoticeAck(nextFingerprint);
    },
    [builtinNotice],
  );

  const loadData = useCallback(
    async (forceReload = false) => {
      if (dataLoadedRef.current && !forceReload) return;

      setLoading(true);
      try {
        const [poolSkills, workspaceSummaries, notice] = await Promise.all([
          api.listSkillPoolSkills(),
          api.listSkillWorkspaces(),
          api.getPoolBuiltinNotice(),
        ]);
        setSkills(poolSkills);
        setWorkspaces(workspaceSummaries);
        setBuiltinNotice(notice);
        dataLoadedRef.current = true;
      } catch (error) {
        message.error(
          error instanceof Error ? error.message : "Failed to load skill pool",
        );
      } finally {
        setLoading(false);
      }
    },
    [message],
  );

  const handleRefresh = useCallback(async () => {
    setLoading(true);
    try {
      invalidateSkillCache({ pool: true, workspaces: true });
      const [poolSkills, workspaceSummaries, notice] = await Promise.all([
        api.refreshSkillPool(),
        api.listSkillWorkspaces(),
        api.getPoolBuiltinNotice(),
      ]);
      setSkills(poolSkills);
      setWorkspaces(workspaceSummaries);
      setBuiltinNotice(notice);
      dataLoadedRef.current = true;
    } catch (error) {
      message.error(
        error instanceof Error ? error.message : "Failed to refresh",
      );
    } finally {
      setLoading(false);
    }
  }, [message]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  return {
    skills,
    workspaces,
    builtinNotice,
    setBuiltinNotice,
    loading,
    loadData,
    handleRefresh,
    markBuiltinNoticeSeen,
    hasUnseenBuiltinNotice,
    builtinNoticeTotal,
  };
}
