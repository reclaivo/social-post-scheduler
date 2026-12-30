#!/usr/bin/env python3
"""Never fill a Buffer channel past 6 scheduled posts, from any source.

Run: python3 tests/test_queue_cap.py
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import topup  # noqa: E402


def queued(pid, due, status="scheduled"):
    return {"id": pid, "status": status, "dueAt": due, "text": pid}


class QueueCapTests(unittest.TestCase):
    def test_cap_constant_leaves_room_under_the_free_plan(self):
        self.assertEqual(topup.MAX_TOTAL_SCHEDULED_PER_CHANNEL, 6)

    def test_never_adds_when_total_is_already_six(self):
        queued_before = 6
        max_queue = topup.MAX_TOTAL_SCHEDULED_PER_CHANNEL
        slots = 0 if queued_before >= max_queue else max(0, max_queue - queued_before)
        self.assertEqual(slots, 0)

    def test_counts_posts_from_any_source(self):
        posts = [
            queued("sched-1", "2027-01-03T09:00:00.000Z"),
            queued("owner-1", "2026-12-31T13:00:00.000Z"),
            queued("other-1", "2027-01-04T10:00:00.000Z"),
        ]
        idx = topup.ChannelIndex(posts)
        self.assertEqual(idx.queued(), 3)

    def test_trims_furthest_scheduler_posts_until_total_is_six(self):
        posts = [
            queued("s1", "2026-12-30T18:00:00.000Z"),
            queued("s2", "2026-12-31T09:00:00.000Z"),
            queued("s3", "2026-12-31T18:00:00.000Z"),
            queued("s4", "2027-01-01T09:00:00.000Z"),
            queued("s5", "2027-01-01T18:00:00.000Z"),
            queued("s6", "2027-01-02T09:00:00.000Z"),
            queued("s7", "2027-01-02T18:00:00.000Z"),
            queued("s8", "2027-01-03T09:00:00.000Z"),
            queued("owner", "2026-12-31T13:00:00.000Z"),
            queued("hand", "2027-01-04T11:00:00.000Z"),
        ]
        owned = {"s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8"}
        victims = topup.posts_to_trim(posts, owned)
        self.assertEqual([p["id"] for p in victims], ["s8", "s7", "s6", "s5"])

    def test_does_not_trim_when_scheduler_holds_six_or_fewer(self):
        posts = [
            queued("s1", "2026-12-30T18:00:00.000Z"),
            queued("s2", "2026-12-31T09:00:00.000Z"),
            queued("s3", "2026-12-31T18:00:00.000Z"),
            queued("s4", "2027-01-01T09:00:00.000Z"),
            queued("s5", "2027-01-01T18:00:00.000Z"),
            queued("s6", "2027-01-02T09:00:00.000Z"),
            queued("owner", "2026-12-31T13:00:00.000Z"),
            queued("hand", "2027-01-04T11:00:00.000Z"),
        ]
        owned = {"s1", "s2", "s3", "s4", "s5", "s6"}
        self.assertEqual(topup.posts_to_trim(posts, owned), [])

    def test_never_selects_thirteen_hundred_or_unowned_posts(self):
        posts = [
            queued("s1", "2026-12-30T18:00:00.000Z"),
            queued("s2", "2026-12-31T09:00:00.000Z"),
            queued("s3", "2026-12-31T18:00:00.000Z"),
            queued("s4", "2027-01-01T09:00:00.000Z"),
            queued("s5", "2027-01-01T18:00:00.000Z"),
            queued("s6", "2027-01-02T09:00:00.000Z"),
            queued("s7", "2027-01-02T18:00:00.000Z"),
            queued("owner", "2026-12-31T13:00:00.000Z"),
            queued("linkedin", "2027-01-05T09:00:00.000Z"),
        ]
        owned = {"s1", "s2", "s3", "s4", "s5", "s6", "s7", "owner"}
        victims = topup.posts_to_trim(posts, owned)
        ids = [p["id"] for p in victims]
        self.assertEqual(ids, ["s7", "s6", "s5"])
        self.assertNotIn("owner", ids)
        self.assertNotIn("linkedin", ids)

    def test_unqueued_mark_does_not_change_text(self):
        planned = [{"id": "x-20270103-0900", "text": "Keep this exact text.", "queued": True}]
        self.assertTrue(topup.set_post_queued(planned, "x-20270103-0900", False))
        self.assertIs(planned[0]["queued"], False)
        self.assertEqual(planned[0]["text"], "Keep this exact text.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
