#!/usr/bin/env python3
"""X is scheduled only before the London cutoff. Threads keeps every slot.

Run: python3 tests/test_x_cutoff.py
"""
import datetime as dt
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import topup  # noqa: E402


KNOWN = {"x": "x-id", "threads": "threads-id"}


def at(s):
    return topup.parse_time(s)


class XCutoffTests(unittest.TestCase):
    def test_winter_morning_and_afternoon_keep_x(self):
        cutoff = 16
        for stamp in (
            "2026-12-17T08:30+00:00",
            "2026-12-17T11:30+00:00",
            "2026-12-17T15:30+00:00",
            "2026-12-17T15:59+00:00",
        ):
            selected, unknown, skipped = topup.select_channels(
                ["x", "threads"], at(stamp), KNOWN, cutoff)
            self.assertEqual(selected, ["x", "threads"], stamp)
            self.assertEqual(unknown, [])
            self.assertEqual(skipped, 0, stamp)

    def test_winter_evening_and_exact_cutoff_skip_x_only(self):
        cutoff = 16
        for stamp in (
            "2026-12-17T16:00+00:00",
            "2026-12-17T17:30+00:00",
            "2026-12-17T19:30+00:00",
            "2026-12-17T21:30+00:00",
        ):
            selected, unknown, skipped = topup.select_channels(
                ["x", "threads"], at(stamp), KNOWN, cutoff)
            self.assertEqual(selected, ["threads"], stamp)
            self.assertEqual(unknown, [])
            self.assertEqual(skipped, 1, stamp)

    def test_bst_compares_london_clock_not_the_stored_offset(self):
        # July is BST (UTC+1). 15:30 UTC is 16:30 in London, so X is skipped.
        self.assertFalse(topup.schedules_on_x(at("2026-07-15T15:30+00:00"), 16))
        # 14:30 UTC is 15:30 in London, so X is kept.
        self.assertTrue(topup.schedules_on_x(at("2026-07-15T14:30+00:00"), 16))
        # The same London clock times written with a +01:00 offset.
        self.assertTrue(topup.schedules_on_x(at("2026-07-15T15:30+01:00"), 16))
        self.assertFalse(topup.schedules_on_x(at("2026-07-15T16:00+01:00"), 16))
        self.assertFalse(topup.schedules_on_x(at("2026-07-15T17:30+01:00"), 16))
        july_afternoon = at("2026-07-15T15:30+01:00")
        self.assertEqual(july_afternoon.astimezone(topup.LONDON).strftime("%H:%M %Z"), "15:30 BST")
        july_evening = at("2026-07-15T17:30+01:00")
        self.assertEqual(july_evening.astimezone(topup.LONDON).strftime("%H:%M %Z"), "17:30 BST")
        winter = at("2026-12-17T15:30+00:00")
        self.assertEqual(winter.astimezone(topup.LONDON).strftime("%H:%M %Z"), "15:30 GMT")

    def test_cutoff_can_be_turned_off(self):
        self.assertIsNone(topup.x_cutoff_hour(None))
        self.assertIsNone(topup.x_cutoff_hour(24))
        selected, _, skipped = topup.select_channels(
            ["x", "threads"], at("2026-12-17T21:30+00:00"), KNOWN, None)
        self.assertEqual(selected, ["x", "threads"])
        self.assertEqual(skipped, 0)

    def test_cutoff_config_rejects_bad_values(self):
        self.assertEqual(topup.x_cutoff_hour(16), 16)
        self.assertEqual(topup.x_cutoff_hour(0), 0)
        for bad in (True, False, "16", 16.5, -1, 25):
            with self.assertRaises(ValueError):
                topup.x_cutoff_hour(bad)

    def test_posts_file_dry_check(self):
        """posts.json keeps every evening post. Buffer would send X only before 16:00 London."""
        with open(os.path.join(ROOT, "posts", "posts.json"), encoding="utf-8") as f:
            planned = json.load(f)["posts"]
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        cutoff = topup.x_cutoff_hour(cfg["x_cutoff_hour_london"])
        self.assertIsNone(cutoff)

        x_posts = threads_posts = 0
        now = dt.datetime.now(dt.timezone.utc)
        for post in planned:
            due = at(post["at"])
            selected, unknown, skipped = topup.select_channels(
                post["channels"], due, KNOWN, cutoff)
            self.assertEqual(unknown, [], post["id"])
            self.assertEqual(selected, post["channels"], post["id"])
            self.assertEqual(skipped, 0, post["id"])
            if due <= now:
                continue
            if post["channels"] == ["x"]:
                x_posts += 1
            elif post["channels"] == ["threads"]:
                threads_posts += 1
            else:
                self.fail(f"{post['id']} should list one scheduler channel")
        self.assertGreater(x_posts, 0)
        self.assertGreater(threads_posts, 0)
        print(
            f"dry-check posts={len(planned)} x_only={x_posts} threads_only={threads_posts} "
            f"x_cutoff=off"
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
