#!/usr/bin/env python3
"""Only Threads 08:30/19:00/21:30 and X 09:00/15:30/18:00 UK are scheduler slots.

Run: python3 tests/test_slots.py
"""
import datetime as dt
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import topup  # noqa: E402


class SlotGuardTests(unittest.TestCase):
    def test_allowed_slots(self):
        self.assertTrue(topup.allowed_slot("threads", topup.parse_time("2026-12-29T08:30+00:00")))
        self.assertTrue(topup.allowed_slot("threads", topup.parse_time("2026-12-29T19:00+00:00")))
        self.assertTrue(topup.allowed_slot("threads", topup.parse_time("2026-12-29T21:30+00:00")))
        self.assertTrue(topup.allowed_slot("x", topup.parse_time("2026-12-29T09:00+00:00")))
        self.assertTrue(topup.allowed_slot("x", topup.parse_time("2026-12-29T15:30+00:00")))
        self.assertTrue(topup.allowed_slot("x", topup.parse_time("2026-12-29T18:00+00:00")))

    def test_removed_slots_are_blocked(self):
        self.assertFalse(topup.allowed_slot("x", topup.parse_time("2026-12-29T11:00+00:00")))
        self.assertFalse(topup.allowed_slot("x", topup.parse_time("2026-12-29T21:00+00:00")))
        self.assertFalse(topup.allowed_slot("x", topup.parse_time("2026-12-29T21:30+00:00")))
        self.assertFalse(topup.allowed_slot("threads", topup.parse_time("2026-12-29T15:30+00:00")))
        self.assertFalse(topup.allowed_slot("x", topup.parse_time("2026-12-29T08:30+00:00")))
        self.assertFalse(topup.allowed_slot("threads", topup.parse_time("2026-12-29T09:00+00:00")))
        self.assertFalse(topup.allowed_slot("x", topup.parse_time("2026-12-29T13:00+00:00")))
        self.assertFalse(topup.allowed_slot("threads", topup.parse_time("2026-12-29T13:00+00:00")))

    def test_unpublished_posts_use_only_allowed_slots(self):
        now = dt.datetime.now(dt.timezone.utc)
        with open(os.path.join(ROOT, "posts", "posts.json"), encoding="utf-8") as f:
            planned = json.load(f)["posts"]
        bad = []
        future = 0
        for post in planned:
            due = topup.parse_time(post["at"])
            if due <= now:
                continue
            future += 1
            for ch in post.get("channels") or []:
                if not topup.allowed_slot(ch, due):
                    bad.append(post["id"])
        self.assertGreater(future, 0)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
