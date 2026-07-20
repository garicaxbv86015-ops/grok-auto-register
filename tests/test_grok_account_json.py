#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Unit tests for per-account Grok JSON sink (grok_accounts/)."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest

import grok_register_ttk as app


class GrokAccountFileNameTests(unittest.TestCase):
    def test_email_filename(self):
        self.assertEqual(
            app.grok_account_file_name("a@example.com"),
            "grok-a@example.com.json",
        )

    def test_sanitizes_unsafe_chars(self):
        name = app.grok_account_file_name("a b/c@example.com")
        self.assertTrue(name.startswith("grok-"))
        self.assertTrue(name.endswith(".json"))
        self.assertNotIn("/", name)
        self.assertNotIn(" ", name)

    def test_empty_falls_back_to_timestamp(self):
        name = app.grok_account_file_name("")
        self.assertTrue(name.startswith("grok-"))
        self.assertTrue(name.endswith(".json"))


class ProxyUrlPortSubdirTests(unittest.TestCase):
    def test_socks5_with_port(self):
        self.assertEqual(
            app.proxy_url_port_subdir("socks5://172.18.0.1:12091"),
            "12091",
        )

    def test_http_with_userinfo(self):
        self.assertEqual(
            app.proxy_url_port_subdir("http://user:pass@1.2.3.4:7890"),
            "7890",
        )

    def test_bare_host_port(self):
        self.assertEqual(app.proxy_url_port_subdir("172.18.0.1:12087"), "12087")

    def test_digits_only(self):
        self.assertEqual(app.proxy_url_port_subdir("12091"), "12091")

    def test_empty_or_no_port(self):
        self.assertEqual(app.proxy_url_port_subdir(""), "")
        self.assertEqual(app.proxy_url_port_subdir(None), "")
        self.assertEqual(app.proxy_url_port_subdir("socks5://172.18.0.1"), "")


class WriteGrokAccountJsonTests(unittest.TestCase):
    def setUp(self):
        self.original_config = app.config.copy()
        self.out_dir = tempfile.mkdtemp(prefix="grok_accounts_")
        app.config["grok_account_dir"] = self.out_dir
        app.config["cpa_cap_proxy_url"] = "socks5://172.18.0.1:12091"

    def tearDown(self):
        app.config = self.original_config
        shutil.rmtree(self.out_dir, ignore_errors=True)

    def test_writes_five_fields_atomically(self):
        account = {
            "email": "a@example.com",
            "access_token": "at",
            "refresh_token": "rt",
            "sso_token": "sso123",
            "proxy_url": "socks5://1.2.3.4:1080",
        }
        path = app.write_grok_account_json(account)
        self.assertIsNotNone(path)
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(os.path.basename(path), "grok-a@example.com.json")
        # 按代理端口分子目录
        self.assertEqual(
            os.path.normpath(os.path.dirname(path)),
            os.path.normpath(os.path.join(self.out_dir, "1080")),
        )
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data, {
            "email": "a@example.com",
            "access_token": "at",
            "refresh_token": "rt",
            "sso_token": "sso123",
            "proxy_url": "socks5://1.2.3.4:1080",
        })
        # no leftover temp files in subdir
        leftovers = [n for n in os.listdir(os.path.dirname(path)) if n.startswith(".grok-")]
        self.assertEqual(leftovers, [])

    def test_same_email_same_port_overwrites(self):
        app.write_grok_account_json({
            "email": "a@example.com",
            "access_token": "old",
            "refresh_token": "old-r",
            "sso_token": "old-s",
            "proxy_url": "socks5://x:1",
        })
        path = app.write_grok_account_json({
            "email": "a@example.com",
            "access_token": "new",
            "refresh_token": "new-r",
            "sso_token": "new-s",
            "proxy_url": "socks5://x:1",
        })
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["access_token"], "new")
        self.assertEqual(data["proxy_url"], "socks5://x:1")
        # still only one file under that port subdir
        files = [n for n in os.listdir(os.path.join(self.out_dir, "1")) if n.endswith(".json")]
        self.assertEqual(files, ["grok-a@example.com.json"])

    def test_same_email_different_ports_separate_files(self):
        p1 = app.write_grok_account_json({
            "email": "a@example.com",
            "access_token": "at1",
            "refresh_token": "rt1",
            "sso_token": "s1",
            "proxy_url": "socks5://172.18.0.1:12091",
        })
        p2 = app.write_grok_account_json({
            "email": "a@example.com",
            "access_token": "at2",
            "refresh_token": "rt2",
            "sso_token": "s2",
            "proxy_url": "socks5://172.18.0.1:12087",
        })
        self.assertTrue(p1.endswith(os.path.join("12091", "grok-a@example.com.json")))
        self.assertTrue(p2.endswith(os.path.join("12087", "grok-a@example.com.json")))
        self.assertTrue(os.path.isfile(p1))
        self.assertTrue(os.path.isfile(p2))
        with open(p1, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["access_token"], "at1")
        with open(p2, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["access_token"], "at2")

    def test_empty_proxy_writes_to_base_dir(self):
        path = app.write_grok_account_json({
            "email": "a@example.com",
            "access_token": "at",
            "refresh_token": "rt",
            "sso_token": "s",
            "proxy_url": "",
        })
        self.assertEqual(
            os.path.normpath(os.path.dirname(path)),
            os.path.normpath(self.out_dir),
        )
        self.assertEqual(os.path.basename(path), "grok-a@example.com.json")

    def test_skips_empty_tokens(self):
        path = app.write_grok_account_json({"email": "a@example.com"})
        self.assertIsNone(path)

    def test_skips_missing_email(self):
        path = app.write_grok_account_json({
            "access_token": "at",
            "refresh_token": "rt",
            "sso_token": "s",
        })
        self.assertIsNone(path)

    def test_auth_dir_override_still_uses_port_subdir(self):
        other = tempfile.mkdtemp(prefix="grok_other_")
        try:
            path = app.write_grok_account_json(
                {
                    "email": "b@example.com",
                    "access_token": "at",
                    "refresh_token": "rt",
                    "sso_token": "s",
                    "proxy_url": "socks5://h:9999",
                },
                auth_dir=other,
            )
            self.assertTrue(path.startswith(other))
            self.assertEqual(
                os.path.normpath(os.path.dirname(path)),
                os.path.normpath(os.path.join(other, "9999")),
            )
            self.assertTrue(os.path.isfile(path))
        finally:
            shutil.rmtree(other, ignore_errors=True)


class SaveFromCpaTests(unittest.TestCase):
    def setUp(self):
        self.original_config = app.config.copy()
        self.out_dir = tempfile.mkdtemp(prefix="grok_accounts_")
        app.config["grok_account_dir"] = self.out_dir
        app.config["cpa_cap_proxy_url"] = "socks5://cap:1"
        fd, self.cpa_path = tempfile.mkstemp(prefix="xai-", suffix=".json", text=True)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({
                "type": "xai",
                "email": "c@example.com",
                "access_token": "c-at",
                "refresh_token": "c-rt",
            }, f)

    def tearDown(self):
        app.config = self.original_config
        shutil.rmtree(self.out_dir, ignore_errors=True)
        if os.path.exists(self.cpa_path):
            os.unlink(self.cpa_path)

    def test_reads_cpa_and_writes_grok_json(self):
        path = app.save_grok_account_json_from_cpa(
            "c@example.com",
            sso="sso-from-browser",
            cpa_path=self.cpa_path,
        )
        self.assertIsNotNone(path)
        # cpa_cap_proxy_url = socks5://cap:1 → 子目录 1
        self.assertEqual(
            os.path.normpath(os.path.dirname(path)),
            os.path.normpath(os.path.join(self.out_dir, "1")),
        )
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["email"], "c@example.com")
        self.assertEqual(data["access_token"], "c-at")
        self.assertEqual(data["refresh_token"], "c-rt")
        self.assertEqual(data["sso_token"], "sso-from-browser")
        self.assertEqual(data["proxy_url"], "socks5://cap:1")

    def test_cpa_result_path(self):
        path = app.save_grok_account_json_from_cpa(
            "c@example.com",
            sso="sso",
            cpa_result={"ok": True, "path": self.cpa_path},
        )
        self.assertIsNotNone(path)
        self.assertTrue(os.path.isfile(path))


if __name__ == "__main__":
    unittest.main()
