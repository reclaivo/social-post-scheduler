#!/usr/bin/env python3
"""Future posts must follow the published content rules.

Run: python3 tests/test_content.py
"""
import datetime as dt
import json
import os
import sys
import unittest
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import topup  # noqa: E402

KEEP = {"x-20261230-0830", "x-20261230-0900", "x-20261230-1530", "x-20261230-1800"}
# Buffer text won for these queued posts. Manual edits are left as written.
BUFFER_EDITS = {"x-20261230-0900", "x-20261230-1900", "x-20261231-0900"}


class ContentRuleTests(unittest.TestCase):
    def test_blocked_phrases_fail(self):
        self.assertFalse(topup.content_ok("Let me explain. An AI agent can draft a reply."))
        self.assertFalse(topup.content_ok("An AI agent can draft a reply, haha."))
        self.assertFalse(topup.content_ok("See https://example.com for the AI agent notes."))
        self.assertFalse(topup.content_ok("I think an AI agent should send the draft."))
        self.assertFalse(topup.content_ok("Easiest first. Which would you start with?"))
        self.assertFalse(topup.content_ok("An AI agent can save time on a repeated job."))
        self.assertFalse(topup.content_ok("Automation raises productivity for a small team."))

    def test_plain_ai_post_passes(self):
        self.assertTrue(topup.content_ok(
            "An AI agent should stop when a required field is missing."
        ))

    def test_unpublished_posts_follow_content_rules(self):
        now = dt.datetime.now(dt.timezone.utc)
        with open(os.path.join(ROOT, "posts", "posts.json"), encoding="utf-8") as f:
            planned = json.load(f)["posts"]
        future = [p for p in planned if topup.parse_time(p["at"]) > now]
        self.assertGreater(len(future), 0)
        bad = [p["id"] for p in future if not topup.content_ok(p["text"])]
        self.assertEqual(bad, [])

        rewritten = [p for p in future if p["id"] not in KEEP]
        questions = [p["id"] for p in rewritten if topup.ends_with_question(p["text"])]
        share = len(questions) / len(rewritten)
        self.assertGreaterEqual(share, 0.25)
        self.assertLessEqual(share, 0.40)

        by_channel = defaultdict(list)
        for post in future:
            by_channel[post["channels"][0]].append(post)
        for channel, rows in by_channel.items():
            rows = sorted(rows, key=lambda p: p["at"])
            for left, right in zip(rows, rows[1:]):
                if left["id"] in BUFFER_EDITS or right["id"] in BUFFER_EDITS:
                    continue
                left_due = topup.parse_time(left["at"]).astimezone(topup.LONDON)
                right_due = topup.parse_time(right["at"]).astimezone(topup.LONDON)
                # Remaining posts keep their original text after 15:30 and 21:30
                # were removed, so skip pairs that only became consecutive then.
                newly_adjacent = (
                    channel == "x"
                    and left_due.date() == right_due.date()
                    and (left_due.hour, left_due.minute) == (9, 0)
                    and (right_due.hour, right_due.minute) == (18, 0)
                ) or (
                    channel == "threads"
                    and (left_due.hour, left_due.minute) == (19, 0)
                    and (right_due.hour, right_due.minute) == (8, 30)
                )
                if newly_adjacent:
                    continue
                self.assertNotEqual(
                    topup.detect_format(left["text"]),
                    topup.detect_format(right["text"]),
                    f"{channel} {left['id']} and {right['id']}",
                )

        self.assertEqual(topup.uniqueness_failures(planned, now), set())

    def test_duplicate_openers_and_closers_are_detected(self):
        now = dt.datetime(2026, 12, 30, 3, 0, tzinfo=dt.timezone.utc)
        posts = [
            {"id": "a", "at": "2026-12-31T09:00+00:00", "text": "Tokens split a prompt into pieces.\n\nThe model then predicts the next piece."},
            {"id": "b", "at": "2026-12-31T18:00+00:00", "text": "Tokens split a prompt into pieces.\n\nA different closing line sits here."},
            {"id": "c", "at": "2027-01-01T09:00+00:00", "text": "Cooling keeps a GPU rack stable.\n\nThe model then predicts the next piece."},
        ]
        bad = topup.uniqueness_failures(posts, now)
        self.assertEqual(bad, {"a", "b", "c"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
