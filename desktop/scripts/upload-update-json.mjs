// 上传单个 release 文件到 Gitee（Release 附件 API 通道，适合 update.json 等
// 小文件的单点修复；完整发布走 scripts/release.mjs，大附件它自己传）
// 用法: GITEE_TOKEN=xxx node scripts/upload-update-json.mjs [releases/ 相对路径]
//   不传路径时默认 stable-win-x64-update.json（兼容旧用法）
// 目标：固定 tag `stable` 的 Release（客户端 Updater 的 baseUrl 编译期指向它的
//   附件目录）。同名旧附件先删后传（Gitee raw 直链对大文件强制登录，附件才是
//   匿名可下的通道；本脚本只处理小文件，tar.zst 等大附件走 release.mjs 同逻辑）。
// ⚠️ token 只从环境变量读：历史上硬编码过一个真实 token 并随仓库泄漏，
//    那个 token 必须作废；这里没有也不允许任何回退默认值。
import { readFileSync, statSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const TOKEN = process.env.GITEE_TOKEN;
if (!TOKEN) {
  console.error("缺少 GITEE_TOKEN 环境变量（Gitee 私人令牌）。");
  process.exit(1);
}
// 与 src/shared/release.ts 的 RELEASE_REPO / UPDATER_RELEASE_TAG 同源
const OWNER = "minglinli";
const REPO = "yanzhiti";
const API = `https://gitee.com/api/v5/repos/${OWNER}/${REPO}`;
const UPDATER_TAG = "stable";
const FILE_PATH = process.argv[2] ?? "releases/stable-win-x64-update.json";
const FILE_NAME = FILE_PATH.split("/").at(-1);

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const localPath = join(root, FILE_PATH);
const content = readFileSync(localPath);

async function main() {
  // 1. 找固定 tag 的 Release
  console.log(`查找 Release ${UPDATER_TAG}...`);
  const relRes = await fetch(`${API}/releases/tags/${UPDATER_TAG}?access_token=${TOKEN}`, {
    headers: { "User-Agent": "yanzhiti-desk-release" },
  });
  if (!relRes.ok) {
    console.error(
      `找不到 Release ${UPDATER_TAG}（HTTP ${relRes.status}）。先跑一次 release.mjs 让它自动创建。`,
    );
    process.exit(1);
  }
  const release = await relRes.json();
  console.log(`Release id=${release.id}（tag ${release.tag_name}）`);

  // 2. 删同名旧附件（同名覆盖语义）
  const listRes = await fetch(`${API}/releases/${release.id}/attach_files?access_token=${TOKEN}`, {
    headers: { "User-Agent": "yanzhiti-desk-release" },
  });
  if (listRes.ok) {
    for (const old of (await listRes.json()).filter((a) => a.name === FILE_NAME)) {
      const delRes = await fetch(
        `${API}/releases/${release.id}/attach_files/${old.id}?access_token=${TOKEN}`,
        { method: "DELETE", headers: { "User-Agent": "yanzhiti-desk-release" } },
      );
      console.log(`删除旧附件 ${FILE_NAME}（id=${old.id}）→ HTTP ${delRes.status}`);
    }
  }

  // 3. 上传新附件（multipart；body 是 fetch 标准形态，node18+/bun 通用）
  const body = new FormData();
  body.append("file", new Blob([content]), FILE_NAME);
  console.log(`上传 ${FILE_PATH}（${(statSync(localPath).size / 1024).toFixed(1)} KB）...`);
  const upRes = await fetch(`${API}/releases/${release.id}/attach_files?access_token=${TOKEN}`, {
    method: "POST",
    body,
    headers: { "User-Agent": "yanzhiti-desk-release" },
  });
  if (!upRes.ok) {
    console.error("上传失败:", upRes.status, (await upRes.text()).slice(0, 300));
    process.exit(1);
  }
  const result = await upRes.json();
  console.log("上传成功! 附件 id:", result.id);

  // 4. 验证（匿名下载 releases/download/{tag}/{file}，302 fetch 默认跟随）
  console.log("验证匿名下载...");
  const verifyRes = await fetch(
    `https://gitee.com/${OWNER}/${REPO}/releases/download/${UPDATER_TAG}/${FILE_NAME}`,
  );
  const remote = await verifyRes.text();
  console.log("远程内容:", remote.trim().slice(0, 200));
  if (remote !== content.toString("utf8")) {
    console.error("⚠️ 远程内容与本地不一致！");
    process.exit(1);
  }
  console.log("内容一致 ✅");
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
