declare module "*.png" {
  const src: string;
  export default src;
}

declare module "*.svg" {
  const src: string;
  export default src;
}

// TS 7 (tsgo) 对副作用导入要求模块声明；CSS 副作用导入（import "./foo.css"）无导出，
// 空声明即可。Vite 在构建时处理 CSS 提取，类型层面只需告诉 TS 该模块存在。
declare module "*.css";
