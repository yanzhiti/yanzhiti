import { useState, useEffect, useCallback, type ChangeEvent } from "react";
import {
  Input,
  InputNumber,
  Switch,
  Button,
  Typography,
  Divider,
  Space,
  Tooltip,
  message,
} from "@/components/ui";
import { FolderOutlined, ThunderboltOutlined, SyncOutlined } from "@/components/ui/icons";
import { localModelApi } from "@/api";
import type { LocalModelConfig, LocalModelConfigRequest } from "@/api/types";

const { Text, Paragraph } = Typography;

/** Special value: -1 means "auto" for GPU layers */
const GPU_AUTO = -1;
/** Special value: 0 means "auto" for threads */
const THREADS_AUTO = 0;

export default function LocalModelSettings() {
  const [config, setConfig] = useState<LocalModelConfig | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [optimizing, setOptimizing] = useState(false);

  // Local editing state (only pushed to backend on save)
  const [modelPath, setModelPath] = useState<string>("");
  const [gpuLayers, setGpuLayers] = useState<number>(GPU_AUTO);
  const [threads, setThreads] = useState<number>(THREADS_AUTO);
  const [maxContextLength, setMaxContextLength] = useState<number>(65536);
  const [batchSize, setBatchSize] = useState<number>(512);
  const [ubatchSize, setUbatchSize] = useState<number>(512);
  const [flashAttention, setFlashAttention] = useState<boolean>(false);
  const [port, setPort] = useState<number | null>(null);
  const [llamacppBinPath, setLlamacppBinPath] = useState<string>("");

  // Load config from backend
  const loadConfig = useCallback(async () => {
    setLoading(true);
    try {
      const cfg = await localModelApi.getLocalModelConfig();
      setConfig(cfg);
      // Sync local state
      setModelPath(cfg.model_path || "");
      setGpuLayers(cfg.gpu_layers);
      setThreads(cfg.threads);
      setMaxContextLength(cfg.max_context_length);
      setBatchSize(cfg.batch_size);
      setUbatchSize(cfg.ubatch_size);
      setFlashAttention(cfg.flash_attention);
      setPort(cfg.port);
      setLlamacppBinPath(cfg.llamacpp_bin_path || "");
    } catch {
      // Config endpoint may not be available yet, use defaults
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadConfig();
  }, [loadConfig]);

  // Auto-optimize config based on hardware detection
  const handleAutoOptimize = useCallback(async () => {
    setOptimizing(true);
    try {
      const optimized = await localModelApi.autoOptimizeConfig();
      // Sync local state with optimized values
      setGpuLayers(optimized.gpu_layers);
      setThreads(optimized.threads);
      setMaxContextLength(optimized.max_context_length);
      setBatchSize(optimized.batch_size);
      setUbatchSize(optimized.ubatch_size);
      setFlashAttention(optimized.flash_attention);
      setLlamacppBinPath(optimized.llamacpp_bin_path || "");
      setConfig(optimized);
      message.success("已根据硬件自动优化配置");
    } catch (err) {
      message.error(`自动优化失败: ${err}`);
    } finally {
      setOptimizing(false);
    }
  }, []);

  // Browse for model file using Tauri dialog
  const browseModelPath = useCallback(async () => {
    try {
      const { open } = await import("@tauri-apps/plugin-dialog");
      const selected = await open({
        multiple: false,
        filters: [
          { name: "GGUF 模型", extensions: ["gguf"] },
          { name: "所有文件", extensions: ["*"] },
        ],
      });
      if (selected && typeof selected === "string") {
        setModelPath(selected);
      } else if (selected && typeof selected === "object" && "path" in selected) {
        setModelPath((selected as { path: string }).path);
      }
    } catch (err) {
      message.error(`文件选择失败: ${err}`);
    }
  }, []);

  // Save config to backend
  const saveConfig = useCallback(async () => {
    setSaving(true);
    try {
      const req: LocalModelConfigRequest = {
        model_path: modelPath || null,
        gpu_layers: gpuLayers,
        threads,
        max_context_length: maxContextLength,
        batch_size: batchSize,
        ubatch_size: ubatchSize,
        flash_attention: flashAttention,
        port,
        llamacpp_bin_path: llamacppBinPath || null,
      };
      await localModelApi.updateLocalModelConfig(req);
      message.success("本地模型配置已保存");
      // Reload to confirm
      await loadConfig();
    } catch (err) {
      message.error(`保存失败: ${err}`);
    } finally {
      setSaving(false);
    }
  }, [
    modelPath, gpuLayers, threads, maxContextLength, batchSize, ubatchSize,
    flashAttention, port, llamacppBinPath, loadConfig,
  ]);

  if (loading && !config) {
    return <Text type="secondary">加载配置中...</Text>;
  }

  return (
    <div>
      {/* Auto Optimize */}
      <div style={{ marginBottom: 16 }}>
        <Button
          icon={<SyncOutlined spin={optimizing} />}
          onClick={handleAutoOptimize}
          loading={optimizing}
          type="primary"
          ghost
          block
        >
          一键优化参数
        </Button>
        <Paragraph type="secondary" style={{ fontSize: 11, margin: "4px 0 0", textAlign: "center" }}>
          自动检测硬件并设置最佳参数
        </Paragraph>
      </div>

      <Divider style={{ margin: "12px 0" }} />

      {/* Model Path */}
      <div style={{ marginBottom: 16 }}>
        <Text strong>模型路径</Text>
        <Paragraph type="secondary" style={{ fontSize: 12, margin: "4px 0 8px" }}>
          选择 GGUF 模型文件路径，覆盖默认模型
        </Paragraph>
        <Space.Compact style={{ width: "100%" }}>
          <Input
            value={modelPath}
            onChange={(e: ChangeEvent<HTMLInputElement>) => setModelPath(e.target.value)}
            placeholder="留空使用默认模型"
            style={{ flex: 1 }}
          />
          <Button icon={<FolderOutlined />} onClick={browseModelPath}>
            浏览
          </Button>
        </Space.Compact>
      </div>

      <Divider style={{ margin: "12px 0" }} />

      {/* Llamacpp Bin Path */}
      <div style={{ marginBottom: 16 }}>
        <Text strong>llama.cpp 路径</Text>
        <Paragraph type="secondary" style={{ fontSize: 12, margin: "4px 0 8px" }}>
          自定义 llama-server 二进制目录（如 Vulkan 构建），留空使用默认
        </Paragraph>
        <Space.Compact style={{ width: "100%" }}>
          <Input
            value={llamacppBinPath}
            onChange={(e: ChangeEvent<HTMLInputElement>) => setLlamacppBinPath(e.target.value)}
            placeholder="留空使用默认构建"
            style={{ flex: 1 }}
          />
          <Button
            icon={<FolderOutlined />}
            onClick={async () => {
              try {
                const { open } = await import("@tauri-apps/plugin-dialog");
                const selected = await open({
                  multiple: false,
                  directory: true,
                });
                if (selected && typeof selected === "string") {
                  setLlamacppBinPath(selected);
                } else if (selected && typeof selected === "object" && "path" in selected) {
                  setLlamacppBinPath((selected as { path: string }).path);
                }
              } catch (err) {
                message.error(`目录选择失败: ${err}`);
              }
            }}
          >
            浏览
          </Button>
        </Space.Compact>
      </div>

      <Divider style={{ margin: "12px 0" }} />

      {/* GPU Layers */}
      <div style={{ marginBottom: 16 }}>
        <Space>
          <ThunderboltOutlined style={{ color: "#faad14" }} />
          <Text strong>GPU 卸载层数</Text>
        </Space>
        <Paragraph type="secondary" style={{ fontSize: 12, margin: "4px 0 8px" }}>
          -1 = 自动检测，0 = 纯 CPU，N = 指定层数卸载到 GPU
        </Paragraph>
        <InputNumber
          value={gpuLayers}
          onChange={(v) => setGpuLayers(v ?? GPU_AUTO)}
          min={-1}
          max={999}
          step={1}
          style={{ width: 120 }}
          addonAfter={
            <Tooltip title="设为 -1 让 llama.cpp 自动检测 GPU 层数">
              <span style={{ cursor: "help" }}>层</span>
            </Tooltip>
          }
        />
      </div>

      <Divider style={{ margin: "12px 0" }} />

      {/* Context Length */}
      <div style={{ marginBottom: 16 }}>
        <Text strong>上下文长度</Text>
        <Paragraph type="secondary" style={{ fontSize: 12, margin: "4px 0 8px" }}>
          最大上下文窗口大小，越大占用显存越多
        </Paragraph>
        <InputNumber
          value={maxContextLength}
          onChange={(v) => setMaxContextLength(v ?? 65536)}
          min={512}
          max={1048576}
          step={1024}
          style={{ width: 160 }}
        />
      </div>

      <Divider style={{ margin: "12px 0" }} />

      {/* Batch Size */}
      <div style={{ marginBottom: 16 }}>
        <Text strong>批处理大小</Text>
        <Paragraph type="secondary" style={{ fontSize: 12, margin: "4px 0 8px" }}>
          逻辑批大小 (batch-size) 和物理批大小 (ubatch-size)
        </Paragraph>
        <Space>
          <div>
            <Text type="secondary" style={{ fontSize: 11 }}>逻辑批</Text>
            <InputNumber
              value={batchSize}
              onChange={(v) => setBatchSize(v ?? 512)}
              min={1}
              max={65536}
              step={256}
              style={{ width: 110 }}
            />
          </div>
          <div>
            <Text type="secondary" style={{ fontSize: 11 }}>物理批</Text>
            <InputNumber
              value={ubatchSize}
              onChange={(v) => setUbatchSize(v ?? 512)}
              min={1}
              max={65536}
              step={256}
              style={{ width: 110 }}
            />
          </div>
        </Space>
      </div>

      <Divider style={{ margin: "12px 0" }} />

      {/* Flash Attention */}
      <div style={{ marginBottom: 16 }}>
        <Space>
          <Switch
            checked={flashAttention}
            onChange={setFlashAttention}
            size="small"
          />
          <Text strong>Flash Attention</Text>
        </Space>
        <Paragraph type="secondary" style={{ fontSize: 12, margin: "4px 0 0" }}>
          启用可加速注意力计算，需模型和硬件支持
        </Paragraph>
      </div>

      <Divider style={{ margin: "12px 0" }} />

      {/* Threads */}
      <div style={{ marginBottom: 16 }}>
        <Text strong>CPU 线程数</Text>
        <Paragraph type="secondary" style={{ fontSize: 12, margin: "4px 0 8px" }}>
          0 = 自动检测，建议设为物理核心数
        </Paragraph>
        <InputNumber
          value={threads}
          onChange={(v) => setThreads(v ?? THREADS_AUTO)}
          min={0}
          max={256}
          step={1}
          style={{ width: 120 }}
          addonAfter={
            <Tooltip title="设为 0 让 llama.cpp 自动选择线程数">
              <span style={{ cursor: "help" }}>线程</span>
            </Tooltip>
          }
        />
      </div>

      <Divider style={{ margin: "12px 0" }} />

      {/* Port */}
      <div style={{ marginBottom: 16 }}>
        <Text strong>服务端口</Text>
        <Paragraph type="secondary" style={{ fontSize: 12, margin: "4px 0 8px" }}>
          llama-server 监听端口，留空自动分配
        </Paragraph>
        <InputNumber
          value={port}
          onChange={(v) => setPort(v)}
          min={1024}
          max={65535}
          step={1}
          placeholder="自动"
          style={{ width: 120 }}
        />
      </div>

      <Divider style={{ margin: "12px 0" }} />

      {/* Save Button */}
      <Button
        type="primary"
        onClick={saveConfig}
        loading={saving}
        block
      >
        保存配置
      </Button>
      <Paragraph type="secondary" style={{ fontSize: 11, margin: "8px 0 0", textAlign: "center" }}>
        配置将在下次启动本地模型时生效
      </Paragraph>
    </div>
  );
}