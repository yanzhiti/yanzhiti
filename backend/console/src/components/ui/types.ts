/**
 * 衍智体 TypeScript 类型导出
 *
 * 统一导出所有从 antd deep import 引用的类型，
 * 避免代码库中出现 antd/es/* 路径。
 */
export type { InputRef } from './Input';
export type { ColumnType, ColumnGroupType, TableColumnsType, TableProps } from './Table';
export type { BaseOptionType, DefaultOptionType } from './Select';
export type { MessageInstance } from './message';
export type { Locale } from './locale';

// 兼容别名
export type { TableColumnsType as ColumnsType } from './Table';
