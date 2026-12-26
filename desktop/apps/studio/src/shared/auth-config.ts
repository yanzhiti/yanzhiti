/**
 * Casdoor 统一登录 — 编译期配置。
 *
 * 登录跳转系统默认浏览器到 Casdoor 授权页，应用在本地回环端口接收授权码。
 * 三种登录方式（账号密码 / 手机验证码 / 微信扫码）全部由 Casdoor 侧承载，
 * 客户端只做标准 OAuth 2.0 授权码 + PKCE 对接。
 *
 * 首次接入请（Casdoor 管理后台 → Applications）：
 *   1. 建 Application（如 yanzhiti-desk），Redirect URLs 填下面
 *      CASDOOR_REDIRECT_URLS 里的候选地址（逐字一致，可只填第一条）
 *   2. 把 Client ID / Client Secret 填到下面的常量
 *   3. 微信 / 短信 Provider 在 Casdoor 侧配置，客户端零改动
 */

/** Casdoor 服务地址（含协议，无尾斜杠）。留占位值时登录按钮会提示未配置。 */
export const CASDOOR_ORIGIN = "http://192.168.3.9:8001";

export const CASDOOR_CLIENT_ID = "8b92b332516e06ea01e0";

/** 机密客户端凭据：仅主进程使用（token 换取），不进 webview。 */
export const CASDOOR_CLIENT_SECRET = "74a4a59acafd68f02a0e3080bd667433db58f834";

/**
 * 回调地址候选列表（依次探测，第一个端口绑定成功的胜出）。
 * 每一项必须与 Casdoor Application 的 Redirect URLs **逐字一致**（精确匹配）。
 *
 * 当前与 Casdoor 后台一致：三条 127.0.0.1 回调（19783/19785/19786 为本项目
 * 预留端口段，避开 19782 图片服务 / 19784 command server）。
 * - 若要在 Casdoor 里追加别的地址（如默认示例 http://localhost:8001/yanziti，
 *   要求本机 8001 端口空闲即 Casdoor 不跑在本机），同步加到这个列表最前面即可。
 * - localhost 可能先解析到 IPv6 ::1（回调服务只绑 127.0.0.1，浏览器会自动回落
 *   IPv4）；若回调偶发丢失，优先使用 127.0.0.1 字面量条目（RFC 8252 建议）。
 */
export const CASDOOR_REDIRECT_URLS = [
  "http://127.0.0.1:19783/callback",
  "http://127.0.0.1:19785/callback",
  "http://127.0.0.1:19786/callback",
];

/**
 * Dev Mock 开关（默认关）：Casdoor 尚未配置时，跳过浏览器直接注入测试身份，
 * 让「登录门 → 侧栏头像 → 退出」UI 全链路可开发验证。
 *
 * 双重编译期隔离：
 *   1. 默认 false —— 不设置 YANZHITI_AUTH_MOCK=1 时永远是 false；
 *   2. 仅非生产构建可生效 —— 生产构建里 NODE_ENV 在打包期就是 "production" 常量，
 *      整个表达式恒为 false，bundler 把 mock 分支裁剪掉，运行时无法开启。
 */
export const AUTH_USE_MOCK =
  process.env.NODE_ENV !== "production" && process.env.YANZHITI_AUTH_MOCK === "1";
