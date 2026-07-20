import datetime
import os
import tempfile
import unittest
from unittest.mock import patch

import grok_register_ttk as app


def _tok(seed):
    """构造一个长度合法的 MSA 风格 refresh_token。"""
    return "M.C531_" + seed + "x" * 40


class OutlookProviderTests(unittest.TestCase):
    def setUp(self):
        self.original_config = app.config.copy()
        app.outlook_reset_run_state()

    def tearDown(self):
        app.config = self.original_config
        app.outlook_reset_run_state()

    # --- outlook_parse_line ---

    def test_parse_line_valid(self):
        p = app.outlook_parse_line("a@outlook.com----pw----client-id----" + _tok("A"))
        self.assertIsNotNone(p)
        self.assertEqual(p["email"], "a@outlook.com")
        self.assertEqual(p["password"], "pw")
        self.assertEqual(p["client_id"], "client-id")
        self.assertEqual(p["refresh_token"], _tok("A"))

    def test_parse_line_too_few_fields(self):
        self.assertIsNone(app.outlook_parse_line("a@outlook.com----pw----only3"))

    def test_parse_line_short_token(self):
        self.assertIsNone(app.outlook_parse_line("a@outlook.com----pw----cid----short"))

    def test_parse_line_missing_at(self):
        self.assertIsNone(app.outlook_parse_line("noatsign----pw----cid----" + _tok("A")))

    def test_parse_line_comment_and_blank(self):
        self.assertIsNone(app.outlook_parse_line("# a comment"))
        self.assertIsNone(app.outlook_parse_line(""))
        self.assertIsNone(app.outlook_parse_line("   "))

    def test_parse_line_preserves_inner_dashes_in_token(self):
        token = "M.ABC----DEF" + "x" * 30  # token 自身含 ----，不能被错切
        p = app.outlook_parse_line("a@outlook.com----pw----cid----" + token)
        self.assertEqual(p["refresh_token"], token)

    # --- dev_token 打包/解包 ---

    def test_pack_unpack_roundtrip(self):
        email, dev_token = "z@outlook.com", "outlook::CID::" + _tok("Z")
        cid, rt = app.outlook_unpack_dev_token(dev_token)
        self.assertEqual(cid, "CID")
        self.assertEqual(rt, _tok("Z"))
        self.assertEqual(email, "z@outlook.com")

    def test_unpack_rejects_bad_format(self):
        with self.assertRaises(Exception):
            app.outlook_unpack_dev_token("imap_forward")
        with self.assertRaises(Exception):
            app.outlook_unpack_dev_token("outlook::onlyone")

    # --- XOAUTH2 ---

    # --- token refresh ---

    def test_refresh_uses_form_data_and_returns_tokens(self):
        captured = {}

        class Resp:
            status_code = 200
            text = ""

            def json(self):
                return {"access_token": "AT", "refresh_token": "NEWRT", "expires_in": 3600}

        def fake_post(url, **kwargs):
            captured["url"] = url
            captured["data"] = kwargs.get("data")
            return Resp()

        with patch.object(app, "http_post", side_effect=fake_post):
            at, rt = app.outlook_refresh_access_token("CID", "OLDRT")

        self.assertEqual(at, "AT")
        self.assertEqual(rt, "NEWRT")
        self.assertEqual(captured["data"]["client_id"], "CID")
        self.assertEqual(captured["data"]["grant_type"], "refresh_token")
        self.assertEqual(captured["data"]["refresh_token"], "OLDRT")
        self.assertIn("graph.microsoft.com/Mail.Read", captured["data"]["scope"])
        self.assertTrue(captured["url"].endswith("/token"))
        # 必须用 data=（表单），不是 json=
        self.assertNotIn("json", captured)

    def test_refresh_raises_on_error_response(self):
        class Resp:
            status_code = 400
            text = '{"error":"invalid_grant"}'

            def json(self):
                return {"error": "invalid_grant", "error_description": "bad token"}

        with patch.object(app, "http_post", return_value=Resp()):
            with self.assertRaises(Exception) as ctx:
                app.outlook_refresh_access_token("CID", "RT")
        self.assertIn("bad token", str(ctx.exception))

    # --- get_oai_code（Graph，patch outlook_graph_fetch_inbox）---

    def _code_msg(self, mid, code, iso_ts=None):
        msg = {"id": mid, "subject": "{} xAI confirmation code".format(code),
               "bodyPreview": "Enter code {}".format(code),
               "from": {"emailAddress": {"address": "noreply@x.ai", "name": "xAI"}}}
        if iso_ts:
            msg["receivedDateTime"] = iso_ts
        return msg

    def test_graph_get_oai_code_extracts_new_code(self):
        dev_token = "outlook::CID::" + _tok("X")
        calls = {"n": 0}

        def fake_fetch(access_token, top=20):
            calls["n"] += 1
            return [] if calls["n"] == 1 else [self._code_msg("m1", "ABC-123")]

        with patch.object(app, "outlook_refresh_access_token", return_value=("AT", _tok("X"))), \
                patch.object(app, "outlook_graph_fetch_inbox", side_effect=fake_fetch):
            code = app.outlook_get_oai_code(dev_token, "some@outlook.com", timeout=4, poll_interval=1)
        self.assertEqual(code, "ABC-123")

    def test_graph_get_oai_code_ignores_stale_baseline_returns_fresh(self):
        # 收件箱里残留着很久以前的旧验证码（时间窗外），轮询期间才到本次新验证码：只取新的，不取旧的。
        # 注意：用时间戳区分新旧，而不是靠“是否在 baseline 集合”——后者会误吞投递很快的本次验证码。
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        stale_iso = (datetime.datetime.now(datetime.timezone.utc)
                     - datetime.timedelta(hours=1)).isoformat()
        stale = self._code_msg("old1", "OLD-999", iso_ts=stale_iso)
        fresh = self._code_msg("new1", "NEW-123", iso_ts=now_iso)
        state = {"n": 0}

        def fake_fetch(access_token, top=20):
            state["n"] += 1
            # Graph 按 receivedDateTime desc 返回，fresh 最新在前
            return [stale] if state["n"] == 1 else [fresh, stale]

        dev_token = "outlook::CID::" + _tok("X")
        with patch.object(app, "outlook_refresh_access_token", return_value=("AT", _tok("X"))), \
                patch.object(app, "outlook_graph_fetch_inbox", side_effect=fake_fetch):
            code = app.outlook_get_oai_code(dev_token, "some@outlook.com", timeout=4, poll_interval=1)
        self.assertEqual(code, "NEW-123")

    def test_graph_get_oai_code_picks_recent_code_already_in_baseline(self):
        # 本次 bug 的核心场景：x.ai 验证码投递只要 1~2 秒，邮件在基线快照建立之前已到达，
        # 落进了 baseline 集合。这封“刚到”的 x.ai 邮件就是本次验证码，应立即返回，
        # 而不是被 baseline 当成旧邮件吞掉、白等一个 timeout。
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        recent = self._code_msg("m1", "ABC-123", iso_ts=now_iso)

        def fake_fetch(access_token, top=20):
            return [recent]  # 第 1 次（基线）里这封刚到的码已在收件箱

        dev_token = "outlook::CID::" + _tok("X")
        with patch.object(app, "outlook_refresh_access_token", return_value=("AT", _tok("X"))), \
                patch.object(app, "outlook_graph_fetch_inbox", side_effect=fake_fetch):
            code = app.outlook_get_oai_code(dev_token, "some@outlook.com", timeout=4, poll_interval=1)
        self.assertEqual(code, "ABC-123")

    def test_pick_xai_code_respects_time_window(self):
        # _outlook_pick_xai_code_from_existing 用时间窗区分新旧：窗口内取最新，窗口外不取。
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        old_iso = (datetime.datetime.now(datetime.timezone.utc)
                   - datetime.timedelta(hours=2)).isoformat()
        msgs = [self._code_msg("fresh", "NEW-111", iso_ts=now_iso),
                self._code_msg("old", "OLD-222", iso_ts=old_iso)]
        self.assertEqual(app._outlook_pick_xai_code_from_existing(msgs, within_seconds=180), "NEW-111")
        # 全部在窗口外 → 不取（避免吃到很久以前的残留旧码）
        self.assertIsNone(app._outlook_pick_xai_code_from_existing(
            [self._code_msg("old", "OLD-222", iso_ts=old_iso)], within_seconds=180))

    def test_graph_get_oai_code_times_out_when_no_new_code(self):
        dev_token = "outlook::CID::" + _tok("X")
        with patch.object(app, "outlook_refresh_access_token", return_value=("AT", _tok("X"))), \
                patch.object(app, "outlook_graph_fetch_inbox", return_value=[]):
            with self.assertRaises(Exception) as ctx:
                app.outlook_get_oai_code(dev_token, "some@outlook.com", timeout=2, poll_interval=1)
        self.assertIn("未收到验证码", str(ctx.exception))

    # --- 消费语义 ---

    def test_commit_moves_line_to_used_and_removes_from_source(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "acc.txt")
            used_dir = os.path.join(d, "used")
            with open(src, "w", encoding="utf-8") as f:
                f.write("a@outlook.com----p1----CID1----" + _tok("A") + "\n")
                f.write("b@outlook.com----p2----CID2----" + _tok("B") + "\n")
            app.config["outlook_accounts_file"] = src
            app.config["outlook_used_dir"] = used_dir

            self.assertTrue(app.outlook_select_next_account())
            self.assertEqual(app.outlook_current_email(), "a@outlook.com")
            app.outlook_commit_current()

            with open(src, encoding="utf-8") as f:
                remaining = f.read()
            self.assertNotIn("a@outlook.com", remaining)
            self.assertIn("b@outlook.com", remaining)

            used_file = os.path.join(used_dir, "outlook_accounts.used.txt")
            with open(used_file, encoding="utf-8") as f:
                used = f.read()
            self.assertIn("a@outlook.com", used)
            self.assertNotIn("b@outlook.com", used)

    def test_select_advances_to_next_after_commit(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "acc.txt")
            with open(src, "w", encoding="utf-8") as f:
                f.write("a@outlook.com----p1----CID1----" + _tok("A") + "\n")
                f.write("b@outlook.com----p2----CID2----" + _tok("B") + "\n")
            app.config["outlook_accounts_file"] = src
            app.config["outlook_used_dir"] = os.path.join(d, "used")

            app.outlook_select_next_account()
            app.outlook_commit_current()
            self.assertTrue(app.outlook_select_next_account())
            self.assertEqual(app.outlook_current_email(), "b@outlook.com")
            self.assertFalse(app.outlook_select_next_account())

    def test_clear_current_keeps_line_in_source(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "acc.txt")
            line = "a@outlook.com----p1----CID1----" + _tok("A") + "\n"
            with open(src, "w", encoding="utf-8") as f:
                f.write(line)
            app.config["outlook_accounts_file"] = src
            app.config["outlook_used_dir"] = os.path.join(d, "used")

            app.outlook_select_next_account()
            app.outlook_clear_current()

            with open(src, encoding="utf-8") as f:
                self.assertIn("a@outlook.com", f.read())
            self.assertFalse(os.path.isdir(os.path.join(d, "used")))

    def test_persist_rotated_token_rewrites_source_line(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "acc.txt")
            with open(src, "w", encoding="utf-8") as f:
                f.write("a@outlook.com----pw----CID----" + _tok("OLD") + "\n")
            app.config["outlook_accounts_file"] = src
            app.config["outlook_used_dir"] = os.path.join(d, "used")

            app.outlook_persist_rotated_token("a@outlook.com", _tok("NEW"))
            with open(src, encoding="utf-8") as f:
                content = f.read()
            self.assertIn(_tok("NEW"), content)
            self.assertNotIn(_tok("OLD"), content)

    def test_rotation_during_get_oai_code_is_reflected_in_used_archive(self):
        # 取码期间 refresh_token 被轮换：commit 归档到 used 的必须是新 token，而非缓存的旧 raw_line
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "acc.txt")
            used_dir = os.path.join(d, "used")
            with open(src, "w", encoding="utf-8") as f:
                f.write("a@outlook.com----pw----CID----" + _tok("OLD") + "\n")
            app.config["outlook_accounts_file"] = src
            app.config["outlook_used_dir"] = used_dir

            app.outlook_select_next_account()
            # 模拟 outlook_get_oai_code 内部的轮换处理：回写源文件 + 同步 _outlook_current
            applied = app._outlook_apply_rotation("a@outlook.com", _tok("OLD"), _tok("NEW"))
            self.assertEqual(applied, _tok("NEW"))
            self.assertEqual(app._outlook_current["refresh_token"], _tok("NEW"))

            with open(src, encoding="utf-8") as f:
                self.assertIn(_tok("NEW"), f.read())

            app.outlook_commit_current()
            used_file = os.path.join(used_dir, "outlook_accounts.used.txt")
            with open(used_file, encoding="utf-8") as f:
                used = f.read()
            self.assertIn(_tok("NEW"), used)
            self.assertNotIn(_tok("OLD"), used)

    # --- 渠道分发 ---

    def test_get_email_and_token_routes_to_outlook(self):
        app.config["email_provider"] = "outlook"
        app._outlook_current = {
            "email": "z@outlook.com",
            "client_id": "CID",
            "refresh_token": _tok("Z"),
        }
        email, tok = app.get_email_and_token()
        self.assertEqual(email, "z@outlook.com")
        self.assertTrue(tok.startswith("outlook::CID::"))

    def test_get_email_and_token_outlook_raises_when_empty(self):
        app.config["email_provider"] = "outlook"
        app._outlook_current = None
        with self.assertRaises(Exception):
            app.get_email_and_token()

    def test_get_oai_code_routes_to_outlook(self):
        app.config["email_provider"] = "outlook"
        with patch.object(app, "outlook_get_oai_code", return_value="XYZ-9") as mock_fn:
            code = app.get_oai_code("outlook::C::R", "z@outlook.com")
        mock_fn.assert_called_once()
        self.assertEqual(code, "XYZ-9")


if __name__ == "__main__":
    unittest.main()
