NAME = "route_feedback_credit_planner"
CAPABILITY = "为体验路由器把历史路由结果与反馈信号转化为通道级信用画像，输出可解释的通道优先级、探索保留与降级顺序，避免仅按静态亲和度重复选择低收益通道。"
CONSUMER = "dual_model_gateway/experience_router.py"


def run(route_records: list[dict], candidate_channels: list[str], context: dict | None = None) -> dict:
    candidates = list(dict.fromkeys(candidate_channels or []))
    if not candidates:
        return {
            "ranking": [],
            "scores": {},
            "exploration": [],
            "demotion_order": [],
        }

    context_features = {}
    if isinstance(context, dict) and isinstance(context.get("task_features"), dict):
        context_features = context["task_features"]

    records = route_records if isinstance(route_records, list) else []
    matched_counts = {channel: 0 for channel in candidates}
    weighted_sums = {channel: 0.0 for channel in candidates}

    for record in records:
        if not isinstance(record, dict):
            continue
        channel = record.get("channel")
        if channel not in matched_counts:
            continue

        record_features = record.get("task_features")
        if context_features:
            if not isinstance(record_features, dict):
                continue
            if any(record_features.get(key) != value for key, value in context_features.items()):
                continue

        matched_counts[channel] += 1
        success = record.get("success")
        feedback = record.get("feedback")

        if isinstance(success, bool):
            outcome = 1.0 if success else 0.0
        elif isinstance(feedback, (int, float)) and not isinstance(feedback, bool):
            outcome = max(0.0, min(1.0, (float(feedback) + 1.0) / 2.0))
        else:
            outcome = 0.5

        if isinstance(feedback, (int, float)) and not isinstance(feedback, bool):
            feedback_value = float(feedback)
            if feedback_value < 0:
                outcome = min(outcome, 0.0)
            elif feedback_value > 0:
                outcome = max(outcome, 1.0 if success is not False else outcome)

        weighted_sums[channel] += outcome

    scores = {}
    for channel in candidates:
        count = matched_counts[channel]
        if count == 0:
            scores[channel] = 0.5
        else:
            scores[channel] = round(weighted_sums[channel] / count, 6)

    original_index = {channel: index for index, channel in enumerate(candidates)}

    def priority_key(channel):
        count = matched_counts[channel]
        score = scores[channel]
        evidence = 1 if count > 0 else 0
        return (-score, -evidence, -count, original_index[channel])

    ranking = sorted(candidates, key=priority_key)

    exploration = [
        channel for channel in candidates
        if matched_counts[channel] == 0 or 0.25 <= scores[channel] <= 0.75
    ]
    exploration.sort(key=lambda channel: (-scores[channel], original_index[channel]))

    demotion_order = sorted(
        candidates,
        key=lambda channel: (scores[channel], matched_counts[channel] > 0, original_index[channel]),
    )

    return {
        "ranking": ranking,
        "scores": {channel: round(scores[channel], 6) for channel in candidates},
        "exploration": exploration,
        "demotion_order": demotion_order,
    }
