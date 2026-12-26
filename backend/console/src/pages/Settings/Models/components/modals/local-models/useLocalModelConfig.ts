import {
  useState,
  useMemo,
  useCallback,
  type MutableRefObject,
} from "react";
import type { ProviderInfo } from "@/api/types";
import { useAppMessage } from "@/hooks/useAppMessage";
import { useTranslation } from "react-i18next";
import api from "@/api";
import {
  getInitialLocalModelConfig,
  DEFAULT_LOCAL_MAX_CONTEXT_LENGTH,
  MIN_LOCAL_MAX_CONTEXT_LENGTH,
  MIN_LOCAL_SERVER_PORT,
  MAX_LOCAL_SERVER_PORT,
} from "./shared";

export interface UseLocalModelConfigParams {
  provider: ProviderInfo;
  onSavedRef: MutableRefObject<() => void>;
  message: ReturnType<typeof useAppMessage>["message"];
  t: ReturnType<typeof useTranslation>["t"];
}

export function useLocalModelConfig({
  provider,
  onSavedRef,
  message,
  t,
}: UseLocalModelConfigParams) {
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [advancedSaving, setAdvancedSaving] = useState(false);
  const [loadingLocalConfig, setLoadingLocalConfig] = useState(false);
  const [maxContextLength, setMaxContextLength] = useState<number>(
    DEFAULT_LOCAL_MAX_CONTEXT_LENGTH,
  );
  const [savedMaxContextLength, setSavedMaxContextLength] = useState<number>(
    DEFAULT_LOCAL_MAX_CONTEXT_LENGTH,
  );
  const [serverPort, setServerPort] = useState<number | null>(null);
  const [savedServerPort, setSavedServerPort] = useState<number | null>(null);
  const [generateKwargsText, setGenerateKwargsText] = useState("");
  const [savedGenerateKwargsText, setSavedGenerateKwargsText] = useState("");

  const initialLocalConfig = useMemo(
    () => ({
      generateKwargsText:
        Object.keys(provider.generate_kwargs ?? {}).length > 0
          ? JSON.stringify(provider.generate_kwargs, null, 2)
          : "",
    }),
    [provider.generate_kwargs],
  );

  const parseGenerateConfig = useCallback(
    (value?: string) => {
      const trimmed = value?.trim();
      if (!trimmed) {
        return undefined;
      }

      let parsed: unknown;
      try {
        parsed = JSON.parse(trimmed);
      } catch {
        throw new Error(t("models.generateConfigInvalidJson"));
      }

      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error(t("models.generateConfigMustBeObject"));
      }

      return parsed as Record<string, unknown>;
    },
    [t],
  );

  const generateKwargsError = useMemo(() => {
    try {
      parseGenerateConfig(generateKwargsText);
      return null;
    } catch (error) {
      return error instanceof Error
        ? error.message
        : t("models.generateConfigInvalidJson");
    }
  }, [generateKwargsText, parseGenerateConfig, t]);

  const fetchLocalConfig = useCallback(async () => {
    setLoadingLocalConfig(true);
    try {
      const config = await api.getLocalModelConfig();
      const normalizedConfig = getInitialLocalModelConfig(config);
      setMaxContextLength(normalizedConfig.maxContextLength);
      setSavedMaxContextLength(normalizedConfig.maxContextLength);
      setServerPort(normalizedConfig.port);
      setSavedServerPort(normalizedConfig.port);
      return normalizedConfig;
    } catch {
      const fallbackConfig = getInitialLocalModelConfig();
      setMaxContextLength(fallbackConfig.maxContextLength);
      setSavedMaxContextLength(fallbackConfig.maxContextLength);
      setServerPort(fallbackConfig.port);
      setSavedServerPort(fallbackConfig.port);
      return fallbackConfig;
    } finally {
      setLoadingLocalConfig(false);
    }
  }, []);

  const handleSaveMaxContextLength = useCallback(async () => {
    if (!Number.isInteger(maxContextLength)) {
      message.error(t("models.localMaxContextLengthRequired"));
      return;
    }

    if (maxContextLength < MIN_LOCAL_MAX_CONTEXT_LENGTH) {
      message.error(
        t("models.localMaxContextLengthMin", {
          min: MIN_LOCAL_MAX_CONTEXT_LENGTH,
        }),
      );
      return;
    }

    setAdvancedSaving(true);
    try {
      await api.configureLocalModelSettings({
        max_context_length: maxContextLength,
      });
      setSavedMaxContextLength(maxContextLength);
      message.success(t("models.localAdvancedConfigSaved"));
      await onSavedRef.current();
    } catch (error) {
      const errMsg =
        error instanceof Error
          ? error.message
          : t("models.localAdvancedConfigSaveFailed");
      message.error(errMsg);
    } finally {
      setAdvancedSaving(false);
    }
  }, [maxContextLength, message, onSavedRef, t]);

  const handleSaveServerPort = useCallback(async () => {
    if (
      serverPort !== null &&
      (!Number.isInteger(serverPort) ||
        serverPort < MIN_LOCAL_SERVER_PORT ||
        serverPort > MAX_LOCAL_SERVER_PORT)
    ) {
      message.error(
        t("models.localServerPortRange", {
          min: MIN_LOCAL_SERVER_PORT,
          max: MAX_LOCAL_SERVER_PORT,
        }),
      );
      return;
    }

    setAdvancedSaving(true);
    try {
      await api.configureLocalModelSettings({
        port: serverPort,
      });
      setSavedServerPort(serverPort);
      message.success(t("models.localAdvancedConfigSaved"));
      await onSavedRef.current();
    } catch (error) {
      const errMsg =
        error instanceof Error
          ? error.message
          : t("models.localAdvancedConfigSaveFailed");
      message.error(errMsg);
    } finally {
      setAdvancedSaving(false);
    }
  }, [message, onSavedRef, serverPort, t]);

  const handleSaveGenerateKwargs = useCallback(async () => {
    let parsed: Record<string, unknown> = {};

    try {
      parsed = parseGenerateConfig(generateKwargsText) ?? {};
    } catch (error) {
      message.error(
        error instanceof Error
          ? error.message
          : t("models.generateConfigInvalidJson"),
      );
      return;
    }

    const trimmed = generateKwargsText.trim();
    const normalizedText = trimmed ? JSON.stringify(parsed, null, 2) : "";

    setAdvancedSaving(true);
    try {
      await api.configureLocalModelSettings({
        generate_kwargs: parsed,
      });
      setGenerateKwargsText(normalizedText);
      setSavedGenerateKwargsText(normalizedText);
      message.success(t("models.localAdvancedConfigSaved"));
      await onSavedRef.current();
    } catch (error) {
      const errMsg =
        error instanceof Error
          ? error.message
          : t("models.localAdvancedConfigSaveFailed");
      message.error(errMsg);
    } finally {
      setAdvancedSaving(false);
    }
  }, [generateKwargsText, message, onSavedRef, parseGenerateConfig, t]);

  return {
    loadingLocalConfig,
    advancedOpen,
    advancedSaving,
    maxContextLength,
    savedMaxContextLength,
    serverPort,
    savedServerPort,
    generateKwargsText,
    savedGenerateKwargsText,
    generateKwargsError,
    initialLocalConfig,
    setAdvancedOpen,
    setMaxContextLength,
    setServerPort,
    setGenerateKwargsText,
    setSavedMaxContextLength,
    setSavedServerPort,
    setSavedGenerateKwargsText,
    fetchLocalConfig,
    handleSaveMaxContextLength,
    handleSaveServerPort,
    handleSaveGenerateKwargs,
  };
}
