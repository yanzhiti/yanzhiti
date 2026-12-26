"""
BM25 检索策略选择模型 — 逻辑回归（8特征→3类，softmax）

替代 kb-index.ts:26-29 的固定 BM25 参数：
  BM25_K1 = 1.5, BM25_B = 0.75, HEADING_WEIGHT = 1.5

3种策略：
  0: 标准（k1=1.5, b=0.75, hw=1.5）— 中等长度查询
  1: 关键词优先（k1=2.0, b=0.5, hw=2.0）— 短查询，提高词频饱和度和标题权重
  2: 长文档优先（k1=1.2, b=0.9, hw=1.0）— 长查询，降低词频饱和度，提高长度归一化
"""

import json
import re
import random
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import cross_val_score, StratifiedKFold

random.seed(42)
np.random.seed(42)


def extract_features(query: str) -> list:
    q = query.strip()
    has_chinese = bool(re.search(r"[\u4e00-\u9fff]", q))
    if has_chinese:
        cn_chars = len(re.findall(r"[\u4e00-\u9fff]", q))
        en_words = re.findall(r"[A-Za-z0-9]+", q)
        word_count = cn_chars + len(en_words)
        avg_word_len = 2.0
    else:
        words = re.findall(r"\S+", q)
        word_count = len(words)
        avg_word_len = np.mean([len(w) for w in words]) if words else 0
    has_question = 1.0 if "?" in q or "？" in q else 0.0
    if has_chinese:
        short_ratio = 1.0 if word_count <= 4 else 0.0
    else:
        words = re.findall(r"\S+", q)
        short_words = sum(1 for w in words if len(w) <= 2)
        short_ratio = short_words / len(words) if words else 0
    has_quotes = 1.0 if '"' in q or '"' in q or '"' in q or "'" in q else 0.0
    if has_chinese:
        unique_chars = len(set(re.findall(r"[\u4e00-\u9fff]", q)))
        unique_ratio = unique_chars / word_count if word_count > 0 else 1.0
    else:
        words = re.findall(r"\S+", q)
        unique_ratio = len(set(words)) / len(words) if words else 1.0
    return [
        min(len(q), 200) / 200.0,
        min(word_count, 30) / 30.0,
        1.0 if has_chinese else 0.0,
        min(avg_word_len, 10) / 10.0,
        has_question,
        short_ratio,
        has_quotes,
        unique_ratio,
    ]


def expert_label(query: str) -> int:
    q = query.strip()
    has_chinese = bool(re.search(r"[\u4e00-\u9fff]", q))
    if has_chinese:
        cn_chars = len(re.findall(r"[\u4e00-\u9fff]", q))
        en_words = re.findall(r"[A-Za-z0-9]+", q)
        wc = cn_chars + len(en_words)
    else:
        words = re.findall(r"\S+", q)
        wc = len(words)

    if wc <= 4:
        return 1
    if wc >= 15:
        return 2
    if len(q) <= 10:
        return 1
    if len(q) >= 60 and has_chinese:
        return 2
    if len(q) >= 80:
        return 2
    if "?" in q or "？" in q:
        if wc >= 8:
            return 2
    if not has_chinese and re.match(r"^[A-Za-z0-9_\-.]+$", q):
        return 1
    return 0


SHORT_QUERIES = [
    "退款", "部署", "bun", "npm", "API", "OCR", "bug", "崩溃",
    "install", "config", "login", "auth", "404", "timeout", "OOM",
    "内存", "性能", "测试", "文档", "帮助",
    "退款政策", "部署流程", "bun build", "npm install", "API key",
    "OCR 识别", "bug 修复", "内存泄漏", "性能优化", "测试覆盖",
    "如何退款", "怎么部署", "what is bun", "how to install",
    "退款 退货", "部署 失败", "bun run", "npm run",
]

MEDIUM_QUERIES = [
    "退款政策是什么", "如何部署到生产环境", "bun build 和 npm build 区别",
    "npm install 失败怎么办", "API key 在哪里配置", "OCR 识别准确率太低",
    "bug 修复后需要重新部署吗", "内存泄漏怎么排查", "性能优化有哪些方法",
    "测试覆盖率怎么提高", "文档在哪里可以找到", "帮助我理解这个系统",
    "退款流程需要多长时间", "部署时遇到端口占用", "bun 和 node 的区别",
    "如何配置代理服务器", "模型下载失败怎么办", "知识库怎么创建",
    "Agent 工具怎么使用", "语音识别支持哪些语言",
    "What is the refund policy", "How to deploy to production",
    "bun build vs npm build differences", "npm install failed what to do",
    "API key configuration location", "OCR accuracy too low how to fix",
]

LONG_QUERIES = [
    "退款政策是什么，需要多长时间才能到账，有哪些条件限制",
    "如何部署到生产环境，需要配置哪些环境变量，有哪些注意事项",
    "bun build 和 npm build 的区别是什么，在什么情况下应该用 bun",
    "npm install 失败了怎么办，提示权限不足，我已经试过 sudo 但还是不行",
    "API key 在哪里配置，我找了半天没找到，文档里也没有说明",
    "OCR 识别准确率太低了，有什么方法可以提高，比如预处理或者换模型",
    "bug 修复后需要重新部署吗，还是说热更新就可以了，如果不行怎么回滚",
    "内存泄漏怎么排查，有没有什么工具可以帮忙定位是哪段代码的问题",
    "性能优化有哪些方法，我的接口响应时间太长，数据库查询也慢",
    "测试覆盖率怎么提高，现在的覆盖率只有 30%，哪些部分应该优先覆盖",
    "What is the refund policy and how long does it take to process",
    "How to deploy to production environment with all the required env vars",
    "bun build vs npm build what are the differences and when to use bun",
    "npm install failed with permission denied even with sudo what should I do",
    "The OCR recognition accuracy is too low what methods can improve it",
    "After fixing a bug do I need to redeploy or is hot reload sufficient",
    "How to troubleshoot memory leaks are there tools to help identify the issue",
    "What are the performance optimization methods for slow API responses",
    "How to improve test coverage from 30 percent which parts to prioritize",
    "知识库检索时有时候找不到相关文档，即使我知道里面确实有相关内容，怎么调优",
]

QUERIES_WITH_QUOTES = [
    '"退款政策"', '"bun build"', '"npm install"',
    '搜索 "内存泄漏" 的文档', '查找 "性能优化" 相关内容',
    '搜索 "部署流程" 和 "环境变量"',
]

QUESTION_QUERIES = [
    "退款？", "怎么部署？", "bun 是什么？", "为什么 npm install 失败？",
    "如何提高 OCR 准确率？", "内存泄漏怎么排查？",
    "性能优化有哪些方法？", "测试覆盖率怎么提高？",
    "知识库怎么创建？", "Agent 工具怎么使用？",
]


def generate_dataset():
    X, y, texts = [], [], []

    for q in SHORT_QUERIES:
        for variant in [q, q.upper(), q + " ?", q + " ？"]:
            X.append(extract_features(variant))
            y.append(expert_label(variant))
            texts.append(variant)

    for q in MEDIUM_QUERIES:
        for variant in [q, q + "？", q + "?"]:
            X.append(extract_features(variant))
            y.append(expert_label(variant))
            texts.append(variant)

    for q in LONG_QUERIES:
        X.append(extract_features(q))
        y.append(expert_label(q))
        texts.append(q)

    for q in QUERIES_WITH_QUOTES:
        X.append(extract_features(q))
        y.append(expert_label(q))
        texts.append(q)

    for q in QUESTION_QUERIES:
        X.append(extract_features(q))
        y.append(expert_label(q))
        texts.append(q)

    random_words = [
        "系统", "配置", "错误", "日志", "网络", "安全", "数据", "模型",
        "server", "config", "error", "log", "network", "security", "data", "model",
        "部署", "测试", "优化", "调试", "监控", "备份", "恢复", "迁移",
        "deploy", "test", "optimize", "debug", "monitor", "backup", "restore", "migrate",
    ]
    for _ in range(200):
        wc = random.randint(1, 15)
        words = random.sample(random_words, min(wc, len(random_words)))
        q = " ".join(words)
        X.append(extract_features(q))
        y.append(expert_label(q))
        texts.append(q)

    for _ in range(100):
        wc = random.randint(1, 3)
        words = random.sample(random_words, min(wc, len(random_words)))
        q = " ".join(words)
        X.append(extract_features(q))
        y.append(expert_label(q))
        texts.append(q)

    for _ in range(100):
        wc = random.randint(10, 20)
        words = [random.choice(random_words) for _ in range(wc)]
        q = " ".join(words)
        X.append(extract_features(q))
        y.append(expert_label(q))
        texts.append(q)

    return np.array(X), np.array(y), texts


def main():
    X, y, texts = generate_dataset()

    print(f"数据集: {len(X)} 样本, {X.shape[1]} 特征")
    for cls in range(3):
        count = sum(y == cls)
        print(f"  类{cls}: {count} ({count / len(y) * 100:.1f}%)")

    model = LogisticRegression(
        C=1.0, max_iter=2000, solver="lbfgs", random_state=42
    )
    model.fit(X, y)

    train_acc = model.score(X, y)
    print(f"\n训练集准确率: {train_acc * 100:.2f}%")

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    cv_scores = cross_val_score(model, X, y, cv=cv, scoring="accuracy")
    print(f"5折CV准确率: {cv_scores.mean() * 100:.2f}% ± {cv_scores.std() * 100:.2f}%")

    print("\n特征权重:")
    feat_names = [
        "query_len", "word_count", "has_chinese", "avg_word_len",
        "has_question", "short_ratio", "has_quotes", "unique_ratio",
    ]
    for i, name in enumerate(feat_names):
        vals = [model.coef_[c][i] for c in range(3)]
        print(f"  {name:15s}: {vals}")

    key_cases = [
        ("退款", 1, "单关键词"),
        ("bun", 1, "单英文关键词"),
        ("退款政策", 1, "双关键词"),
        ("如何退款", 1, "短问句"),
        ("退款政策是什么", 0, "中等查询"),
        ("bun build 和 npm build 区别", 0, "中等英文"),
        ("退款政策是什么需要多长时间才能到账", 2, "长查询"),
        ("How to deploy to production with all env vars configured", 2, "长英文"),
        ("OCR 识别准确率太低了有什么方法可以提高", 2, "长技术查询"),
        ("?", 1, "极短"),
        ("部署 失败 端口 占用", 1, "多关键词"),
        ("知识库检索时找不到相关文档怎么调优", 2, "长问题"),
        ("API key", 1, "双词技术"),
        ("what is bun", 1, "短英文问句"),
        ("性能优化有哪些方法我的接口响应时间太长数据库查询也慢", 2, "长描述"),
    ]
    print("\n关键用例验证:")
    correct = 0
    for text, expected, desc in key_cases:
        feats = extract_features(text)
        pred = model.predict([feats])[0]
        probs = model.predict_proba([feats])[0]
        ok = "✓" if pred == expected else "✗"
        if pred == expected:
            correct += 1
        print(f"  {ok} [{probs[pred]:.3f}] {desc}: '{text[:40]}' → {pred} (期望 {expected})")
    print(f"  {correct}/{len(key_cases)} 正确")

    output = {
        "weights": model.coef_.tolist(),
        "bias": model.intercept_.tolist(),
        "feature_names": feat_names,
        "classes": [0, 1, 2],
        "class_names": ["standard", "keyword优先", "长文档优先"],
        "params": {
            "0": {"k1": 1.5, "b": 0.75, "hw": 1.5},
            "1": {"k1": 2.0, "b": 0.5, "hw": 2.0},
            "2": {"k1": 1.2, "b": 0.9, "hw": 1.0},
        },
        "train_accuracy": train_acc,
        "cv_accuracy": cv_scores.mean(),
        "cv_std": cv_scores.std(),
        "n_samples": len(X),
        "n_features": X.shape[1],
    }
    with open("bm25_strategy_model.json", "w") as f:
        json.dump(output, f, indent=2)
    print(f"\n模型已保存到 bm25_strategy_model.json")


if __name__ == "__main__":
    main()