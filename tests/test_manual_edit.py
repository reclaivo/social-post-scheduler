#!/usr/bin/env python3
"""A Buffer edit made outside the scheduler wins over posts.json.

Run: python3 tests/test_manual_edit.py
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import topup  # noqa: E402


class ManualEditTests(unittest.TestCase):
    def test_matching_text_is_not_a_manual_edit(self):
        found = {"text": "Same planned text."}
        ent = {"text": "Same planned text."}
        self.assertFalse(topup.buffer_edit_is_manual(found, "Same planned text.", ent))

    def test_scheduler_rewrite_is_not_treated_as_manual(self):
        found = {"text": "Old scheduler text."}
        ent = {"text": "Old scheduler text."}
        self.assertFalse(topup.buffer_edit_is_manual(found, "New planned text.", ent))

    def test_outside_edit_is_detected(self):
        found = {"text": "Edited in Buffer by hand."}
        ent = {"text": "Last text the scheduler wrote."}
        self.assertTrue(topup.buffer_edit_is_manual(found, "Last text the scheduler wrote.", ent))

    def test_writeback_updates_posts_json_entry(self):
        planned = [{"id": "x-20261230-0900", "text": "Old planned text."}]
        self.assertTrue(topup.apply_buffer_text_to_posts(
            planned, "x-20261230-0900", "Edited in Buffer by hand."))
        self.assertEqual(planned[0]["text"], "Edited in Buffer by hand.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
