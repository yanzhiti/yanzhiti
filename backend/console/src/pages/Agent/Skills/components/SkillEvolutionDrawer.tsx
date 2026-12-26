/**
 * Skill Evolution Drawer (MindMemOS-style skill evolution).
 *
 * Lists workspace skills and lets the user inspect each skill's evolution
 * history (snapshots produced by experience distillation / manual edits /
 * rollbacks), view a unified diff between two versions, and roll back.
 */

import { useCallback, useEffect, useState } from "react";
import {
  Button,
  Collapse,
  Drawer,
  Empty,
  Modal,
  Space,
  Spin,
  Tag,
  Timeline,
  message,
} from "@/components/ui";
import { GitBranch, History, RotateCcw } from "lucide-react";
import { skillEvolutionApi } from "../../../../api/modules/skillEvolution";
import type { SkillEvolutionEntry } from "../../../../api/modules/skillEvolution";

interface SkillSummary {
  name: string;
  display_name?: string;
}

interface Props {
  open: boolean;
  onClose: () => void;
  skills: SkillSummary[];
}

const SOURCE_COLOR: Record<string, string> = {
  experience: "blue",
  user: "green",
  rollback: "orange",
};

export function SkillEvolutionDrawer({ open, onClose, skills }: Props) {
  const [msgApi, contextHolder] = message.useMessage();
  const [loading, setLoading] = useState(false);
  const [histories, setHistories] = useState<Record<string, SkillEvolutionEntry[]>>({});
  const [diffText, setDiffText] = useState<string | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);

  const loadHistory = useCallback(
    async (skill: string) => {
      setLoading(true);
      try {
        const res = await skillEvolutionApi.history(skill);
        setHistories((prev) => ({ ...prev, [skill]: res.history }));
      } catch {
        // skill may have no SKILL.md yet → ignore
      } finally {
        setLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    if (open) {
      skills.forEach((s) => loadHistory(s.name));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const viewDiff = useCallback(async (skill: string, v1: number, v2: number) => {
    setDiffLoading(true);
    try {
      const res = await skillEvolutionApi.diff(skill, v1, v2);
      setDiffText(res.diff || "(无差异)");
    } catch (e) {
      msgApi.error(`查看差异失败：${(e as Error).message}`);
    } finally {
      setDiffLoading(false);
    }
  }, [msgApi]);

  const rollback = useCallback(
    async (skill: string, version: number) => {
      setLoading(true);
      try {
        await skillEvolutionApi.rollback(skill, version);
        msgApi.success(`已回滚 ${skill} 到 v${version}`);
        await loadHistory(skill);
      } catch (e) {
        msgApi.error(`回滚失败：${(e as Error).message}`);
      } finally {
        setLoading(false);
      }
    },
    [loadHistory, msgApi],
  );

  return (
    <Drawer
      title={
        <Space>
          <GitBranch size={16} /> 技能演化 (MindMemOS)
        </Space>
      }
      open={open}
      onClose={onClose}
      width={560}
    >
      {contextHolder}
      <Spin spinning={loading}>
        {skills.length === 0 ? (
          <Empty description="暂无可演化的技能" />
        ) : (
          <Collapse accordion>
            {skills.map((s) => {
              const h = histories[s.name] ?? [];
              return (
                <Collapse.Panel header={s.display_name || s.name} key={s.name}>
                  {h.length === 0 ? (
                    <Empty description="暂无演化历史" />
                  ) : (
                    <Timeline
                      items={h
                        .slice()
                        .reverse()
                        .map((e: any) => ({
                          color:
                            SOURCE_COLOR[e.source] === "orange"
                              ? "orange"
                              : SOURCE_COLOR[e.source] === "green"
                                ? "green"
                                : "blue",
                          children: (
                            <div>
                              <Space size={6}>
                                <Tag color={SOURCE_COLOR[e.source] ?? "default"}>
                                  {e.source}
                                </Tag>
                                <strong>{e.label}</strong>
                                <span style={{ color: "#999" }}>{e.timestamp}</span>
                              </Space>
                              <div style={{ marginTop: 4 }}>{e.note || e.label}</div>
                              <Space style={{ marginTop: 6 }}>
                                <Button
                                  size="small"
                                  icon={<History size={12} />}
                                  onClick={() =>
                                    h.length >= 2 &&
                                    viewDiff(s.name, h[h.length - 2].version, e.version)
                                  }
                                >
                                  与前一版对比
                                </Button>
                                {e.source !== "rollback" && (
                                  <Button
                                    size="small"
                                    danger
                                    icon={<RotateCcw size={12} />}
                                    onClick={() => rollback(s.name, e.version)}
                                  >
                                    回滚到此版
                                  </Button>
                                )}
                              </Space>
                            </div>
                          ),
                        }))}
                    />
                  )}
                </Collapse.Panel>
              );
            })}
          </Collapse>
        )}
      </Spin>
      <Modal
        title="版本差异 (unified diff)"
        open={diffText !== null}
        onCancel={() => setDiffText(null)}
        footer={[
          <Button key="close" onClick={() => setDiffText(null)}>
            关闭
          </Button>,
        ]}
        width={680}
      >
        <Spin spinning={diffLoading}>
          <pre
            style={{
              maxHeight: 420,
              overflow: "auto",
              background: "#1e1e1e",
              color: "#d4d4d4",
              padding: 12,
              borderRadius: 6,
              fontSize: 12,
            }}
          >
            {diffText}
          </pre>
        </Spin>
      </Modal>
    </Drawer>
  );
}

export default SkillEvolutionDrawer;
