import unittest
from collections import Counter

from merge_gkd import merge_group_config, rule_signature, merge_rules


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


if __name__ == "__main__":
    unittest.main()
