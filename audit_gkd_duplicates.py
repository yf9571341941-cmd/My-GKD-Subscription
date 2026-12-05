#!/usr/bin/env python3
"""Read-only semantic duplicate audit for the generated GKD subscription.

This script never edits or removes rules. It writes a JSON report so every
candidate can be reviewed before any destructive deduplication is considered.
"""
import collections
import json
import json5
from pathlib import Path

INPUT = Path("dist/gkd.json5")
OUTPUT = Path("dist/dedup-audit-report.json")
DISPLAY_ONLY = {
    "key", "name", "desc", "snapshotUrls", "excludeSnapshotUrls",
    "exampleUrls",
}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def normalize_rule(rule):
    if isinstance(rule, str):
        return {"matches": rule.strip()}
    if isinstance(rule, dict):
        return rule
    return {"__invalid_rule_value__": rule}


def signature(rule):
    rule = normalize_rule(rule)
    return canonical({k: v for k, v in rule.items() if k not in DISPLAY_ONLY})


def context_signature(group):
    # Keep every execution-context field; only labels and the rule payload
    # are excluded. Different timing/action contexts are never conflated.
    context = {k: v for k, v in group.items()
               if k not in {"name", "key", "desc", "rules"}}
    return canonical(context)


def audit_groups(groups, owner, scope, report):
    seen = {}
    for gi, group in enumerate(groups or []):
        raw_rules = group.get("rules", [])
        if isinstance(raw_rules, str) or isinstance(raw_rules, dict):
            report["malformed_rule_groups"].append({
                "owner": owner, "scope": scope, "group": group.get("name"),
                "group_index": gi, "rules_type": type(raw_rules).__name__,
            })
            rules = [raw_rules]
        elif isinstance(raw_rules, list):
            rules = raw_rules
        else:
            report["malformed_rule_groups"].append({
                "owner": owner, "scope": scope, "group": group.get("name"),
                "group_index": gi, "rules_type": type(raw_rules).__name__,
            })
            rules = []

        group_context = context_signature(group)
        local_keys = {
            r.get("key") for r in rules if isinstance(r, dict) and "key" in r
        }
        for ri, raw in enumerate(rules):
            rule = normalize_rule(raw)
            report["rules_scanned"] += 1
            if not isinstance(raw, (str, dict)):
                report["invalid_rule_values"] += 1
                continue
            if isinstance(raw, str):
                report["string_rules"] += 1
            if not (rule.get("matches") or rule.get("anyMatches")):
                report["rules_without_trigger"] += 1

            pk = rule.get("preKeys", [])
            pk = [pk] if isinstance(pk, int) else pk if isinstance(pk, list) else []
            missing = [x for x in pk if x not in local_keys]
            if missing:
                report["broken_prekeys"].append({
                    "owner": owner, "scope": scope,
                    "group": group.get("name"), "rule_key": rule.get("key"),
                    "missing_preKeys": missing,
                })

            sig = (group_context, signature(rule))
            location = {
                "owner": owner, "scope": scope, "group": group.get("name"),
                "group_index": gi, "rule_index": ri, "rule_key": rule.get("key"),
            }
            if sig in seen:
                report["duplicate_candidates"].append({
                    "first": seen[sig], "duplicate": location,
                    "has_preKeys": bool(pk),
                    "note": "候选重复；只报告，不自动删除",
                })
            else:
                seen[sig] = location




def audit_app_group_name_collisions(apps, report):
    """Report repeated group names per package, retaining app identity."""
    for app in apps or []:
        groups_by_name = collections.defaultdict(list)
        for index, group in enumerate(app.get("groups", []) or []):
            rules = group.get("rules", [])
            if not isinstance(rules, list):
                rules = [rules] if isinstance(rules, (str, dict)) else []
            behavior = [signature(rule) for rule in rules
                        if isinstance(rule, (str, dict))]
            context = context_signature(group)
            groups_by_name[group.get("name", "<unnamed>")].append({
                "group_index": index,
                "key": group.get("key"),
                "rule_count": len(rules),
                "unique_behavior_signatures": len(set(behavior)),
                "context_signature": context,
                "behavior_signatures": behavior,
            })
        for name, entries in groups_by_name.items():
            if len(entries) < 2:
                continue
            common = set(entries[0]["behavior_signatures"])
            for entry in entries[1:]:
                common.intersection_update(entry["behavior_signatures"])
            report["app_group_name_collisions"].append({
                "app_id": app.get("id", "?"),
                "app_name": app.get("name", app.get("id", "?")),
                "name": name,
                "group_count": len(entries),
                "groups": [{k: v for k, v in entry.items()
                            if k not in {"context_signature", "behavior_signatures"}}
                           for entry in entries],
                "same_context": len({e["context_signature"] for e in entries}) == 1,
                "shared_rule_signatures_count": len(common),
                "note": "同一应用内同名规则组；需比较规则和上下文，禁止仅按名称自动合并",
            })

def audit_global_group_name_collisions(groups, report):
    """Report same-name global groups without assuming they are safe to merge."""
    by_name = collections.defaultdict(list)
    for index, group in enumerate(groups or []):
        rules = group.get("rules", [])
        if not isinstance(rules, list):
            rules = [rules] if isinstance(rules, (str, dict)) else []
        signatures = [signature(rule) for rule in rules
                      if isinstance(rule, (str, dict))]
        by_name[group.get("name", "<unnamed>")].append({
            "group_index": index,
            "key": group.get("key"),
            "enable": group.get("enable", "default"),
            "rule_count": len(rules),
            "unique_behavior_signatures": len(set(signatures)),
            "behavior_signatures": signatures,
        })

    for name, entries in by_name.items():
        if len(entries) < 2:
            continue
        common = set(entries[0]["behavior_signatures"])
        for entry in entries[1:]:
            common.intersection_update(entry["behavior_signatures"])
        report["global_group_name_collisions"].append({
            "name": name,
            "group_count": len(entries),
            "groups": [{k: v for k, v in entry.items()
                        if k != "behavior_signatures"} for entry in entries],
            "shared_rule_signatures_count": len(common),
            "note": "同名全局组；需比较规则与启用语义，禁止仅按名称自动合并",
        })



def audit_source_group_name_collisions(report):
    """Inspect downloaded upstream files before merge, so same-name groups
    collapsed by the merger are not invisible in the final output."""
    source_report = []
    for path in sorted(Path("gkd").glob("*.json5")):
        try:
            source = json5.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            report["source_read_errors"].append({
                "file": str(path), "error": str(exc),
            })
            continue
        app_collisions = []
        for app in source.get("apps", []) or []:
            by_name = collections.defaultdict(list)
            for idx, group in enumerate(app.get("groups", []) or []):
                by_name[group.get("name", "<unnamed>")].append({
                    "index": idx,
                    "key": group.get("key"),
                    "rule_count": len(group.get("rules", []))
                        if isinstance(group.get("rules", []), list) else 1,
                    "context": context_signature(group),
                    "config": {k: v for k, v in group.items()
                               if k not in {"rules", "key", "name", "desc"}},
                    "behavior_signatures": [signature(rule) for rule in
                        (group.get("rules", []) if isinstance(group.get("rules", []), list)
                         else [group.get("rules")])
                        if isinstance(rule, (str, dict))],
                })
            for name, groups in by_name.items():
                if len(groups) > 1:
                    app_collisions.append({
                        "app_id": app.get("id", "?"),
                        "app_name": app.get("name", app.get("id", "?")),
                        "group_name": name,
                        "groups": [{
                            **{k: v for k, v in g.items()
                               if k != "behavior_signatures"},
                            "unique_behavior_signatures": len(set(g["behavior_signatures"])),
                        } for g in groups],
                        "same_context": len({g["context"] for g in groups}) == 1,
                        "shared_rule_signatures_count": len(
                            set.intersection(*(set(g["behavior_signatures"]) for g in groups))
                        ) if groups else 0,
                        "identical_rule_sets": len({
                            tuple(sorted(set(g["behavior_signatures"]))) for g in groups
                        }) == 1,
                    })
        global_by_name = collections.defaultdict(list)
        for idx, group in enumerate(source.get("globalGroups", []) or []):
            global_by_name[group.get("name", "<unnamed>")].append({
                "index": idx,
                "key": group.get("key"),
                "rule_count": len(group.get("rules", []))
                    if isinstance(group.get("rules", []), list) else 1,
                "context": context_signature(group),
            })
        global_collisions = [
            {"group_name": name, "groups": groups,
             "same_context": len({g["context"] for g in groups}) == 1}
            for name, groups in global_by_name.items() if len(groups) > 1
        ]
        source_report.append({
            "file": str(path),
            "apps_with_duplicate_group_names": app_collisions,
            "duplicate_global_group_names": global_collisions,
        })
    report["source_group_name_audit"] = source_report

def main():
    data = json5.loads(INPUT.read_text(encoding="utf-8"))
    report = {
        "audit": "read-only-semantic-dedup-v1",
        "rules_scanned": 0,
        "string_rules": 0,
        "invalid_rule_values": 0,
        "rules_without_trigger": 0,
        "malformed_rule_groups": [],
        "broken_prekeys": [],
        "duplicate_candidates": [],
        "global_group_name_collisions": [],
        "app_group_name_collisions": [],
        "source_group_name_audit": [],
        "source_read_errors": [],
    }
    for app in data.get("apps", []):
        audit_groups(app.get("groups", []), app.get("id", app.get("name", "?")),
                     "app", report)
    audit_groups(data.get("globalGroups", []), "global", "global", report)
    audit_source_group_name_collisions(report)
    audit_app_group_name_collisions(data.get("apps", []), report)
    audit_global_group_name_collisions(data.get("globalGroups", []), report)

    report["summary"] = {
        "apps": len(data.get("apps", [])),
        "app_groups": sum(len(a.get("groups", [])) for a in data.get("apps", [])),
        "global_groups": len(data.get("globalGroups", [])),
        "duplicate_candidates": len(report["duplicate_candidates"]),
        "malformed_rule_groups": len(report["malformed_rule_groups"]),
        "broken_prekeys": len(report["broken_prekeys"]),
        "global_group_name_collisions": len(report["global_group_name_collisions"]),
        "app_group_name_collisions": len(report["app_group_name_collisions"]),
        "source_files_audited": len(report["source_group_name_audit"]),
        "source_read_errors": len(report["source_read_errors"]),
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print("只读重复审计:", json.dumps(report["summary"], ensure_ascii=False))
    print("详细报告:", OUTPUT)


if __name__ == "__main__":
    main()
