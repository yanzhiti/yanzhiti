/**
 * 衍智体全局样式
 *
 * Phase 1: 替代 antd-style 的 createGlobalStyle，用原生 style 注入。
 * Phase 2: 迁移至 CSS Modules / vanilla-extract。
 *
 * 用法：在 App.tsx 中 import { injectGlobalStyles } from '@/components/ui/style';
 *       然后在组件中调用 injectGlobalStyles()。
 */

type CSSString = string;

let _injected = false;
const STYLE_ID = 'yanzhiti-global-style';

/**
 * 注入全局样式（幂等，多次调用只注入一次）。
 * 替代 createGlobalStyle`` 模板字面量。
 */
export function injectGlobalStyle(css: CSSString): void {
  if (_injected) return;

  const existing = document.getElementById(STYLE_ID);
  if (existing) {
    existing.textContent = css;
    _injected = true;
    return;
  }

  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = css;
  document.head.appendChild(style);
  _injected = true;
}

/**
 * 移除注入的全局样式（用于 HMR 或清理）。
 */
export function removeGlobalStyle(): void {
  const el = document.getElementById(STYLE_ID);
  if (el) el.remove();
  _injected = false;
}
