from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import json5

ROOT = Path(__file__).resolve().parents[1]


def rule_signature(rule: object) -> str:
    if isinstance(rule, str):
        value = {"matches": rule}
    elif isinstance(rule, dict):
        value = {key: item for key, item in rule.items() if key != "key"}
        # Official-template compatibility may append a numeric display suffix
        # to duplicate names; compare the original name for baseline preservation.
        name = value.get("name")
        if isinstance(name, str):
            value["name"] = re.sub(r"（[2-9][0-9]*）$", "", name)
    else:
        value = {"invalid": rule}
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def verify_group_rules(scope: str, baseline_groups: list, output_groups: list) -> tuple[int, int]:
    output_by_name = {group.get("name"): group for group in output_groups}
    missing_groups = [group.get("name") for group in baseline_groups if group.get("name") not in output_by_name]
    if missing_groups:
        raise SystemExit(f"{scope} 丢失规则组: {missing_groups[:10]}")

    baseline_count = 0
    output_count = 0
    for group in baseline_groups:
        name = group.get("name")
        original = Counter(rule_signature(rule) for rule in (group.get("rules") or []))
        current = Counter(
            rule_signature(rule)
            for rule in (output_by_name[name].get("rules") or [])
        )
        missing = original - current
        if missing:
            raise SystemExit(
                f"{scope}/{name} 丢失现有规则行为: {sum(missing.values())} 条"
            )
        baseline_count += sum(original.values())
        output_count += sum(current.values())
    return baseline_count, output_count


def main() -> None:
    baseline = json5.loads((ROOT / "source/base-gkd.json5").read_text(encoding="utf-8"))
    output = json5.loads((ROOT / "dist/gkd.json5").read_text(encoding="utf-8"))

    # These four removals were explicitly approved by the subscription owner.
    approved_removals = {
        ("com.huawei.health", "功能类-卡卡领取", 0),
        ("com.jiaohua_browser", "局部广告-关闭个人界面广告", 0),
        ("com.picacomic.fregata", "功能类-关闭本子下面的广告", 0),
        ("com.zhiliaoapp.musically", "全屏广告-好友推荐弹窗", 3),
    }
    found_removals = set()
    for app in baseline.get("apps") or []:
        for group in app.get("groups") or []:
            kept = []
            for rule in group.get("rules") or []:
                identity = (app.get("id"), group.get("name"), rule.get("key")) if isinstance(rule, dict) else None
                if identity in approved_removals and rule.get("quickFind") is True:
                    found_removals.add(identity)
                    continue
                kept.append(rule)
            group["rules"] = kept
    if found_removals != approved_removals:
        raise SystemExit(
            "已批准移除规则清单与原始基线不一致，停止发布: "
            f"missing={sorted(approved_removals - found_removals)}"
        )

    if baseline.get("id") != 957134 or output.get("id") != 957134:
        raise SystemExit("订阅 ID 不匹配，阻止发布")

    output_apps = {app.get("id"): app for app in (output.get("apps") or [])}
    missing_apps = [
        app.get("id")
        for app in (baseline.get("apps") or [])
        if app.get("id") not in output_apps
    ]
    if missing_apps:
        raise SystemExit(f"正式订阅丢失现有 APP: {missing_apps[:10]}")

    base_app_rules = 0
    output_app_rules = 0
    for app in baseline.get("apps") or []:
        current = output_apps[app["id"]]
        base_count, out_count = verify_group_rules(
            f"{app['id']}",
            app.get("groups") or [],
            current.get("groups") or [],
        )
        base_app_rules += base_count
        output_app_rules += out_count

    base_global, out_global = verify_group_rules(
        "globalGroups",
        baseline.get("globalGroups") or [],
        output.get("globalGroups") or [],
    )

    base_groups = sum(len(app.get("groups") or []) for app in baseline.get("apps") or [])
    out_groups = sum(len(app.get("groups") or []) for app in output.get("apps") or [])
    if len(output_apps) < len(baseline.get("apps") or []) or out_groups < base_groups:
        raise SystemExit("正式订阅 APP 或规则组数量低于迁移基线")

    print(
        "基线完整性通过: "
        f"apps={len(baseline.get('apps') or [])}->{len(output_apps)}, "
        f"groups={base_groups}->{out_groups}, "
        f"appRules={base_app_rules}->{output_app_rules}, "
        f"globalRules={base_global}->{out_global}"
    )


if __name__ == "__main__":
    main()
