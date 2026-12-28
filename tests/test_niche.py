#!/usr/bin/env python3
"""Future posts must stay inside the AI automation niche.

Run: python3 tests/test_niche.py
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import topup  # noqa: E402


class NicheGuardTests(unittest.TestCase):
    def test_ai_automation_posts_are_kept(self):
        self.assertTrue(topup.niche_ok(
            "A missing field is a useful test for any AI automation."
        ))
        self.assertTrue(topup.niche_ok(
            "Self hosted n8n keeps costs low if someone handles updates."
        ))
        self.assertTrue(topup.niche_ok(
            "Zapier is simpler but costs grow with volume. Make sits in between."
        ))

    def test_life_example_is_fine_when_the_post_is_about_an_ai_agent(self):
        self.assertTrue(topup.niche_ok(
            "A test for an AI booking agent. Change the party size from four to six "
            "after the booking is confirmed."
        ))

    def test_travel_and_lifestyle_main_topics_are_rejected(self):
        self.assertFalse(topup.niche_ok(
            "A different question for travel planning. If an AI agent replans a trip "
            "after a delay, should it tell you what it changed?"
        ))
        self.assertFalse(topup.niche_ok(
            "A late arrival is a useful test for any AI travel planner."
        ))
        self.assertFalse(topup.niche_ok(
            "An AI assistant offers to plan your weekly food shop within a set budget."
        ))
        self.assertFalse(topup.niche_ok(
            "Weekend cinema plans and a long walk by the river."
        ))

    def test_unpublished_posts_file_is_on_niche(self):
        import datetime as dt
        import json
        now = dt.datetime.now(dt.timezone.utc)
        with open(os.path.join(ROOT, "posts", "posts.json"), encoding="utf-8") as f:
            planned = json.load(f)["posts"]
        future = [p for p in planned if topup.parse_time(p["at"]) > now]
        self.assertGreater(len(future), 0)
        off = [p["id"] for p in future if not topup.niche_ok(p["text"])]
        self.assertEqual(off, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
