#!/usr/bin/env python3
"""Post text sent to Buffer is lowercase, except URLs.

Run: python3 tests/test_lowercase.py
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import topup  # noqa: E402


class LowercasePostTextTests(unittest.TestCase):
    def test_lowercases_first_letter_names_acronyms_and_hashtags(self):
        src = "Give an AI agent one job. Ask OpenAI. #SmallBusiness"
        self.assertEqual(
            topup.lowercase_post_text(src),
            "give an ai agent one job. ask openai. #smallbusiness",
        )

    def test_leaves_http_urls_untouched(self):
        src = "Read more at https://Example.com/Path?Q=AI and HTTPS://Keep.Me/X then AI."
        self.assertEqual(
            topup.lowercase_post_text(src),
            "read more at https://Example.com/Path?Q=AI and HTTPS://Keep.Me/X then ai.",
        )

    def test_empty_and_already_lowercase(self):
        self.assertEqual(topup.lowercase_post_text(""), "")
        self.assertIsNone(topup.lowercase_post_text(None))
        self.assertEqual(topup.lowercase_post_text("already lower"), "already lower")

    def test_match_key_is_case_insensitive(self):
        self.assertEqual(topup.match_key("Hello  AI"), topup.match_key("hello ai"))
        self.assertNotEqual(topup.norm("Hello"), topup.norm("hello"))

    def test_index_matches_mixed_case_buffer_text(self):
        due = topup.parse_time("2026-12-29T09:00+00:00")
        idx = topup.ChannelIndex([{
            "id": "buf-1",
            "status": "scheduled",
            "dueAt": "2026-12-29T09:00:00.000Z",
            "channelId": "x",
            "text": "Before Adding an AI Assistant",
        }])
        found = idx.find("before adding an ai assistant", due)
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], "buf-1")
        sent = topup.ChannelIndex([{
            "id": "buf-2",
            "status": "sent",
            "dueAt": "2026-12-28T09:00:00.000Z",
            "channelId": "x",
            "text": "A Buffer in an AI Agent Travel Plan",
        }])
        self.assertIsNotNone(sent.sent_match("a buffer in an ai agent travel plan"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
