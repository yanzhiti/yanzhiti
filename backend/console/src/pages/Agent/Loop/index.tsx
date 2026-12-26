// -*- coding: utf-8 -*-
// Loop Studio — no-code loop orchestration (inspired by QwenPaw "Creator").
// Lists catalogued loops and lets the operator create / edit / delete them.
import { useEffect, useState, useCallback } from "react";
import { useTranslation } from "react-i18next";
import {
  Table,
  Button,
  Modal,
  Form,
  Input,
  Select,
  Typography,
  Space,
  message,
  Card,
} from "antd";
import { PlusOutlined, DeleteOutlined, EditOutlined } from "@ant-design/icons";
import { loopsApi, type LoopSpec } from "@/api/modules/loops";

const TEMPLATES = ["UltraQA", "Ralph", "Ultrawork", "Autopilot", "Team"];

export default function LoopStudioPage() {
  const { t } = useTranslation();
  const [loops, setLoops] = useState<LoopSpec[]>([]);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState<LoopSpec | null>(null);
  const [modalOpen, setModalOpen] = useState(false);
  const [form] = Form.useForm();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await loopsApi.list();
      setLoops(res.loops);
    } catch (e) {
      message.error(String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const openCreate = () => {
    setEditing(null);
    form.resetFields();
    form.setFieldsValue({ template: "UltraQA", gate: {} });
    setModalOpen(true);
  };

  const openEdit = (rec: LoopSpec) => {
    setEditing(rec);
    form.setFieldsValue(rec);
    setModalOpen(true);
  };

  const onDelete = async (name: string) => {
    try {
      await loopsApi.remove(name);
      message.success(t("loop.deleted", "Loop deleted"));
      load();
    } catch (e) {
      message.error(String(e));
    }
  };

  const onSubmit = async () => {
    const values = await form.validateFields();
    try {
      await loopsApi.upsert(values);
      message.success(t("loop.saved", "Loop saved"));
      setModalOpen(false);
      load();
    } catch (e) {
      message.error(String(e));
    }
  };

  const columns = [
    {
      title: t("loop.name", "Name"),
      dataIndex: "name",
      key: "name",
    },
    {
      title: t("loop.template", "Template"),
      dataIndex: "template",
      key: "template",
    },
    {
      title: t("loop.description", "Description"),
      dataIndex: "description",
      key: "description",
      ellipsis: true,
    },
    {
      title: t("common.action", "Action"),
      key: "action",
      render: (_: unknown, rec: LoopSpec) => (
        <Space>
          <Button
            size="small"
            icon={<EditOutlined />}
            onClick={() => openEdit(rec)}
          >
            {t("common.edit", "Edit")}
          </Button>
          <Button
            size="small"
            danger
            icon={<DeleteOutlined />}
            onClick={() => onDelete(rec.name)}
          >
            {t("common.delete", "Delete")}
          </Button>
        </Space>
      ),
    },
  ];

  return (
    <div style={{ padding: 24, maxWidth: 1040, margin: "0 auto" }}>
      <Card
        title={t("loop.studio", "Loop Studio")}
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
            {t("loop.new", "New Loop")}
          </Button>
        }
      >
        <Typography.Paragraph type="secondary">
          {t(
            "loop.hint",
            "Compose autonomous loops (UltraQA / Ralph / Ultrawork / Autopilot / Team) without code. Definitions persist to the loop catalog.",
          )}
        </Typography.Paragraph>
        <Table
          rowKey="name"
          loading={loading}
          columns={columns}
          dataSource={loops}
          pagination={false}
        />
      </Card>

      <Modal
        title={
          editing
            ? t("loop.editTitle", "Edit Loop")
            : t("loop.createTitle", "New Loop")
        }
        open={modalOpen}
        onOk={onSubmit}
        onCancel={() => setModalOpen(false)}
        destroyOnClose
      >
        <Form form={form} layout="vertical">
          <Form.Item
            name="name"
            label={t("loop.name", "Name")}
            rules={[{ required: true, message: t("loop.nameReq", "Name required") }]}
          >
            <Input disabled={!!editing} placeholder="my-loop" />
          </Form.Item>
          <Form.Item
            name="template"
            label={t("loop.template", "Template")}
            rules={[{ required: true }]}
          >
            <Select options={TEMPLATES.map((x) => ({ label: x, value: x }))} />
          </Form.Item>
          <Form.Item name="description" label={t("loop.description", "Description")}>
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item
            name="gate"
            label={t("loop.gate", "Gate (JSON)")}
            getValueFromEvent={(e) => {
              try {
                return JSON.parse(e.target.value || "{}");
              } catch {
                return {};
              }
            }}
          >
            <Input.TextArea rows={3} placeholder='{"max_iterations": 10}' />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
