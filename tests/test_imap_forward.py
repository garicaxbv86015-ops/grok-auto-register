import email as email_module
import unittest
from base64 import b64encode
from email.message import EmailMessage
from unittest.mock import patch

import grok_register_ttk as app


def _utf8_b64_word(text):
    return "=?utf-8?b?" + b64encode(text.encode("utf-8")).decode("ascii") + "?="


class FakeIMAP:
    """Minimal IMAP4 stand-in: serves a fixed list of RFC822 messages."""

    def __init__(self, messages):
        self._messages = messages

    def login(self, *args, **kwargs):
        return ("OK", [None])

    def _simple_command(self, *args, **kwargs):
        return ("OK", [None])

    def select(self, name="INBOX"):
        return ("OK", [str(len(self._messages))])

    def search(self, charset, query):
        ids = [str(i + 1).encode() for i in range(len(self._messages))]
        return ("OK", [b" ".join(ids)])

    def fetch(self, msg_id, spec):
        idx = int(msg_id) - 1
        raw = self._messages[idx]
        return ("OK", [(b"%d (RFC822)" % (idx + 1), raw)])

    def store(self, *args, **kwargs):
        return ("OK", [None])

    def logout(self):
        return ("OK", [None])


class ImapForwardTests(unittest.TestCase):
    def setUp(self):
        self.original_config = app.config.copy()

    def tearDown(self):
        app.config = self.original_config

    def _set_imap_config(self):
        app.config.update({
            "email_provider": "imap_forward",
            "forward_domain": "vitassk.com",
            "imap_server": "imap.example.com",
            "imap_email": "recv@example.com",
            "imap_password": "pwd",
            "imap_port": 993,
            "imap_inbox": "INBOX",
        })

    def test_imap_forward_get_email_and_token_uses_forward_domain(self):
        self._set_imap_config()
        addr, token = app.imap_forward_get_email_and_token()
        self.assertTrue(addr.endswith("@vitassk.com"))
        self.assertEqual(len(addr.split("@")[0]), 10)
        self.assertEqual(token, "imap_forward")

    def test_imap_forward_get_email_and_token_strips_leading_at(self):
        app.config.update({"forward_domain": "@vitassk.com"})
        addr, _ = app.imap_forward_get_email_and_token()
        self.assertTrue(addr.endswith("@vitassk.com"))

    def test_imap_forward_get_email_and_token_requires_domain(self):
        app.config.update({"forward_domain": ""})
        with self.assertRaises(Exception):
            app.imap_forward_get_email_and_token()

    def test_get_email_and_token_routes_to_imap_forward(self):
        app.config["email_provider"] = "imap_forward"
        with patch.object(
            app, "imap_forward_get_email_and_token", return_value=("a@b.com", "imap_forward")
        ) as mock_fn:
            result = app.get_email_and_token()
        mock_fn.assert_called_once_with()
        self.assertEqual(result, ("a@b.com", "imap_forward"))

    def test_get_oai_code_routes_to_imap_forward(self):
        app.config["email_provider"] = "imap_forward"
        with patch.object(app, "imap_forward_get_oai_code", return_value="ABC-123") as mock_fn:
            code = app.get_oai_code("imap_forward", "a@vitassk.com")
        mock_fn.assert_called_once()
        self.assertEqual(code, "ABC-123")

    def test_imap_message_matches_by_to_header(self):
        msg = EmailMessage()
        msg["To"] = "Some User <someuser@vitassk.com>"
        self.assertTrue(app.imap_message_matches(msg, "someuser@vitassk.com"))

    def test_imap_message_matches_by_delivered_to_header(self):
        msg = EmailMessage()
        msg["Delivered-To"] = "forwarded@vitassk.com"
        self.assertTrue(app.imap_message_matches(msg, "forwarded@vitassk.com"))

    def test_imap_message_matches_by_body(self):
        msg = EmailMessage()
        msg.set_content("hello someuser@vitassk.com please verify")
        self.assertTrue(app.imap_message_matches(msg, "someuser@vitassk.com", "hello someuser@vitassk.com"))

    def test_imap_message_matches_returns_true_when_no_expected(self):
        msg = EmailMessage()
        self.assertTrue(app.imap_message_matches(msg, ""))

    def test_imap_message_matches_false_on_unrelated_mail(self):
        msg = EmailMessage()
        msg["To"] = "other@example.com"
        msg.set_content("nothing relevant here")
        self.assertFalse(app.imap_message_matches(msg, "someuser@vitassk.com", "nothing relevant here"))

    def test_imap_decode_header_plain_text(self):
        self.assertEqual(app.imap_decode_header("ABC-123 xAI"), "ABC-123 xAI")

    def test_imap_decode_header_utf8_encoded(self):
        encoded = _utf8_b64_word("xAI 验证码")
        self.assertEqual(app.imap_decode_header(encoded), "xAI 验证码")

    def test_imap_get_body_single_part(self):
        msg = EmailMessage()
        msg.set_content("Your verification code is ABC-123")
        body = app.imap_get_body(msg)
        self.assertIn("ABC-123", body)

    def test_imap_get_body_multipart_prefers_text(self):
        msg = email_module.message_from_string(
            'Content-Type: multipart/alternative; boundary="b"\r\n\r\n'
            "--b\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n\r\n"
            "plain code ABC-123\r\n"
            "--b\r\n"
            "Content-Type: text/html; charset=utf-8\r\n\r\n"
            "<p>html code ABC-123</p>\r\n"
            "--b--\r\n"
        )
        body = app.imap_get_body(msg)
        self.assertIn("plain code ABC-123", body)
        self.assertIn("html code ABC-123", body)

    def test_imap_forward_extracts_code_from_forwarded_mail(self):
        self._set_imap_config()
        raw = (
            b"From: xAI <noreply@x.ai>\r\n"
            b"To: someuser@vitassk.com\r\n"
            b"Subject: ABC-123 xAI\r\n"
            b"Content-Type: text/plain; charset=utf-8\r\n"
            b"\r\n"
            b"Enter this verification code: ABC-123\r\n"
        )
        fake = FakeIMAP([raw])
        with patch.object(app, "imap_connect", return_value=fake):
            code = app.imap_forward_get_oai_code(
                "imap_forward",
                "someuser@vitassk.com",
                timeout=6,
                poll_interval=1,
            )
        self.assertEqual(code, "ABC-123")

    def test_imap_forward_raises_on_login_failure(self):
        self._set_imap_config()

        def _fail_connect():
            raise Exception("LOGIN Login error or password error")

        with patch.object(app, "imap_connect", side_effect=_fail_connect):
            with self.assertRaises(Exception) as ctx:
                app.imap_forward_get_oai_code(
                    "imap_forward", "someuser@vitassk.com", timeout=3, poll_interval=1
                )
        self.assertIn("IMAP 登录失败", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
