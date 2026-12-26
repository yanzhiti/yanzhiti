/**
 * 跨机信令令牌的有效期：签发方（org-signal-token）与读取方（org-access 的成员名单）
 * 用的是同一个常量。
 *
 * 单独放在 shared 的理由：org-access 要算"令牌什么时候到期"给界面显示，
 * 但它不能 import org-signal-token —— 后者已经依赖前者（要查成员身份），
 * 反向 import 会形成运行时环。常量本身是纯数据，放这里没有依赖。
 */
export const ORG_SIGNAL_TOKEN_TTL_MS = 30 * 24 * 60 * 60 * 1000;
