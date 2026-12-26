/**
 * MindMemOS 记忆演化页面
 *
 * Tabs:
 *   1. 组合检索 (Unified)       - 跨私有/共享/Schema/文件系统的融合检索
 *   2. 跨Agent共享记忆 (Shared)  - 用户级可迁移记忆池的检索与写入
 *   3. 纠正与反馈 (Feedback)    - 对记忆结果标记错误 / 提交反馈
 *   4. 模式与文件 (Schema/FS)   - MindSchema 模式检索 + 工作区文件检索
 */

import { useCallback, useState } from "react";
import {
  Button,
  Card,
  Empty,
  Input,
  List,
  Modal,
  Space,
  Spin,
  Tabs,
  Tag,
  Tooltip,
  message,
} from "@/components/ui";
import {
  Database,
  FileSearch,
  Layers,
  Share2,
  Search,
  ThumbsUp,
  Wrench,
} from "lucide-react";
import { PageHeader } from "@/components/PageHeader";
import { PageContainer } from "@/components/PageContainer";
import { memoryApi } from "../../../api/modules/memory";
import type { MemoryResult } from "../../../api/modules/memory";
import styles from "./index.module.less";

function ProvenanceTag({ meta }: { meta?: Record<string, unknown> }) {
  if (!meta) return null;
  const tags: { color: string; label: string }[] = [];
  if (meta.shared) tags.push({ color: "blue", label: "共享" });
  if (meta.schema) tags.push({ color: "purple", label: "Schema" });
  if (meta.filesystem) tags.push({ color: "green", label: "文件" });
  if (meta.backend) tags.push({ color: "default", label: String(meta.backend) });
  return (
    <Space size={4}>
      {tags.map((t) => (
        <Tag key={t.label} color={t.color}>
          {t.label}
        </Tag>
      ))}
    </Space>
  );
}

function ResultList({
  data,
  onCorrect,
}: {
  data: MemoryResult[];
  onCorrect?: (item: MemoryResult) => void;
}) {
  if (data.length === 0) return <Empty description="无结果" />;
  return (
    <List
      dataSource={data}
      renderItem={(item: any) => (
        <List.Item>
          <Card
            size="small"
            className={styles.resultCard}
            style={{ width: "100%", cursor: onCorrect ? "pointer" : "default" }}
            onClick={() => onCorrect?.(item)}
          >
            <div className={styles.resultHead}>
              <ProvenanceTag meta={item.metadata} />
              {item.score != null && (
                <Tag color="gold">score {item.score.toFixed(2)}</Tag>
              )}
            </div>
            <div className={styles.resultBody}>
              {item.memory ?? item.pattern ?? item.snippet ?? item.path}
            </div>
            {item.path && (
              <div className={styles.resultPath}>
                <FileSearch size={12} /> {item.path}
              </div>
            )}
          </Card>
        </List.Item>
      )}
    />
  );
}

export default function MemoryEvolutionPage() {
  const [activeTab, setActiveTab] = useState("unified");
  const [loading, setLoading] = useState(false);
  const [msgApi, contextHolder] = message.useMessage();

  // unified
  const [uQuery, setUQuery] = useState("");
  const [uResults, setUResults] = useState<MemoryResult[]>([]);
  // shared
  const [sQuery, setSQuery] = useState("");
  const [sResults, setSResults] = useState<MemoryResult[]>([]);
  const [sInput, setSInput] = useState("");
  // schema / fs
  const [sfQuery, setSfQuery] = useState("");
  const [schemaResults, setSchemaResults] = useState<MemoryResult[]>([]);
  const [fsResults, setFsResults] = useState<MemoryResult[]>([]);
  // feedback
  const [fMemoryId, setFMemoryId] = useState("");
  const [fQuery, setFQuery] = useState("");
  const [fComment, setFComment] = useState("");

  const runUnified = useCallback(async () => {
    if (!uQuery.trim()) return;
    setLoading(true);
    try {
      const res = await memoryApi.search(uQuery, {
        include_shared: true,
        include_schema: true,
        include_filesystem: true,
        top_k: 6,
      });
      setUResults(res.results);
    } catch (e) {
      msgApi.error(`检索失败：${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  }, [uQuery, msgApi]);

  const runShared = useCallback(async () => {
    if (!sQuery.trim()) return;
    setLoading(true);
    try {
      const res = await memoryApi.sharedSearch(sQuery);
      setSResults(res.results);
    } catch (e) {
      msgApi.error(`共享记忆检索失败：${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  }, [sQuery, msgApi]);

  const addShared = useCallback(async () => {
    if (!sInput.trim()) return;
    setLoading(true);
    try {
      await memoryApi.sharedAdd(sInput);
      msgApi.success("已写入跨 Agent 共享记忆");
      setSInput("");
    } catch (e) {
      msgApi.error(`写入失败：${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  }, [sInput, msgApi]);

  const runSchemaFs = useCallback(async () => {
    if (!sfQuery.trim()) return;
    setLoading(true);
    try {
      const [sch, fs] = await Promise.all([
        memoryApi.schemaSearch(sfQuery).catch(() => ({ results: [] })),
        memoryApi.filesystemSearch(sfQuery).catch(() => ({ results: [] })),
      ]);
      setSchemaResults(sch.results);
      setFsResults(fs.results);
    } catch (e) {
      msgApi.error(`检索失败：${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  }, [sfQuery, msgApi]);

  const submitFeedback = useCallback(async () => {
    setLoading(true);
    try {
      await memoryApi.feedback(fQuery || "memory-feedback", {
        memory_id: fMemoryId || undefined,
        comment: fComment || undefined,
      });
      msgApi.success("反馈已记录，将用于记忆优化");
      setFComment("");
    } catch (e) {
      msgApi.error(`反馈失败：${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  }, [fQuery, fMemoryId, fComment, msgApi]);

  const [correctTarget, setCorrectTarget] = useState<MemoryResult | null>(null);
  const [correctText, setCorrectText] = useState("");
  const submitCorrect = useCallback(async () => {
    if (!correctTarget) return;
    setLoading(true);
    try {
      await memoryApi.correct(String(correctTarget.metadata?.memory_id ?? correctTarget.memory), {
        corrected_content: correctText || undefined,
        feedback: correctText || undefined,
      });
      msgApi.success("记忆已纠正");
      setCorrectTarget(null);
      setCorrectText("");
    } catch (e) {
      msgApi.error(`纠正失败：${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  }, [correctTarget, correctText, msgApi]);

  return (
    <PageContainer>
      {contextHolder}
      <PageHeader
        current="记忆演化 (MindMemOS)"
        subRow="跨 Agent 可迁移记忆 · 模式学习 · 记忆纠正 · 文件系统记忆"
      />
      <Card>
        <Tabs activeKey={activeTab} onChange={setActiveTab}>
          <Tabs.TabPane
            tab={
              <span>
                <Layers size={14} /> 组合检索
              </span>
            }
            key="unified"
          >
            <Space.Compact style={{ width: "100%" }}>
              <Input
                placeholder="检索记忆（融合私有/共享/Schema/文件）"
                value={uQuery}
                onChange={(e: any) => setUQuery(e.target.value)}
                onPressEnter={runUnified}
                prefix={<Search size={14} />}
              />
              <Button type="primary" loading={loading} onClick={runUnified}>
                检索
              </Button>
            </Space.Compact>
            <div className={styles.resultWrap}>
              <Spin spinning={loading}>
                <ResultList data={uResults} onCorrect={setCorrectTarget} />
              </Spin>
            </div>
          </Tabs.TabPane>

          <Tabs.TabPane
            tab={
              <span>
                <Share2 size={14} /> 跨Agent共享记忆
              </span>
            }
            key="shared"
          >
            <Space.Compact style={{ width: "100%" }}>
              <Input
                placeholder="检索用户级共享记忆池"
                value={sQuery}
                onChange={(e: any) => setSQuery(e.target.value)}
                onPressEnter={runShared}
                prefix={<Search size={14} />}
              />
              <Button type="primary" loading={loading} onClick={runShared}>
                检索
              </Button>
            </Space.Compact>
            <div className={styles.resultWrap}>
              <Spin spinning={loading}>
                <ResultList data={sResults} onCorrect={setCorrectTarget} />
              </Spin>
            </div>
            <Card size="small" title="写入共享记忆（供所有同用户 Agent 复用）" className={styles.addCard}>
              <Input.TextArea
                rows={3}
                placeholder="输入要共享给其它 Agent 的知识/事实"
                value={sInput}
                onChange={(e: any) => setSInput(e.target.value)}
              />
              <Button
                className={styles.addBtn}
                type="dashed"
                loading={loading}
                onClick={addShared}
                icon={<Share2 size={14} />}
              >
                写入共享池
              </Button>
            </Card>
          </Tabs.TabPane>

          <Tabs.TabPane
            tab={
              <span>
                <ThumbsUp size={14} /> 纠正与反馈
              </span>
            }
            key="feedback"
          >
            <Card size="small" title="提交记忆反馈" className={styles.addCard}>
              <Space direction="vertical" style={{ width: "100%" }}>
                <Input
                  placeholder="关联记忆ID（可选）"
                  value={fMemoryId}
                  onChange={(e: any) => setFMemoryId(e.target.value)}
                />
                <Input
                  placeholder="关联检索 query（可选）"
                  value={fQuery}
                  onChange={(e: any) => setFQuery(e.target.value)}
                />
                <Input.TextArea
                  rows={3}
                  placeholder="反馈内容：这条记忆错了/过时了/应该是什么…"
                  value={fComment}
                  onChange={(e: any) => setFComment(e.target.value)}
                />
                <Button
                  type="primary"
                  loading={loading}
                  onClick={submitFeedback}
                  icon={<ThumbsUp size={14} />}
                >
                  提交反馈
                </Button>
              </Space>
            </Card>
            <Card size="small" title="纠正已有记忆" className={styles.addCard}>
              <Tooltip title="在组合/共享检索结果中点击记忆卡片即可发起纠正">
                <Button
                  type="dashed"
                  icon={<Wrench size={14} />}
                  onClick={() =>
                    msgApi.info("在「组合检索」或「共享记忆」结果上点击卡片即可纠正")
                  }
                >
                  选择记忆进行纠正
                </Button>
              </Tooltip>
            </Card>
          </Tabs.TabPane>

          <Tabs.TabPane
            tab={
              <span>
                <Database size={14} /> 模式与文件
              </span>
            }
            key="schemafs"
          >
            <Space.Compact style={{ width: "100%" }}>
              <Input
                placeholder="检索 MindSchema 模式 / 工作区文件"
                value={sfQuery}
                onChange={(e: any) => setSfQuery(e.target.value)}
                onPressEnter={runSchemaFs}
                prefix={<Search size={14} />}
              />
              <Button type="primary" loading={loading} onClick={runSchemaFs}>
                检索
              </Button>
            </Space.Compact>
            <Card size="small" title="MindSchema 学习到的模式" className={styles.addCard}>
              <Spin spinning={loading}>
                <ResultList data={schemaResults} />
              </Spin>
            </Card>
            <Card size="small" title="工作区文件记忆" className={styles.addCard}>
              <Spin spinning={loading}>
                <ResultList data={fsResults} />
              </Spin>
            </Card>
          </Tabs.TabPane>
        </Tabs>
      </Card>

      <Modal
        title="纠正记忆"
        open={!!correctTarget}
        onCancel={() => setCorrectTarget(null)}
        onOk={submitCorrect}
        confirmLoading={loading}
        okText="保存纠正"
        cancelText="取消"
      >
        <p>记忆内容：</p>
        <div className={styles.correctPreview}>
          {correctTarget?.memory ?? correctTarget?.pattern}
        </div>
        <Input.TextArea
          rows={4}
          placeholder="填写正确内容或纠正说明"
          value={correctText}
          onChange={(e: any) => setCorrectText(e.target.value)}
        />
      </Modal>
    </PageContainer>
  );
}
