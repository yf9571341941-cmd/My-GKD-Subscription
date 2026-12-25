import unittest
from collections import Counter

from merge_gkd import (
    merge_group_config, rule_signature, merge_rules,
    management_rule_fingerprint, sanitize_dangling_prekeys,
)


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

    def test_conflicting_unreferenced_source_key_is_reassigned_safely(self):
        stats = Counter()
        result = merge_rules(
            [("custom", [
                {"key": 3, "matches": "[text='A']", "action": "click"},
                {"key": 3, "matches": "[text='B']", "action": "click"},
            ])],
            stats, "rule",
        )
        self.assertEqual(2, len(result))
        self.assertEqual({"[text='A']", "[text='B']"}, {r["matches"] for r in result})
        keys = [r["key"] for r in result]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertIn(3, keys)
        self.assertEqual(1, stats["rule_conflicting_unreferenced_key_reassigned"])

    def test_conflicting_source_key_referenced_by_prekeys_fails_closed(self):
        stats = Counter()
        with self.assertRaisesRegex(ValueError, "重复且被 preKeys 引用"):
            merge_rules(
                [("custom", [
                    {"key": 3, "matches": "[text='A']"},
                    {"key": 3, "matches": "[text='B']"},
                    {"key": 4, "matches": "[text='C']", "preKeys": [3]},
                ])],
                stats, "rule",
            )

    def test_multi_level_prekeys_chain_is_preserved(self):
        stats = Counter()
        result = merge_rules(
            [("custom", [
                {"key": 3, "matches": "[text='A']", "action": "click"},
                {"key": 4, "matches": "[text='B']", "preKeys": [3], "action": "click"},
                {"key": 5, "matches": "[text='C']", "preKeys": [4], "action": "click"},
            ])],
            stats, "rule",
        )
        by_key = {r["key"]: r for r in result}
        self.assertEqual([3], by_key[4]["preKeys"])
        self.assertEqual([4], by_key[5]["preKeys"])
        sanitize_dangling_prekeys([{"name": "chain", "rules": result}], Counter())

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

    def test_valid_prekeys_remain_unchanged(self):
        groups = [{"name": "测试组", "rules": [
            {"key": 1, "matches": "[text='A']"},
            {"key": 2, "matches": "[text='B']", "preKeys": [1]},
        ]}]
        sanitize_dangling_prekeys(groups, Counter())
        self.assertEqual([1], groups[0]["rules"][1]["preKeys"])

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
