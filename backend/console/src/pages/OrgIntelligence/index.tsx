import { useEffect, useState } from "react";
import {
  Card,
  Col,
  Empty,
  List,
  Progress,
  Row,
  Spin,
  Statistic,
  Tag,
  Typography,
} from "@/components/ui";
import { useTranslation } from "react-i18next";
import { PageHeader } from "@/components/PageHeader";
import { PageContainer } from "@/components/PageContainer";
import { api } from "@/api";
import type {
  OrgIntelligenceSummary,
  OrgIntelligenceToolStat,
} from "@/api/modules/orgIntelligence";

const { Text, Paragraph } = Typography;

function fmtRate(rate: number | null): string {
  if (rate === null) return "—";
  return `${(rate * 100).toFixed(1)}%`;
}

function fmtTime(ts: number): string {
  try {
    const d = new Date(ts * 1000);
    return d.toLocaleString();
  } catch {
    return String(ts);
  }
}

export default function OrgIntelligencePage() {
  const { t } = useTranslation();
  const [loading, setLoading] = useState(true);
  const [data, setData] = useState<OrgIntelligenceSummary | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = () => {
    setLoading(true);
    setErr(null);
    api
      .getSummary()
      .then((res) => setData(res))
      .catch((e: any) => setErr(e?.message || String(e)))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    load();
  }, []);

  const byToolEntries: [string, OrgIntelligenceToolStat][] = data
    ? Object.entries(data.by_tool).sort((a, b) => b[1].total - a[1].total)
    : [];

  return (
    <PageContainer>
      <PageHeader
        current={t("nav.orgIntelligence", "组织智能")}
        subRow={t(
          "orgIntelligence.subtitle",
          "客户绑定与结果反馈的运行视图（原则 #1 / #4）",
        )}
        extra={
          <a onClick={load} style={{ cursor: "pointer" }}>
            {t("orgIntelligence.refresh", "刷新")}
          </a>
        }
      />

      {loading && (
        <div style={{ textAlign: "center", padding: 48 }}>
          <Spin />
        </div>
      )}

      {!loading && err && (
        <Card>
          <Paragraph type="danger">{err}</Paragraph>
        </Card>
      )}

      {!loading && !err && data && (
        <>
          <Row gutter={16}>
            <Col span={6}>
              <Card>
                <Statistic
                  title={t("orgIntelligence.totalNotifications", "结果反馈总数")}
                  value={data.total}
                />
              </Card>
            </Col>
            <Col span={6}>
              <Card>
                <Statistic
                  title={t("orgIntelligence.success", "成功数")}
                  value={data.ok}
                  valueStyle={{ color: "#3f8600" }}
                />
              </Card>
            </Col>
            <Col span={6}>
              <Card>
                <Statistic
                  title={t("orgIntelligence.successRate", "成功率")}
                  value={fmtRate(data.success_rate)}
                />
              </Card>
            </Col>
            <Col span={6}>
              <Card>
                <Statistic
                  title={t("orgIntelligence.boundCustomers", "绑定客户数")}
                  value={data.bound_customers}
                />
              </Card>
            </Col>
          </Row>

          <Row gutter={16} style={{ marginTop: 16 }}>
            <Col span={12}>
              <Card
                title={t("orgIntelligence.byTool", "按工具分布")}
                bodyStyle={{ maxHeight: 360, overflow: "auto" }}
              >
                {byToolEntries.length === 0 ? (
                  <Empty
                    description={t("orgIntelligence.noData", "暂无反馈数据")}
                  />
                ) : (
                  <List
                    dataSource={byToolEntries}
                    renderItem={([tool, stat]) => {
                      const rate =
                        stat.total > 0 ? (stat.ok / stat.total) * 100 : 0;
                      return (
                        <List.Item>
                          <div style={{ width: "100%" }}>
                            <div
                              style={{
                                display: "flex",
                                justifyContent: "space-between",
                                marginBottom: 4,
                              }}
                            >
                              <Text strong>{tool}</Text>
                              <Tag color={rate >= 80 ? "green" : "orange"}>
                                {stat.ok}/{stat.total}
                              </Tag>
                            </div>
                            <Progress
                              percent={Math.round(rate)}
                              showInfo={false}
                              size="small"
                            />
                          </div>
                        </List.Item>
                      );
                    }}
                  />
                )}
              </Card>
            </Col>

            <Col span={12}>
              <Card
                title={t("orgIntelligence.recent", "最近活动")}
                bodyStyle={{ maxHeight: 360, overflow: "auto" }}
              >
                {data.recent.length === 0 ? (
                  <Empty
                    description={t("orgIntelligence.noData", "暂无反馈数据")}
                  />
                ) : (
                  <List
                    dataSource={data.recent}
                    renderItem={(item) => (
                      <List.Item>
                        <div style={{ display: "flex", gap: 8 }}>
                          <Tag color={item.ok ? "green" : "red"}>
                            {item.ok
                              ? t("orgIntelligence.ok", "成功")
                              : t("orgIntelligence.fail", "失败")}
                          </Tag>
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <Text strong>{item.tool}</Text>
                            <div>
                              <Text type="secondary" style={{ fontSize: 12 }}>
                                {item.customer_id
                                  ? `${t("orgIntelligence.customer", "客户")}: ${item.customer_id} · `
                                  : ""}
                                {fmtTime(item.ts)}
                              </Text>
                            </div>
                          </div>
                        </div>
                      </List.Item>
                    )}
                  />
                )}
              </Card>
            </Col>
          </Row>
        </>
      )}
    </PageContainer>
  );
}
