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
        self.assertEqual(cutoff, 16)

        by_clock = {}
        both = threads_only = 0
        for post in planned:
            due = at(post["at"])
            local = due.astimezone(topup.LONDON)
            # The file itself still lists both channels, including the evening slots.
            self.assertEqual(post["channels"], ["x", "threads"], post["id"])
            selected, unknown, skipped = topup.select_channels(
                post["channels"], due, KNOWN, cutoff)
            self.assertEqual(unknown, [], post["id"])
            clock = local.strftime("%H:%M")
            by_clock.setdefault(clock, set()).add(tuple(selected))
            if local.timetz().replace(tzinfo=None) < dt.time(cutoff, 0):
                self.assertEqual(selected, ["x", "threads"], post["id"])
                self.assertEqual(skipped, 0, post["id"])
                both += 1
            else:
                self.assertEqual(selected, ["threads"], post["id"])
                self.assertEqual(skipped, 1, post["id"])
                threads_only += 1

        self.assertEqual(by_clock["08:30"], {("x", "threads")})
        self.assertEqual(by_clock["11:30"], {("x", "threads")})
        self.assertEqual(by_clock["15:30"], {("x", "threads")})
        self.assertEqual(by_clock["17:30"], {("threads",)})
        self.assertEqual(by_clock["19:30"], {("threads",)})
        self.assertEqual(by_clock["21:30"], {("threads",)})
        self.assertGreater(both, 0)
        self.assertGreater(threads_only, 0)
        self.assertEqual(both + threads_only, len(planned))
        print(
            f"dry-check posts={len(planned)} before_16:00_london_on=x+threads ({both}) "
            f"at_or_after_16:00_london_on=threads ({threads_only})"
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
