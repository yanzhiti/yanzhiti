/**
 * `bun test` 预加载（见 bunfig.toml）：把数据目录指向临时目录。
 *
 * db/index.ts 在 **import 阶段**就会打开 SQLite 并执行迁移，而 gateway /
 * knowledge / rpc 等模块在 import 期就会读表。若不做隔离，单独跑某个测试文件
 * （或将来换成进程隔离的 runner）会直接打开并迁移开发者/用户真实的
 * `~/Library/Application Support/yanzhiti-desk.yanzhiti.com/…/yanzhiti-desk.db`。
 *
 * 需要自己造库的测试仍可覆盖 YANZHITI_DATA_DIR / YANZHITI_DB_PATH（它们用 mkdtemp 自建）。
 */
import { mkdtempSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { Window } from "happy-dom";

const dir = mkdtempSync(join(tmpdir(), `yanzhiti-test-${process.pid}-`));
process.env.YANZHITI_DATA_DIR = dir;
process.env.YANZHITI_DB_PATH = join(dir, "yanzhiti-desk.db");
process.env.NODE_ENV = "test";

/**
 * HF 缓存环境变量也要钉进测试临时目录。
 *
 * 背景：getHfHubCacheDir() 按 HF 库的规则读 HUGGINGFACE_HUB_CACHE / HF_HOME，
 * 宿主 shell 里若设置过这两个变量（指向另一块盘、网络盘，甚至一个根本不存在的
 * 盘符），model-scan / model-store 的测试就会真的往那个位置 mkdir / 写文件 ——
 * 宿主环境污染测试（Z: 盘不存在 → EPERM mkdir '\'），测试也会反过来污染宿主
 * 的真实 HF 缓存。与 YANZHITI_DATA_DIR 同理：测试一律用临时目录内的路径。
 */
process.env.HUGGINGFACE_HUB_CACHE = join(dir, "hf-cache", "hub");
delete process.env.HF_HOME;

/**
 * 回环地址一律直连，不走宿主的代理。
 *
 * 背景：Bun 的 fetch 读 HTTP(S)_PROXY 环境变量，但**不像产品代码那样绕过回环**——
 * 开发机 / CI 上只要 shell 里导出过代理，测试里所有 `127.0.0.1` 请求都会先发给代理。
 * 网关测试就直接被打穿：Bun.serve 起在 10123，请求却被代理接走，整片用例拿到
 * 404（代理回的错），而单跑又因为连接复用碰巧是绿的 —— 典型的"并跑红、单跑绿"。
 * 实测（Bun 1.4.2）：
 * - 启动时带 HTTP_PROXY → 回环请求也走代理；
 * - 运行时 `delete process.env.HTTP_PROXY` **无效**（Bun 只在启动时 latch 一次）；
 * - 运行时写 NO_PROXY **有效**，立刻回到直连。
 * 所以这里只能靠 NO_PROXY 覆盖，不能删变量。写法与 shared/proxy.ts 的"回环恒在"一致：
 * 只绕回环与 localhost，测试里访问真实外网时仍然走代理。
 */
process.env.NO_PROXY = ["127.0.0.1", "localhost", "[::1]", "::1"].join(",");
process.env.no_proxy = process.env.NO_PROXY;

/**
 * 全局测试 DOM：happy-dom 在这里装一次，之后谁都别再拆。
 *
 * 背景：`--isolate` 只隔离每个测试文件的 **module registry**，globalThis 仍是同一份。
 * 之前各前端测试文件自己 `new Window()` 往 globalThis 上挂一整套 DOM，再在 afterAll
 * 里"还原成原值"——而原值是 **undefined**。于是排在它后面的文件（哪怕只是一个纯
 * store 测试，本身不碰 DOM）拿到 `window === undefined`，只要链路上有 react-dom 的
 * scheduler 就会报 `undefined is not an object (evaluating 'window.event')`。
 * 症状是"单跑绿、并跑红"，极难定位。这里统一装好一份，各文件的"还原"就还原成
 * 这份 window，不会再有人遇到 undefined。
 */
const dom = new Window({ url: "http://localhost/" });

/**
 * 这些保留 Bun 原生实现：后端测试要走真实网络 / 二进制 / 定时器。
 *
 * 另外必须包含**全部 ECMAScript 内置**（Object / Array / JSON / Promise / Date / …）：
 * happy-dom 的 window 上同名值与 Bun 全局**不是同一引用**。一旦覆盖 globalThis.Object
 * （或 Array），任何 `Object.getPrototypeOf(v) !== Object.prototype` 式的原型身份检查
 * 都会对普通字面量恒为真——pi-durable / chord 的 strict JSON copy（json.js copy()）
 * 就这样把所有 `{}` 判成"非 plain object"抛 TypeError（2026-10 durable 测试排查结论，
 * 最小重现：preload 只挂 Object 一个 key 即可复现）。
 */
const KEEP_NATIVE = new Set([
  // —— ECMAScript 内置（值与 Bun 全局不同源，覆盖即破坏原型身份）——
  "Object",
  "Function",
  "Array",
  "Symbol",
  "Error",
  "EvalError",
  "RangeError",
  "ReferenceError",
  "SyntaxError",
  "TypeError",
  "URIError",
  "AggregateError",
  "Boolean",
  "Number",
  "BigInt",
  "String",
  "Math",
  "Date",
  "RegExp",
  "JSON",
  "Map",
  "Set",
  "WeakMap",
  "WeakSet",
  "WeakRef",
  "Promise",
  "Proxy",
  "Reflect",
  "ArrayBuffer",
  "SharedArrayBuffer",
  "DataView",
  "Atomics",
  "Int8Array",
  "Uint8Array",
  "Uint8ClampedArray",
  "Int16Array",
  "Uint16Array",
  "Int32Array",
  "Uint32Array",
  "Float32Array",
  "Float64Array",
  "BigInt64Array",
  "BigUint64Array",
  "Intl",
  "globalThis",
  "global",
  "Infinity",
  "NaN",
  "undefined",
  "eval",
  "isFinite",
  "isNaN",
  "parseFloat",
  "parseInt",
  "decodeURI",
  "decodeURIComponent",
  "encodeURI",
  "encodeURIComponent",
  "escape",
  "unescape",
  // —— Bun / Node 全局 ——
  "fetch",
  "Request",
  "Response",
  "Headers",
  "Blob",
  "File",
  "FormData",
  "URL",
  "URLSearchParams",
  "AbortController",
  "AbortSignal",
  "TextEncoder",
  "TextDecoder",
  "ReadableStream",
  "WritableStream",
  "TransformStream",
  "performance",
  "crypto",
  "structuredClone",
  "queueMicrotask",
  "setTimeout",
  "clearTimeout",
  "setInterval",
  "clearInterval",
  "setImmediate",
  "clearImmediate",
  "console",
  "process",
  "Buffer",
  "WebSocket",
]);

const keys = new Set<string>();
for (let proto: unknown = dom; proto; proto = Object.getPrototypeOf(proto)) {
  for (const key of Object.getOwnPropertyNames(proto as object)) keys.add(key);
}

const g = globalThis as unknown as Record<string, unknown>;
for (const key of keys) {
  if (KEEP_NATIVE.has(key)) continue;
  let value: unknown;
  try {
    value = (dom as unknown as Record<string, unknown>)[key];
  } catch {
    continue; // happy-dom 上有少数 getter 在 Node 环境取值会抛
  }
  if (value === undefined) continue;
  try {
    g[key] = value;
  } catch {
    /* 只读全局，跳过 */
  }
}

// 上面遍历不到 / 必须显式覆盖的几个
g.window = dom;
g.document = dom.document;
g.self = dom;
g.top = dom;
g.parent = dom;
g.frames = dom;

/**
 * 系统界面语言钉成中文（zh-CN）。
 *
 * 界面语言默认跟随系统（detectSystemLang() 读 navigator.language），而 happy-dom 的
 * Navigator.prototype.language 是硬编码 'en-US' 的 getter —— 不钉的话，所有渲染组件的
 * 测试都会拿到英文界面，和既有的中文断言（zh(...) 构造期望文案）大面积冲突。
 *
 * 钉在原型上而不是单个实例：各测试文件自己 `new Window()` 造出来的 navigator 是同一个
 * Navigator 类，一并生效；需要验证「英文系统」行为的测试在自己的文件里用
 * Object.defineProperty 盖掉实例自有属性即可（自有属性优先于原型值），
 * 见 setup-screen-lang.test.tsx / i18n-lang.test.ts。
 */
Object.defineProperty(
  (dom.navigator as unknown as { constructor: { prototype: object } }).constructor.prototype,
  "language",
  { value: "zh-CN", configurable: true },
);
