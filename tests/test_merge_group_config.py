import unittest

from merge_gkd import merge_group_config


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


if __name__ == "__main__":
    unittest.main()
