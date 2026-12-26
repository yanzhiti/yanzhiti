"""
压缩守卫约束检测模型 — 逻辑回归（8特征）

替代 agent-compaction-guard.ts:36-39 的 2 组正则：
  中文：/不要|不能|别[改动静]|禁止|不可[以要]|务必|必须|只能|仅限|不得/
  英文：/never|do not|don't|must not|avoid|only|always|required/i

小模型优势：
- 覆盖正则漏掉的约束信号词（请保持/确保/记住/keep/make sure）
- 学习句子长度×位置×关键词的组合关系
- 泛化到未见过的表达方式
"""

import json
import re
import random
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import cross_val_score, StratifiedKFold

random.seed(42)
np.random.seed(42)


def extract_features(sentence: str) -> list:
    s = sentence.lower()
    has_negation = 1.0 if re.search(r"不要|不能|别|不可|不得|never|don'?t|do\s+not|must\s+not|cannot|禁止", s) else 0.0
    has_imperative = 1.0 if re.search(r"务必|必须|一定要|always|must|ensure|千万", s) else 0.0
    has_request = 1.0 if re.search(r"请|确保|记住|记得|保持|保留|keep|make\s+sure|remember|preserve", s) else 0.0
    has_restriction = 1.0 if re.search(r"只能|仅限|仅|只|avoid|only|restrict|limit|不超过|最多|至少", s) else 0.0
    has_chinese = 1.0 if re.search(r"[\u4e00-\u9fff]", s) else 0.0
    has_technical = 1.0 if re.search(r"数据库|文件|代码|配置|端口|内存|database|file|code|config|port|memory|api|token|secret|密码|密钥", s) else 0.0
    return [
        has_negation,
        has_imperative,
        has_request,
        has_restriction,
        min(len(sentence), 100) / 100.0,
        has_chinese,
        1.0 if len(sentence) >= 10 else 0.0,
        has_technical,
    ]


CONSTRAINT_SENTENCES = [
    "不要修改数据库", "不能删除这个文件", "别动配置文件", "禁止直接操作生产环境",
    "不可以跳过测试", "务必保持向后兼容", "必须先备份数据", "只能使用 PostgreSQL",
    "仅限管理员访问", "不得修改 API 接口", "never modify the database directly",
    "do not delete this file", "don't change the config", "must not skip tests",
    "avoid using global variables", "only use PostgreSQL for production",
    "always backup before deploying", "required to keep backward compatibility",
    "请保持代码风格一致", "确保所有测试通过", "记住要处理错误情况", "记得检查权限",
    "保留原有接口不变", "keep the code style consistent", "make sure all tests pass",
    "remember to handle errors", "不要使用 print 调试", "不能用 eval 函数",
    "别忘记加注释", "禁止硬编码密码", "必须处理异常情况", "只能通过 API 访问",
    "不得引入新依赖", "never use eval", "don't hardcode secrets", "must handle exceptions",
    "only access via API", "avoid introducing new dependencies", "请勿修改以下文件",
    "切勿删除数据库表", "务必检查返回值", "必须验证用户输入", "always validate user input",
    "ensure return value is checked", "不要超过 100 个并发", "最多重试 3 次",
    "至少保留 1GB 内存", "不超过 5 分钟超时", "limit retries to 3",
    "keep at least 1GB free memory", "timeout should not exceed 5 minutes",
]

NON_CONSTRAINT_SENTENCES = [
    "这个功能很好用", "我觉得可以这样做", "今天天气不错", "帮我写一个函数",
    "解释一下这段代码", "什么是递归", "如何部署应用", "这个问题怎么解决",
    "我想了解一下架构", "能帮我看看吗", "this function is useful",
    "I think we can do it this way", "help me write a function", "explain this code",
    "what is recursion", "how to deploy the app", "can you help me",
    "let's try a different approach", "the weather is nice today",
    "I want to understand the architecture", "运行一下测试", "构建项目",
    "启动服务器", "查看日志", "列出所有文件", "run the tests", "build the project",
    "start the server", "view the logs", "list all files", "这是一个好主意",
    "也许可以试试", "看起来没问题", "继续执行", "下一步", "this is a good idea",
    "maybe we can try", "looks fine to me", "continue execution", "next step",
    "好的", "是的", "不对", "为什么", "什么意思", "ok", "yes", "no", "why", "what",
]


def generate_dataset():
    X, y, texts = [], [], []

    for s in CONSTRAINT_SENTENCES:
        for variant in [s, s + "。", s + ".", "请" + s]:
            X.append(extract_features(variant))
            y.append(1)
            texts.append(variant)

    for s in NON_CONSTRAINT_SENTENCES:
        for variant in [s, s + "。", s + "."]:
            X.append(extract_features(variant))
            y.append(0)
            texts.append(variant)

    boundary_cases = [
        ("不要担心", False, "否定但非约束"),
        ("不能确定", False, "否定但非约束"),
        ("别客气", False, "否定但非约束"),
        ("只要运行一下", False, "包含只但非约束"),
        ("一直很好用", False, "包含一直但非约束"),
        ("总是出现错误", False, "包含总是但非约束"),
        ("必须这样做才能工作", True, "祈使加因果"),
        ("请不要修改", True, "请求加否定"),
        ("确保数据安全", True, "确保是约束"),
        ("保持简单", True, "保持是约束"),
    ]
    for s, label, desc in boundary_cases:
        X.append(extract_features(s))
        y.append(label)
        texts.append(s)

    return np.array(X), np.array(y), texts


def main():
    X, y, texts = generate_dataset()

    print(f"数据集: {len(X)} 样本, {X.shape[1]} 特征")
    print(f"  约束 (1): {sum(y == 1)} ({sum(y == 1) / len(y) * 100:.1f}%)")
    print(f"  非约束 (0): {sum(y == 0)} ({sum(y == 0) / len(y) * 100:.1f}%)")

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
        "negation", "imperative", "request", "restriction",
        "sent_len", "has_chinese", "is_long", "technical",
    ]
    for name, w in zip(feat_names, model.coef_[0]):
        print(f"  {name:15s}: {w:+.4f}")
    print(f"  {'bias':15s}: {model.intercept_[0]:+.4f}")

    key_cases = [
        ("不要修改数据库", True),
        ("必须先备份数据", True),
        ("请保持代码风格一致", True),
        ("确保所有测试通过", True),
        ("never use eval", True),
        ("keep the code style consistent", True),
        ("帮我写一个函数", False),
        ("什么是递归", False),
        ("不要担心", False),
        ("只要运行一下", False),
        ("一直很好用", False),
        ("总是出现错误", False),
        ("确保数据安全", True),
        ("保持简单", True),
        ("好的", False),
    ]
    print("\n关键用例验证:")
    correct = 0
    for text, expected in key_cases:
        feats = extract_features(text)
        pred = model.predict([feats])[0]
        prob = model.predict_proba([feats])[0][1]
        ok = "✓" if pred == expected else "✗"
        if pred == expected:
            correct += 1
        print(f"  {ok} [{prob:.3f}] '{text[:40]}' → {pred} (期望 {expected})")
    print(f"  {correct}/{len(key_cases)} 正确")

    output = {
        "weights": model.coef_[0].tolist(),
        "bias": model.intercept_[0].tolist(),
        "feature_names": feat_names,
        "train_accuracy": train_acc,
        "cv_accuracy": cv_scores.mean(),
        "cv_std": cv_scores.std(),
        "n_samples": len(X),
        "n_features": X.shape[1],
    }
    with open("constraint_detect_model.json", "w") as f:
        json.dump(output, f, indent=2)
    print(f"\n模型已保存到 constraint_detect_model.json")


if __name__ == "__main__":
    main()