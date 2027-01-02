import { useState, useEffect, useCallback } from "react";
import {
  Drawer,
  Tabs,
  Table,
  Button,
  Input,
  Select,
  Modal,
  Popconfirm,
  Space,
  Typography,
} from "@/components/ui";
import {
  DeleteOutlined,
  LinkOutlined,
  PlusOutlined,
  ReloadOutlined,
} from "@/components/ui/icons";
import { useTranslation } from "react-i18next";
import type React from "react";
import { useAppMessage } from "../../../../hooks/useAppMessage";
import {
  identityMapApi,
  type IdentityMapping,
  type UnbindEntry,
  type UnboundIdentity,
} from "../../../../api/modules/identityMap";
import { getChannelLabel, type ChannelKey } from "./constants";

interface IdentityMapDrawerProps {
  open: boolean;
  onClose: () => void;
}

function formatTime(ts: number): string {
  if (!ts) return "-";
  return new Date(ts * 1000).toLocaleString();
}

export function IdentityMapDrawer({ open, onClose }: IdentityMapDrawerProps) {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const [activeTab, setActiveTab] = useState<"bound" | "unbound">("bound");
  const [loading, setLoading] = useState(false);
  const [mappings, setMappings] = useState<IdentityMapping[]>([]);
  const [unboundList, setUnboundList] = useState<UnboundIdentity[]>([]);
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);
  const [batchLoading, setBatchLoading] = useState(false);

  // 按账号解绑
  const [accountInput, setAccountInput] = useState("");
  const [accountLoading, setAccountLoading] = useState(false);

  // 绑定弹窗
  const [bindModalOpen, setBindModalOpen] = useState(false);
  const [bindChannel, setBindChannel] = useState("");
  const [bindUserId, setBindUserId] = useState("");
  const [bindAccount, setBindAccount] = useState("");

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const [mapResp, unboundResp] = await Promise.all([
        identityMapApi.getAll(),
        identityMapApi.unbound(),
      ]);
      setMappings(mapResp.mappings ?? []);
      setUnboundList(unboundResp.unbound ?? []);
    } catch {
      // silent
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) fetchData();
  }, [open, fetchData]);

  const handleUnbind = async (entries: UnbindEntry[]) => {
    try {
      const resp = await identityMapApi.unbind(entries);
      if (resp.unbound > 0) {
        message.success(
          t("channels.unbindSuccessWithCount", { count: resp.unbound }),
        );
      } else {
        message.info(t("channels.unbindNothing"));
      }
      setSelectedRowKeys([]);
      await fetchData();
    } catch {
      message.error(t("channels.operationFailed"));
    }
  };

  const handleBatchUnbind = async () => {
    if (selectedRowKeys.length === 0) return;
    setBatchLoading(true);
    try {
      // 行 key 为 "channel:im_user_id"，与后端存储键一致
      const entries: UnbindEntry[] = selectedRowKeys.map((key) => {
        const [channel, ...rest] = String(key).split(":");
        return { channel, im_user_id: rest.join(":") };
      });
      await handleUnbind(entries);
    } finally {
      setBatchLoading(false);
    }
  };

  const handleUnbindAccount = async () => {
    const accountId = accountInput.trim();
    if (!accountId) return;
    setAccountLoading(true);
    try {
      const resp = await identityMapApi.unbindAccount(accountId);
      if (resp.unbound > 0) {
        message.success(
          t("channels.accountUnboundSuccess", { count: resp.unbound }),
        );
      } else {
        message.info(t("channels.unbindNothing"));
      }
      setAccountInput("");
      await fetchData();
    } catch {
      message.error(t("channels.operationFailed"));
    } finally {
      setAccountLoading(false);
    }
  };

  const openBindModal = (identity?: UnboundIdentity) => {
    setBindChannel(identity?.channel ?? "");
    setBindUserId(identity?.im_user_id ?? "");
    setBindAccount("");
    setBindModalOpen(true);
  };

  const handleBind = async () => {
    const channel = bindChannel.trim();
    const userId = bindUserId.trim();
    const account = bindAccount.trim();
    if (!channel || !userId || !account) return;
    try {
      await identityMapApi.bind([
        { channel, im_user_id: userId, web_account: account },
      ]);
      message.success(t("channels.bindSuccess"));
      setBindModalOpen(false);
      await fetchData();
    } catch {
      message.error(t("channels.operationFailed"));
    }
  };

  const boundColumns = [
    {
      title: t("channels.channelName"),
      dataIndex: "channel",
      key: "channel",
      width: 110,
      render: (channel: string) =>
        getChannelLabel(channel as ChannelKey, t),
    },
    {
      title: t("channels.imUser"),
      dataIndex: "im_user_id",
      key: "im_user_id",
      ellipsis: { showTitle: false },
      render: (userId: string) => (
        <Space size={4}>
          <Typography.Text
            ellipsis={{ tooltip: userId }}
            style={{ maxWidth: 160 }}
          >
            {userId}
          </Typography.Text>
          <Typography.Text copyable={{ text: userId }} />
        </Space>
      ),
    },
    {
      title: t("channels.webAccount"),
      dataIndex: "web_account",
      key: "web_account",
      width: 140,
      ellipsis: { showTitle: true },
    },
    {
      title: t("channels.bindTime"),
      dataIndex: "updated_at",
      key: "updated_at",
      width: 150,
      render: (ts: number) => (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {formatTime(ts)}
        </Typography.Text>
      ),
    },
    {
      title: t("channels.actions"),
      key: "actions",
      width: 80,
      render: (
        _: unknown,
        record: IdentityMapping,
      ) => (
        <Popconfirm
          title={t("channels.unbindConfirmTitle")}
          description={`${record.im_user_id} → ${record.web_account}`}
          onConfirm={() =>
            handleUnbind([
              { channel: record.channel, im_user_id: record.im_user_id },
            ])
          }
        >
          <Button type="text" danger size="small">
            {t("channels.unbind")}
          </Button>
        </Popconfirm>
      ),
    },
  ];

  const unboundColumns = [
    {
      title: t("channels.channelName"),
      dataIndex: "channel",
      key: "channel",
      width: 110,
      render: (channel: string) =>
        getChannelLabel(channel as ChannelKey, t),
    },
    {
      title: t("channels.imUser"),
      dataIndex: "im_user_id",
      key: "im_user_id",
      ellipsis: { showTitle: false },
      render: (userId: string) => (
        <Space size={4}>
          <Typography.Text
            ellipsis={{ tooltip: userId }}
            style={{ maxWidth: 160 }}
          >
            {userId}
          </Typography.Text>
          <Typography.Text copyable={{ text: userId }} />
        </Space>
      ),
    },
    {
      title: t("channels.lastChat"),
      dataIndex: "last_chat_name",
      key: "last_chat_name",
      ellipsis: { showTitle: true },
      render: (name: string) =>
        name || <span style={{ color: "#bbb" }}>-</span>,
    },
    {
      title: t("channels.chatCount"),
      dataIndex: "chat_count",
      key: "chat_count",
      width: 80,
    },
    {
      title: t("channels.actions"),
      key: "actions",
      width: 80,
      render: (_: unknown, record: UnboundIdentity) => (
        <Button type="link" size="small" onClick={() => openBindModal(record)}>
          {t("channels.bind")}
        </Button>
      ),
    },
  ];

  return (
    <Drawer
      width={720}
      title={t("channels.identityMapping")}
      open={open}
      onClose={onClose}
      destroyOnHidden
      extra={
        <Button
          icon={<ReloadOutlined />}
          size="small"
          onClick={() => fetchData()}
        >
          {t("channels.refreshList")}
        </Button>
      }
    >
      <Tabs
        activeKey={activeTab}
        onChange={(k) => {
          setActiveTab(k as "bound" | "unbound");
          setSelectedRowKeys([]);
        }}
        items={[
          {
            key: "bound",
            label: `${t("channels.boundTab")} (${mappings.length})`,
          },
          {
            key: "unbound",
            label: `${t("channels.unboundTab")} (${unboundList.length})`,
          },
        ]}
        tabBarExtraContent={
          <Button
            type="primary"
            icon={<PlusOutlined />}
            size="small"
            onClick={() => openBindModal()}
          >
            {t("channels.bind")}
          </Button>
        }
      />

      {activeTab === "bound" ? (
        <>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginBottom: 12,
              gap: 8,
            }}
          >
            <Space size={8}>
              <Input
                value={accountInput}
                onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                  setAccountInput(e.target.value)
                }
                placeholder={t("channels.accountIdPlaceholder")}
                style={{ width: 200 }}
                size="small"
                allowClear
              />
              <Popconfirm
                title={t("channels.unbindAccount")}
                description={t("channels.unbindAccountConfirm")}
                onConfirm={handleUnbindAccount}
                disabled={!accountInput.trim()}
              >
                <Button
                  danger
                  size="small"
                  icon={<LinkOutlined />}
                  disabled={!accountInput.trim()}
                  loading={accountLoading}
                >
                  {t("channels.unbindAccount")}
                </Button>
              </Popconfirm>
            </Space>
            <Space>
              {selectedRowKeys.length > 0 && (
                <Typography.Text type="secondary" style={{ fontSize: 13 }}>
                  {t("channels.selectedCount", {
                    count: selectedRowKeys.length,
                  })}
                </Typography.Text>
              )}
              <Popconfirm
                title={t("channels.unbindConfirmTitle")}
                description={t("channels.batchUnbindConfirm", {
                  count: selectedRowKeys.length,
                })}
                onConfirm={handleBatchUnbind}
                disabled={selectedRowKeys.length === 0}
              >
                <Button
                  danger
                  size="small"
                  icon={<DeleteOutlined />}
                  disabled={selectedRowKeys.length === 0}
                  loading={batchLoading}
                >
                  {t("channels.batchUnbind")}
                </Button>
              </Popconfirm>
            </Space>
          </div>

          <Table
            dataSource={mappings}
            columns={boundColumns}
            rowKey={(record: IdentityMapping) =>
              `${record.channel}:${record.im_user_id}`
            }
            rowSelection={{
              selectedRowKeys,
              onChange: (keys) => setSelectedRowKeys(keys),
            }}
            size="small"
            loading={loading}
            pagination={{ pageSize: 10, showSizeChanger: false }}
            locale={{
              emptyText: (
                <div style={{ padding: "48px 0" }}>
                  {t("channels.boundEmpty")}
                </div>
              ),
            }}
          />
        </>
      ) : (
        <Table
          dataSource={unboundList}
          columns={unboundColumns}
          rowKey={(record: UnboundIdentity) =>
            `${record.channel}:${record.im_user_id}`
          }
          size="small"
          loading={loading}
          pagination={{ pageSize: 10, showSizeChanger: false }}
          locale={{
            emptyText: (
              <div style={{ padding: "48px 0" }}>
                {t("channels.unboundEmpty")}
              </div>
            ),
          }}
        />
      )}

      <Modal
        title={t("channels.bindModalTitle")}
        open={bindModalOpen}
        onCancel={() => setBindModalOpen(false)}
        onOk={async () => {
          await handleBind();
        }}
        okButtonProps={{
          disabled:
            !bindChannel.trim() ||
            !bindUserId.trim() ||
            !bindAccount.trim(),
        }}
        destroyOnHidden
      >
        <Space direction="vertical" style={{ width: "100%" }} size={16}>
          <div>
            <Typography.Text
              strong
              style={{ display: "block", marginBottom: 6 }}
            >
              {t("channels.channelName")}
            </Typography.Text>
            <Select
              value={bindChannel || undefined}
              onChange={(value: string) => setBindChannel(value)}
              style={{ width: "100%" }}
              placeholder={t("channels.filterByChannel")}
              options={[
                "wecom",
                "feishu",
                "dingtalk",
                "wechat",
                "qq",
                "telegram",
                "discord",
                "slack",
                "onebot",
                "matrix",
                "mattermost",
              ].map((ch) => ({
                label: getChannelLabel(ch as ChannelKey, t),
                value: ch,
              }))}
            />
          </div>
          <div>
            <Typography.Text
              strong
              style={{ display: "block", marginBottom: 6 }}
            >
              {t("channels.imUser")}
            </Typography.Text>
            <Input
              value={bindUserId}
              onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                setBindUserId(e.target.value)
              }
              placeholder={t("channels.userIdPlaceholder")}
            />
          </div>
          <div>
            <Typography.Text
              strong
              style={{ display: "block", marginBottom: 6 }}
            >
              {t("channels.webAccount")}
            </Typography.Text>
            <Input
              value={bindAccount}
              onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                setBindAccount(e.target.value)
              }
              placeholder={t("channels.webAccountPlaceholder")}
            />
          </div>
        </Space>
      </Modal>
    </Drawer>
  );
}
