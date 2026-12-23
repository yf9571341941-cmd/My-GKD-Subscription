import json5, collections, json

d = json5.loads(open("dist/gkd.json5", encoding="utf-8").read())
apps = d["apps"]

err = []
# 1. app 去重
ids = [a["id"] for a in apps]
if len(ids) != len(set(ids)):
    dup = [k for k, v in collections.Counter(ids).items() if v > 1]
    err.append(f"应用包名重复: {dup[:5]}")


# 1b. 规则组名称唯一（应用内与全局）
for a in apps:
    names = [g.get("name") for g in a.get("groups", [])]
    dup_names = [n for n, count in collections.Counter(names).items() if count > 1]
    if dup_names:
        err.append(f"应用内同名规则组: {a['id']} -> {dup_names[:5]}")
global_names = [g.get("name") for g in d.get("globalGroups", [])]
dup_global = [n for n, count in collections.Counter(global_names).items() if count > 1]
if dup_global:
    err.append(f"全局同名规则组: {dup_global}")

# 2. 组内 key 唯一 + preKeys 可解析
bad_prekey = 0
for a in apps:
    gkeys = [g["key"] for g in a["groups"]]
    if len(gkeys) != len(set(gkeys)):
        err.append(f"规则组 key 重复: {a['id']}")
    for g in a["groups"]:
        rkeys = [r.get("key") if isinstance(r, dict) else None for r in g["rules"]]
        rkeys = [k for k in rkeys if k is not None]
        if len(rkeys) != len(set(rkeys)):
            err.append(f"规则 key 重复: {a['id']}/{g['name']}")
        valid = set(rkeys)
        for r in g["rules"]:
            if isinstance(r, dict) and "preKeys" in r:
                pk = r["preKeys"]
                pk = [pk] if isinstance(pk, int) else pk
                miss = [p for p in pk if p not in valid]
                if miss:
                    bad_prekey += 1
                    if bad_prekey <= 3:
                        err.append(f"preKeys 指向不存在: {a['id']}/{g['name']} -> {miss}")

# 全局规则组也执行相同的 key / preKeys 检查，避免只验证应用规则。
global_groups = d.get("globalGroups", [])
global_gkeys = [g.get("key") for g in global_groups]
if len(global_gkeys) != len(set(global_gkeys)):
    err.append("全局规则组 key 重复")
for g in global_groups:
    rkeys = [r.get("key") if isinstance(r, dict) else None for r in g.get("rules", [])]
    rkeys = [k for k in rkeys if k is not None]
    if len(rkeys) != len(set(rkeys)):
        err.append(f"全局规则 key 重复: {g.get('name')}")
    valid = set(rkeys)
    for r in g.get("rules", []):
        if isinstance(r, dict) and "preKeys" in r:
            pk = r["preKeys"]
            pk = [pk] if isinstance(pk, int) else pk
            miss = [p for p in pk if p not in valid]
            if miss:
                bad_prekey += 1
                if bad_prekey <= 3:
                    err.append(f"全局 preKeys 指向不存在: {g.get('name')} -> {miss}")

# 3. 每条规则都必须有触发条件
no_match = 0
for a in apps:
    for g in a["groups"]:
        for r in g["rules"]:
            if isinstance(r, str):
                continue
            if not r.get("matches") and not r.get("anyMatches"):
                no_match += 1
for g in global_groups:
    for r in g.get("rules", []):
        if isinstance(r, str):
            continue
        if not r.get("matches") and not r.get("anyMatches"):
            no_match += 1
if no_match:
    err.append(f"无 matches 的规则: {no_match} 条")

# 4. 规则组名 -> 分类归属覆盖
catnames = [c["name"] for c in d["categories"]]
uncat = collections.Counter()
for a in apps:
    for g in a["groups"]:
        n = g["name"]
        if not any(n.startswith(c) for c in catnames):
            uncat[n.split("-")[0]] += 1
print("未归入任何分类的规则组前缀 TOP15:", uncat.most_common(15))

# 5. 每应用规则数分布
cnt = sorted(((len([r for g in a["groups"] for r in g["rules"]]), a["id"], a["name"]) for a in apps), reverse=True)
print("\n规则数最多的应用 TOP10:")
for c, i, n in cnt[:10]:
    print(f"  {c:5d}  {i}  ({n})")

# 6. 全局组
print("\n全局规则组:")
for g in d["globalGroups"]:
    print(f"  key={g['key']} name={g['name']} rules={len(g['rules'])} enable={g.get('enable', '默认开')}")

# 7. 体积构成
s_all = len(open("dist/gkd.json5", encoding="utf-8").read())
meta = 0
for a in apps:
    for g in a["groups"]:
        for r in g["rules"]:
            if isinstance(r, dict):
                if "snapshotUrls" in r:
                    meta += len(json.dumps(r["snapshotUrls"], ensure_ascii=False))
                if "exampleUrls" in r:
                    meta += len(json.dumps(r["exampleUrls"], ensure_ascii=False))
print(f"\n文件字符数: {s_all}  其中 snapshotUrls+exampleUrls 约占 {meta} ({meta/s_all*100:.1f}%)")


# 8. 改名覆盖配置完整性（仅校验，不改变订阅版本号策略）
override_path = "management/group-name-overrides.json"
if __import__("os").path.exists(override_path):
    overrides = json.load(open(override_path, encoding="utf-8")).get("overrides", [])
    seen_override_ids = set()
    for item in overrides:
        if not isinstance(item, dict):
            err.append("规则组改名配置存在非对象条目")
            continue
        aid = str(item.get("appId") or "").strip()
        old_name = str(item.get("originalName") or "").strip()
        new_name = str(item.get("newName") or "").strip()
        identity = (aid, old_name)
        if not aid or not old_name or not new_name:
            err.append("规则组改名配置存在空 appId / originalName / newName")
        if identity in seen_override_ids:
            err.append(f"规则组改名配置重复: {aid}/{old_name}")
        seen_override_ids.add(identity)


# 9. 持久化合并操作配置结构校验
merge_path = "management/merge-operations.json"
if __import__("os").path.exists(merge_path):
    merge_cfg = json.load(open(merge_path, encoding="utf-8"))
    for op in merge_cfg.get("ruleMerges", []) or []:
        if not op.get("appId") or not op.get("groupName"):
            err.append("细分规则合并缺少 appId / groupName")
        fps = op.get("sourceFingerprints", [])
        merged = op.get("mergedRule")
        if not isinstance(fps, list) or len(fps) < 2 or len(fps) != len(set(fps)):
            err.append("细分规则合并 sourceFingerprints 无效")
        if not isinstance(merged, dict) or not isinstance(merged.get("anyMatches"), list) or "matches" in merged:
            err.append("细分规则合并结果必须是 anyMatches 规则")
    for op in merge_cfg.get("groupMerges", []) or []:
        names = op.get("sourceGroupNames", [])
        if not op.get("appId") or not isinstance(names, list) or len(names) < 2 or len(names) != len(set(names)) or not str(op.get("targetName") or "").strip():
            err.append("规则组合并配置无效")

print("\n错误:", err if err else "无")
if err:
    raise SystemExit(1)
print("应用数:", len(apps), " 规则组:", sum(len(a['groups']) for a in apps),
      " 规则数:", sum(len(g['rules']) for a in apps for g in a['groups']))
