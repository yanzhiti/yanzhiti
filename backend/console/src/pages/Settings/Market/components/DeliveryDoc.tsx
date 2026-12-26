import React from "react";
import { useTranslation } from "react-i18next";

/**
 * V7 私有化交付说明（白手套）。
 * 纯前端内嵌：展示企业微信人工确认门禁的卖点 + Demo Day 演示脚本。
 * 数据取自手册 docs/V7企业微信人工确认门禁-交付手册.md，不依赖后端。
 */
const DeliveryDoc: React.FC = () => {
  const { t } = useTranslation("market");

  const section: React.CSSProperties = {
    marginBottom: 24,
    maxWidth: 760,
  };
  const code: React.CSSProperties = {
    background: "var(--color-bg-subtle, #f5f6f8)",
    border: "1px solid var(--color-border, #e3e6ea)",
    borderRadius: 8,
    padding: "12px 16px",
    fontFamily: "monospace",
    fontSize: 13,
    whiteSpace: "pre-wrap",
    lineHeight: 1.6,
  };
  const note: React.CSSProperties = {
    color: "var(--color-text-secondary, #6b7280)",
    fontSize: 13,
    marginTop: 8,
  };

  return (
    <div style={{ padding: "8px 4px" }}>
      <h2 style={{ margin: "0 0 8px", fontSize: 20 }}>{t("delivery.title")}</h2>
      <p style={{ color: "var(--color-text-secondary, #6b7280)", margin: "0 0 20px" }}>
        {t("delivery.lead")}
      </p>

      <section style={section}>
        <h3 style={{ margin: "0 0 10px" }}>{t("delivery.gateTitle")}</h3>
        <ul style={{ paddingLeft: 20, lineHeight: 1.9 }}>
          <li>{t("delivery.gate1")}</li>
          <li>{t("delivery.gate2")}</li>
          <li>{t("delivery.gate3")}</li>
        </ul>
      </section>

      <section style={section}>
        <h3 style={{ margin: "0 0 10px" }}>{t("delivery.demoTitle")}</h3>
        <ol style={{ paddingLeft: 20, lineHeight: 1.9 }}>
          <li>{t("delivery.demo1")}</li>
          <li>{t("delivery.demo2")}</li>
          <li>{t("delivery.demo3")}</li>
          <li>{t("delivery.demo4")}</li>
          <li>{t("delivery.demo5")}</li>
        </ol>
      </section>

      <section style={section}>
        <h3 style={{ margin: "0 0 10px" }}>{t("delivery.configTitle")}</h3>
        <pre style={code}>
          {`WECOM_REQUIRE_HUMAN_APPROVAL=1   # 默认开启, 合规优先
WECOM_REPLY_APPROVAL_TIMEOUT_MINUTES=5`}
        </pre>
        <p style={note}>{t("delivery.configNote")}</p>
      </section>

      <section style={section}>
        <h3 style={{ margin: "0 0 10px" }}>{t("delivery.faqTitle")}</h3>
        <p style={{ lineHeight: 1.8 }}>
          <strong>Q:</strong> {t("delivery.faqQ1")}
        </p>
        <p style={{ lineHeight: 1.8 }}>
          <strong>A:</strong> {t("delivery.faqA1")}
        </p>
      </section>
    </div>
  );
};

export default DeliveryDoc;
