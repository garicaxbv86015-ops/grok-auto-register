#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""单独验证 outlook 账号能否换 access_token + 走 Microsoft Graph 读收件箱。

与 outlook 渠道走完全相同的路径(outlook_refresh_access_token + Graph),
不走 x.ai 注册流程,只验证微软邮箱收件链路本身。

用法:
  python scripts/test_outlook_mail.py <账户文件>             # 取第 1 行
  python scripts/test_outlook_mail.py <账户文件> --index 3   # 取第 3 行(1-based)
  python scripts/test_outlook_mail.py --line 'email----pwd----cid----rt'
  echo 'email----...' | python scripts/test_outlook_mail.py   # 从 stdin 读一行
  python scripts/test_outlook_mail.py <文件> --insecure       # 本机 curl_cffi CA bug 时跳过证书校验

输出里所有 token / client_id 都脱敏，不会打印明文。
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import grok_register_ttk as app  # noqa: E402
from curl_cffi import requests as _cffi_requests  # noqa: E402


def mask(value, edge=4):
    if not value:
        return "<empty>"
    if len(value) <= edge * 2:
        return "*" * len(value)
    return "{}...{}(len={})".format(value[:edge], value[-edge:], len(value))


def read_raw_line(args):
    if args.line:
        return args.line.strip()
    if args.accounts_file:
        with open(args.accounts_file, "r", encoding="utf-8") as f:
            lines = [ln.strip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
        if not lines:
            sys.exit("[!] 账户文件没有有效行")
        if args.index < 1 or args.index > len(lines):
            sys.exit("[!] --index 超范围，文件共 {} 行".format(len(lines)))
        return lines[args.index - 1]
    if not sys.stdin.isatty():
        data = sys.stdin.read().strip()
        if data:
            return data.splitlines()[0].strip()
    sys.exit("[!] 需要提供账户文件、--line 或通过 stdin 传入一行")


def main():
    p = argparse.ArgumentParser(description="验证 outlook 账号收件链路(Graph)")
    p.add_argument("accounts_file", nargs="?", help="账户文件路径")
    p.add_argument("--index", type=int, default=1, help="取第几行(1-based，默认 1)")
    p.add_argument("--line", help="直接传一行 email----pwd----client_id----refresh_token")
    p.add_argument("--list", type=int, default=10, help="列出最近几封邮件(默认 10)")
    p.add_argument("--proxy", default="", help="代理地址，留空=直连")
    p.add_argument("--insecure", action="store_true", help="跳过 TLS 证书校验(仅排查用；绕开本机 curl_cffi CA bug)")
    p.add_argument("--junk", action="store_true", help="同时列出垃圾邮件文件夹")
    args = p.parse_args()

    app.config["proxy"] = args.proxy  # 直连留空

    if args.insecure:
        # 仅排查用：让 http_get/http_post 不校验证书。正式注册不要用。
        _orig_get, _orig_post = app.http_get, app.http_post
        app.http_get = lambda url, **kw: _orig_get(url, **{**kw, "verify": False})
        app.http_post = lambda url, **kw: _orig_post(url, **{**kw, "verify": False})
        print("[i] --insecure 已开启：跳过 TLS 证书校验(仅排查本机 curl_cffi CA bug)\n")

    raw_line = read_raw_line(args)
    acc = app.outlook_parse_line(raw_line)
    if not acc:
        sys.exit("[!] 该行格式无效，应为 email----password----client_id----refresh_token")

    print("=" * 60)
    print(" 账号:    {}".format(acc["email"]))
    print(" client_id:    {}".format(mask(acc["client_id"])))
    print(" refresh_token:{}".format(mask(acc["refresh_token"])))
    print(" 代理:    {}".format(args.proxy or "直连"))
    print("=" * 60)

    # ---- 1) 换 access_token(Graph 作用域) ----
    print("\n[1/2] 用 refresh_token 换 access_token (scope=Mail.Read) ...")
    try:
        access_token, new_refresh = app.outlook_refresh_access_token(
            acc["client_id"], acc["refresh_token"], log_callback=lambda m: print("      " + m)
        )
    except Exception as exc:
        print("[!] 刷新失败: {}".format(exc))
        print("      常见原因: refresh_token 过期/失效、client_id 与该 token 不匹配、")
        print("      该 client_id 未授权 Mail.Read、租户不对(把 outlook_oauth_token_url 里 consumers 改 common)、网络问题。")
        return
    print("[✓] access_token 刷新成功: {}".format(mask(access_token)))
    if new_refresh and new_refresh != acc["refresh_token"]:
        print("[i] 微软下发了新的 refresh_token(已轮换): {}".format(mask(new_refresh)))
        if args.accounts_file:
            try:
                app._outlook_rewrite_token_in_file(args.accounts_file, acc["email"], new_refresh)
                print("[i] 新 refresh_token 已回写到源文件")
            except Exception as exc:
                print("[!] 新 refresh_token 回写失败: {}".format(exc))

    # ---- 2) Graph 读收件箱 ----
    print("\n[2/2] Microsoft Graph 读收件箱 ...")
    headers = {"Authorization": "Bearer " + access_token}
    base = app.OUTLOOK_GRAPH_BASE

    def list_folder(folder, top):
        url = "{}/me/mailFolders/{}/messages".format(base, folder)
        r = _cffi_requests.get(
            url, headers=headers, timeout=20,
            params={"$top": str(top), "$orderby": "receivedDateTime desc",
                    "$select": "subject,from,receivedDateTime,bodyPreview"},
            **({"verify": False} if args.insecure else {}),
        )
        try:
            j = r.json()
        except Exception:
            j = {}
        return r.status_code, j

    status, j = list_folder("inbox", args.list)
    if status != 200:
        err = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else str(j)[:200]
        print("[!] Graph 读收件箱失败 status={}: {}".format(status, err))
        return
    msgs = j.get("value", [])
    print("[✓] 收件箱 {} 封{}".format(len(msgs), "，最近 %d 封：" % min(args.list, len(msgs)) if msgs else ""))
    for m in msgs:
        frm = (m.get("from") or {}).get("emailAddress", {})
        print("  - {} | {} | from={} <{}>".format(
            m.get("receivedDateTime"), m.get("subject"), frm.get("name"), frm.get("address")))

    if args.junk:
        status2, j2 = list_folder("junkemail", 5)
        if status2 == 200:
            print("\n[*] 垃圾邮件文件夹 {} 封".format(len(j2.get("value", []))))
            for m in j2.get("value", []):
                frm = (m.get("from") or {}).get("emailAddress", {})
                print("  - {} | {} | from={} <{}>".format(
                    m.get("receivedDateTime"), m.get("subject"), frm.get("name"), frm.get("address")))

    print("\n[✓✓] outlook 收件链路正常：换 token / Graph 读邮件 全部通过。")


if __name__ == "__main__":
    main()
