// 验证 augmentPath 修复：对比修复前后 Windows PATH 的解析结果
const PATH = "C:\\Windows\\System32;C:\\Windows;C:\\Program Files\\nodejs";
const USERPROFILE = "C:\\Users\\test";

// 修复前（POSIX 分隔符 + POSIX 路径）
function augmentPathOld() {
  const extra = [
    "/usr/local/bin",
    "/opt/homebrew/bin",
    "/opt/homebrew/sbin",
    "/usr/bin",
    "/bin",
    "/usr/sbin",
    "/sbin",
    `${undefined}/.nvm/versions/node/*/bin`,
    `${undefined}/.bun/bin`,
    `${undefined}/.cargo/bin`,
  ];
  return [...extra, PATH].join(":");
}

// 修复后（平台感知）
function augmentPathNew() {
  const isWin = process.platform === "win32";
  const sep = isWin ? ";" : ":";
  const home = process.env.HOME ?? USERPROFILE ?? "";
  const extra = isWin
    ? [`${home}\\.bun\\bin`, `${home}\\.cargo\\bin`]
    : [
        "/usr/local/bin",
        "/opt/homebrew/bin",
        "/opt/homebrew/sbin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
        `${home}/.nvm/versions/node/*/bin`,
        `${home}/.bun/bin`,
        `${home}/.cargo/bin`,
      ];
  return [...extra, process.env.PATH ?? PATH].join(sep);
}

const oldPath = augmentPathOld();
const newPath = augmentPathNew();

console.log("=== 修复前 PATH (用 : 拼接) ===");
console.log(oldPath);
console.log(
  "\ncmd.exe 按 ; 拆分后，System32 是否可寻址:",
  oldPath.split(";").some((e) => e.includes("System32")),
);

console.log("\n=== 修复后 PATH (用 ; 拼接) ===");
console.log(newPath);
console.log(
  "\ncmd.exe 按 ; 拆分后，System32 是否可寻址:",
  newPath.split(";").some((e) => e.includes("System32")),
);
