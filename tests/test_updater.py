"""Run with: python3 -m unittest discover tests     (nothing is sent to Discord)"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import updater  # noqa: E402

URL = "https://discord.com/api/webhooks/123/secret-token"


def uk(*args):
    return datetime(*args, tzinfo=updater.UK)


class Dates(unittest.TestCase):
    def test_early_in_the_month_the_coming_wipe_is_shown(self):
        for now in (uk(2026, 12, 29), uk(2027, 1, 1), uk(2027, 1, 7, 18, 59)):
            self.assertEqual(updater.wipes_around(now), (uk(2026, 12, 3, 19), uk(2027, 1, 7, 19)))

    def test_moves_on_at_the_moment_of_the_wipe(self):
        self.assertEqual(updater.wipes_around(uk(2027, 1, 7, 19)), (uk(2027, 1, 7, 19), uk(2027, 2, 4, 19)))

    def test_month_starting_on_a_thursday(self):
        self.assertEqual(updater.first_thursday(2026, 1), uk(2026, 1, 1, 19))
        self.assertEqual(updater.wipes_around(uk(2025, 12, 31))[1], uk(2026, 1, 1, 19))

    def test_always_1900_uk_time(self):
        self.assertEqual(updater.first_thursday(2027, 1).astimezone(timezone.utc).hour, 19)
        self.assertEqual(updater.first_thursday(2027, 7).astimezone(timezone.utc).hour, 18)

    def test_every_hour_for_five_years(self):
        wipes = [updater.first_thursday(y, m) for y in range(2025, 2033) for m in range(1, 13)]
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        while now.year < 2031:
            last, following = updater.wipes_around(now)
            self.assertEqual(following, next(w for w in wipes if w > now))
            self.assertEqual(last, [w for w in wipes if w <= now][-1])
            now += timedelta(hours=1)


class Embed(unittest.TestCase):
    def test_colours(self):
        day = 86400
        for days, square in ((8, "🟩"), (7.9, "🟨"), (3, "🟨"), (2.9, "🟥"), (0, "🟥")):
            self.assertEqual(updater.urgency(days * day)[1], square, days)

    def test_progress(self):
        text = lambda now: updater.build_embed(now)["description"]
        self.assertTrue(text(uk(2027, 1, 7, 19)).endswith("⬜" * 10 + " 0%"))
        self.assertTrue(text(uk(2027, 1, 7, 18, 59)).endswith("🟥" * 9 + "⬜ 99%"))

    def test_progress_across_a_clock_change(self):
        last, following = updater.wipes_around(uk(2027, 3, 20))  # the clocks go forward on 28 March
        middle = datetime.fromtimestamp((last.timestamp() + following.timestamp()) / 2, timezone.utc)
        self.assertTrue(updater.build_embed(middle)["description"].endswith(" 50%"))


class Discord(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name) / "message.json"
        self.env = Path(folder.name) / ".env"
        self.env.write_text(f'WEBHOOK_URL="{URL}"\n')
        self.replies, self.calls = [], []
        for patch in (
            mock.patch.object(updater, "STATE_FILE", self.state),
            mock.patch.object(updater, "ENV_FILE", self.env),
            mock.patch.dict(updater.os.environ, clear=True),
            mock.patch.object(updater.requests, "request", self.request),
            mock.patch.object(updater.time, "sleep"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def request(self, method, url, params, json, timeout):
        self.calls.append((method, url, params))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        status, body = reply
        return mock.Mock(status_code=status, json=lambda: body)

    def run_bot(self, *replies):
        self.replies, self.calls = list(replies), []
        result = updater.update(uk(2026, 12, 29))
        self.assertEqual(self.replies, [])
        return result

    def test_first_run_posts_then_edits(self):
        self.run_bot((200, {"id": "55"}))
        self.assertEqual(self.calls, [("POST", URL, {"wait": "true"})])
        self.run_bot((200, {"id": "55"}))
        self.assertEqual(self.calls, [("PATCH", f"{URL}/messages/55", {})])

    def test_existing_message_is_kept_and_replaced_once_if_deleted(self):
        self.env.write_text(f"WEBHOOK_URL={URL}\nMESSAGE_ID=44\n")
        self.run_bot((200, {}))
        self.assertEqual(self.calls[0][1], f"{URL}/messages/44")
        self.run_bot((404, {"code": 10008}), (200, {"id": "66"}))
        self.run_bot((200, {}))
        self.assertEqual(self.calls, [("PATCH", f"{URL}/messages/66", {})])

    def test_changing_the_webhook_starts_again(self):
        self.run_bot((200, {"id": "55"}))
        self.env.write_text("WEBHOOK_URL=https://discord.com/api/webhooks/999/other\n")
        self.run_bot((200, {"id": "77"}))
        self.assertEqual(self.calls[0][0], "POST")

    def test_other_errors_never_post_a_second_message(self):
        self.run_bot((200, {"id": "55"}))
        for reply in ((404, {"code": 10015, "message": "Unknown Webhook"}), (500, {}), (403, {})):
            with self.assertRaises(updater.BotError):
                self.run_bot(reply)
            self.assertEqual([c[0] for c in self.calls], ["PATCH"])

    def test_nothing_is_posted_if_the_id_cannot_be_saved(self):
        with mock.patch.object(updater, "STATE_FILE", self.state.parent / "missing" / "message.json"):
            with self.assertRaises(updater.BotError):
                self.run_bot()
        self.assertEqual(self.calls, [])

    def test_waits_when_rate_limited(self):
        self.run_bot((429, {"retry_after": 1.5}), (200, {"id": "55"}))
        updater.time.sleep.assert_called_once_with(1.5)

    def test_errors_do_not_reveal_the_webhook(self):
        with self.assertRaises(updater.BotError) as caught:
            self.run_bot(updater.requests.ConnectionError(f"failed: {URL}"))
        self.assertNotIn("secret-token", str(caught.exception))

    def test_failure_gives_a_failing_exit_code(self):
        self.replies = [(500, {})]
        with mock.patch("sys.stderr"):
            self.assertEqual(updater.main(), 1)

    def test_settings(self):
        self.env.write_text(f"WEBHOOK_URL={URL}?thread_id=9\n")
        self.run_bot((200, {"id": "55"}))
        self.assertEqual(self.calls, [("POST", URL, {"thread_id": "9", "wait": "true"})])
        for text in ("", "WEBHOOK_URL=https://example.com/x", f"WEBHOOK_URL={URL}\nMESSAGE_ID=abc"):
            self.env.write_text(text)
            with self.assertRaises(updater.BotError):
                updater.load_settings()


if __name__ == "__main__":
    unittest.main()
