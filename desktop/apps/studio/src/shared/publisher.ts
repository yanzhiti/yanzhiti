// 发布者元数据单一来源（spec 5.2 / design.md D-META）。
// 所有产物 CompanyName / NSIS PUBLISHER / rcedit stampExe / signing-manifest
// 必须引用此处常量，杜绝三处漂移（XINGZIER / XZE / yanzhiti-desk05）。
// 构建脚本（build-installer.mjs 等）用 readFileSync + 正则提取本文件常量值
// （.mjs 用 node 运行不能直接 import .ts），提取逻辑见 loadPublisher()。
// src/shared/* 不导入 electrobun（AGENTS.md 硬规则）。

export const REGISTERED_PUBLISHER = "XINGZIER";
export const LEGAL_ENTITY_CN = "深圳市行自迩科技有限公司";
export const PRODUCT_DISPLAY_NAME = "YANZHITI DESK";
export const BUNDLE_SHORT_NAME = "YANZHITI";
export const IDENTIFIER = "com.xze.yanzhitidesk";
export const LEGAL_COPYRIGHT = `Copyright (c) 2026 ${REGISTERED_PUBLISHER} - LML`;
