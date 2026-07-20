import json
import os
import tempfile
import unittest
from unittest.mock import patch

import grok_register_ttk as app
import cpa_export


class DummyResponse:
    def __init__(self, payload=None, status_code=200, reason=""):
        self._payload = payload or {}
        self.status_code = status_code
        self.reason = reason
        self.text = ""

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP Error {self.status_code}: {self.reason}")

    def json(self):
        return self._payload


class CpaCapUploadTests(unittest.TestCase):
    def setUp(self):
        self.original_config = app.config.copy()
        app.config.update({
            "cpa_import_grok_url": "http://127.0.0.1:8317/v0/management/auth-files",
            "cpa_import_grok_api_key": "mgmt_test_token",
            "cpa_import_grok_timeout_sec": 30,
        })
        fd, self.local_path = tempfile.mkstemp(prefix="xai-", suffix=".json", text=True)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"type": "xai", "email": "a@example.com", "access_token": "t"}, f)

    def tearDown(self):
        app.config = self.original_config
        if os.path.exists(self.local_path):
            os.unlink(self.local_path)

    def _capture_post(self, status_code=201):
        calls = []

        def fake_post(url, **kwargs):
            calls.append((url, kwargs))
            return DummyResponse(status_code=status_code)

        return calls, fake_post

    def test_appends_name_query_and_posts_raw_bytes(self):
        calls, fake_post = self._capture_post(201)
        with patch.object(app, "http_post", side_effect=fake_post):
            ok = app.upload_cpa_to_cap_management(self.local_path)

        self.assertTrue(ok)
        url = calls[0][0]
        self.assertEqual(url, "http://127.0.0.1:8317/v0/management/auth-files?name=" + os.path.basename(self.local_path))
        kwargs = calls[0][1]
        # Body must be the raw file bytes (not json=), so管理中心拿到原始 JSON
        self.assertIsInstance(kwargs["data"], bytes)
        with open(self.local_path, encoding="utf-8") as fh:
            self.assertEqual(kwargs["data"].decode("utf-8"), fh.read())
        self.assertEqual(kwargs["headers"]["Content-Type"], "application/json")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer mgmt_test_token")
        # 直连、不走注册代理
        self.assertEqual(kwargs["proxies"], {})
        self.assertFalse(kwargs["verify"])

    def test_uses_amp_when_base_url_already_has_query(self):
        app.config["cpa_import_grok_url"] = "http://127.0.0.1:8317/v0/management/auth-files?foo=bar"
        calls, fake_post = self._capture_post(200)
        with patch.object(app, "http_post", side_effect=fake_post):
            ok = app.upload_cpa_to_cap_management(self.local_path)

        self.assertTrue(ok)
        self.assertIn("&name=" + os.path.basename(self.local_path), calls[0][0])
        self.assertNotIn("?name=", calls[0][0])

    def test_returns_false_and_skips_when_config_missing(self):
        app.config["cpa_import_grok_url"] = ""
        calls, fake_post = self._capture_post()
        with patch.object(app, "http_post", side_effect=fake_post):
            ok = app.upload_cpa_to_cap_management(self.local_path)
        self.assertFalse(ok)
        self.assertEqual(calls, [])  # 没配置就不发请求

    def test_returns_false_on_http_error(self):
        _, fake_post = self._capture_post(400)
        with patch.object(app, "http_post", side_effect=fake_post):
            ok = app.upload_cpa_to_cap_management(self.local_path)
        self.assertFalse(ok)

    def test_does_not_delete_source_after_success(self):
        calls, fake_post = self._capture_post(201)
        with patch.object(app, "http_post", side_effect=fake_post):
            app.upload_cpa_to_cap_management(self.local_path)
        # 只读契约：成功后源文件必须保留
        self.assertTrue(os.path.exists(self.local_path))


class Grok2ApiUploadTests(unittest.TestCase):
    def setUp(self):
        self.original_config = app.config.copy()
        app.config.update({
            "grok2api_upload_url": "http://127.0.0.1:8080/api/admin/v1/account-imports",
            "grok2api_upload_api_key": "admin_access_token",
            "grok2api_upload_timeout_sec": 30,
            "cpa_cap_proxy_url": "socks5://172.18.0.1:12091",
        })

    def tearDown(self):
        app.config = self.original_config

    def _capture_post(self, status_code=200):
        calls = []

        def fake_post(url, **kwargs):
            calls.append((url, kwargs))
            return DummyResponse(status_code=status_code)

        return calls, fake_post

    def test_posts_accounts_array_with_bearer(self):
        calls, fake_post = self._capture_post(200)
        account = app.build_grok2api_account(
            "a@example.com", "at", "rt", "sso123", proxy_url="socks5://1.2.3.4:1080"
        )
        with patch.object(app, "http_post", side_effect=fake_post):
            ok = app.upload_account_to_grok2api(account)

        self.assertTrue(ok)
        self.assertEqual(calls[0][0], "http://127.0.0.1:8080/api/admin/v1/account-imports")
        kwargs = calls[0][1]
        self.assertEqual(kwargs["json"], {
            "accounts": [{
                "email": "a@example.com",
                "access_token": "at",
                "refresh_token": "rt",
                "sso_token": "sso123",
                "proxy_url": "socks5://1.2.3.4:1080",
            }]
        })
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer admin_access_token")
        self.assertEqual(kwargs["headers"]["Content-Type"], "application/json")
        self.assertEqual(kwargs["proxies"], {})
        self.assertFalse(kwargs["verify"])

    def test_omits_authorization_when_api_key_empty(self):
        app.config["grok2api_upload_api_key"] = ""
        calls, fake_post = self._capture_post(200)
        with patch.object(app, "http_post", side_effect=fake_post):
            ok = app.upload_account_to_grok2api({
                "email": "a@example.com",
                "access_token": "at",
                "refresh_token": "rt",
                "sso_token": "sso",
                "proxy_url": "socks5://1.2.3.4:1080",
            })
        self.assertTrue(ok)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("Authorization", calls[0][1]["headers"])

    def test_defaults_proxy_url_from_cap_proxy(self):
        account = app.build_grok2api_account("a@example.com", "at", "rt", "sso")
        self.assertEqual(account["proxy_url"], "socks5://172.18.0.1:12091")

    def test_skips_when_config_missing(self):
        app.config["grok2api_upload_url"] = ""
        calls, fake_post = self._capture_post()
        with patch.object(app, "http_post", side_effect=fake_post):
            ok = app.upload_account_to_grok2api({
                "email": "a@example.com",
                "access_token": "at",
                "refresh_token": "rt",
                "sso_token": "sso",
                "proxy_url": "",
            })
        self.assertFalse(ok)
        self.assertEqual(calls, [])

    def test_returns_false_on_http_error(self):
        _, fake_post = self._capture_post(500)
        with patch.object(app, "http_post", side_effect=fake_post):
            ok = app.upload_account_to_grok2api({
                "email": "a@example.com",
                "access_token": "at",
                "refresh_token": "rt",
                "sso_token": "sso",
            })
        self.assertFalse(ok)


class DualUploadGateTests(unittest.TestCase):
    """maybe_upload_exported_account / cpa_export：CPA + grok2api 可同时上传。"""

    def setUp(self):
        self.original_config = app.config.copy()
        fd, self.local_path = tempfile.mkstemp(prefix="xai-", suffix=".json", text=True)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({
                "type": "xai",
                "email": "a@example.com",
                "access_token": "at",
                "refresh_token": "rt",
            }, f)
        self.out_dir = tempfile.mkdtemp(prefix="cpa_auths_")

    def tearDown(self):
        app.config = self.original_config
        if os.path.exists(self.local_path):
            os.unlink(self.local_path)

    def test_maybe_upload_calls_both_when_configured(self):
        cpa_calls, g2_calls = [], []
        account = {
            "email": "a@example.com",
            "access_token": "at",
            "refresh_token": "rt",
            "sso_token": "sso",
            "proxy_url": "socks5://172.18.0.1:12091",
        }
        cfg = {
            "cpa_upload_enabled": True,
            "grok2api_upload_enabled": True,
            "cpa_import_grok_url": "http://cpa/auth-files",
            "cpa_import_grok_api_key": "cpa-key",
            "grok2api_upload_url": "http://g2/api/admin/v1/account-imports",
            "grok2api_upload_api_key": "g2-key",
            "cpa_cap_proxy_url": "socks5://172.18.0.1:12091",
        }
        with patch.object(app, "upload_cpa_to_cap_management",
                          side_effect=lambda *a, **k: cpa_calls.append((a, k)) or True), \
                patch.object(app, "upload_account_to_grok2api",
                             side_effect=lambda *a, **k: g2_calls.append((a, k)) or True):
            results = app.maybe_upload_exported_account(
                account=account, cpa_path=self.local_path, cfg=cfg, log_callback=lambda m: None
            )
        self.assertEqual(len(cpa_calls), 1)
        self.assertEqual(len(g2_calls), 1)
        self.assertTrue(results["cpa"])
        self.assertTrue(results["grok2api"])

    def test_maybe_upload_cpa_only(self):
        cpa_calls, g2_calls = [], []
        cfg = {
            "cpa_upload_enabled": True,
            "grok2api_upload_enabled": True,
            "cpa_import_grok_url": "http://cpa/auth-files",
            "cpa_import_grok_api_key": "cpa-key",
            "grok2api_upload_url": "",
            "grok2api_upload_api_key": "",
        }
        with patch.object(app, "upload_cpa_to_cap_management",
                          side_effect=lambda *a, **k: cpa_calls.append((a, k)) or True), \
                patch.object(app, "upload_account_to_grok2api",
                             side_effect=lambda *a, **k: g2_calls.append((a, k)) or True):
            results = app.maybe_upload_exported_account(
                account={"email": "a@example.com", "access_token": "a", "refresh_token": "r", "sso_token": "s"},
                cpa_path=self.local_path,
                cfg=cfg,
                log_callback=lambda m: None,
            )
        self.assertEqual(len(cpa_calls), 1)
        self.assertEqual(len(g2_calls), 0)
        self.assertTrue(results["cpa"])
        self.assertIsNone(results["grok2api"])

    def test_maybe_upload_grok2api_only(self):
        cpa_calls, g2_calls = [], []
        cfg = {
            "cpa_upload_enabled": True,
            "grok2api_upload_enabled": True,
            "cpa_import_grok_url": "",
            "cpa_import_grok_api_key": "",
            "grok2api_upload_url": "http://g2/import",
            "grok2api_upload_api_key": "g2-key",
            "cpa_cap_proxy_url": "socks5://x:1",
        }
        with patch.object(app, "upload_cpa_to_cap_management",
                          side_effect=lambda *a, **k: cpa_calls.append((a, k)) or True), \
                patch.object(app, "upload_account_to_grok2api",
                             side_effect=lambda *a, **k: g2_calls.append((a, k)) or True):
            results = app.maybe_upload_exported_account(
                account={"email": "a@example.com", "access_token": "a", "refresh_token": "r", "sso_token": "s"},
                cpa_path=self.local_path,
                cfg=cfg,
                log_callback=lambda m: None,
            )
        self.assertEqual(len(cpa_calls), 0)
        self.assertEqual(len(g2_calls), 1)
        self.assertIsNone(results["cpa"])
        self.assertTrue(results["grok2api"])

    def test_maybe_upload_grok2api_without_api_key(self):
        """上游取消鉴权时：只配 url、api_key 为空也应触发上传。"""
        g2_calls = []
        cfg = {
            "cpa_upload_enabled": True,
            "grok2api_upload_enabled": True,
            "cpa_import_grok_url": "",
            "cpa_import_grok_api_key": "",
            "grok2api_upload_url": "http://g2/import",
            "grok2api_upload_api_key": "",
            "cpa_cap_proxy_url": "socks5://x:1",
        }
        with patch.object(app, "upload_account_to_grok2api",
                          side_effect=lambda *a, **k: g2_calls.append((a, k)) or True):
            results = app.maybe_upload_exported_account(
                account={"email": "a@example.com", "access_token": "a", "refresh_token": "r", "sso_token": "s"},
                cpa_path=self.local_path,
                cfg=cfg,
                log_callback=lambda m: None,
            )
        self.assertEqual(len(g2_calls), 1)
        self.assertEqual(g2_calls[0][1].get("api_key"), "")
        self.assertTrue(results["grok2api"])

    def test_maybe_upload_respects_disabled_flags(self):
        """两侧 URL 都配齐，但未勾选的一侧不推送。"""
        cpa_calls, g2_calls = [], []
        account = {
            "email": "a@example.com",
            "access_token": "at",
            "refresh_token": "rt",
            "sso_token": "sso",
            "proxy_url": "socks5://x:1",
        }
        base = {
            "cpa_import_grok_url": "http://cpa/auth-files",
            "cpa_import_grok_api_key": "cpa-key",
            "grok2api_upload_url": "http://g2/import",
            "grok2api_upload_api_key": "g2-key",
            "cpa_cap_proxy_url": "socks5://x:1",
        }

        # 只勾 CPA
        cfg_cpa = {**base, "cpa_upload_enabled": True, "grok2api_upload_enabled": False}
        with patch.object(app, "upload_cpa_to_cap_management",
                          side_effect=lambda *a, **k: cpa_calls.append((a, k)) or True), \
                patch.object(app, "upload_account_to_grok2api",
                             side_effect=lambda *a, **k: g2_calls.append((a, k)) or True):
            results = app.maybe_upload_exported_account(
                account=account, cpa_path=self.local_path, cfg=cfg_cpa, log_callback=lambda m: None
            )
        self.assertEqual(len(cpa_calls), 1)
        self.assertEqual(len(g2_calls), 0)
        self.assertTrue(results["cpa"])
        self.assertIsNone(results["grok2api"])

        # 只勾 grok2api
        cpa_calls.clear()
        g2_calls.clear()
        cfg_g2 = {**base, "cpa_upload_enabled": False, "grok2api_upload_enabled": True}
        with patch.object(app, "upload_cpa_to_cap_management",
                          side_effect=lambda *a, **k: cpa_calls.append((a, k)) or True), \
                patch.object(app, "upload_account_to_grok2api",
                             side_effect=lambda *a, **k: g2_calls.append((a, k)) or True):
            results = app.maybe_upload_exported_account(
                account=account, cpa_path=self.local_path, cfg=cfg_g2, log_callback=lambda m: None
            )
        self.assertEqual(len(cpa_calls), 0)
        self.assertEqual(len(g2_calls), 1)
        self.assertIsNone(results["cpa"])
        self.assertTrue(results["grok2api"])

        # 都不勾
        cpa_calls.clear()
        g2_calls.clear()
        cfg_none = {**base, "cpa_upload_enabled": False, "grok2api_upload_enabled": False}
        with patch.object(app, "upload_cpa_to_cap_management",
                          side_effect=lambda *a, **k: cpa_calls.append((a, k)) or True), \
                patch.object(app, "upload_account_to_grok2api",
                             side_effect=lambda *a, **k: g2_calls.append((a, k)) or True):
            results = app.maybe_upload_exported_account(
                account=account, cpa_path=self.local_path, cfg=cfg_none, log_callback=lambda m: None
            )
        self.assertEqual(len(cpa_calls), 0)
        self.assertEqual(len(g2_calls), 0)
        self.assertIsNone(results["cpa"])
        self.assertIsNone(results["grok2api"])

    def _mint_stub(self, capture):
        def _mint(**kwargs):
            capture["kwargs"] = kwargs
            return {"ok": True, "path": self.local_path, "email": "a@example.com"}
        return _mint

    def _run_export(self, cfg):
        mint_capture, upload_calls = {}, []
        with patch("cpa_xai.mint_and_export", side_effect=self._mint_stub(mint_capture)), \
                patch("grok_register_ttk.maybe_upload_exported_account",
                      side_effect=lambda **k: upload_calls.append(k) or {"cpa": True, "grok2api": True}):
            cpa_export.export_cpa_xai_for_account(
                "a@example.com", "pw", sso="sso-token", config=cfg, log_callback=lambda m: None
            )
        return mint_capture, upload_calls

    def test_export_always_injects_cap_proxy_and_calls_upload_gate(self):
        cfg = {
            "cpa_export_enabled": True,
            "cpa_auth_dir": self.out_dir,
            "cpa_cap_proxy_url": "socks5://172.18.0.1:12085",
            "cpa_cap_priority": 3,
            "cpa_import_grok_url": "http://127.0.0.1:8317/v0/management/auth-files",
            "cpa_import_grok_api_key": "mgmt_xxx",
            "grok2api_upload_url": "http://g2/import",
            "grok2api_upload_api_key": "g2-key",
        }
        mint_capture, upload_calls = self._run_export(cfg)
        self.assertEqual(mint_capture["kwargs"].get("proxy_url"), "socks5://172.18.0.1:12085")
        self.assertEqual(mint_capture["kwargs"].get("priority"), 3)
        self.assertEqual(len(upload_calls), 1)
        self.assertEqual(upload_calls[0]["account"]["sso_token"], "sso-token")
        self.assertEqual(upload_calls[0]["cpa_path"], self.local_path)

    def test_export_without_upload_config_still_mints_with_proxy(self):
        cfg = {
            "cpa_export_enabled": True,
            "cpa_auth_dir": self.out_dir,
            "cpa_cap_proxy_url": "socks5://172.18.0.1:12085",
        }
        mint_capture, upload_calls = self._run_export(cfg)
        self.assertEqual(mint_capture["kwargs"].get("proxy_url"), "socks5://172.18.0.1:12085")
        # maybe_upload 仍会调用，但两侧都缺配置 → 内部 no-op
        self.assertEqual(len(upload_calls), 1)


if __name__ == "__main__":
    unittest.main()
