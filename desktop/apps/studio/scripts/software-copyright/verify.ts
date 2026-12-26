/**
 * 验证软著 .docx 文件内容
 * 检查：文件存在、关键字段非空、著作权人/开发者/公司信息正确
 */
import { existsSync, readFileSync } from "fs";
import { join } from "path";
import { unzipSync } from "fflate";

const OUTPUT_DIR = join(import.meta.dir, "output");
const files = [
  "01-源代码文档.docx",
  "02-用户操作手册.docx",
  "03-软件设计说明书.docx",
  "04-软件著作权登记申请表.docx",
];

const EXPECTED = {
  company: "深圳市行自迩科技有限公司",
  author: "李明林",
  software: "YANZHITI DESK",
  version: "V1.0.0",
};

interface CheckResult {
  file: string;
  size: number;
  text: string;
  checks: { name: string; pass: boolean; detail: string }[];
}

const results: CheckResult[] = [];
let allPass = true;

for (const fname of files) {
  const fpath = join(OUTPUT_DIR, fname);
  const checks: { name: string; pass: boolean; detail: string }[] = [];

  if (!existsSync(fpath)) {
    checks.push({ name: "文件存在", pass: false, detail: "文件不存在" });
    results.push({ file: fname, size: 0, text: "", checks });
    allPass = false;
    continue;
  }

  const buf = readFileSync(fpath);
  const size = buf.length;
  checks.push({ name: "文件存在", pass: true, detail: `${(size / 1024).toFixed(0)}KB` });

  let text = "";
  try {
    const unzipped = unzipSync(new Uint8Array(buf));
    const xmlBytes = unzipped["word/document.xml"];
    if (xmlBytes) {
      text = new TextDecoder().decode(xmlBytes);
    }
    checks.push({ name: "XML解析", pass: text.length > 0, detail: `${text.length} 字符` });
  } catch (e) {
    checks.push({ name: "XML解析", pass: false, detail: String(e) });
    results.push({ file: fname, size, text, checks });
    allPass = false;
    continue;
  }

  const hasCompany = text.includes(EXPECTED.company);
  checks.push({ name: "公司名称", pass: hasCompany, detail: hasCompany ? "找到" : "未找到" });
  if (!hasCompany) allPass = false;

  if (fname.includes("申请表")) {
    const hasAuthor = text.includes(EXPECTED.author);
    checks.push({
      name: "开发者姓名",
      pass: hasAuthor,
      detail: hasAuthor ? "找到李明林" : "未找到",
    });
    if (!hasAuthor) allPass = false;

    const emptyFields = text.match(/<[a-z]:t>\s*<\/[a-z]:t>/g);
    const emptyCount = emptyFields ? emptyFields.length : 0;
    checks.push({
      name: "空字段检查",
      pass: emptyCount === 0,
      detail: `${emptyCount} 个空文本节点`,
    });
    if (emptyCount > 0) allPass = false;

    const requiredFields = [
      "软件全称",
      "软件简称",
      "版本号",
      "开发完成日期",
      "首次发表日期",
      "发表状态",
      "开发地点",
      "开发方式",
      "软件用途",
      "技术特点",
      "编程语言",
      "源程序量",
      "开发运行环境",
      "硬件平台",
      "操作系统",
      "著作权人",
      "著作权人类型",
      "著作权人国籍",
      "著作权人地址",
      "开发者",
      "证件类型",
      "权利取得方式",
      "权利范围",
      "登记机构",
    ];
    let missingFields: string[] = [];
    for (const field of requiredFields) {
      if (!text.includes(field)) missingFields.push(field);
    }
    checks.push({
      name: "必填字段完整",
      pass: missingFields.length === 0,
      detail:
        missingFields.length === 0
          ? `${requiredFields.length} 个字段全找到`
          : `缺少: ${missingFields.join(", ")}`,
    });
    if (missingFields.length > 0) allPass = false;
  }

  const hasSoftware = text.includes(EXPECTED.software);
  checks.push({ name: "软件名称", pass: hasSoftware, detail: hasSoftware ? "找到" : "未找到" });
  if (!hasSoftware) allPass = false;

  const hasVersion = text.includes(EXPECTED.version);
  checks.push({ name: "版本号", pass: hasVersion, detail: hasVersion ? "找到" : "未找到" });
  if (!hasVersion) allPass = false;

  results.push({ file: fname, size, text, checks });
}

console.log("=".repeat(60));
console.log("软著 .docx 文件验证报告");
console.log("=".repeat(60));

for (const r of results) {
  console.log(`\n📄 ${r.file} (${(r.size / 1024).toFixed(0)}KB)`);
  for (const c of r.checks) {
    const icon = c.pass ? "✓" : "✗";
    console.log(`  ${icon} ${c.name}: ${c.detail}`);
  }
}

console.log("\n" + "=".repeat(60));
console.log(`总结果: ${allPass ? "✓ 全部通过" : "✗ 有失败项"}`);
console.log("=".repeat(60));

if (!allPass) process.exit(1);
