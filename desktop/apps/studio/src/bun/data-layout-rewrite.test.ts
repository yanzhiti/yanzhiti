import { describe, test, expect, beforeEach } from "bun:test";
import { Database } from "bun:sqlite";
import { mkdirSync } from "fs";
import { join } from "path";
import { getDataDir, getAccountDataDir, getGuestAccountId } from "./paths";
import { rewritePathPrefixes } from "./data-layout";

const BASE_DATA_DIR = process.env.YANZHITI_DATA_DIR ?? "";
let testIdx = 0;

function uniqueDataDir(): string {
  const dir = join(BASE_DATA_DIR, `b1t8-${process.pid}-${testIdx++}`);
  process.env.YANZHITI_DATA_DIR = dir;
  mkdirSync(dir, { recursive: true });
  return dir;
}

function createGuestDbWithPaths(): { db: Database; dataDir: string; guestDataDir: string } {
  const dataDir = getDataDir();
  const guestDataDir = getAccountDataDir(getGuestAccountId());
  mkdirSync(guestDataDir, { recursive: true });
  const dbPath = join(guestDataDir, "yanzhiti-desk.db");
  const db = new Database(dbPath, { create: true });
  db.exec("PRAGMA journal_mode = DELETE;");
  db.exec(
    `CREATE TABLE documents (id integer PRIMARY KEY AUTOINCREMENT NOT NULL, path text NOT NULL, type text NOT NULL, size integer NOT NULL, images_dir text)`,
  );
  db.exec(
    `CREATE TABLE image_records (id integer PRIMARY KEY AUTOINCREMENT NOT NULL, image_path text)`,
  );
  db.exec(
    `CREATE TABLE knowledge_docs (id integer PRIMARY KEY AUTOINCREMENT NOT NULL, kb_id integer NOT NULL, name text NOT NULL, kind text NOT NULL, source_path text, repo_path text)`,
  );
  db.exec(
    `CREATE TABLE agent_artifacts (id integer PRIMARY KEY AUTOINCREMENT NOT NULL, conversation_id integer NOT NULL, path text NOT NULL, abs_path text NOT NULL, title text NOT NULL, kind text NOT NULL)`,
  );
  db.exec(
    `CREATE TABLE skill_projects (id text PRIMARY KEY, name text NOT NULL, path text NOT NULL)`,
  );

  db.prepare("INSERT INTO documents (path, type, size, images_dir) VALUES (?, ?, ?, ?)").run(
    join(dataDir, "uploads", "report.pdf"),
    "pdf",
    100,
    join(dataDir, "images", "doc1"),
  );
  db.prepare("INSERT INTO image_records (image_path) VALUES (?)").run(
    join(dataDir, "images", "gen", "img001.png"),
  );
  db.prepare(
    "INSERT INTO knowledge_docs (kb_id, name, kind, source_path, repo_path) VALUES (?, ?, ?, ?, ?)",
  ).run(1, "doc1", "file", join(dataDir, "uploads", "source.txt"), null);
  db.prepare(
    "INSERT INTO agent_artifacts (conversation_id, path, abs_path, title, kind) VALUES (?, ?, ?, ?, ?)",
  ).run(1, "relative/path.md", join(dataDir, "images", "artifact.png"), "artifact", "image");
  db.prepare("INSERT INTO skill_projects (id, name, path) VALUES (?, ?, ?)").run(
    "proj1",
    "Proj1",
    join(dataDir, "uploads", "workspace"),
  );

  return { db, dataDir, guestDataDir };
}

describe("路径前缀重写 (B1-T8)", () => {
  beforeEach(() => {
    uniqueDataDir();
  });

  test("documents.path + images_dir 前缀重写到 guest/data/", () => {
    const { db, dataDir, guestDataDir } = createGuestDbWithPaths();
    const { rewritten } = rewritePathPrefixes(db, dataDir, guestDataDir, ["images", "uploads"]);
    expect(rewritten).toBeGreaterThanOrEqual(2);
    const docs = db.query("SELECT path, images_dir FROM documents").all() as {
      path: string;
      images_dir: string;
    }[];
    expect(docs[0]!.path).toBe(join(guestDataDir, "uploads", "report.pdf"));
    expect(docs[0]!.images_dir).toBe(join(guestDataDir, "images", "doc1"));
    db.close();
  }, 30000);

  test("image_records.image_path 前缀重写", () => {
    const { db, dataDir, guestDataDir } = createGuestDbWithPaths();
    rewritePathPrefixes(db, dataDir, guestDataDir, ["images", "uploads"]);
    const imgs = db.query("SELECT image_path FROM image_records").all() as { image_path: string }[];
    expect(imgs[0]!.image_path).toBe(join(guestDataDir, "images", "gen", "img001.png"));
    db.close();
  }, 30000);

  test("相对路径不被重写（agent_artifacts.path 保持原样）", () => {
    const { db, dataDir, guestDataDir } = createGuestDbWithPaths();
    rewritePathPrefixes(db, dataDir, guestDataDir, ["images", "uploads"]);
    const arts = db.query("SELECT path, abs_path FROM agent_artifacts").all() as {
      path: string;
      abs_path: string;
    }[];
    expect(arts[0]!.path).toBe("relative/path.md");
    expect(arts[0]!.abs_path).toBe(join(guestDataDir, "images", "artifact.png"));
    db.close();
  }, 30000);

  test("null/空路径列不被重写", () => {
    const { db, dataDir, guestDataDir } = createGuestDbWithPaths();
    rewritePathPrefixes(db, dataDir, guestDataDir, ["images", "uploads"]);
    const docs = db.query("SELECT repo_path FROM knowledge_docs").all() as {
      repo_path: string | null;
    }[];
    expect(docs[0]!.repo_path).toBeNull();
    db.close();
  }, 30000);

  test("skill_projects.path 前缀重写", () => {
    const { db, dataDir, guestDataDir } = createGuestDbWithPaths();
    rewritePathPrefixes(db, dataDir, guestDataDir, ["images", "uploads"]);
    const projs = db.query("SELECT path FROM skill_projects").all() as { path: string }[];
    expect(projs[0]!.path).toBe(join(guestDataDir, "uploads", "workspace"));
    db.close();
  }, 30000);

  test("rewritePathPrefixes 单独调用：只重写指定子目录", () => {
    const dataDir = getDataDir();
    const dbPath = join(dataDir, "test-rewrite.db");
    const db = new Database(dbPath, { create: true });
    db.exec(
      "CREATE TABLE documents (id integer PRIMARY KEY, path text NOT NULL, type text NOT NULL, size integer NOT NULL, images_dir text)",
    );
    db.exec("CREATE TABLE image_records (id integer PRIMARY KEY, image_path text)");
    const oldDataDir = dataDir;
    const guestDataDir = join(dataDir, "guest-data");
    db.prepare("INSERT INTO documents (path, type, size, images_dir) VALUES (?, ?, ?, ?)").run(
      join(oldDataDir, "images", "x.png"),
      "png",
      1,
      null,
    );
    db.prepare("INSERT INTO image_records (image_path) VALUES (?)").run(
      join(oldDataDir, "images", "y.png"),
    );
    const { rewritten, skipped } = rewritePathPrefixes(db, oldDataDir, guestDataDir, ["images"]);
    expect(rewritten).toBe(2);
    expect(skipped).toBe(0);
    const docs = db.query("SELECT path FROM documents").all() as { path: string }[];
    expect(docs[0]!.path).toBe(join(guestDataDir, "images", "x.png"));
    db.close();
  }, 30000);

  test("不匹配的子目录路径不被重写", () => {
    const { db, dataDir, guestDataDir } = createGuestDbWithPaths();
    rewritePathPrefixes(db, dataDir, guestDataDir, ["images"]);
    const docs = db.query("SELECT path FROM documents").all() as { path: string }[];
    expect(docs[0]!.path).toBe(join(dataDir, "uploads", "report.pdf"));
    db.close();
  }, 30000);
});
