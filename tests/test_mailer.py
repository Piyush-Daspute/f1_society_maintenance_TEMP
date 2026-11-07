import os
import unittest
from unittest.mock import patch

from app import mailer


class MailerTests(unittest.TestCase):
    @patch("app.mailer.requests.post")
    def test_resend_request_uses_https_api_and_attachment(self, post):
        response = post.return_value
        response.raise_for_status.return_value = None
        with patch.dict(
            os.environ,
            {"RESEND_API_KEY": "test-key"},
            clear=False,
        ):
            mailer.send(
                {"sender": "verified@example.com", "sender_name": "Society"},
                "owner@example.com",
                "Receipt",
                "Payment received",
                b"pdf",
                "receipt.pdf",
            )

        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], mailer.RESEND_URL)
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-key")
        self.assertEqual(kwargs["json"]["from"], "Society <verified@example.com>")
        self.assertEqual(kwargs["json"]["to"], ["owner@example.com"])
        self.assertEqual(kwargs["json"]["attachments"][0]["filename"], "receipt.pdf")
        response.raise_for_status.assert_called_once_with()

    def test_missing_api_key_is_explicit(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "RESEND_API_KEY"):
                mailer.send(
                    {"sender": "verified@example.com", "sender_name": "Society"},
                    "owner@example.com",
                    "Receipt",
                    "Payment received",
                )


if __name__ == "__main__":
    unittest.main()
