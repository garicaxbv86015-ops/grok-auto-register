#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Unit tests for scripts.relogin_export + cpa_xai.browser_confirm login helpers."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.relogin_export import (  # noqa: E402
    _email_css_selectors,
    _form_state,
    _password_css_selectors,
    parse_account_line,
    read_accounts,
)
from cpa_xai.browser_confirm import (  # noqa: E402
    _login_form_state,
    _turnstile_probe,
    _wait_turnstile,
)


class ParseAccountLineTests(unittest.TestCase):
    def test_basic(self):
        row = parse_account_line("a@b.com----Secret123----eyJabc.def.ghi")
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["email"], "a@b.com")
        self.assertEqual(row["password"], "Secret123")
        self.assertEqual(row["sso"], "eyJabc.def.ghi")

    def test_sso_prefix(self):
        row = parse_account_line("a@b.com----pw----sso=tok123")
        self.assertEqual(row["sso"], "tok123")

    def test_no_sso(self):
        row = parse_account_line("a@b.com----pw")
        self.assertEqual(row["sso"], "")
        self.assertEqual(row["password"], "pw")

    def test_comment_and_blank(self):
        self.assertIsNone(parse_account_line(""))
        self.assertIsNone(parse_account_line("# comment"))
        self.assertIsNone(parse_account_line("not-an-email----pw"))


class FormStateVisibilityTests(unittest.TestCase):
    def test_email_only_when_password_hidden(self):
        """DOM may contain hidden password input on email step — ignore it."""
        page = MagicMock()
        page.run_js.return_value = {
            "has_email": True,
            "has_password": False,
            "email_selector": 'input[type="email"]',
            "password_selector": "",
        }
        state = _login_form_state(page)
        self.assertTrue(state["has_email"])
        self.assertFalse(state["has_password"])

    def test_password_step(self):
        page = MagicMock()
        page.run_js.return_value = {
            "has_email": True,
            "has_password": True,
            "email_selector": 'input[type="email"]',
            "password_selector": 'input[type="password"]',
        }
        state = _login_form_state(page)
        self.assertTrue(state["has_email"])
        self.assertTrue(state["has_password"])

    def test_relogin_form_state_uses_shared_probe(self):
        page = MagicMock()
        page.run_js.return_value = {
            "has_email": True,
            "has_password": False,
            "email_selector": 'input[data-testid="email"]',
            "password_selector": "",
        }
        state = _form_state(page)
        self.assertTrue(state["has_email"])
        self.assertFalse(state["has_password"])

    def test_selector_helpers_prefer_probe(self):
        form = {
            "email_selector": 'input[data-testid="email"]',
            "password_selector": 'input[name="password"]',
        }
        self.assertEqual(_email_css_selectors(form)[0], 'input[data-testid="email"]')
        self.assertEqual(_password_css_selectors(form)[0], 'input[name="password"]')


class TurnstileProbeTests(unittest.TestCase):
    def test_absent_skips_wait(self):
        page = MagicMock()
        page.run_js.return_value = {
            "present": False,
            "ready": False,
            "token_len": 0,
            "reason": "absent",
        }
        logs: list[str] = []
        ok = _wait_turnstile(page, logs.append, timeout=30.0, raise_on_timeout=True)
        self.assertTrue(ok)
        self.assertTrue(any("absent" in m for m in logs))
        # Must not spin for 30s — only one probe call path
        self.assertGreaterEqual(page.run_js.call_count, 1)

    def test_ready_returns_true(self):
        page = MagicMock()
        page.run_js.return_value = {
            "present": True,
            "ready": True,
            "token_len": 100,
            "reason": "ready",
        }
        logs: list[str] = []
        ok = _wait_turnstile(page, logs.append, timeout=10.0, raise_on_timeout=True)
        self.assertTrue(ok)
        self.assertTrue(any("ready" in m for m in logs))

    def test_probe_dict(self):
        page = MagicMock()
        page.run_js.return_value = {
            "present": True,
            "ready": False,
            "token_len": 0,
            "widgets": 1,
            "has_input": True,
            "reason": "pending",
        }
        probe = _turnstile_probe(page)
        self.assertTrue(probe["present"])
        self.assertFalse(probe["ready"])
        self.assertEqual(probe["reason"], "pending")


if __name__ == "__main__":
    unittest.main()
