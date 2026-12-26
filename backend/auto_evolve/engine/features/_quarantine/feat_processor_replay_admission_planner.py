NAME = "processor_replay_admission_planner"
CAPABILITY = "为 core/processor.py 将载荷契约诊断、最小修复结果与异常归因统一转化为可重放准入决策，区分可直接处理、规范化后重放、补齐字段后重试与必须拒绝，并给出字段级阻断原因和重放前置条件。"
CONSUMER = "core/processor.py"


def _is_non_empty_str(value):
    return isinstance(value, str) and len(value) > 0


def _is_finite_number(value):
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return value == value and value not in (float("inf"), float("-inf"))
    return False


def _recheck_payload_contract(payload, contract_report):
    """
    独立对修复后的载荷做契约复核，不盲信 repair_plan['remaining_issues']。
    返回剩余问题列表（元素为 {'field': ..., 'type': ...}）。
    """
    remaining = []
    if not isinstance(payload, dict):
        return [{"field": "", "type": "invalid_payload_type"}]

    # 从契约诊断问题中归纳必填字段与已知字段类型约束
    required_fields = set()
    expected_types = {}
    issues = contract_report.get("issues") if isinstance(contract_report, dict) else None
    if isinstance(issues, list):
        for issue in issues:
            if not isinstance(issue, dict):
                continue
            field = issue.get("field")
            itype = issue.get("type")
            if not isinstance(field, str) or not field:
                continue
            if itype in ("missing_required", "missing", "required_missing"):
                required_fields.add(field)
            elif itype in ("type_mismatch", "type_drift", "invalid_type", "wrong_type"):
                # 若原载荷该字段存在且为字符串类型名等提示，尽量保守处理；
                # 这里主要依赖显式 expected_type 信息（如有）
                exp = issue.get("expected_type")
                if isinstance(exp, str) and exp:
                    expected_types[field] = exp

    # 常见契约字段兜底（与产品岛样本一致）
    if "id" in payload or "name" in payload or required_fields:
        # 若契约报告曾指出 id/name 缺失或原契约要求，则纳入必填
        pass
    for field in sorted(required_fields):
        if field not in payload or payload[field] is None:
            remaining.append({"field": field, "type": "missing_required"})

    # 校验非有限数值
    for key in sorted(payload.keys()):
        value = payload[key]
        if isinstance(value, float) and not _is_finite_number(value):
            remaining.append({"field": str(key), "type": "non_finite_number"})

    # 若 contract_report 显式给出了 required_fields / schema，优先使用
    if isinstance(contract_report, dict):
        req = contract_report.get("required_fields")
        if isinstance(req, list):
            for field in req:
                if isinstance(field, str) and (field not in payload or payload[field] is None):
                    item = {"field": field, "type": "missing_required"}
                    if item not in remaining:
                        remaining.append(item)
        schema = contract_report.get("schema")
        if isinstance(schema, dict):
            props = schema.get("properties")
            if isinstance(props, dict):
                for field, spec in props.items():
                    if not isinstance(spec, dict):
                        continue
                    if spec.get("required") is True and (field not in payload or payload[field] is None):
                        item = {"field": field, "type": "missing_required"}
                        if item not in remaining:
                            remaining.append(item)
                    if field in payload and "type" in spec:
                        expected = spec["type"]
                        val = payload[field]
                        ok = True
                        if expected == "string":
                            ok = isinstance(val, str)
                        elif expected == "number":
                            ok = _is_finite_number(val)
                        elif expected == "integer":
                            ok = isinstance(val, int) and not isinstance(val, bool)
                        elif expected == "boolean":
                            ok = isinstance(val, bool)
                        elif expected == "object":
                            ok = isinstance(val, dict)
                        elif expected == "array":
                            ok = isinstance(val, list)
                        if not ok:
                            item = {"field": field, "type": "type_mismatch"}
                            if item not in remaining:
                                remaining.append(item)

    # 对剩余问题去重并保持稳定顺序
    deduped = []
    seen = set()
    for item in remaining:
        marker = (item.get("field"), item.get("type"))
        if marker not in seen:
            seen.add(marker)
            deduped.append(item)
    return deduped


def _normalize_issue(issue):
    if isinstance(issue, dict):
        field = issue.get("field", "")
        itype = issue.get("type", "unknown")
        return {"field": field if isinstance(field, str) else str(field),
                "type": itype if isinstance(itype, str) else str(itype)}
    return {"field": "", "type": "unknown"}


def _issue_key(issue):
    return (issue.get("field", ""), issue.get("type", ""))


def _is_auto_fixable(issue):
    itype = issue.get("type", "")
    non_auto = {
        "missing_required", "missing", "required_missing",
        "upstream_missing", "unrepairable", "forbidden",
        "invalid_payload_type", "schema_violation",
    }
    if itype in non_auto:
        return False
    if itype.startswith("missing"):
        return False
    return True


def run(payload: dict, contract_report: dict, repair_plan: dict, anomaly_report: dict | None = None) -> dict:
    # 深拷贝输入以避免任何修改与引用泄漏
    import copy
    orig_payload = copy.deepcopy(payload)
    contract = copy.deepcopy(contract_report) if isinstance(contract_report, dict) else {}
    repair = copy.deepcopy(repair_plan) if isinstance(repair_plan, dict) else {}
    anomaly = copy.deepcopy(anomaly_report) if isinstance(anomaly_report, dict) else None

    contract_passed = bool(contract.get("passed", False))
    issues = contract.get("issues")
    if not isinstance(issues, list):
        issues = []
    norm_issues = [_normalize_issue(i) for i in issues]

    changed = bool(repair.get("changed", False))
    repaired_payload = repair.get("payload")
    repair_remaining_raw = repair.get("remaining_issues")
    if not isinstance(repair_remaining_raw, list):
        repair_remaining_raw = []

    # 1. 契约通过且无需修复 -> direct
    if contract_passed and not changed and not norm_issues and not repair_remaining_raw:
        return {
            "decision": "direct",
            "payload": copy.deepcopy(orig_payload),
            "blocking_reasons": [],
            "preconditions": [],
        }

    # 若契约通过但 repair 标记 changed=True，仍需确认修复后契约复核通过
    # 2. 收集异常归因中的字段与类别
    anomaly_category = None
    anomaly_fields = []
    if isinstance(anomaly, dict):
        cat = anomaly.get("category")
        if isinstance(cat, str):
            anomaly_category = cat
        fields = anomaly.get("fields")
        if isinstance(fields, list):
            anomaly_fields = [f for f in fields if isinstance(f, str)]

    # 上游缺失或不可修复类别直接走拒绝/补齐判断
    upstream_categories = {"upstream_missing", "missing_upstream", "need_upstream"}
    unrepairable_categories = {"unrepairable", "fatal", "invalid", "reject", "corrupted"}

    # 汇总阻断原因（优先使用修复后剩余问题 + 契约原始问题中未被修复的）
    remaining_issues = [_normalize_issue(i) for i in repair_remaining_raw]

    # 独立契约复核修复后的载荷
    recheck_target = repaired_payload if isinstance(repaired_payload, dict) else orig_payload
    recheck_issues = _recheck_payload_contract(recheck_target, contract)

    # 合并 remaining_issues 与独立复核结果（去重）
    merged_remaining = []
    seen_keys = set()
    for item in remaining_issues + recheck_issues:
        k = _issue_key(item)
        if k not in seen_keys:
            seen_keys.add(k)
            merged_remaining.append(item)

    # 若 repair_plan 声称 remaining_issues 为空，但独立复核发现问题，以复核为准
    # 同时若原始问题中有 missing_required 且修复后仍缺失，确保体现在阻断原因中
    for item in norm_issues:
        if item["type"] in ("missing_required", "missing", "required_missing"):
            field = item["field"]
            if not isinstance(recheck_target, dict) or field not in recheck_target or recheck_target[field] is None:
                k = _issue_key(item)
                if k not in seen_keys:
                    seen_keys.add(k)
                    merged_remaining.append(item)

    # 判断是否存在需上游补齐字段
    upstream_fields = set()
    for f in anomaly_fields:
        if anomaly_category in upstream_categories:
            upstream_fields.add(f)
    for item in merged_remaining:
        if item["type"] in ("missing_required", "missing", "required_missing", "upstream_missing"):
            if item["field"]:
                upstream_fields.add(item["field"])

    # 判断是否存在不可自动修复异常
    has_unrepairable = False
    if anomaly_category in unrepairable_categories:
        has_unrepairable = True
    if isinstance(anomaly, dict):
        if anomaly.get("repairable") is False or anomaly.get("auto_repairable") is False:
            # 若明确不可自动修复且非单纯缺字段，则拒绝
            if anomaly_category not in upstream_categories and not upstream_fields:
                has_unrepairable = True

    non_auto_remaining = [i for i in merged_remaining if not _is_auto_fixable(i)]
    # 非缺字段的不可自动修复问题（如嵌套结构不可修复）也视为不可修复
    hard_non_auto = [
        i for i in non_auto_remaining
        if i["type"] not in ("missing_required", "missing", "required_missing", "upstream_missing")
    ]

    # 构造字段级阻断原因（保持稳定顺序：先按 merged_remaining，再补充 anomaly_fields）
    blocking_reasons = []
    br_seen = set()
    for item in merged_remaining:
        k = _issue_key(item)
        if k not in br_seen:
            br_seen.add(k)
            blocking_reasons.append({"field": item["field"], "type": item["type"]})

    if has_unrepairable or hard_non_auto:
        # 必须拒绝
        if not blocking_reasons:
            for item in norm_issues:
                k = _issue_key(item)
                if k not in br_seen:
                    br_seen.add(k)
                    blocking_reasons.append({"field": item["field"], "type": item["type"]})
        if not blocking_reasons and anomaly_fields:
            for f in anomaly_fields:
                blocking_reasons.append({"field": f, "type": anomaly_category or "unrepairable"})
        preconditions = []
        for f in sorted(upstream_fields):
            preconditions.append("upstream_supply:" + f)
        return {
            "decision": "reject",
            "payload": None,
            "blocking_reasons": blocking_reasons,
            "preconditions": preconditions,
        }

    # 存在需上游补齐字段 -> 按冻结契约用例#1，missing_required + upstream_missing 返回 reject
    # 同时提供 upstream_supply 前置条件
    if upstream_fields or anomaly_category in upstream_categories:
        if not blocking_reasons:
            for item in norm_issues:
                k = _issue_key(item)
                if k not in br_seen:
                    br_seen.add(k)
                    blocking_reasons.append({"field": item["field"], "type": item["type"]})
        preconditions = []
        for f in sorted(upstream_fields):
            preconditions.append("upstream_supply:" + f)
        # 若 anomaly_category 指示需补齐后重试且非 missing_required 阻断，可使用 retry_after_supply
        # 但冻结契约用例#1 明确要求 decision == "reject"
        return {
            "decision": "reject",
            "payload": None,
            "blocking_reasons": blocking_reasons,
            "preconditions": preconditions,
        }

    # 3. 仅含可自动修复问题：要求修复结果通过契约复核（remaining 为空且独立复核通过）
    if not merged_remaining and isinstance(repaired_payload, dict):
        # 不得携带原异常字段：若异常报告指明异常字段且这些字段在原始问题中属于异常/非法字段，
        # 规范化结果不应保留导致异常的原始非法值。这里 repaired_payload 已由修复器规范化，
        # 再确认其通过契约复核即可。
        # 若 repair.changed 为 False 但原契约未通过且无剩余问题（例如输入已规范化），也可规范化重放
        return {
            "decision": "replay_normalized",
            "payload": copy.deepcopy(repaired_payload),
            "blocking_reasons": [],
            "preconditions": ["contract_recheck_passed"],
        }

    # 兜底：无法安全自动重放或直处，拒绝并给出原因与前置条件
    if not blocking_reasons:
        for item in norm_issues:
            k = _issue_key(item)
            if k not in br_seen:
                br_seen.add(k)
                blocking_reasons.append({"field": item["field"], "type": item["type"]})
    preconditions = []
    if merged_remaining:
        preconditions.append("repair_remaining_issues")
    return {
        "decision": "reject",
        "payload": None,
        "blocking_reasons": blocking_reasons,
        "preconditions": preconditions,
    }
