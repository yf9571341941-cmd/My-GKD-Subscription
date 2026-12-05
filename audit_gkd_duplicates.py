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
    }
    for app in data.get("apps", []):
        audit_groups(app.get("groups", []), app.get("id", app.get("name", "?")),
                     "app", report)
    audit_groups(data.get("globalGroups", []), "global", "global", report)

    report["summary"] = {
        "apps": len(data.get("apps", [])),
        "app_groups": sum(len(a.get("groups", [])) for a in data.get("apps", [])),
        "global_groups": len(data.get("globalGroups", [])),
        "duplicate_candidates": len(report["duplicate_candidates"]),
        "malformed_rule_groups": len(report["malformed_rule_groups"]),
        "broken_prekeys": len(report["broken_prekeys"]),
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print("只读重复审计:", json.dumps(report["summary"], ensure_ascii=False))
    print("详细报告:", OUTPUT)


if __name__ == "__main__":
    main()
