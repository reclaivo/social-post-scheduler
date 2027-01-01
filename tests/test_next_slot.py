#!/usr/bin/env python3
"""Next-slot computation for the self-chaining slot timer.

ALLOWED_SLOTS in scripts/topup.py is the single source of truth.
Run: python3 tests/test_next_slot.py
"""
import datetime as dt
import os
import sys
import unittest
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import topup  # noqa: E402

LONDON = ZoneInfo("Europe/London")
UTC = dt.timezone.utc


def london(stamp):
    return dt.datetime.fromisoformat(stamp).replace(tzinfo=LONDON)


def utc(stamp):
    return dt.datetime.fromisoformat(stamp).replace(tzinfo=UTC)


class NextSlotTests(unittest.TestCase):
    def test_clocks_come_from_allowed_slots(self):
        clocks = topup.allowed_slot_clocks()
        expected = set()
        for slots in topup.ALLOWED_SLOTS.values():
            expected.update(slots)
        self.assertEqual(clocks, expected)
        self.assertIn((8, 30), clocks)
        self.assertIn((9, 0), clocks)
        self.assertIn((18, 0), clocks)
        self.assertIn((19, 0), clocks)

    def test_friday_night_waits_for_saturday_threads_0830(self):
        now = london("2027-01-01T22:45:00")
        slot = topup.next_slot_london(now)
        self.assertEqual(slot, london("2027-01-02T08:30:00"))
        self.assertEqual(topup.slot_channels(slot), ["threads"])
        plan = topup.plan_slot_wait(now)
        self.assertTrue(plan["capped"])
        self.assertFalse(plan["reached_slot"])
        self.assertEqual(plan["sleep_seconds"], int(topup.MAX_SLOT_SLEEP.total_seconds()))

    def test_slot_stays_current_until_one_minute_after(self):
        just_after = london("2027-01-02T08:30:30")
        self.assertEqual(topup.next_slot_london(just_after), london("2027-01-02T08:30:00"))
        plan = topup.plan_slot_wait(just_after)
        self.assertFalse(plan["capped"])
        self.assertTrue(plan["reached_slot"])
        self.assertEqual(plan["sleep_seconds"], 30)

        at_wake = london("2027-01-02T08:31:00")
        self.assertEqual(topup.next_slot_london(at_wake), london("2027-01-02T09:00:00"))
        self.assertEqual(topup.slot_channels(topup.next_slot_london(at_wake)), ["x"])

    def test_after_morning_x_slot_next_is_evening_x(self):
        now = london("2027-01-02T09:01:00")
        slot = topup.next_slot_london(now)
        self.assertEqual(slot, london("2027-01-02T18:00:00"))
        self.assertEqual(topup.slot_channels(slot), ["x"])

    def test_after_last_slot_rolls_to_next_morning(self):
        now = london("2027-01-02T19:01:00")
        slot = topup.next_slot_london(now)
        self.assertEqual(slot, london("2027-01-03T08:30:00"))

    def test_winter_slot_is_utc_same_clock(self):
        now = utc("2027-01-02T07:00:00")
        slot = topup.next_slot_london(now)
        self.assertEqual(slot.astimezone(UTC), utc("2027-01-02T08:30:00"))
        self.assertEqual(slot.utcoffset(), dt.timedelta(0))

    def test_bst_morning_slot_is_one_hour_ahead_of_utc(self):
        # BST in 2027 starts on 28 March.
        now = london("2027-07-15T08:00:00")
        slot = topup.next_slot_london(now)
        self.assertEqual(slot, london("2027-07-15T08:30:00"))
        self.assertEqual(slot.astimezone(UTC), utc("2027-07-15T07:30:00"))
        self.assertEqual(slot.utcoffset(), dt.timedelta(hours=1))

    def test_spring_forward_night_uses_london_clock(self):
        # 28 March 2027 01:00 GMT -> 02:00 BST. Evening before, next slot is 08:30 BST.
        now = london("2027-03-27T19:01:00")
        slot = topup.next_slot_london(now)
        self.assertEqual(slot, london("2027-03-28T08:30:00"))
        self.assertEqual(slot.astimezone(UTC), utc("2027-03-28T07:30:00"))
        self.assertEqual(slot.utcoffset(), dt.timedelta(hours=1))

        after_x = london("2027-03-28T09:01:00")
        evening = topup.next_slot_london(after_x)
        self.assertEqual(evening, london("2027-03-28T18:00:00"))
        self.assertEqual(evening.astimezone(UTC), utc("2027-03-28T17:00:00"))

    def test_autumn_fallback_night_uses_london_clock(self):
        # 31 October 2027 02:00 BST -> 01:00 GMT. Evening before, next slot is 08:30 GMT.
        now = london("2027-10-30T19:01:00")
        slot = topup.next_slot_london(now)
        self.assertEqual(slot, london("2027-10-31T08:30:00"))
        self.assertEqual(slot.astimezone(UTC), utc("2027-10-31T08:30:00"))
        self.assertEqual(slot.utcoffset(), dt.timedelta(0))

        before_change = london("2027-10-30T18:00:30")
        self.assertEqual(topup.next_slot_london(before_change), london("2027-10-30T18:00:00"))
        after_wake = london("2027-10-30T18:01:00")
        self.assertEqual(topup.next_slot_london(after_wake), london("2027-10-30T19:00:00"))

    def test_uncapped_sleep_when_slot_is_within_limit(self):
        now = london("2027-01-02T04:00:00")
        plan = topup.plan_slot_wait(now)
        self.assertFalse(plan["capped"])
        self.assertTrue(plan["reached_slot"])
        self.assertEqual(plan["slot"], london("2027-01-02T08:30:00"))
        # 04:00 to 08:31 is 4 h 31 min.
        self.assertEqual(plan["sleep_seconds"], 4 * 3600 + 31 * 60)

    def test_cap_is_under_six_hours(self):
        self.assertLess(topup.MAX_SLOT_SLEEP, dt.timedelta(hours=6))
        self.assertEqual(topup.MAX_SLOT_SLEEP, dt.timedelta(hours=5, minutes=45))


class PublishIdempotencyTests(unittest.TestCase):
    def test_sent_text_is_treated_as_already_published(self):
        text = "A retry after a timeout can write the same record twice."
        idx = topup.ChannelIndex([
            {"id": "sent-1", "status": "sent", "dueAt": "2027-01-02T09:00:00.000Z", "text": text},
        ])
        due = topup.parse_time("2027-01-02T09:00:00+00:00")
        self.assertIsNotNone(idx.sent_match(text))
        self.assertIsNotNone(idx.find(text, due))

    def test_queued_text_blocks_a_second_publish(self):
        text = "A retry after a timeout can write the same record twice."
        idx = topup.ChannelIndex([
            {"id": "queued-1", "status": "scheduled", "dueAt": "2027-01-02T09:00:00.000Z", "text": text},
        ])
        due = topup.parse_time("2027-01-02T09:00:00+00:00")
        self.assertIsNone(idx.sent_match(text))
        self.assertIsNotNone(idx.find(text, due))

    def test_thirteen_hundred_owner_post_is_not_a_scheduler_slot(self):
        due = topup.parse_time("2027-01-01T13:00:00+00:00")
        self.assertFalse(topup.allowed_slot("x", due))
        self.assertFalse(topup.allowed_slot("threads", due))
        self.assertTrue(topup.is_thirteen_hundred({"dueAt": "2027-01-01T13:00:00.000Z"}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
