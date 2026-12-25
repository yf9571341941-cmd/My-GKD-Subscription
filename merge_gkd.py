"""
GKD 订阅整合器
- 读取多份上游订阅与用户自定义快照规则
- 以应用包名聚合，按「规则组名」归并，组内按规则语义去重
- 重映射 rule.key / preKeys，避免跨源引用失效
- 输出 dist/gkd.json5 + dist/gkd.version.json5
"""
import json5, json, os, hashlib, collections, copy, re

SRC = [
    # APP 上传规则优先；冻结的当前主订阅作为唯一基础规则集。
    ("custom", "custom/gkd.json5", "APP 上传的新规则"),
    ("base", "source/base-gkd.json5", "当前主订阅规则基线"),
]

CATEGORY_NAMES = [
    "开屏广告", "青少年模式", "更新提示", "评价提示", "通知提示", "权限提示",
    "局部广告", "全屏广告", "分段广告", "功能类", "其他",
    "定位提示", "全屏弹窗", "权限控制", "青少年弹窗", "其它",
]
CATEGORIES = [{"key": i, "name": n, "enable": (n == "开屏广告")} for i, n in enumerate(CATEGORY_NAMES)]

DROP_GROUP_FIELDS = {"scopeKeys"}   # 依赖源分类 key，跨源失效
BASE_GLOBAL_SRC = "base"

# 用户明确要求移除的旧规则组（仅按应用包名 + 组名精确过滤）。
EXCLUDED_APP_GROUPS = set()  # 迁移后不再保留旧上游排除项；以冻结基线为准。

# key 是订阅内部引用编号，不属于规则内容；其他字段全部参与严格比较。
# 名称、描述和快照元数据也属于规则记录的一部分，不能因这些字段不同而去重。
NON_SEMANTIC_RULE_FIELDS = {"key"}


def normalize_rule_list(value, stats=None, tag="rule"):
    """兼容历史订阅：rules 既可能是数组，也可能是单条字符串/对象。"""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, (str, dict)):
        if stats is not None:
            stats[tag + ("_string_group" if isinstance(value, str) else "_object_group")] += 1
        return [value]
    if stats is not None:
        stats[tag + "_invalid_group"] += 1
    return []


def rule_signature(r):
    """严格规则签名：仅忽略内部 key，其他字段和值均必须完全一致。"""
    if isinstance(r, str):
        return json.dumps({"matches": r}, sort_keys=True, ensure_ascii=False)
    if not isinstance(r, dict):
        return json.dumps({"invalid_rule": r}, sort_keys=True, ensure_ascii=False)
    content = {k: v for k, v in r.items() if k not in NON_SEMANTIC_RULE_FIELDS}
    return json.dumps(content, sort_keys=True, ensure_ascii=False)


def has_ambiguous_referenced_source_keys(value):
    """Detect conflicting duplicate source keys that are referenced by preKeys."""
    rules = normalize_rule_list(value)
    signatures = {}
    conflicting = set()
    referenced = set()
    for idx, raw in enumerate(rules):
        if not isinstance(raw, dict):
            continue
        key = raw.get("key", idx)
        if isinstance(key, int):
            sig = rule_signature(raw)
            if key in signatures and signatures[key] != sig:
                conflicting.add(key)
            else:
                signatures.setdefault(key, sig)
        refs = raw.get("preKeys")
        if isinstance(refs, int):
            referenced.add(refs)
        elif isinstance(refs, list):
            referenced.update(ref for ref in refs if isinstance(ref, int))
    return bool(conflicting & referenced)


def norm_rule(r):
    # 保留字符串规则原文，避免后续二次去重时因 strip 把不同内容合并。
    return {"matches": r} if isinstance(r, str) else dict(r)


def is_empty_rule(r):
    """空选择器规则（源数据坏数据），无法触发且可能误匹配，丢弃"""
    if isinstance(r, str):
        return not r.strip()
    m, am = r.get("matches"), r.get("anyMatches")
    m_ok = bool(m) if not isinstance(m, list) else any(x for x in m)
    am_ok = bool(am) if not isinstance(am, list) else any(x for x in am)
    return not (m_ok or am_ok)


def merge_rules(buckets, stats, tag):
    """buckets: [(srcname, [rule...])] 按优先级；rule.key 仅在当前规则组内唯一。"""
    seen = {}                                  # sig -> final key
    out = []
    used = set()                                # 当前规则组已占用 key
    keymaps = collections.defaultdict(dict)    # (src, bucket_index) -> {oldkey: newkey}
    pending = []                               # (bucket_id, raw_rule, target_key)

    # 同一来源可能在同一合并组中贡献多个原始规则组（例如全局分类归并）。
    # 映射必须按“来源 + 原始组序号”隔离，不能只按 src，否则后一个组会覆盖前一个组的 key 映射。
    for bucket_index, (src, rules) in enumerate(buckets):
        bucket_id = (src, bucket_index)
        rules = normalize_rule_list(rules, stats, tag)
        km = keymaps[bucket_id]
        source_keys = {}
        referenced_source_keys = set()
        for item in rules:
            if not isinstance(item, dict):
                continue
            refs = item.get("preKeys")
            if isinstance(refs, int):
                referenced_source_keys.add(refs)
            elif isinstance(refs, list):
                referenced_source_keys.update(ref for ref in refs if isinstance(ref, int))
        for idx, raw in enumerate(rules):
            if isinstance(raw, dict) and isinstance(raw.get("key", idx), int):
                source_key = raw.get("key", idx)
                source_sig = rule_signature(raw)
                if (source_key in source_keys
                        and source_keys[source_key] != source_sig
                        and source_key in referenced_source_keys):
                    raise ValueError(
                        f"源规则组内部 key 重复且被 preKeys 引用，无法安全重映射依赖: {src} / key={source_key}"
                    )
                source_keys.setdefault(source_key, source_sig)
            if is_empty_rule(raw):
                stats[tag + "_empty"] += 1
                continue
            sig = rule_signature(raw)
            oldkey = raw.get("key", idx) if isinstance(raw, dict) else idx
            if sig in seen:
                stats[tag + "_dup"] += 1
                km[oldkey] = seen[sig]
                if isinstance(raw, dict) and raw.get("preKeys"):
                    pending.append((bucket_id, raw, seen[sig]))
                continue
            # 组内优先保号（preKeys 依赖原 key），否则从应用级池分配
            newkey = oldkey if (isinstance(oldkey, int) and oldkey not in used) else None
            if newkey is None:
                n = 0
                while n in used:
                    n += 1
                newkey = n
            used.add(newkey)
            r = norm_rule(raw)
            r["key"] = newkey
            out.append(r)
            seen[sig] = newkey
            km[oldkey] = newkey
            stats[tag + "_keep"] += 1
            if isinstance(raw, dict) and raw.get("preKeys"):
                pending.append((bucket_id, raw, newkey))

    # 重映射 preKeys：优先采用高优先级源的定义
    bykey = {x["key"]: x for x in out}
    touched = set()
    for bucket_id, raw, target in pending:
        if target in touched:
            continue
        tgt = bykey.get(target)
        if tgt is None:
            continue
        km = keymaps[bucket_id]
        pk = raw["preKeys"]
        pk = [pk] if isinstance(pk, int) else list(pk)
        tgt["preKeys"] = sorted({km.get(p, p) for p in pk})
        touched.add(target)
    # key/preKeys 重映射后，原本来自不同源的规则可能首次变成完全相同。
    # 此时按最终行为签名再去重，并把被合并规则的 key 引用重定向到保留规则。
    out = dedupe_post_remap_rules(out, stats, tag)
    return out


def dedupe_post_remap_rules(rules, stats, tag):
    """在 preKeys 重映射完成后做安全的组内二次去重。"""
    seen = {}
    key_remap = {}
    kept = []
    for rule in rules:
        sig = rule_signature(rule)
        if sig not in seen:
            seen[sig] = rule
            kept.append(rule)
            continue
        primary = seen[sig]
        old_key = rule.get("key") if isinstance(rule, dict) else None
        new_key = primary.get("key") if isinstance(primary, dict) else None
        if isinstance(old_key, int) and isinstance(new_key, int) and old_key != new_key:
            key_remap[old_key] = new_key
        if isinstance(primary, dict) and isinstance(rule, dict):
            for field in ("snapshotUrls", "excludeSnapshotUrls", "exampleUrls"):
                old, new = primary.get(field), rule.get(field)
                if new is None:
                    continue
                values = []
                for value in ([old] if isinstance(old, str) else (old or [])) + ([new] if isinstance(new, str) else (new or [])):
                    if value not in values:
                        values.append(value)
                if values:
                    primary[field] = values[0] if len(values) == 1 else values
        stats[tag + "_post_remap_dup"] += 1

    if key_remap:
        for rule in kept:
            if not isinstance(rule, dict) or "preKeys" not in rule:
                continue
            raw = rule["preKeys"]
            refs = [raw] if isinstance(raw, int) else list(raw) if isinstance(raw, list) else []
            mapped = []
            for ref in refs:
                target = key_remap.get(ref, ref)
                if target not in mapped:
                    mapped.append(target)
            rule["preKeys"] = mapped[0] if len(mapped) == 1 else mapped
    return kept


def merge_group_config(srcs):
    cfg = {}
    # activityIds is a matching constraint, not merely display metadata.
    # When a user adds a snapshot rule from a new Activity to an existing
    # published group, keep both the upstream and imported Activity IDs.
    activity_ids = []
    for src, g in srcs:
        for k, v in g.items():
            if k in ("rules", "key", "name", "enable", "desc", "activityIds"):
                continue
            if k in DROP_GROUP_FIELDS:
                continue
            if k not in cfg:
                cfg[k] = v
        raw_activities = g.get("activityIds")
        if isinstance(raw_activities, str):
            values = [raw_activities]
        elif isinstance(raw_activities, list):
            values = raw_activities
        else:
            values = []
        for activity in values:
            if isinstance(activity, str) and activity and activity not in activity_ids:
                activity_ids.append(activity)
    if activity_ids:
        cfg["activityIds"] = activity_ids[0] if len(activity_ids) == 1 else activity_ids
    return cfg



def dedupe_across_groups(groups, stats):
    """仅删除执行上下文完全相同的跨组重复规则；保留存在 preKeys 依赖的规则。"""
    seen = {}
    result = []
    for group in groups:
        context = {k: v for k, v in group.items()
                   if k not in ("name", "key", "desc", "rules")}
        context_sig = json.dumps(context, sort_keys=True, ensure_ascii=False)
        kept = []
        rules = group.get("rules", []) or []
        referenced = set()
        for item in rules:
            if isinstance(item, dict) and item.get("preKeys"):
                pk = item["preKeys"]
                referenced.update([pk] if isinstance(pk, int) else pk)
        for rule in rules:
            if not isinstance(rule, dict):
                kept.append(rule)
                continue
            sig = (context_sig, rule_signature(rule))
            key = rule.get("key")
            if sig not in seen:
                seen[sig] = rule
                kept.append(rule)
                continue
            if rule.get("preKeys") or key in referenced:
                stats["cross_group_dup_preserved_dependency"] += 1
                kept.append(rule)
                continue
            primary = seen[sig]
            for field in ("snapshotUrls", "excludeSnapshotUrls", "exampleUrls"):
                old, new = primary.get(field), rule.get(field)
                if new is None:
                    continue
                values = []
                for value in ([old] if isinstance(old, str) else (old or [])) + ([new] if isinstance(new, str) else (new or [])):
                    if value not in values:
                        values.append(value)
                if values:
                    primary[field] = values[0] if len(values) == 1 else values
            stats["cross_group_dup_removed"] += 1
        if kept:
            group["rules"] = kept
            result.append(group)
        else:
            stats["cross_group_empty_group_removed"] += 1
    return result




def normalize_duplicate_group_name(name):
    """忽略名称中的装饰符号、空白和标点，识别仅格式不同的同名规则组。"""
    import unicodedata
    out = []
    for ch in (name or "").casefold():
        category = unicodedata.category(ch)
        if category.startswith(("P", "Z")) or category in ("So", "Sk", "Cf"):
            continue
        if 0xFE00 <= ord(ch) <= 0xFE0F:
            continue
        out.append(ch)
    return "".join(out)


def merge_group_metadata(primary, duplicate):
    """合并重复组的快照/示例元数据，不覆盖主组配置。"""
    for field in ("snapshotUrls", "excludeSnapshotUrls", "exampleUrls"):
        old, new = primary.get(field), duplicate.get(field)
        if new is None:
            continue
        values = []
        for value in ([old] if isinstance(old, str) else (old or [])) + ([new] if isinstance(new, str) else (new or [])):
            if value not in values:
                values.append(value)
        if values:
            primary[field] = values[0] if len(values) == 1 else values


def dedupe_duplicate_named_groups(groups, stats):
    """仅合并归一化名称相同、行为配置相同且规则完全被主组覆盖的重复组。"""
    metadata_fields = ("snapshotUrls", "excludeSnapshotUrls", "exampleUrls")
    ignored_context = ("name", "key", "desc", "rules", *metadata_fields)
    kept = []
    for group in groups:
        name_sig = normalize_duplicate_group_name(group.get("name"))
        context = {k: v for k, v in group.items() if k not in ignored_context}
        context_sig = json.dumps(context, sort_keys=True, ensure_ascii=False)
        rule_map = {
            rule_signature(rule): rule
            for rule in (group.get("rules", []) or [])
        }
        duplicate_of = None
        for primary in kept:
            if normalize_duplicate_group_name(primary.get("name")) != name_sig:
                continue
            primary_context = {k: v for k, v in primary.items() if k not in ignored_context}
            if json.dumps(primary_context, sort_keys=True, ensure_ascii=False) != context_sig:
                continue
            primary_rules = {
                rule_signature(rule): rule
                for rule in (primary.get("rules", []) or [])
            }
            if not set(rule_map).issubset(primary_rules):
                continue
            # 两组除展示/快照元数据外配置完全一致，且重复组所有规则均已存在于主组。
            merge_group_metadata(primary, group)
            for signature, duplicate_rule in rule_map.items():
                primary_rule = primary_rules[signature]
                if isinstance(primary_rule, dict) and isinstance(duplicate_rule, dict):
                    merge_group_metadata(primary_rule, duplicate_rule)
            duplicate_of = primary
            break
        if duplicate_of is None:
            kept.append(group)
        else:
            stats["duplicate_variant_groups_removed"] += 1
    return kept



def merge_wechat_related_groups(groups, stats):
    """合并微信中执行上下文一致的订阅号消息广告规则组；保留每组规则的独立前置依赖。"""
    if not groups:
        return groups
    targets = {
        "局部广告-订阅号消息-推荐文章",
        "分段广告-订阅号消息-视频推荐",
        "分段广告-订阅号消息-推荐阅读",
        "分段广告-订阅号消息页面广告",
        "持续-页面内广告-订阅号消息-推荐阅读",
    }
    selected = [g for g in groups if g.get("name") in targets]
    if len(selected) < 2:
        return groups

    def activity_signature(value):
        values = value if isinstance(value, list) else [value] if value else []
        return tuple(sorted({str(v).split("com.tencent.mm")[-1] for v in values}))

    def context(group):
        ignored = {"name", "key", "desc", "rules", "activityIds",
                   "snapshotUrls", "excludeSnapshotUrls", "exampleUrls"}
        return {k: v for k, v in group.items() if k not in ignored}

    base_context = json.dumps(context(selected[0]), sort_keys=True, ensure_ascii=False)
    base_activity = activity_signature(selected[0].get("activityIds"))
    compatible = [
        g for g in selected
        if json.dumps(context(g), sort_keys=True, ensure_ascii=False) == base_context
        and activity_signature(g.get("activityIds")) == base_activity
    ]
    if len(compatible) < 2:
        return groups

    all_keys = [
        r.get("key") for g in groups for r in (g.get("rules", []) or [])
        if isinstance(r, dict) and isinstance(r.get("key"), int)
    ]
    next_key = max(all_keys, default=-1) + 1
    merged = dict(compatible[0])
    merged["name"] = "分段广告-订阅号消息广告"
    merged["desc"] = "合并订阅号消息中的推荐文章、视频推荐及页面广告处理规则；各规则原有触发条件和前置依赖分别保留。"
    merged_rules = []

    for group in compatible:
        local_map = {}
        source_rules = group.get("rules", []) or []
        for rule in source_rules:
            if isinstance(rule, dict) and isinstance(rule.get("key"), int):
                local_map[rule["key"]] = next_key
                next_key += 1
        for raw in source_rules:
            if not isinstance(raw, dict):
                merged_rules.append(raw)
                continue
            rule = dict(raw)
            old_key = rule.get("key")
            if isinstance(old_key, int):
                rule["key"] = local_map[old_key]
            if "preKeys" in rule:
                refs = rule["preKeys"] if isinstance(rule["preKeys"], list) else [rule["preKeys"]]
                mapped = [local_map.get(ref, ref) for ref in refs]
                rule["preKeys"] = mapped[0] if len(mapped) == 1 else mapped
            merged_rules.append(rule)
        merge_group_metadata(merged, group)

    merged["rules"] = dedupe_post_remap_rules(merged_rules, stats, "wechat_group")
    first_index = min(groups.index(g) for g in compatible)
    compatible_ids = {id(g) for g in compatible}
    result = [g for g in groups if id(g) not in compatible_ids]
    result.insert(first_index, merged)
    stats["wechat_related_groups_merged"] += len(compatible) - 1
    stats["wechat_related_rules_kept"] += len(merged["rules"])
    return result


def consolidate_wechat_original_image_rules(groups, stats):
    """合并微信发送原图与查看原图的重复规则组，保留所有不同选择器和前置依赖。"""
    targets = {
        "功能类-自动[选中]发送原图",
        "功能类-自动选中发送原图",
    }
    selected = [g for g in groups if g.get("name") in targets]
    if len(selected) >= 2:
        merged = dict(selected[0])
        merged["name"] = "功能类-自动选中发送原图"
        merged["desc"] = "自动选中发送原图；保留不同微信版本及相册页面的选择器，可手动取消勾选"
        merged_rules = []
        next_key = max(
            [r.get("key", -1) for g in groups for r in (g.get("rules", []) or [])
             if isinstance(r, dict) and isinstance(r.get("key"), int)],
            default=-1
        ) + 1
        for group_index, group in enumerate(selected):
            source_rules = group.get("rules", []) or []
            key_map = {}
            for rule in source_rules:
                if isinstance(rule, dict) and isinstance(rule.get("key"), int):
                    old = rule["key"]
                    key_map[old] = old if group_index == 0 else next_key
                    if group_index != 0:
                        next_key += 1
            for raw in source_rules:
                if not isinstance(raw, dict):
                    merged_rules.append(raw)
                    continue
                rule = dict(raw)
                old_key = rule.get("key")
                if isinstance(old_key, int):
                    rule["key"] = key_map[old_key]
                if "preKeys" in rule:
                    refs = rule["preKeys"] if isinstance(rule["preKeys"], list) else [rule["preKeys"]]
                    mapped = [key_map.get(ref, ref) for ref in refs]
                    rule["preKeys"] = mapped[0] if len(mapped) == 1 else mapped
                merged_rules.append(rule)
            merge_group_metadata(merged, group)
        merged["rules"] = dedupe_post_remap_rules(merged_rules, stats, "wechat_send_original")

        # 微信 LocalMediaPickerUI（本次新增快照）：点击发送栏底部的“原图”勾选项。
        # 快照节点树为空，使用 Activity 限定 + 可点击父容器下的“原图”文本定位，
        # 同时兼容带 checkable 子节点和不暴露 checkable 属性的两种层级。
        if not any(
            isinstance(rule, dict)
            and rule.get("activityIds") == ".plugin.picker.LocalMediaPickerUI"
            for rule in merged["rules"]
        ):
            used_rule_keys = {
                rule.get("key") for rule in merged["rules"]
                if isinstance(rule, dict) and isinstance(rule.get("key"), int)
            }
            new_key = max(used_rule_keys, default=-1) + 1
            merged["rules"].append({
                "key": new_key,
                "activityIds": ".plugin.picker.LocalMediaPickerUI",
                "anyMatches": [
                    "@[clickable=true] > [checkable=true][checked=false] + [text=\"原图\"][visibleToUser=true]",
                    "@[clickable=true] > [text=\"原图\"][visibleToUser=true]"
                ]
            })
            stats["wechat_local_media_picker_original_image_rule_added"] += 1

        first_index = min(groups.index(g) for g in selected)
        selected_ids = {id(g) for g in selected}
        groups = [g for g in groups if id(g) not in selected_ids]
        groups.insert(first_index, merged)
        stats["wechat_send_original_groups_merged"] += len(selected) - 1
        stats["wechat_send_original_rules_kept"] += len(merged["rules"])

    # 查看原图与发送原图是不同场景；只合并查看原图的重复入口。
    primary_names = {"功能类-自动查看原图"}
    duplicate_names = {"功能类-自动点击[查看原图和视频]"}
    primary = next((g for g in groups if g.get("name") in primary_names), None)
    duplicate = next((g for g in groups if g.get("name") in duplicate_names), None)
    if primary is None or duplicate is None:
        return groups
    primary_rules = primary.get("rules", []) or []
    duplicate_rules = duplicate.get("rules", []) or []
    target = next((r for r in primary_rules if isinstance(r, dict) and r.get("key") == 0 and r.get("anyMatches")), None)
    source = next((r for r in duplicate_rules if isinstance(r, dict) and r.get("key") == 0 and r.get("anyMatches")), None)
    if target is not None and source is not None:
        values = []
        for rule in (target, source):
            raw = rule.get("anyMatches", [])
            for value in ([raw] if isinstance(raw, str) else (raw or [])):
                if value not in values:
                    values.append(value)
        target["anyMatches"] = values
        stats["wechat_original_image_entry_merged"] += 1
    # 迁移重复组的非入口规则时重新分配 key，避免与主组已有 key 冲突；
    # 同时重映射 preKeys，保持“我知道了”等后续确认步骤的依赖关系。
    used_keys = {
        r.get("key") for r in primary_rules
        if isinstance(r, dict) and isinstance(r.get("key"), int)
    }
    next_key = max(used_keys, default=-1) + 1
    key_map = {}
    for rule in duplicate_rules:
        if isinstance(rule, dict) and isinstance(rule.get("key"), int) and rule.get("key") != 0:
            old_key = rule["key"]
            if old_key not in key_map:
                while next_key in used_keys:
                    next_key += 1
                key_map[old_key] = next_key
                used_keys.add(next_key)
                next_key += 1

    for raw in duplicate_rules:
        if not isinstance(raw, dict) or raw.get("key") == 0:
            continue
        rule = dict(raw)
        old_key = rule.get("key")
        if isinstance(old_key, int):
            rule["key"] = key_map.get(old_key, old_key)
        if "preKeys" in rule:
            refs = rule["preKeys"] if isinstance(rule["preKeys"], list) else [rule["preKeys"]]
            mapped = [key_map.get(ref, ref) for ref in refs]
            rule["preKeys"] = mapped[0] if len(mapped) == 1 else mapped
        signature = rule_signature(rule)
        if not any(isinstance(existing, dict) and rule_signature(existing) == signature for existing in primary_rules):
            primary_rules.append(rule)
            stats["wechat_original_image_unique_rule_preserved"] += 1
    primary["rules"] = primary_rules
    groups = [g for g in groups if g is not duplicate]
    stats["wechat_original_image_duplicate_group_removed"] += 1
    return groups


def sanitize_dangling_prekeys(groups, stats):
    """按规则组自身的 key 空间校验规则编号与 preKeys 依赖。"""
    for group in groups:
        valid_keys = set()
        for rule in (group.get("rules", []) or []):
            if not isinstance(rule, dict):
                continue
            key = rule.get("key")
            if isinstance(key, int):
                if key in valid_keys:
                    raise ValueError(
                        f"规则组内规则编号重复，停止构建: {group.get('name')} / key={key}"
                    )
                valid_keys.add(key)

        for rule in (group.get("rules", []) or []):
            if not isinstance(rule, dict) or "preKeys" not in rule:
                continue
            key = rule.get("key")
            raw = rule["preKeys"]
            if isinstance(raw, int):
                refs = [raw]
            elif isinstance(raw, list) and raw and all(isinstance(x, int) for x in raw):
                refs = raw
            else:
                raise ValueError(
                    f"preKeys 格式无效，停止构建: {group.get('name')} / 规则 key={key} / preKeys={raw!r}"
                )
            missing = sorted(set(refs) - valid_keys)
            if missing:
                raise ValueError(
                    f"preKeys 依赖缺失，停止构建: {group.get('name')} / "
                    f"规则 key={key} / 缺失依赖={missing}"
                )
    return groups


def load_group_name_overrides():
    """读取规则管理器的规则组改名覆盖；以 appId + 原始组名精确定位，不改动规则行为。"""
    path = "management/group-name-overrides.json"
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    result = {}
    for item in raw.get("overrides", []) or []:
        if not isinstance(item, dict):
            continue
        app_id = str(item.get("appId") or "").strip()
        original = str(item.get("originalName") or "").strip()
        renamed = str(item.get("newName") or "").strip()
        if app_id and original and renamed:
            result[(app_id, original)] = renamed
    return result

def load_management_merge_operations():
    path = "management/merge-operations.json"
    if not os.path.exists(path):
        return {"ruleMerges": [], "groupMerges": [], "selectorRepairs": []}
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    return {"ruleMerges": raw.get("ruleMerges", []) or [], "groupMerges": raw.get("groupMerges", []) or [], "selectorRepairs": raw.get("selectorRepairs", []) or []}

def load_management_exclusions():
    """读取规则管理器生成的持久化排除项；不存在时保持原订阅不变。"""
    path = "management/exclusions.json"
    if not os.path.exists(path):
        return {"apps": set(), "groups": set(), "rules": set(), "deleted_apps": set(), "deleted_groups": set(), "deleted_rules": set()}
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    return {
        "apps": set(raw.get("excludedApps", []) or []),
        "groups": {(x.get("appId"), x.get("groupName")) for x in raw.get("excludedGroups", []) or []},
        "rules": {(x.get("appId"), x.get("groupName"), x.get("fingerprint")) for x in raw.get("excludedRules", []) or []},
        "deleted_apps": set(raw.get("deletedApps", []) or []),
        "deleted_groups": {(x.get("appId"), x.get("groupName")) for x in raw.get("deletedGroups", []) or []},
        "deleted_rules": {(x.get("appId"), x.get("groupName"), x.get("fingerprint")) for x in raw.get("deletedRules", []) or []},
    }


# 管理器的持久化指纹必须保持历史算法兼容：
# 严格去重使用 rule_signature（仅忽略 key），管理器指纹仍忽略展示/快照元数据。
MANAGEMENT_FINGERPRINT_IGNORED_FIELDS = {
    "key", "name", "desc", "snapshotUrls", "excludeSnapshotUrls", "exampleUrls",
}


def management_rule_fingerprint(rule):
    """保持 Android 管理器历史指纹算法，避免严格去重升级使已有合并操作失效。"""
    if isinstance(rule, str):
        content = {"matches": rule}
    elif isinstance(rule, dict):
        content = {k: v for k, v in rule.items() if k not in MANAGEMENT_FINGERPRINT_IGNORED_FIELDS}
    else:
        content = {"invalid_rule": rule}
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def apply_management_merge_operations(app_id, groups, operations, stats):
    """应用显式合并操作；过期操作跳过并保留原始规则，避免阻断订阅发布。"""
    for op in operations.get("ruleMerges", []):
        if op.get("appId") != app_id:
            continue
        group_name = op.get("groupName")
        group = next((g for g in groups if g.get("name") == group_name), None)
        if group is None:
            raise ValueError(f"细分规则合并目标规则组不存在: {app_id}/{group_name}")
        fps = list(op.get("sourceFingerprints", []) or [])
        if len(fps) < 2 or len(fps) != len(set(fps)):
            raise ValueError(f"细分规则合并指纹无效: {app_id}/{group_name}")
        rules = group.get("rules", []) or []
        matched = [(i, r) for i, r in enumerate(rules) if management_rule_fingerprint(r) in set(fps)]
        if len(matched) != len(fps):
            # 上游规则已更新、删除或指纹不再唯一时，整条历史合并操作作废。
            # 不触碰任何源规则，避免旧管理记录阻断发布或造成规则丢失。
            stats["management_rule_merge_skipped_incompatible"] += 1
            continue
        selected = [r for _, r in matched]
        if any(not isinstance(r, dict) or not isinstance(r.get("matches"), str) or
               any(k in r for k in ("anyMatches", "allMatches", "excludeMatches", "preKeys")) for r in selected):
            raise ValueError(f"细分规则合并只允许简单 matches 规则，已阻止不兼容项: {app_id}/{group_name}")
        selected_keys = {r.get("key") for r in selected if isinstance(r.get("key"), int)}
        for r in rules:
            if r not in selected and isinstance(r, dict) and "preKeys" in r:
                refs = r.get("preKeys")
                refs = [refs] if isinstance(refs, int) else refs if isinstance(refs, list) else []
                if selected_keys.intersection(refs):
                    raise ValueError(f"细分规则合并源 Key 被其他规则引用，已阻止: {app_id}/{group_name}")
        signatures = []
        for r in selected:
            behavior = {k: v for k, v in r.items() if k not in NON_SEMANTIC_RULE_FIELDS and k != "matches"}
            signatures.append(json.dumps(behavior, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
        if len(set(signatures)) != 1:
            # 上游规则行为已变化时，历史合并操作不再适用；保留原始规则并跳过该操作，
            # 不让一条过期管理记录阻断整份订阅发布。
            stats["management_rule_merge_skipped_incompatible"] += 1
            continue
        selectors = []
        for r in selected:
            if r["matches"] not in selectors:
                selectors.append(r["matches"])
        if len(selectors) < 2:
            raise ValueError(f"细分规则选择器重复，无需合并: {app_id}/{group_name}")
        merged = copy.deepcopy(op.get("mergedRule") or {})
        if merged.get("anyMatches") != selectors or "matches" in merged:
            raise ValueError(f"细分规则合并结果与源选择器不一致: {app_id}/{group_name}")
        merged_key = selected[0].get("key")
        if merged_key is not None:
            merged["key"] = merged_key
        merged_behavior = {k: v for k, v in merged.items() if k not in NON_SEMANTIC_RULE_FIELDS and k != "anyMatches"}
        if json.dumps(merged_behavior, sort_keys=True, ensure_ascii=False, separators=(",", ":")) != signatures[0]:
            raise ValueError(f"细分规则合并结果行为字段发生变化: {app_id}/{group_name}")
        insert_at = min(i for i, _ in matched)
        source_ids = set(fps)
        out = []
        inserted = False
        for i, rule in enumerate(rules):
            if management_rule_fingerprint(rule) in source_ids:
                if not inserted:
                    out.append(merged)
                    inserted = True
                continue
            out.append(rule)
        group["rules"] = out
        stats["management_rule_merges"] += 1

    for op in operations.get("groupMerges", []):
        if op.get("appId") != app_id:
            continue
        names = list(op.get("sourceGroupNames", []) or [])
        target_name = str(op.get("targetName") or "").strip()
        if len(names) < 2 or len(names) != len(set(names)) or not target_name:
            raise ValueError(f"规则组合并配置无效: {app_id}")
        selected = [g for g in groups if g.get("name") in set(names)]
        if len(selected) != len(names):
            raise ValueError(f"规则组合并源已变化或不存在: {app_id}/{names}")
        if any(g.get("name") == target_name and g not in selected for g in groups):
            raise ValueError(f"规则组合并目标名称已被占用: {app_id}/{target_name}")
        def group_config(g):
            return {k: v for k, v in g.items() if k not in ("name", "key", "rules", "desc")}
        configs = [json.dumps(group_config(g), sort_keys=True, ensure_ascii=False, separators=(",", ":")) for g in selected]
        if len(set(configs)) != 1:
            raise ValueError(f"规则组执行配置不同，不能合并: {app_id}/{names}")
        if any(isinstance(r, dict) and "preKeys" in r for g in selected for r in (g.get("rules", []) or [])):
            raise ValueError(f"规则组存在 preKeys 依赖，当前安全模式不允许跨组拼接: {app_id}/{names}")
        merged_group = copy.deepcopy(selected[0])
        merged_group["name"] = target_name
        merged_rules = []
        for g in selected:
            merged_rules.extend(copy.deepcopy(g.get("rules", []) or []))
        keys = [r.get("key") for r in merged_rules if isinstance(r, dict) and "key" in r]
        if len(keys) != len(set(keys)):
            raise ValueError(f"规则组合并后 Key 冲突: {app_id}/{names}")
        merged_group["rules"] = merged_rules
        first_index = min(groups.index(g) for g in selected)
        groups[:] = [g for g in groups if g not in selected]
        groups.insert(first_index, merged_group)
        stats["management_group_merges"] += 1



def apply_management_selector_repairs(app_id, groups, operations, exclusions, stats):
    """Apply explicitly previewed, fingerprint-guarded selector repairs; repeated builds are idempotent."""
    pattern = re.compile(r"""\[bounds\s*=\s*["'](-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)["']\]""")

    def repair_value(value):
        if isinstance(value, str):
            return pattern.sub(lambda m: f"[left={m.group(1)}][top={m.group(2)}][right={m.group(3)}][bottom={m.group(4)}]", value)
        if isinstance(value, list):
            return [repair_value(item) for item in value]
        return value

    for op in operations.get("selectorRepairs", []):
        if op.get("appId") != app_id:
            continue
        group_name = op.get("groupName")
        group = next((g for g in groups if g.get("name") == group_name), None)
        if group is None:
            if (app_id, group_name) in exclusions["groups"] or (app_id, group_name) in exclusions["deleted_groups"]:
                continue
            raise ValueError(f"选择器修复目标规则组不存在: {app_id}/{group_name}")
        source_fp = op.get("sourceFingerprint")
        repaired_fp = op.get("repairedFingerprint")
        if not source_fp or not repaired_fp:
            raise ValueError(f"选择器修复指纹缺失: {app_id}/{group_name}")
        rules = group.get("rules", []) or []
        matches = [r for r in rules if isinstance(r, dict) and management_rule_fingerprint(r) == source_fp]
        if not matches:
            already = [r for r in rules if isinstance(r, dict) and management_rule_fingerprint(r) == repaired_fp]
            if len(already) == 1:
                continue
            if (app_id, group_name, source_fp) in exclusions["rules"] or (app_id, group_name, source_fp) in exclusions["deleted_rules"]:
                continue
            raise ValueError(f"选择器修复源已变化或无法唯一定位: {app_id}/{group_name}")
        if len(matches) != 1:
            raise ValueError(f"选择器修复源指纹不唯一，已停止构建以避免误改: {app_id}/{group_name}")
        rule = matches[0]
        changed = False
        for field in ("matches", "anyMatches", "allMatches", "excludeMatches"):
            if field in rule:
                updated = repair_value(rule[field])
                if updated != rule[field]:
                    rule[field] = updated
                    changed = True
        if not changed:
            if management_rule_fingerprint(rule) == repaired_fp:
                continue
            raise ValueError(f"选择器修复未产生预期变化: {app_id}/{group_name}")
        if management_rule_fingerprint(rule) != repaired_fp:
            raise ValueError(f"选择器修复结果与预览指纹不一致: {app_id}/{group_name}")
        stats["management_selector_repairs"] += 1

# 用户批准移除的官方模板不支持规则：只按 APP + 规则组 + key 精确匹配。
APPROVED_UNSUPPORTED_RULES = {
    ("com.huawei.health", "功能类-卡卡领取", 0),
    ("com.jiaohua_browser", "局部广告-关闭个人界面广告", 0),
    ("com.picacomic.fregata", "功能类-关闭本子下面的广告", 0),
    ("com.zhiliaoapp.musically", "全屏广告-好友推荐弹窗", 3),
}


def remove_approved_unsupported_rules(data, stats):
    base = data["base"]
    found = set()
    for app in base.get("apps", []) or []:
        app_id = app.get("id")
        for group in app.get("groups", []) or []:
            group_name = group.get("name")
            kept = []
            for rule in group.get("rules", []) or []:
                identity = (app_id, group_name, rule.get("key")) if isinstance(rule, dict) else None
                if identity in APPROVED_UNSUPPORTED_RULES and rule.get("quickFind") is True:
                    found.add(identity)
                    stats["approved_unsupported_rules_removed"] += 1
                    continue
                kept.append(rule)
            group["rules"] = kept
    if found != APPROVED_UNSUPPORTED_RULES:
        missing = sorted(APPROVED_UNSUPPORTED_RULES - found)
        extra = sorted(found - APPROVED_UNSUPPORTED_RULES)
        raise SystemExit(f"官方不支持规则移除清单与基线不一致，停止构建: missing={missing}, extra={extra}")


def ensure_unique_rule_names(groups, stats):
    """官方模板要求同一规则组内规则名称唯一；仅调整重复项的展示名称，不改规则行为。"""
    for group in groups:
        used = set()
        for rule in group.get("rules", []) or []:
            if not isinstance(rule, dict):
                continue
            name = rule.get("name")
            if not isinstance(name, str) or not name:
                continue
            if name not in used:
                used.add(name)
                continue
            suffix = 2
            candidate = f"{name}（{suffix}）"
            while candidate in used:
                suffix += 1
                candidate = f"{name}（{suffix}）"
            rule["name"] = candidate
            used.add(candidate)
            stats["duplicate_rule_names_renamed"] += 1

def main():
    data = {n: json5.loads(open(p, encoding="utf-8").read()) for n, p, _ in SRC}
    stats = collections.Counter()
    remove_approved_unsupported_rules(data, stats)
    exclusions = load_management_exclusions()
    group_name_overrides = load_group_name_overrides()
    merge_operations = load_management_merge_operations()
    apps_index = collections.defaultdict(lambda: collections.defaultdict(list))
    app_names = {}

    for name, _, _ in SRC:
        for a in data[name].get("apps", []):
            pkg = a.get("id")
            if not pkg:
                continue
            app_names.setdefault(pkg, a.get("name") or pkg)
            for g in a.get("groups", []) or []:
                group_name = g.get("name") or "未命名"
                if (pkg, group_name) in EXCLUDED_APP_GROUPS:
                    continue
                # 保留 custom 用户规则；仅跳过无法安全解释 preKeys 的上游规则组。
                if name not in {"custom", "base"} and has_ambiguous_referenced_source_keys(g.get("rules", [])):
                    stats["upstream_ambiguous_groups_skipped"] += 1
                    continue
                apps_index[pkg][group_name].append((name, g))

    merged_apps = []
    applied_group_name_overrides = set()
    for pkg, gbuckets in apps_index.items():
        final_groups = []
        seen_fp = set()
        for gname, srcs in gbuckets.items():
            # GKD rule.key / preKeys 的编号空间属于各自规则组；不同组允许重复 key。
            rules_out = merge_rules([(s, g.get("rules", []) or []) for s, g in srcs],
                                    stats, "rule")
            if not rules_out:
                continue
            cfg = merge_group_config(srcs)
            fp = hashlib.md5(
                (json.dumps([rule_signature(x) for x in rules_out], ensure_ascii=False)
                 + json.dumps(cfg, sort_keys=True, ensure_ascii=False)).encode()
            ).hexdigest()
            if fp in seen_fp:
                stats["group_dup"] += 1
                continue
            seen_fp.add(fp)
            grp = {"name": gname}
            grp.update(cfg)
            for _, g in srcs:
                if g.get("desc"):
                    grp["desc"] = g["desc"]
                    break
            grp["rules"] = rules_out
            final_groups.append(grp)
        if not final_groups:
            continue
        final_groups = dedupe_across_groups(final_groups, stats)
        final_groups = sanitize_dangling_prekeys(final_groups, stats)
        final_groups = dedupe_duplicate_named_groups(final_groups, stats)
        if pkg == "com.tencent.mm":
            final_groups = merge_wechat_related_groups(final_groups, stats)
            final_groups = consolidate_wechat_original_image_rules(final_groups, stats)
        # preKeys 清理可能令原本不同的规则变成相同行为，故在最后再去重并重映射依赖。
        for group in final_groups:
            group["rules"] = dedupe_post_remap_rules(group.get("rules", []), stats, "rule_final")
        # 应用规则管理器的删除项在每次合并时重新应用，避免上游更新后被删除内容复活。
        if pkg in exclusions["apps"]:
            stats["management_app_excluded"] += 1
            continue
        if pkg in exclusions["deleted_apps"]:
            stats["management_app_deleted"] += 1
            continue
        filtered_groups = []
        for group in final_groups:
            group_name = group.get("name") or "未命名"
            if (pkg, group_name) in exclusions["groups"]:
                stats["management_group_excluded"] += 1
                continue
            if (pkg, group_name) in exclusions["deleted_groups"]:
                # A deliberate re-import from the user's custom source is an explicit
                # request to restore/recreate this exact group. Keep the historical
                # group deletion effective for upstream sources, but allow custom
                # rules through; rule-level deletion fingerprints below still apply.
                explicitly_reimported = any(source_name == "custom" for source_name, _ in gbuckets.get(group_name, []))
                if not explicitly_reimported:
                    stats["management_group_deleted"] += 1
                    continue
                stats["management_group_reimported"] += 1
            # A rule explicitly re-imported through custom/gkd.json5 is an intentional
            # restore action. Do not let stale historical deletedRules fingerprints
            # silently discard that user-supplied rule. Other upstream copies remain
            # subject to the existing exclusion/deletion records.
            custom_rules = []
            for source_name, source_group in gbuckets.get(group_name, []):
                if source_name == "custom":
                    custom_rules.extend(source_group.get("rules", []) or [])
            custom_fingerprints = {
                management_rule_fingerprint(rule) for rule in custom_rules
            }
            before = len(group.get("rules", []) or [])
            kept_rules = []
            for rule in (group.get("rules", []) or []):
                fingerprint = management_rule_fingerprint(rule)
                explicitly_reimported = fingerprint in custom_fingerprints
                if (pkg, group_name, fingerprint) in exclusions["rules"]:
                    continue
                if (pkg, group_name, fingerprint) in exclusions["deleted_rules"] and not explicitly_reimported:
                    continue
                kept_rules.append(rule)
            group["rules"] = kept_rules
            stats["management_rule_excluded"] += before - len(group["rules"])
            stats["management_rule_restored_from_custom"] += sum(
                1 for rule in group["rules"]
                if management_rule_fingerprint(rule) in custom_fingerprints
                and (pkg, group_name, management_rule_fingerprint(rule)) in exclusions["deleted_rules"]
            )
            if group["rules"]:
                filtered_groups.append(group)
        final_groups = filtered_groups
        apply_management_merge_operations(pkg, final_groups, merge_operations, stats)
        apply_management_selector_repairs(pkg, final_groups, merge_operations, exclusions, stats)
        # 所有特殊合并、管理操作完成后再做最终依赖完整性检查，任何异常均阻止发布。
        sanitize_dangling_prekeys(final_groups, stats)
        if not final_groups:
            continue
        ensure_unique_rule_names(final_groups, stats)
        # 改名在合并和排除过滤完成后应用；管理记录仍使用原始名称匹配。
        # 目标名称冲突时中止构建，避免同一应用内出现不可区分的规则组。
        renamed_targets = {}
        for g in final_groups:
            original_name = g.get("name") or "未命名"
            target_name = group_name_overrides.get((pkg, original_name))
            if target_name:
                applied_group_name_overrides.add((pkg, original_name))
                if target_name in renamed_targets and renamed_targets[target_name] != original_name:
                    raise ValueError(
                        f"规则组改名冲突: {pkg} / {original_name} -> {target_name}，"
                        f"与 {renamed_targets[target_name]} 重名"
                    )
                renamed_targets[target_name] = original_name
                g["name"] = target_name
        for i, g in enumerate(final_groups):
            g["key"] = i
        merged_apps.append({"id": pkg, "name": app_names.get(pkg, pkg), "groups": final_groups})
        stats["group_keep"] += len(final_groups)

    missing_name_overrides = set(group_name_overrides) - applied_group_name_overrides
    if missing_name_overrides:
        raise ValueError(
            "规则组改名目标已不存在，拒绝静默忽略: "
            + ", ".join(f"{app}/{name}" for app, name in sorted(missing_name_overrides))
        )

    # ---------- 全局规则组 ----------
    def global_category(gname):
        for c in CATEGORY_NAMES:
            if (gname or "").startswith(c):
                return c
        return "其他"

    # 同名全局组必须跨来源合并：主源 collection 排在 SRC 首位，
    # merge_rules 会优先保留主源规则，再补充其他来源的独有规则。
    # 旧逻辑把主源和补充源分成两个 bucket，导致订阅中出现同名组。
    gbuckets = collections.defaultdict(list)
    for name, _, _ in SRC:
        for g in data[name].get("globalGroups", []) or []:
            merged_name = global_category(g.get("name") or "") + "-全局"
            gbuckets[merged_name].append((name, g))

    merged_globals = []
    for gname, srcs in gbuckets.items():
        rules_out = merge_rules([(s, g.get("rules", []) or []) for s, g in srcs], stats, "grule")
        if not rules_out:
            continue
        cfg = merge_group_config(srcs)
        appmap = {}
        for _, g in srcs:
            for e in g.get("apps", []) or []:
                aid = e.get("id")
                if aid is None:
                    continue
                appmap[aid] = (appmap[aid] and e.get("enable", False)) if aid in appmap else e.get("enable", False)
        if appmap:
            cfg["apps"] = [{"id": k, "enable": v} for k, v in appmap.items()]
        grp = {"name": gname}
        grp.update(cfg)
        grp["rules"] = rules_out
        base_group = next((g for src, g in srcs if src == BASE_GLOBAL_SRC), None)
        if base_group is None:
            grp["enable"] = False  # 只有补充来源的全局组默认关闭，避免误触
        elif "enable" in base_group:
            grp["enable"] = base_group["enable"]
        merged_globals.append(grp)
    merged_globals = sanitize_dangling_prekeys(merged_globals, stats)
    for group in merged_globals:
        group["rules"] = dedupe_post_remap_rules(group.get("rules", []), stats, "grule_final")
    merged_globals = [g for g in merged_globals if g.get("rules")]
    sanitize_dangling_prekeys(merged_globals, stats)
    ensure_unique_rule_names(merged_globals, stats)
    for i, g in enumerate(merged_globals):
        g["key"] = i

    # ---------- 输出 ----------
    from datetime import datetime, timezone
    SUB_ID = 957134
    # 仅当订阅实际内容变化时才生成新版本；仅修改构建脚本/代码时保留现有版本号。
    VERSION = int(datetime.now(timezone.utc).timestamp())
    out = {
        "id": SUB_ID,
        "name": data["base"].get("name", "GKD整合订阅"),
        "version": VERSION,
        "author": data["base"].get("author", "merged"),
        "checkUpdateUrl": data["base"].get("checkUpdateUrl", "https://raw.githubusercontent.com/yf9571341941-cmd/My-GKD-Subscription/main/dist/gkd.version.json5"),
        "supportUri": data["base"].get("supportUri", "https://github.com/yf9571341941-cmd/My-GKD-Subscription/issues"),
        "categories": data["base"].get("categories", CATEGORIES),
        "globalGroups": merged_globals,
        "apps": merged_apps,
    }
    os.makedirs("dist", exist_ok=True)
    previous_path = "dist/gkd.json5"
    try:
        with open(previous_path, encoding="utf-8") as previous_file:
            previous_out = json5.loads(previous_file.read())
        previous_version = int(previous_out.get("version"))
        previous_content = dict(previous_out)
        previous_content.pop("version", None)
        current_content = dict(out)
        current_content.pop("version", None)
        if previous_content == current_content:
            VERSION = previous_version
            out["version"] = VERSION
    except (OSError, TypeError, ValueError):
        pass
    body = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    version_body = '{"id":%d,"version":%d}\n' % (SUB_ID, VERSION)
    open("dist/gkd.json5", "w", encoding="utf-8").write(body)
    open("dist/gkd.version.json5", "w", encoding="utf-8").write(version_body)

    n_rule = sum(len(g["rules"]) for a in merged_apps for g in a["groups"])
    n_grule = sum(len(g["rules"]) for g in merged_globals)
    print("=== 合并结果 ===")
    print("应用数: %d" % len(merged_apps))
    print("应用规则组: %d" % stats["group_keep"])
    print("应用规则数: %d" % n_rule)
    print("全局规则组: %d  全局规则数: %d" % (len(merged_globals), n_grule))
    print("去重丢弃: 应用规则 %d 条 / 全局规则 %d 条 / 重复规则组 %d 个 / 空选择器 %d 条"
          % (stats["rule_dup"], stats["grule_dup"], stats["group_dup"], stats["rule_empty"]))
    print("兼容修复: 字符串规则组 %d 个 / 对象规则组 %d 个 / 非法规则组 %d 个"
          % (stats["rule_string_group"] + stats["grule_string_group"],
             stats["rule_object_group"] + stats["grule_object_group"],
             stats["rule_invalid_group"] + stats["grule_invalid_group"]))
    print("跳过无法安全重映射的上游规则组: %d 个" % stats["upstream_ambiguous_groups_skipped"])
    print("文件大小: %.2f MB" % (len(body.encode("utf-8")) / 1024 / 1024))


if __name__ == "__main__":
    main()

# Final post-sanitization deduplication is validated by CI.
