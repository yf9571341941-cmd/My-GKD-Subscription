import unittest
from collections import Counter

from merge_gkd import (
    SRC, merge_group_config, rule_signature, merge_rules,
    has_ambiguous_referenced_source_keys,
    management_rule_fingerprint, sanitize_dangling_prekeys, sanitize_dangling_prekeys_resilient,
    apply_management_merge_operations, consolidate_wechat_original_image_rules,
)


class SourcePriorityTest(unittest.TestCase):
    def test_custom_upload_source_has_highest_priority(self):
        self.assertEqual("custom", SRC[0][0])


class MergeGroupConfigTest(unittest.TestCase):
    def test_activity_ids_are_unioned_across_sources(self):
        cfg = merge_group_config([
            ("collection", {"activityIds": "com.example.Main", "matchRoot": True}),
            ("custom", {"activityIds": ["com.example.Dialog", "com.example.Main"]}),
        ])
        self.assertEqual(
            ["com.example.Main", "com.example.Dialog"],
            cfg["activityIds"],
        )
        self.assertTrue(cfg["matchRoot"])

    def test_single_activity_id_remains_a_string(self):
        cfg = merge_group_config([
            ("collection", {"activityIds": ["com.example.Main"]}),
        ])
        self.assertEqual("com.example.Main", cfg["activityIds"])

    def test_groups_without_activity_ids_remain_unrestricted(self):
        cfg = merge_group_config([
            ("collection", {"matchRoot": True}),
            ("custom", {"desc": "ignored by config merge"}),
        ])
        self.assertNotIn("activityIds", cfg)


class StrictRuleDeduplicationTest(unittest.TestCase):
    def test_only_internal_key_is_ignored(self):
        base = {
            "key": 1, "name": "Rule", "desc": "description",
            "matches": ["[text='OK']"], "snapshotUrls": ["https://a.example"],
            "action": "click",
        }
        same_except_key = dict(base, key=99)
        self.assertEqual(rule_signature(base), rule_signature(same_except_key))

        for field, value in [
            ("name", "Different name"),
            ("desc", "Different description"),
            ("snapshotUrls", ["https://b.example"]),
            ("matches", ["[text='Cancel']"]),
            ("action", "close"),
        ]:
            changed = dict(base, **{field: value})
            self.assertNotEqual(rule_signature(base), rule_signature(changed))

    def test_string_rule_whitespace_is_not_normalized_for_deduplication(self):
        self.assertNotEqual(rule_signature("[text='OK']"), rule_signature(" [text='OK'] "))

    def test_merge_keeps_rules_with_different_metadata_or_selectors(self):
        stats = Counter()
        first = {"key": 1, "name": "First", "matches": "[text='OK']"}
        second = {"key": 2, "name": "Second", "matches": "[text='OK']"}
        third = {"key": 3, "name": "First", "matches": "[text='Cancel']"}
        result = merge_rules([("a", [first]), ("b", [second, third])], stats, "rule")
        self.assertEqual(3, len(result))
        self.assertEqual(0, stats["rule_dup"])

    def test_exact_rule_content_still_deduplicates_despite_different_internal_key(self):
        stats = Counter()
        first = {"key": 1, "name": "Same", "matches": "[text='OK']"}
        second = {"key": 2, "name": "Same", "matches": "[text='OK']"}
        result = merge_rules([("a", [first]), ("b", [second])], stats, "rule")
        self.assertEqual(1, len(result))
        self.assertEqual(1, stats["rule_dup"])



class ManagementMergeSafetyTest(unittest.TestCase):
    def test_stale_historical_merge_source_is_skipped_without_losing_rules(self):
        rules = [
            {"key": 0, "matches": "[text='A']", "action": "click"},
            {"key": 1, "matches": "[text='B']", "action": "click"},
            {"key": 2, "matches": "[text='C']", "action": "click"},
        ]
        operations = {"ruleMerges": [{
            "appId": "com.example",
            "groupName": "测试组",
            "sourceFingerprints": [
                management_rule_fingerprint(rules[0]),
                management_rule_fingerprint(rules[1]),
            ],
            "mergedRule": {
                "key": 0,
                "anyMatches": ["[text='A']", "[text='B']"],
                "action": "click",
            },
        }]}
        # 旧指纹只能匹配到部分源规则，整条旧操作必须跳过。
        groups = [{"name": "测试组", "rules": [rules[0], rules[2]]}]
        before = [dict(rule) for rule in groups[0]["rules"]]
        stats = Counter()

        apply_management_merge_operations("com.example", groups, operations, stats)

        self.assertEqual(before, groups[0]["rules"])
        self.assertEqual(1, stats["management_rule_merge_skipped_incompatible"])


    def test_incompatible_historical_merge_is_skipped_without_losing_rules(self):
        rules = [
            {"key": 1, "matches": "[text='A']", "action": "click"},
            {"key": 2, "matches": "[text='B']", "action": "longClick"},
        ]
        before = [dict(rule) for rule in rules]
        fingerprints = [management_rule_fingerprint(rule) for rule in rules]
        operations = {"ruleMerges": [{
            "appId": "com.example",
            "groupName": "测试组",
            "sourceFingerprints": fingerprints,
            "mergedRule": {
                "key": 1,
                "anyMatches": ["[text='A']", "[text='B']"],
                "action": "click",
            },
        }]}
        groups = [{"name": "测试组", "rules": rules}]
        stats = Counter()

        apply_management_merge_operations("com.example", groups, operations, stats)

        self.assertEqual(before, groups[0]["rules"])
        self.assertEqual(1, stats["management_rule_merge_skipped_incompatible"])


class WechatSpecialMergeKeySafetyTest(unittest.TestCase):
    def test_view_original_image_migration_avoids_keys_used_by_other_groups(self):
        groups = [
            {
                "name": "功能类-自动查看原图",
                "rules": [
                    {"key": 0, "anyMatches": ["[text='查看原图']"]},
                    {"key": 42, "matches": "[text='主组规则']"},
                ],
            },
            {
                "name": "功能类-自动点击[查看原图和视频]",
                "rules": [
                    {"key": 0, "anyMatches": ["[text='查看原图']"]},
                    {"key": 1, "matches": "[text='确认']", "preKeys": [0]},
                ],
            },
            {
                "name": "开屏广告-微信小程序",
                "rules": [{"key": 43, "matches": "[text='关闭']"}],
            },
        ]
        stats = Counter()

        result = consolidate_wechat_original_image_rules(groups, stats)

        all_keys = [
            rule["key"]
            for group in result
            for rule in group.get("rules", [])
            if isinstance(rule, dict) and isinstance(rule.get("key"), int)
        ]
        self.assertEqual(len(all_keys), len(set(all_keys)))
        migrated = next(
            rule
            for group in result
            if group["name"] == "功能类-自动查看原图"
            for rule in group["rules"]
            if rule.get("matches") == "[text='确认']"
        )
        self.assertEqual(0, migrated["preKeys"])
        self.assertEqual(44, migrated["key"])


class RuleDependencySafetyTest(unittest.TestCase):
    def test_prekeys_are_remapped_when_duplicate_source_rule_is_deduplicated(self):
        stats = Counter()
        first = {"key": 1, "matches": "[text='A']", "action": "click"}
        duplicate = {"key": 7, "matches": "[text='A']", "action": "click"}
        dependent = {"key": 8, "matches": "[text='B']", "preKeys": [7], "action": "click"}
        result = merge_rules(
            [("primary", [first]), ("custom", [duplicate, dependent])],
            stats, "rule",
        )
        by_key = {r["key"]: r for r in result}
        self.assertEqual(1, len([r for r in result if r.get("matches") == "[text='A']"]))
        self.assertEqual([1], by_key[8]["preKeys"])

    def test_duplicate_source_key_without_prekeys_is_safely_remapped(self):
        stats = Counter()
        result = merge_rules(
            [("collection", [
                {"key": 3, "matches": "[text='A']"},
                {"key": 3, "matches": "[text='B']"},
            ])],
            stats, "rule",
        )
        self.assertEqual(2, len(result))
        self.assertEqual(2, len({rule["key"] for rule in result}))

    def test_application_keys_are_unique_across_separate_groups(self):
        stats = Counter()
        app_used_keys = set()
        first = merge_rules(
            [("source_a", [{"key": 0, "matches": "[text='A']"}])],
            stats, "rule", used=app_used_keys,
        )
        second = merge_rules(
            [("source_b", [
                {"key": 0, "matches": "[text='B']"},
                {"key": 1, "matches": "[text='C']", "preKeys": [0]},
            ])],
            stats, "rule", used=app_used_keys,
        )

        self.assertEqual([0], [rule["key"] for rule in first])
        self.assertEqual([1, 2], [rule["key"] for rule in second])
        self.assertEqual([0, 1, 2], sorted(app_used_keys))
        self.assertEqual([1], second[1]["preKeys"])

        groups = [
            {"name": "第一组", "rules": first},
            {"name": "第二组", "rules": second},
        ]
        sanitize_dangling_prekeys(groups, stats)

    def test_ambiguous_referenced_source_key_detector(self):
        self.assertTrue(has_ambiguous_referenced_source_keys([
            {"key": 3, "matches": "[text='A']"},
            {"key": 3, "matches": "[text='B']"},
            {"key": 4, "matches": "[text='C']", "preKeys": [3]},
        ]))
        self.assertFalse(has_ambiguous_referenced_source_keys([
            {"key": 3, "matches": "[text='A']"},
            {"key": 3, "matches": "[text='B']"},
        ]))

    def test_duplicate_source_key_referenced_by_prekeys_fails_safely(self):
        stats = Counter()
        with self.assertRaisesRegex(ValueError, "重复且被 preKeys 引用"):
            merge_rules(
                [("collection", [
                    {"key": 3, "matches": "[text='A']"},
                    {"key": 3, "matches": "[text='B']"},
                    {"key": 4, "matches": "[text='C']", "preKeys": [3]},
                ])],
                stats, "rule",
            )

    def test_identical_duplicate_source_key_is_safe_to_deduplicate(self):
        stats = Counter()
        identical = {"key": 3, "matches": "[text='A']", "action": "click"}
        result = merge_rules(
            [("custom", [dict(identical), dict(identical)])],
            stats, "rule",
        )
        self.assertEqual(1, len(result))
        self.assertEqual(1, stats["rule_dup"])

    def test_dangling_prekeys_fail_without_silent_rule_removal(self):
        groups = [{"name": "测试组", "rules": [
            {"key": 4, "matches": "[text='OK']", "preKeys": [99], "action": "click"}
        ]}]
        with self.assertRaisesRegex(ValueError, "preKeys 依赖缺失"):
            sanitize_dangling_prekeys(groups, Counter())
        self.assertEqual(1, len(groups[0]["rules"]))
        self.assertEqual([99], groups[0]["rules"][0]["preKeys"])

    def test_cross_group_prekeys_are_validated_against_app_rule_keys(self):
        groups = [
            {"name": "前置组", "rules": [
                {"key": 1501, "matches": "[text='退出']", "action": "back"},
                {"key": 1502, "matches": "[text='确认']"},
            ]},
            {"name": "依赖组", "rules": [
                {"key": 0, "matches": "[parent=null]", "preKeys": [1501, 1502]},
            ]},
        ]
        sanitize_dangling_prekeys(groups, Counter())
        self.assertEqual([1501, 1502], groups[1]["rules"][0]["preKeys"])

    def test_duplicate_rule_keys_across_groups_fail(self):
        groups = [
            {"name": "组一", "rules": [{"key": 1, "matches": "[text='A']"}]},
            {"name": "组二", "rules": [{"key": 1, "matches": "[text='B']"}]},
        ]
        with self.assertRaisesRegex(ValueError, "应用内规则编号重复"):
            sanitize_dangling_prekeys(groups, Counter())

    def test_valid_prekeys_remain_unchanged(self):
        groups = [{"name": "测试组", "rules": [
            {"key": 1, "matches": "[text='A']"},
            {"key": 2, "matches": "[text='B']", "preKeys": [1]},
        ]}]
        sanitize_dangling_prekeys(groups, Counter())
        self.assertEqual([1], groups[0]["rules"][1]["preKeys"])

    def test_resilient_validation_skips_only_conflicting_group_and_keeps_healthy_groups(self):
        stats = Counter()
        groups = [
            {"name": "正常组", "rules": [
                {"key": 1, "matches": "[text='A']"},
            ]},
            {"name": "异常重复组", "rules": [
                {"key": 1, "matches": "[text='B']"},
            ]},
            {"name": "其他正常组", "rules": [
                {"key": 2, "matches": "[text='C']"},
            ]},
        ]
        result = sanitize_dangling_prekeys_resilient(groups, stats)
        self.assertEqual(["正常组", "其他正常组"], [g["name"] for g in result])
        self.assertEqual(1, stats["invalid_rule_groups_skipped"])

    def test_resilient_validation_removes_only_rules_with_missing_dependencies(self):
        stats = Counter()
        groups = [
            {"name": "正常组", "rules": [
                {"key": 1, "matches": "[text='A']"},
                {"key": 2, "matches": "[text='B']", "preKeys": [1]},
                {"key": 3, "matches": "[text='C']", "preKeys": [99]},
            ]},
            {"name": "其他正常组", "rules": [
                {"key": 4, "matches": "[text='D']"},
            ]},
        ]
        result = sanitize_dangling_prekeys_resilient(groups, stats)
        self.assertEqual(2, len(result[0]["rules"]))
        self.assertEqual([1], result[0]["rules"][1]["preKeys"])
        self.assertEqual("其他正常组", result[1]["name"])
        self.assertEqual(1, stats["invalid_rules_skipped"])

    def test_resilient_validation_removes_cross_group_prekeys_even_if_key_exists_elsewhere(self):
        stats = Counter()
        groups = [
            {"name": "前置组", "rules": [
                {"key": 0, "matches": "[text='前置']"},
            ]},
            {"name": "异常依赖组", "rules": [
                {"key": 1, "matches": "[text='依赖']", "preKeys": [0]},
                {"key": 2, "matches": "[text='正常']"},
            ]},
        ]
        result = sanitize_dangling_prekeys_resilient(groups, stats)
        self.assertEqual(1, len(result[0]["rules"]))
        self.assertEqual(1, len(result[1]["rules"]))
        self.assertEqual("[text='正常']", result[1]["rules"][0]["matches"])
        self.assertEqual(1, stats["invalid_rules_skipped"])

    def test_management_fingerprint_remains_compatible_with_metadata_changes(self):
        base = {"key": 1, "name": "旧名称", "desc": "旧描述",
                "matches": "[text='OK']", "snapshotUrls": ["https://a.example"]}
        changed_metadata = dict(base, key=9, name="新名称",
                                desc="新描述", snapshotUrls=["https://b.example"])
        self.assertEqual(
            management_rule_fingerprint(base),
            management_rule_fingerprint(changed_metadata),
        )
        self.assertNotEqual(
            rule_signature(base), rule_signature(changed_metadata),
        )


if __name__ == "__main__":
    unittest.main()