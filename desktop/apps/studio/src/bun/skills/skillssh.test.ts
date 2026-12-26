import { expect, test } from "bun:test";
import { parseLeaderboardHtml } from "./skillssh";

const ITEMS = [
  { source: "vercel-labs/skills", skillId: "find-skills", name: "find-skills", installs: 4542760 },
  {
    source: "heygen-com/hyperframes",
    skillId: "hyperframes-cli",
    name: "hyperframes-cli",
    installs: 1717489,
  },
];

const NORMALIZED = ITEMS.map((s) => ({
  id: `${s.source}/${s.skillId}`,
  skillId: s.skillId,
  name: s.name,
  source: s.source,
  installs: s.installs,
}));

function flightPage(...payloads: string[]): string {
  return `<html>${payloads
    .map((p) => `<script>self.__next_f.push([1,${JSON.stringify(p)}])</script>`)
    .join("")}</html>`;
}

test("解析现行 App Router 数据流中的 initialSkills", () => {
  const payload = `4:["$","$L5",null,{"initialSkills":${JSON.stringify(ITEMS)}}]`;
  expect(parseLeaderboardHtml(flightPage(payload))).toEqual(NORMALIZED);
});

test("initialSkills 被拆成多个 RSC chunk 时拼接后再解析", () => {
  const html = flightPage(
    `4:["$","$L5",null,{"initialSkills":[${JSON.stringify(ITEMS[0])}`,
    `,${JSON.stringify(ITEMS[1])}]}]`,
  );
  expect(parseLeaderboardHtml(html)).toEqual(NORMALIZED);
});

test("仍兼容旧 __NEXT_DATA__ 结构且不与数据流重复", () => {
  const nextData = JSON.stringify({
    props: { pageProps: { initialSkills: { skills: { items: ITEMS } } } },
  });
  const html = `<script id="__NEXT_DATA__" type="application/json">${nextData}</script>${flightPage(
    `4:["$","$L5",null,{"initialSkills":${JSON.stringify(ITEMS)}}]`,
  )}`;
  expect(parseLeaderboardHtml(html)).toEqual(NORMALIZED);
});

test("兜底正则支持 skill_id、字段乱序与缺失 installs", () => {
  const html = `<div>${JSON.stringify({
    name: "No installs",
    source: "a/b",
    skill_id: "no-installs",
  })}</div>`;
  expect(parseLeaderboardHtml(html)).toEqual([
    {
      id: "a/b/no-installs",
      skillId: "no-installs",
      name: "No installs",
      source: "a/b",
      installs: 0,
    },
  ]);
});

test("页面没有榜单数据时返回空数组，由调用方决定报错或降级", () => {
  expect(parseLeaderboardHtml("<html>loading</html>")).toEqual([]);
});
