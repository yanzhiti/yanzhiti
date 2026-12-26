/**
 * 衍智体内部 UI 组件库 (yanzhiticore-ui) —— 自研核心库，零 antd 依赖
 *
 * 所有组件均为原生 React 实现，不依赖 antd / @ant-design/icons / antd-style。
 * 业务层统一通过本文件导入：
 *   import { Button } from '@/components/ui'
 *   import { PlusOutlined } from '@/components/ui/icons'
 *
 * 阶段说明：
 *   Phase 1 ✅ 迁移 import 路径（171+ 文件 → @/components/ui）
 *   Phase 2 ✅ 逐组件自研原生实现（36 组件全部自研）
 *   Phase 3 ✅ 移除 antd / antd-style / @ant-design/icons 直接依赖
 *            （antd 仅作为 @agentscope-ai/chat 的传递依赖保留）
 */

// ── 组件 ──
export { Button } from './Button';
export { Tooltip } from './Tooltip';
export { Modal } from './Modal';
export { Spin } from './Spin';
export { Column, Line, Pie } from './charts';
export type { ChartBaseConfig } from './charts';
export { Input } from './Input';
export { Tag } from './Tag';
export { Tabs } from './Tabs';
export { Typography, Text, Title, Paragraph, Link } from './Typography';
export { Alert } from './Alert';
export { Select } from './Select';
export { Space } from './Space';
export { Card } from './Card';
export { Empty } from './Empty';
export { Popconfirm } from './Popconfirm';
export { Badge } from './Badge';
export { Checkbox } from './Checkbox';
export { Switch } from './Switch';
export { Dropdown } from './Dropdown';
export { Drawer } from './Drawer';
export { Radio } from './Radio';
export { Form } from './Form';
export { InputNumber } from './InputNumber';
export { Progress } from './Progress';
export { Statistic } from './Statistic';
export { AutoComplete } from './AutoComplete';
export { Row, Col } from './Grid';
export { App, useApp } from './App';
export { ConfigProvider } from './ConfigProvider';
export { DatePicker } from './DatePicker';
export { TimePicker } from './TimePicker';
export { Collapse } from './Collapse';
export { Layout } from './Layout';
export { Divider } from './Divider';
export { Table } from './Table';
export { List } from './List';
export { Result } from './Result';
export { Popover } from './Popover';
export { Descriptions } from './Descriptions';
export { Pagination } from './Pagination';
export { Avatar } from './Avatar';
export { Flex } from './Flex';
export { Menu } from './Menu';
export { Upload } from './Upload';
export { Timeline } from './Timeline';
export { Tree } from './Tree';
export { Skeleton } from './Skeleton';
export { Slider } from './Slider';

// ── 类型导出（与 antd 命名对齐，供业务 import type）──
export type { MenuProps } from './Menu';
export type { FormInstance } from './Form';
export type { UploadProps } from './Upload';
export type { ColumnType as TableColumnsType, TableProps } from './Table';
export type { ModalInstance } from './Modal';
export type { IconProps as IconComponentProps } from './icons';
export type { InputRef } from './Input';

// ── 非组件 API ──
export { message } from './message';
export { theme } from './theme';
export { bailianTheme, bailianDarkTheme, purpleTheme, purpleDarkTheme } from './theme';

// ── 全局样式 (替代 antd-style) ──
export { injectGlobalStyle, removeGlobalStyle } from './style';

// ── Locale ──
export { zhCN, enUS, ruRU } from './locale';
