"""
断句决策模型训练脚本

替代 simul-interpret.ts splitSentences() 的固定阈值：
- 逗号 ≥5 字符就断
- 超 80 字符在空格断

用逻辑回归学习：在某个标点后断 vs 不断
特征：
  1. punct_type: 标点类型 (0=逗号/顿号, 1=句号, 2=问号, 3=感叹号, 4=分号, 5=换行)
  2. chars_before: 标点前字符数 (归一化)
  3. is_conjunction_before: 标点前是否是转折/并列连接词
  4. is_connector_after: 标点后是否是连接词/代词开头
  5. current_length: 当前已累积片段长度 (归一化)
  6. has_unclosed_quote: 是否有未闭合引号
  7. has_unclosed_paren: 是否有未闭合括号
  8. chars_to_next_punct: 到下一个标点的距离 (归一化)
"""

import json
import re
import random
import os
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import cross_val_score, StratifiedKFold
import numpy as np

random.seed(42)

CONJUNCTIONS_BEFORE = {
    "和", "与", "及", "或", "但", "而", "且", "则", "故", "然", "虽",
    "即使", "虽然", "但是", "然而", "而且", "并且", "因此", "所以",
    "因为", "由于", "尽管", "哪怕", "只是", "可是", "不过", "由此",
}

CONNECTORS_AFTER = {
    "但", "而", "且", "则", "所以", "因此", "然后", "接着", "不过",
    "但是", "然而", "而且", "并且", "所以", "于是", "从而", "进而",
    "我", "你", "他", "她", "它", "这", "那", "哪", "其", "此",
    "如果", "假如", "只要", "只有", "无论", "不管", "既然", "即使",
}

SENTENCE_END_CHARS = set("。！？!?；;\n")
PAUSE_CHARS = set("，、,")
ALL_PUNCT = SENTENCE_END_CHARS | PAUSE_CHARS

PUNCT_TYPE_MAP = {
    "，": 0, ",": 0, "、": 0,
    "。": 1, ".": 1,
    "？": 2, "?": 2,
    "！": 3, "!": 3,
    "；": 4, ";": 4,
    "\n": 5,
}


def extract_word_before(text, pos):
    """提取 pos 位置前紧邻的中文词（2-4字）"""
    for length in range(4, 0, -1):
        if pos - length >= 0:
            word = text[pos - length:pos]
            if all('\u4e00' <= c <= '\u9fff' for c in word):
                return word
    return ""


def extract_word_after(text, pos):
    """提取 pos 位置后紧邻的中文词（2-4字）"""
    for length in range(4, 0, -1):
        if pos + 1 + length <= len(text):
            word = text[pos + 1:pos + 1 + length]
            if all('\u4e00' <= c <= '\u9fff' for c in word):
                return word
    return ""


def starts_with_connector(text, pos):
    """检查 pos+1 开始的文本是否以任何连接词/代词开头"""
    suffix = text[pos + 1:]
    for conn in CONNECTORS_AFTER:
        if suffix.startswith(conn):
            return True
    return False


def ends_with_conjunction(text, pos):
    """检查 pos 位置前是否以任何连接词结尾"""
    for conj in CONJUNCTIONS_BEFORE:
        if pos >= len(conj) and text[pos - len(conj):pos] == conj:
            return True
    return False


def has_unclosed_quote(text, pos):
    """检查到 pos 为止是否有未闭合的引号"""
    open_count = 0
    for i in range(pos + 1):
        c = text[i]
        if c in '"「『':
            open_count += 1
        elif c in '"」』':
            open_count -= 1
    return open_count > 0


def has_unclosed_paren(text, pos):
    """检查到 pos 为止是否有未闭合的括号"""
    open_count = 0
    for i in range(pos + 1):
        c = text[i]
        if c in '（(【[':
            open_count += 1
        elif c in '）)】]':
            open_count -= 1
    return open_count > 0


def distance_to_next_punct(text, pos):
    """从 pos+1 到下一个标点的距离"""
    for i in range(pos + 1, len(text)):
        if text[i] in ALL_PUNCT:
            return i - pos - 1
    return len(text) - pos - 1


def extract_features(text, pos, current_length):
    """提取一个标点位置的特征向量"""
    punct = text[pos]
    punct_type = PUNCT_TYPE_MAP.get(punct, 0)

    chars_before = min(pos, 80) / 80.0

    word_before = extract_word_before(text, pos)
    is_conj_before = 1.0 if ends_with_conjunction(text, pos) else 0.0

    is_conn_after = 1.0 if starts_with_connector(text, pos) else 0.0

    cur_len = min(current_length, 100) / 100.0

    unclosed_quote = 1.0 if has_unclosed_quote(text, pos) else 0.0
    unclosed_paren = 1.0 if has_unclosed_paren(text, pos) else 0.0

    dist_next = distance_to_next_punct(text, pos)
    dist_next_norm = min(dist_next, 50) / 50.0

    return [
        punct_type / 5.0,
        chars_before,
        is_conj_before,
        is_conn_after,
        cur_len,
        unclosed_quote,
        unclosed_paren,
        dist_next_norm,
    ]


def should_split_label(text, pos, current_length):
    """根据规则生成标签：1=断, 0=不断"""
    punct = text[pos]
    punct_type = PUNCT_TYPE_MAP.get(punct, 0)

    if has_unclosed_quote(text, pos) or has_unclosed_paren(text, pos):
        return 0

    if punct_type >= 1:
        return 1

    word_before = extract_word_before(text, pos)
    if ends_with_conjunction(text, pos):
        return 0

    if starts_with_connector(text, pos):
        if current_length < 20:
            return 0

    if current_length < 5:
        return 0

    if pos < 3:
        return 0

    dist_next = distance_to_next_punct(text, pos)
    if dist_next <= 2 and current_length < 30:
        return 0

    if current_length >= 40:
        return 1

    return 1


SAMPLE_TEXTS = [
    "今天天气很好，但是明天会下雨。",
    "请问您需要什么帮助？我可以为您推荐几种方案。",
    "好的，请问您还有其他问题吗？",
    "这个方案有以下几个优点：第一，成本低；第二，效率高；第三，易于维护。",
    "虽然这个方案有一些缺点，但是总体来说是可行的。",
    "我们计划在下个月发布新版本，届时会包含以下几个新功能。",
    "请注意，这个接口即将废弃，建议您尽快迁移到新版本。",
    "根据测试结果，系统在高并发下表现稳定，平均响应时间为200毫秒。",
    "如果您有任何疑问，可以随时联系我们的客服团队，他们会为您提供帮助。",
    "今天的会议讨论了三个议题，分别是项目进度、预算分配和人员安排。",
    "这项技术的核心思想是利用机器学习来优化传统规则系统，从而提高准确率。",
    "我们需要在性能和成本之间找到平衡点，不能只追求一方面而忽视另一方面。",
    "用户反馈显示，新界面的操作更加流畅，但是部分功能的位置不太直观。",
    "系统会在每天凌晨三点自动备份数据，所以您不需要手动操作。",
    "这个问题的根因是内存泄漏，因此我们需要修复相关的资源管理逻辑。",
    "虽然时间紧迫，但是我们仍然需要保证代码质量，不能为了赶进度而牺牲测试。",
    "根据文档说明，这个参数是可选的，如果不设置则使用默认值。",
    "好的，我现在就用中文回答您的问题。",
    "测试已经全部通过了，可以合并到主分支。",
    "这个功能分为三个阶段，第一阶段是数据收集，第二阶段是模型训练，第三阶段是部署上线。",
    "请注意，这个操作不可逆，所以在执行之前请务必确认。",
    "如果网络连接正常，整个流程通常需要五到十分钟。",
    "我们建议使用最新版本，因为它修复了几个重要的安全漏洞。",
    "今天的报告到此结束，感谢大家的参与，下次会议定在下周三同一时间。",
    "这个问题可以分为两种情况来讨论，一种是单机模式，另一种是集群模式。",
    "虽然这个方案在理论上可行，但是在实际应用中可能会遇到一些挑战。",
    "系统检测到异常流量，已自动触发防护机制，您的数据安全不受影响。",
    "根据用户的使用习惯，我们优化了界面的布局，让常用功能更容易找到。",
    "这个模块负责处理所有的网络请求，包括连接管理、数据传输和错误处理。",
    "好的，我理解您的需求了，让我来为您详细说明一下具体的实现方案。",
    "测试结果显示，优化后的版本在速度上提升了百分之三十，同时内存占用减少了百分之二十。",
    "我们需要考虑多种因素，比如性能、成本、可维护性和团队的技术栈。",
    "如果一切顺利的话，项目将在本季度末完成，届时会进行全面的验收测试。",
    "请注意，这个配置项只对高级用户开放，普通用户不需要也不应该修改它。",
    "虽然这个方法看起来有些复杂，但是它的效率比传统方法高出好几倍。",
    "今天的讨论非常有价值，我们达成了几个重要的共识，下一步就是落实到具体的执行计划。",
    "系统支持多种语言，包括中文、英文、日文和韩文，您可以根据需要选择。",
    "根据日志分析，问题出现在凌晨两点左右，当时正好有一批定时任务在执行。",
    "好的，那我们就先讨论第一个议题，等这个讨论完了再进入下一个。",
    "如果遇到任何问题，可以查阅文档，也可以联系技术支持，我们会尽快回复。",
    "这个功能还在实验阶段，所以可能会有一些不稳定的情况，建议先在测试环境验证。",
    "我们需要在下周之前完成所有的代码审查，这样才能保证发布进度不受影响。",
    "虽然预算有限，但是这个项目的重要性不言而喻，我们应该优先保障资源供给。",
    "根据最新的用户调研，大家最关心的三个问题分别是速度、稳定性和易用性。",
    "好的，我已经把修改提交了，请您查看一下有没有什么问题。",
    "测试环境已经搭建好了，您可以开始验证了，如果需要帮助请随时告诉我。",
    "系统会在检测到异常时自动告警，同时会尝试自动恢复，以减少人工介入。",
    "我们计划引入一些新的工具来提升开发效率，比如自动化测试和持续集成。",
    "如果数据量很大，建议先做采样处理，否则查询可能会超时。",
    "这个接口的调用频率限制是每秒一百次，如果超过这个限制会返回错误。",
    "请注意，修改这个参数可能会影响系统的稳定性，建议在测试环境先验证。",
    "好的，我这就去处理，预计在一个小时内完成，完成后会通知您。",
    "虽然这个方案不是最优的，但是在当前条件下已经是最合理的选择了。",
    "根据规范要求，所有的接口都必须有完善的文档说明，这样其他团队才能正确使用。",
    "我们需要定期检查系统的健康状态，及时发现潜在的问题，防患于未然。",
    "如果用户没有指定语言，系统会根据浏览器设置自动检测，通常都能正确识别。",
    "好的，今天的培训就到这里，大家如果有问题可以留下来单独交流。",
    "测试已经覆盖了所有的主要场景，包括正常流程、异常处理和边界条件。",
    "虽然这个库的功能很丰富，但是我们只需要其中的一小部分，不必全部引入。",
    "根据团队的反馈，新的工作流程大大提高了协作效率，减少了沟通成本。",
    "我们需要在保证质量的前提下尽快发布，所以每个环节都要严格把控。",
    "如果一切正常，您应该能看到一个绿色的对勾，表示操作已成功完成。",
    "好的，我把详细的步骤整理好了，稍后发给您，您可以按照步骤操作。",
    "系统支持自动备份和手动备份两种方式，建议两者结合使用以确保数据安全。",
    "虽然这个错误不常见，但是一旦出现影响很大，所以我们必须处理好。",
    "根据监控数据，系统的平均可用率达到了百分之九十九点九，符合预期。",
    "我们需要在代码提交前运行所有的测试，确保不会引入新的问题。",
    "如果您是第一次使用，建议先阅读快速入门文档，它会引导您完成基本配置。",
    "好的，问题已经定位到了，是缓存没有及时刷新导致的，我现在就修复。",
    "虽然时间比较紧，但是关键的测试不能省，否则上线后出问题代价更大。",
    "根据实际使用情况，我们调整了默认参数，新用户不需要任何配置就能获得不错的体验。",
    "我们需要同时考虑当前的需求和未来的扩展性，不能只顾眼前。",
    "如果文件太大，系统会自动分片上传，您不需要手动处理。",
    "好的，我已经确认了所有细节，可以开始开发了，预计本周内完成。",
    "虽然这个方案需要一些额外的开发工作，但是长远来看是值得的。",
    "根据安全规范，密码必须包含大小写字母和数字，长度不能少于十二位。",
    "我们需要在性能监控和问题排查之间找到平衡，过多的日志也会影响性能。",
    "如果您的网络环境比较特殊，可以联系管理员进行手动配置。",
    "好的，那我们先休息十分钟，等一下继续讨论剩下的议题。",
    "虽然这个功能不是核心需求，但是很多用户都在用，我们不能随便移除。",
    "根据计划，第一阶段在本周完成，第二阶段在下周完成，第三阶段在月底完成。",
    "我们需要确保数据的一致性，所以在修改之前要先加锁，修改完再释放。",
    "如果您在使用过程中遇到任何异常，可以查看日志文件，里面有详细的错误信息。",
    "好的，我已经把问题记录下来了，开发团队会尽快排查并给出解决方案。",
    "虽然这个做法看起来有些保守，但是在生产环境中安全永远是第一位的。",
    "根据用户反馈和数据分析，我们决定优先优化登录流程，因为这是用户的第一接触点。",
    "我们需要在开发效率和运行效率之间做权衡，有时候适度的重复代码是可以接受的。",
    "如果一切顺利，新版本将在今天下午发布，发布后会有简短的公告说明。",
    "好的，我这就安排人去处理，预计今天内就能解决，请您放心。",
    "虽然这个技术栈不是最流行的，但是我们的团队对它最熟悉，开发效率最高。",
    "根据规范，每个函数的行数不应超过五十行，如果超过建议拆分。",
    "我们需要在自动化和人工审核之间找到合适的比例，完全依赖自动化是有风险的。",
    "如果您不确定某个操作的影响，可以先在测试环境试一下，确认没问题再在生产执行。",
    "好的，会议纪要我已经整理好了，会后在群里发给大家，请各位查收。",
    "虽然这次升级改动很大，但是兼容性测试已经通过，应该不会影响现有功能。",
    "根据当前的进度，我们有可能提前完成，但是不能掉以轻心，要继续保持质量。",
    "我们需要在满足需求的同时控制好复杂度，过度设计和不充分设计都是要避免的。",
    "如果您的项目比较特殊，可以自定义配置，系统提供了灵活的选项。",
]


def generate_samples():
    """从样例文本生成训练样本"""
    samples = []
    for text in SAMPLE_TEXTS:
        last_split = 0
        for i, ch in enumerate(text):
            if ch in ALL_PUNCT:
                current_length = i - last_split
                features = extract_features(text, i, current_length)
                label = should_split_label(text, i, current_length)
                samples.append((features, label, ch, text[:i + 1]))
                if label == 1:
                    last_split = i + 1

    return samples


def generate_synthetic_samples():
    """生成合成样本以增加多样性"""
    samples = []

    fragments = [
        "好的", "是的", "不对", "可以", "不行", "当然", "确实",
        "请注意", "根据测试", "结果显示", "系统检测", "用户反馈",
        "虽然如此", "但是", "而且", "因此", "所以", "然后",
        "我们建议", "需要注意的是", "根据规范", "如果一切正常",
        "这个方案", "该功能", "此项配置", "本次更新", "以上内容",
    ]

    connectors = ["但是", "而且", "因此", "所以", "然后", "不过", "然而", "从而"]

    for _ in range(500):
        n_frags = random.randint(2, 6)
        parts = []
        for j in range(n_frags):
            frag = random.choice(fragments)
            if j > 0 and random.random() < 0.3:
                frag = random.choice(connectors) + frag
            parts.append(frag)

        text = "，".join(parts) + "。"

        last_split = 0
        for i, ch in enumerate(text):
            if ch in ALL_PUNCT:
                current_length = i - last_split
                features = extract_features(text, i, current_length)
                label = should_split_label(text, i, current_length)
                samples.append((features, label, ch, text[:i + 1]))
                if label == 1:
                    last_split = i + 1

    return samples


def main():
    print("=" * 60)
    print("断句决策模型训练")
    print("=" * 60)

    samples = generate_samples()
    synthetic = generate_synthetic_samples()
    all_samples = samples + synthetic

    print(f"\n训练样本：{len(samples)} 个真实 + {len(synthetic)} 个合成 = {len(all_samples)} 个")

    X = np.array([s[0] for s in all_samples])
    y = np.array([s[1] for s in all_samples])

    print(f"正样本（断）: {y.sum()} ({y.mean()*100:.1f}%)")
    print(f"负样本（不断）: {len(y) - y.sum()} ({(1-y.mean())*100:.1f}%)")

    feature_names = [
        "punct_type", "chars_before", "is_conj_before",
        "is_conn_after", "current_length", "unclosed_quote",
        "unclosed_paren", "dist_to_next_punct",
    ]

    model = LogisticRegression(
        max_iter=2000,
        C=1.0,
        solver="lbfgs",
        random_state=42,
    )
    model.fit(X, y)

    train_acc = model.score(X, y)
    print(f"\n训练准确率: {train_acc*100:.2f}%")

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    cv_scores = cross_val_score(model, X, y, cv=cv, scoring="accuracy")
    print(f"5折交叉验证: {cv_scores.mean()*100:.2f}% ± {cv_scores.std()*100:.2f}%")

    cv_f1 = cross_val_score(model, X, y, cv=cv, scoring="f1")
    print(f"F1: {cv_f1.mean()*100:.2f}% ± {cv_f1.std()*100:.2f}%")

    print("\n特征权重:")
    for name, coef in zip(feature_names, model.coef_[0]):
        print(f"  {name:25s} {coef:+.4f}")
    print(f"  {'bias':25s} {model.intercept_[0]:+.4f}")

    print("\n典型样本验证:")
    test_cases = [
        ("今天天气很好，但是明天会下雨。", "逗号在'好'后，前是'好'不是连接词，后是'但是'→不断"),
        ("好的，请问您还有其他问题吗？", "逗号在'的'后，后是'请问'→不断"),
        ("测试已经全部通过了，可以合并到主分支。", "逗号在'了'后，后不是连接词→断"),
        ("好的，我现在就用中文回答您的问题。", "逗号在'的'后，后是'我'→不断"),
        ("这个问题可以分为两种情况，一种是单机模式，另一种是集群模式。", "第一个逗号后是'一种'→断"),
    ]
    for text, desc in test_cases:
        last_split = 0
        for i, ch in enumerate(text):
            if ch in ALL_PUNCT:
                current_length = i - last_split
                feats = extract_features(text, i, current_length)
                pred = model.predict([feats])[0]
                prob = model.predict_proba([feats])[0][1]
                actual = should_split_label(text, i, current_length)
                mark = "✓" if pred == actual else "✗"
                print(f"  {mark} '{ch}' at {i} (len={current_length}): pred={pred} prob={prob:.3f} actual={actual} — {desc}")
                if pred == 1:
                    last_split = i + 1
                break

    output = {
        "featureNames": feature_names,
        "weights": model.coef_[0].tolist(),
        "bias": model.intercept_[0].tolist(),
        "metrics": {
            "trainAccuracy": train_acc,
            "cvAccuracy": cv_scores.mean(),
            "cvStd": cv_scores.std(),
            "cvF1": cv_f1.mean(),
            "nSamples": len(all_samples),
            "nPositive": int(y.sum()),
            "nNegative": int(len(y) - y.sum()),
        },
    }

    out_path = os.path.join(os.path.dirname(__file__), "split_model.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"\n模型已保存到 {out_path}")


if __name__ == "__main__":
    main()