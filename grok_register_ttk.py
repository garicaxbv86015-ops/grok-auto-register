#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Grok 注册机 - TTK GUI 版本
整合 DrissionPage_example.py, openai_register.py, batch_open_nsfw.py
"""

import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext, filedialog
import threading
import datetime
import time
import os
import sys
import gc
import queue
import secrets
import struct
import random
import re
import string
import json
import imaplib
import email as email_module
import ssl
from email.header import decode_header
from email.utils import getaddresses, parsedate_to_datetime
from datetime import timezone

imaplib.Commands["ID"] = ("AUTH",)
os.environ.setdefault("TK_SILENCE_DEPRECATION", "1")

# curl_cffi 默认用 certifi 的 cacert.pem;在含中文的 Windows 用户目录
# (C:\Users\雷健\...) 下 libcurl 打不开该路径,会报 curl: (77)
# error setting certificate verify locations。这里强制指向纯 ASCII 路径的证书。
# setdefault 不覆盖用户已有环境变量;文件不存在则退回 curl_cffi 默认(True)。
_DEFAULT_CA_BUNDLE_PATH = r"E:\cert\cacert.pem"
if os.path.isfile(_DEFAULT_CA_BUNDLE_PATH):
    os.environ.setdefault("CURL_CA_BUNDLE", _DEFAULT_CA_BUNDLE_PATH)
    os.environ.setdefault("REQUESTS_CA_BUNDLE", _DEFAULT_CA_BUNDLE_PATH)
    DEFAULT_VERIFY = _DEFAULT_CA_BUNDLE_PATH
else:
    DEFAULT_VERIFY = True

from DrissionPage import Chromium, ChromiumOptions
from DrissionPage.errors import PageDisconnectedError
from curl_cffi import requests

# Windows 控制台默认使用系统区域代码页（中文系统为 GBK/cp936），无法编码 x.ai
# 页面文本里出现的某些 Unicode 字符（例如 xAI 品牌 logo "𝕏" U+1D54F）。一旦某条
# 日志含此类字符，print() 就会抛 UnicodeEncodeError 并整条流程崩溃（CPA 导出就是
# 这么挂的）。这里把 stdout/stderr 强制重配为 UTF-8 并加 errors="replace" 兜底，
# 确保任何日志行、任何字符都不会让进程崩溃。Tkinter 控件本身已是 Unicode 安全的。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
MEMORY_CLEANUP_INTERVAL = 5

UI_BG = "#242424"
UI_PANEL_BG = "#2b2b2b"
UI_FG = "#f2f2f2"
UI_MUTED_FG = "#b8b8b8"
UI_ENTRY_BG = "#333333"
UI_BUTTON_BG = "#3a3a3a"
UI_ACTIVE_BG = "#4a6078"

DEFAULT_CONFIG = {
    "duckmail_api_key": "",
    "cloudflare_api_base": "",
    "cloudflare_api_key": "",
    "cloudflare_auth_mode": "none",
    "cloudflare_path_domains": "/api/domains",
    "cloudflare_path_accounts": "/api/new_address",
    "cloudflare_path_token": "/api/token",
    "cloudflare_path_messages": "/api/mails",
    "forward_domain": "",
    "imap_server": "",
    "imap_port": 993,
    "imap_email": "",
    "imap_password": "",
    "imap_inbox": "INBOX",
    "outlook_accounts_file": "",
    "outlook_used_dir": "",
    "outlook_oauth_token_url": "https://login.microsoftonline.com/consumers/oauth2/v2.0/token",
    "outlook_oauth_scope": "https://graph.microsoft.com/Mail.Read offline_access",
    "outlook_code_timeout": 180,
    "proxy": "http://127.0.0.1:7890",
    "enable_nsfw": True,
    "register_count": 1,
    "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36",
    "cpa_export_enabled": True,
    "cpa_auth_dir": "cpa_auths",
    "cpa_proxy": "",
    "cpa_headless": False,
    "cpa_probe_after_write": True,
    "cpa_mint_timeout_sec": 240,
    "cpa_base_url": "https://cli-chat-proxy.grok.com/v1",
    "cpa_force_standalone": False,
    "cpa_mint_cookie_inject": True,
    "cpa_mint_browser_reuse": True,
    "cpa_mint_browser_recycle_every": 15,
    "cpa_hotload_dir": "",
    "cpa_copy_to_hotload": False,
    "cpa_server_host": "",
    "cpa_server_user": "root",
    "cpa_server_password": "",
    "cpa_server_auth_dir": "",
    # 推送开关：勾选才推；可只推一侧或两侧都推（仍需配齐对应 URL/Token）
    "cpa_upload_enabled": True,
    "cpa_import_grok_url": "",
    "cpa_import_grok_api_key": "",
    "cpa_import_grok_cookie": "",
    "cpa_cap_proxy_url": "",
    "cpa_cap_priority": 0,
    # grok2api account-imports（与 CPA cap 可同时上传）
    "grok2api_upload_enabled": True,
    "grok2api_upload_url": "",
    "grok2api_upload_api_key": "",
    "grok2api_upload_timeout_sec": 30,
    "token_only_file": "",
    # 注册/重登成功后的 Grok 账号 JSON（五字段，一账号一文件，规则对齐 cpa_auths）
    "grok_account_dir": "grok_accounts",
    # 已注册账号重登导出（Build access/refresh + Web SSO）
    "relogin_accounts_file": "",
    "relogin_used_dir": "",
    "relogin_export_dir": "",
    "relogin_proxy_url": "",
    "relogin_count": 1,
}

config = DEFAULT_CONFIG.copy()
_cf_domain_index = 0
_yyds_rejected_domains: set[str] = set()  # 运行期被 x.ai 拒绝的 YYDS 域名


class RegistrationCancelled(Exception):
    pass


class AccountRetryNeeded(Exception):
    pass


def load_config():
    global config
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            config = {**DEFAULT_CONFIG, **loaded}
        except Exception:
            config = DEFAULT_CONFIG.copy()
    return config


def save_config():
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
    except Exception as e:
        print(f"保存配置失败: {e}")


def ensure_stable_python_runtime():
    if sys.version_info < (3, 14) or os.environ.get("DPE_REEXEC_DONE") == "1":
        return

    local_app_data = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        os.path.join(local_app_data, "Programs", "Python", "Python312", "python.exe"),
        os.path.join(local_app_data, "Programs", "Python", "Python313", "python.exe"),
    ]

    current_python = os.path.normcase(os.path.abspath(sys.executable))
    for candidate in candidates:
        if not os.path.isfile(candidate):
            continue
        if os.path.normcase(os.path.abspath(candidate)) == current_python:
            return

        print(
            f"[*] 检测到 Python {sys.version.split()[0]}，自动切换到更稳定的解释器: {candidate}"
        )
        env = os.environ.copy()
        env["DPE_REEXEC_DONE"] = "1"
        os.execve(candidate, [candidate, os.path.abspath(__file__), *sys.argv[1:]], env)


def warn_runtime_compatibility():
    if sys.version_info >= (3, 14):
        print(
            "[提示] 当前 Python 为 3.14+；若出现 Mail.tm TLS 异常，建议改用 Python 3.12 或 3.13。"
        )


ensure_stable_python_runtime()
warn_runtime_compatibility()

load_config()

EXTENSION_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "turnstilePatch")
)


DUCKMAIL_API_BASE = "https://api.duckmail.sbs"


def get_proxies():
    proxy = config.get("proxy", "")
    if proxy:
        return {"http": proxy, "https": proxy}
    return {}


def get_duckmail_api_key():
    return config.get("duckmail_api_key", "")


def get_cloudflare_api_base():
    return str(config.get("cloudflare_api_base", "") or "").rstrip("/")


def get_cloudflare_api_key():
    return config.get("cloudflare_api_key", "")


def get_cloudflare_auth_mode():
    return str(config.get("cloudflare_auth_mode", "none") or "none").lower()


def get_cloudflare_path(key, default_path):
    raw = str(config.get(key, default_path) or default_path).strip()
    if not raw.startswith("/"):
        raw = "/" + raw
    return raw


def cloudflare_build_headers(content_type=False):
    headers = {"Content-Type": "application/json"} if content_type else {}
    key = get_cloudflare_api_key()
    mode = get_cloudflare_auth_mode()
    if key:
        if mode == "x-api-key":
            headers["X-API-Key"] = key
        elif mode == "x-admin-auth":
            headers["x-admin-auth"] = key
        elif mode != "none":
            headers["Authorization"] = f"Bearer {key}"
    return headers


def cloudflare_apply_auth_params(params=None):
    merged = dict(params or {})
    key = get_cloudflare_api_key()
    mode = get_cloudflare_auth_mode()
    if key and mode == "query-key":
        merged["key"] = key
    return merged


def cloudflare_next_default_domain():
    """按配置轮换选择 Cloudflare 临时邮箱域名。"""
    global _cf_domain_index
    domains = [x.strip() for x in str(config.get("defaultDomains", "") or "").split(",") if x.strip()]
    if not domains:
        return ""
    domain = domains[_cf_domain_index % len(domains)]
    _cf_domain_index += 1
    return domain


def cloudflare_is_admin_create_path(path):
    """判断当前创建邮箱路径是否为 cloudflare_temp_email 管理员创建接口。"""
    return str(path or "").rstrip("/").lower() == "/admin/new_address"


def _pick_list_payload(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        if isinstance(data.get("results"), list):
            return data.get("results")
        if isinstance(data.get("hydra:member"), list):
            return data.get("hydra:member")
        if isinstance(data.get("data"), list):
            return data.get("data")
        if isinstance(data.get("messages"), list):
            return data.get("messages")
        if isinstance(data.get("data"), dict):
            nested = data.get("data")
            if isinstance(nested.get("messages"), list):
                return nested.get("messages")
    return []


def cloudflare_create_temp_address(api_base):
    """适配 cloudflare_temp_email 新建地址接口并兼容 admin 创建模式。"""
    path = get_cloudflare_path("cloudflare_path_accounts", "/api/new_address")
    url = f"{api_base}{path}"
    domain = cloudflare_next_default_domain()
    is_admin_create = cloudflare_is_admin_create_path(path)
    if is_admin_create:
        payload = {"name": generate_username(10), "enablePrefix": True}
        if domain:
            payload["domain"] = domain
        headers = cloudflare_build_headers(content_type=True)
    else:
        payload = {}
        if domain:
            payload["domain"] = domain
        headers = {"Content-Type": "application/json"}
    resp = http_post(url, json=payload, headers=headers)
    resp.raise_for_status()
    try:
        data = resp.json()
    except Exception:
        raise Exception(f"Cloudflare {path} 返回非JSON: {resp.text[:300]}")
    address = data.get("address")
    jwt = data.get("jwt")
    if not address or not jwt:
        raise Exception(f"Cloudflare {path} 缺少 address/jwt: {data}")
    return address, jwt


def get_user_agent():
    return config.get(
        "user_agent",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36",
    )


def _normalize_sso_token(raw_token):
    token = str(raw_token or "").strip()
    if token.startswith("sso="):
        token = token[4:]
    return token


def add_token_to_token_only_file(raw_token, log_callback=None):
    token = _normalize_sso_token(raw_token)
    if not token:
        return False
    token_only_file = str(config.get("token_only_file", "") or "").strip()
    if not token_only_file:
        token_only_file = os.path.join(os.path.dirname(__file__), "tokens.txt")
    try:
        with open(token_only_file, "a", encoding="utf-8") as f:
            f.write(f"{token}\n")
        if log_callback:
            log_callback(f"[+] 已写入 token 文件: {token_only_file}")
        return True
    except Exception as exc:
        if log_callback:
            log_callback(f"[Debug] 写入 token 文件失败: {exc}")
        return False


def upload_to_cpa_server(local_path, log_callback=None):
    host = str(config.get("cpa_server_host", "") or "").strip()
    user = str(config.get("cpa_server_user", "root") or "root").strip()
    password = str(config.get("cpa_server_password", "") or "").strip()
    remote_dir = str(config.get("cpa_server_auth_dir", "") or "").strip()
    if not host or not remote_dir:
        return False
    try:
        import paramiko
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(host, username=user, password=password, timeout=15)
        sftp = ssh.open_sftp()
        filename = os.path.basename(local_path)
        remote_path = remote_dir.rstrip("/") + "/" + filename
        sftp.put(local_path, remote_path)
        try:
            sftp.chmod(remote_path, 0o600)
        except Exception:
            pass
        sftp.close()
        ssh.close()
        if log_callback:
            log_callback(f"[cpa] 已上传到服务器: {host}:{remote_path}")
        return True
    except Exception as exc:
        if log_callback:
            log_callback(f"[cpa] 上传到服务器失败: {exc}")
        return False


def build_grok2api_account(email, access_token, refresh_token, sso_token, proxy_url=None):
    """组装 grok2api account-imports 单条账号对象（固定 5 字段）。"""
    if proxy_url is None:
        proxy_url = str(config.get("cpa_cap_proxy_url", "") or "").strip()
    return {
        "email": str(email or "").strip(),
        "access_token": str(access_token or "").strip(),
        "refresh_token": str(refresh_token or "").strip(),
        "sso_token": str(sso_token or "").strip(),
        "proxy_url": str(proxy_url or "").strip(),
    }


def _sanitize_account_file_segment(value):
    """与 CPA credential_file_name 相同的文件名段清洗规则。"""
    value = str(value or "").strip()
    if not value:
        return ""
    out = []
    for ch in value:
        if (
            ("a" <= ch <= "z")
            or ("A" <= ch <= "Z")
            or ("0" <= ch <= "9")
            or ch in {"@", ".", "_", "-"}
        ):
            out.append(ch)
        else:
            out.append("-")
    return "".join(out).strip("-")


def grok_account_file_name(email=""):
    """Grok 账号 JSON 文件名：grok-<email>.json（对齐 CPA 的 xai-<email>.json）。"""
    email_s = _sanitize_account_file_segment(email)
    if email_s:
        return f"grok-{email_s}.json"
    ts = int(time.time() * 1000)
    return f"grok-{ts}.json"


def proxy_url_port_subdir(proxy_url):
    """从 proxy_url 提取端口号，用作 grok_accounts 下的子目录名。

    例：socks5://172.18.0.1:12091 → "12091"
    无端口 / 空串 / 解析失败 → ""（写到基目录，不分子目录）。
    """
    from urllib.parse import urlparse

    s = str(proxy_url or "").strip()
    if not s:
        return ""
    if s.isdigit():
        return s
    try:
        # 无 scheme 时 urlparse 不认 host:port，补 // 前缀
        parsed = urlparse(s if "://" in s else f"//{s}")
        if parsed.port is not None:
            return str(parsed.port)
    except ValueError:
        pass
    # 兜底：取 host 段末尾 :digits（兼容奇怪格式）
    host_part = s.rsplit("@", 1)[-1]
    m = re.search(r":(\d{1,5})(?:/|$)", host_part)
    if m:
        return m.group(1)
    return ""


def resolve_grok_account_dir(cfg=None):
    """解析 grok_account_dir 为绝对路径；相对路径相对本仓库根目录。"""
    cfg = cfg or config
    raw = str(cfg.get("grok_account_dir", "") or "").strip() or "grok_accounts"
    path = os.path.expanduser(raw)
    if not os.path.isabs(path):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), path)
    return os.path.abspath(path)


def write_grok_account_json(account, log_callback=None, *, auth_dir=None, cfg=None):
    """把单条 Grok 账号（五字段）原子写入独立目录，权限 0600。

    规则对齐 cpa_xai.writer.write_cpa_xai_auth：
    - 一账号一文件：grok-<email>.json
    - 按 proxy_url 端口分子目录：<base>/<port>/grok-<email>.json
      （无端口时写到 <base>/ 根下）
    - mkstemp + fsync + os.replace
    - 不删除其它文件；同 email + 同端口覆盖
    返回写入路径；失败返回 None（只记日志，不抛）。
    """
    import tempfile as _tempfile

    cfg = cfg or config
    if not isinstance(account, dict):
        if log_callback:
            log_callback("[grok] 本地 JSON 跳过：account 不是对象")
        return None
    email = str(account.get("email") or "").strip()
    if not email:
        if log_callback:
            log_callback("[grok] 本地 JSON 跳过：缺少 email")
        return None
    # 至少要有 access/refresh 之一或 sso，否则空壳无意义
    if not (
        str(account.get("access_token") or "").strip()
        or str(account.get("refresh_token") or "").strip()
        or str(account.get("sso_token") or "").strip()
    ):
        if log_callback:
            log_callback(f"[grok] 本地 JSON 跳过：{email} 无 token 字段")
        return None

    base_dir = auth_dir or resolve_grok_account_dir(cfg)
    payload = build_grok2api_account(
        email,
        account.get("access_token"),
        account.get("refresh_token"),
        account.get("sso_token"),
        proxy_url=account.get("proxy_url"),
    )
    port_subdir = proxy_url_port_subdir(payload.get("proxy_url"))
    out_dir = os.path.join(base_dir, port_subdir) if port_subdir else base_dir
    try:
        os.makedirs(out_dir, exist_ok=True)
    except Exception as exc:
        if log_callback:
            log_callback(f"[grok] 创建目录失败 {out_dir}: {exc}")
        return None

    filename = grok_account_file_name(email)
    dest = os.path.join(out_dir, filename)
    data = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

    fd, tmp_name = _tempfile.mkstemp(prefix=".grok-", suffix=".tmp", dir=out_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp_name, 0o600)
        except OSError:
            pass
        os.replace(tmp_name, dest)
        try:
            os.chmod(dest, 0o600)
        except OSError:
            pass
    except Exception as exc:
        if log_callback:
            log_callback(f"[grok] 写入 JSON 失败 {email}: {exc}")
        try:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        except OSError:
            pass
        return None
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass

    if log_callback:
        log_callback(f"[+] Grok 账号 JSON 已保存: {dest}")
    return dest


def save_grok_account_json_from_cpa(
    email,
    sso=None,
    cpa_path=None,
    cpa_result=None,
    log_callback=None,
    *,
    proxy_url=None,
    cfg=None,
):
    """注册/重登成功后：从 CPA 文件（或 cpa_result）组装五字段并落盘。

    失败只记日志，不影响主流程。返回路径或 None。
    """
    cfg = cfg or config
    path = cpa_path or (cpa_result or {}).get("path")
    tokens = {}
    if path and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                tokens = json.load(fh) or {}
        except Exception as exc:
            if log_callback:
                log_callback(f"[grok] 读取 CPA 文件失败，跳过本地 JSON: {exc}")
            return None
    elif isinstance(cpa_result, dict):
        tokens = cpa_result
    else:
        if log_callback:
            log_callback("[grok] 本地 JSON 跳过：无 CPA 文件")
        return None

    if proxy_url is None:
        proxy_url = str(cfg.get("cpa_cap_proxy_url", "") or "").strip()
    account = build_grok2api_account(
        tokens.get("email") or email,
        tokens.get("access_token") or "",
        tokens.get("refresh_token") or "",
        sso or "",
        proxy_url=proxy_url,
    )
    return write_grok_account_json(account, log_callback=log_callback, cfg=cfg)


def upload_cpa_to_cap_management(local_path, log_callback=None, *, url=None, token=None, timeout_sec=None):
    """把单个 xai-<email>.json 上传到 CLIProxyAPI 管理中心 auth-files 接口。

    目标：POST <cpa_import_grok_url>?name=<filename>
    请求体 = 原始 JSON 文件内容（Content-Type: application/json），Authorization: Bearer <cpa_import_grok_api_key>。
    只读：不删除源文件。失败只记录、不抛异常。
    直连（不走注册代理），verify=False 对应 --insecure。
    url/token/timeout_sec 可覆盖 config（重登/脚本传入时用）。
    """
    base_url = str(url if url is not None else config.get("cpa_import_grok_url", "") or "").strip()
    token = str(token if token is not None else config.get("cpa_import_grok_api_key", "") or "").strip()
    if not base_url or not token:
        return False
    if not os.path.exists(local_path):
        if log_callback:
            log_callback(f"[cpa] cap 管理上传跳过：文件不存在 {local_path}")
        return False
    try:
        with open(local_path, "r", encoding="utf-8") as f:
            raw_text = f.read()
        # 校验是合法 JSON 再发，避免把坏文件推到管理中心
        json.loads(raw_text)
    except Exception as exc:
        if log_callback:
            log_callback(f"[cpa] cap 管理读取失败：{exc}")
        return False
    filename = os.path.basename(local_path)
    sep = "&" if ("?" in base_url) else "?"
    post_url = f"{base_url}{sep}name={filename}"
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": get_user_agent(),
    }
    if timeout_sec is None:
        timeout_sec = float(config.get("cpa_import_grok_timeout_sec", 30) or 30)
    try:
        r = http_post(
            post_url,
            data=raw_text.encode("utf-8"),
            headers=headers,
            proxies={},
            verify=False,
            timeout=float(timeout_sec),
        )
    except Exception as exc:
        if log_callback:
            log_callback(f"[cpa] cap 管理上传异常：{exc}")
        return False
    text = r.text or ""
    ok = r.status_code in (200, 201)
    if ok:
        if log_callback:
            log_callback(f"[cpa] cap 管理上传成功：{filename} (HTTP {r.status_code})")
    else:
        if log_callback:
            log_callback(f"[cpa] cap 管理上传失败：HTTP {r.status_code} {text[:120]}")
    return ok


def upload_account_to_grok2api(account, log_callback=None, *, url=None, api_key=None, timeout_sec=None):
    """把单条账号上传到 grok2api account-imports 接口。

    POST <grok2api_upload_url>
    body: {"accounts": [{email, access_token, refresh_token, sso_token, proxy_url}]}
    Authorization: Bearer <grok2api_upload_api_key>（可选；空则不带鉴权头）
    只读：不修改本地文件。失败只记录、不抛异常。
    """
    post_url = str(url if url is not None else config.get("grok2api_upload_url", "") or "").strip()
    key = str(api_key if api_key is not None else config.get("grok2api_upload_api_key", "") or "").strip()
    if not post_url:
        return False
    if not isinstance(account, dict):
        if log_callback:
            log_callback("[grok2api] 上传跳过：account 不是对象")
        return False
    body_account = build_grok2api_account(
        account.get("email"),
        account.get("access_token"),
        account.get("refresh_token"),
        account.get("sso_token"),
        proxy_url=account.get("proxy_url"),
    )
    if not body_account["email"]:
        if log_callback:
            log_callback("[grok2api] 上传跳过：缺少 email")
        return False
    if not body_account["sso_token"] and log_callback:
        log_callback(f"[grok2api] 警告：{body_account['email']} 缺少 sso_token，仍将上传")
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": get_user_agent(),
    }
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if timeout_sec is None:
        timeout_sec = float(config.get("grok2api_upload_timeout_sec", 30) or 30)
    try:
        r = http_post(
            post_url,
            json={"accounts": [body_account]},
            headers=headers,
            proxies={},
            verify=False,
            timeout=float(timeout_sec),
        )
    except Exception as exc:
        if log_callback:
            log_callback(f"[grok2api] 上传异常：{exc}")
        return False
    text = r.text or ""
    ok = r.status_code in (200, 201)
    if ok:
        if log_callback:
            log_callback(f"[grok2api] 上传成功：{body_account['email']} (HTTP {r.status_code})")
    else:
        if log_callback:
            log_callback(f"[grok2api] 上传失败：HTTP {r.status_code} {text[:120]}")
    return ok


def maybe_upload_exported_account(account=None, cpa_path=None, log_callback=None, cfg=None):
    """注册/重登成功后：按配置同时尝试 CPA(cap) + grok2api 上传。

    - 开关：cpa_upload_enabled / grok2api_upload_enabled（勾选才推该侧）
    - CPA：开关开 + cpa_import_grok_url + cpa_import_grok_api_key + cpa_path
    - grok2api：开关开 + grok2api_upload_url + account 五字段（api_key 可选，空则不带鉴权）
    两侧独立：只勾一侧只推一侧，都勾则都推；缺配置则跳过该侧。
    异常只记日志。不删除本地文件。
    """
    cfg = cfg or config
    results = {"cpa": None, "grok2api": None}

    cpa_enabled = bool(cfg.get("cpa_upload_enabled", True))
    cpa_url = str(cfg.get("cpa_import_grok_url", "") or "").strip()
    cpa_key = str(cfg.get("cpa_import_grok_api_key", "") or "").strip()
    if not cpa_enabled:
        if log_callback and cpa_path:
            log_callback("[cpa] 推送到 CPA 未勾选，跳过 cap 上传")
    elif cpa_path and cpa_url and cpa_key:
        try:
            results["cpa"] = upload_cpa_to_cap_management(
                cpa_path,
                log_callback=log_callback,
                url=cpa_url,
                token=cpa_key,
                timeout_sec=float(cfg.get("cpa_import_grok_timeout_sec", 30) or 30),
            )
        except Exception as exc:
            if log_callback:
                log_callback(f"[cpa] cap 管理上传异常：{exc}")
            results["cpa"] = False
    elif log_callback and cpa_path and (cpa_url or cpa_key):
        log_callback("[cpa] 未配齐 cpa_import_grok_url / cpa_import_grok_api_key，跳过 cap 上传")

    g2_enabled = bool(cfg.get("grok2api_upload_enabled", True))
    g_url = str(cfg.get("grok2api_upload_url", "") or "").strip()
    g_key = str(cfg.get("grok2api_upload_api_key", "") or "").strip()
    if not g2_enabled:
        if log_callback and account:
            log_callback("[grok2api] 推送到 grok2api 未勾选，跳过上传")
    elif account and g_url:
        try:
            # 上传用的 proxy_url 统一取 cap 代理（可被 account 已有值覆盖）
            acc = dict(account)
            if not str(acc.get("proxy_url") or "").strip():
                acc["proxy_url"] = str(cfg.get("cpa_cap_proxy_url", "") or "").strip()
            results["grok2api"] = upload_account_to_grok2api(
                acc,
                log_callback=log_callback,
                url=g_url,
                api_key=g_key,
                timeout_sec=float(cfg.get("grok2api_upload_timeout_sec", 30) or 30),
            )
        except Exception as exc:
            if log_callback:
                log_callback(f"[grok2api] 上传异常：{exc}")
            results["grok2api"] = False

    return results


def export_cpa_xai_for_account(email, password, sso=None, log_callback=None, page=None):
    if not config.get("cpa_export_enabled", True):
        if log_callback:
            log_callback("[cpa] CPA 导出已禁用，跳过")
        return {"ok": False, "skipped": True, "reason": "disabled"}
    try:
        from cpa_export import export_cpa_xai_for_account as _export
        return _export(
            email, password,
            sso=sso,
            page=page,
            config=config,
            log_callback=log_callback,
        )
    except Exception as exc:
        if log_callback:
            log_callback(f"[cpa] CPA xAI 导出失败: {exc}")
        return {"ok": False, "error": str(exc)}


def create_browser_options():
    options = ChromiumOptions()
    options.auto_port()
    options.set_timeouts(base=1)
    if os.path.exists(EXTENSION_PATH):
        options.add_extension(EXTENSION_PATH)
    return options


def _build_request_kwargs(**kwargs):
    request_kwargs = dict(kwargs)
    proxies = request_kwargs.pop("proxies", None)
    if proxies is None:
        proxies = get_proxies()
    if proxies:
        request_kwargs["proxies"] = proxies
    request_kwargs.setdefault("timeout", 15)
    # 默认用上面的 ASCII 路径证书,绕开中文用户目录下 certifi 路径导致的 curl: (77)。
    # 显式传了 verify(如上传用的 verify=False)不会被覆盖。
    request_kwargs.setdefault("verify", DEFAULT_VERIFY)
    return request_kwargs


def http_get(url, **kwargs):
    try:
        return requests.get(url, **_build_request_kwargs(**kwargs))
    except Exception as exc:
        err = str(exc)
        # 代理不可用时自动回退为直连，避免整个流程直接失败
        if "127.0.0.1 port 7890" in err or "Could not connect to server" in err:
            retry_kwargs = dict(kwargs)
            retry_kwargs["proxies"] = {}
            return requests.get(url, **_build_request_kwargs(**retry_kwargs))
        raise


def http_post(url, **kwargs):
    try:
        return requests.post(url, **_build_request_kwargs(**kwargs))
    except Exception as exc:
        err = str(exc)
        if "127.0.0.1 port 7890" in err or "Could not connect to server" in err:
            retry_kwargs = dict(kwargs)
            retry_kwargs["proxies"] = {}
            return requests.post(url, **_build_request_kwargs(**retry_kwargs))
        raise


def raise_if_cancelled(cancel_callback=None):
    if cancel_callback and cancel_callback():
        raise RegistrationCancelled("鐢ㄦ埛鍋滄娉ㄥ唽")


def sleep_with_cancel(seconds, cancel_callback=None):
    deadline = time.time() + max(seconds, 0)
    while True:
        raise_if_cancelled(cancel_callback)
        remaining = deadline - time.time()
        if remaining <= 0:
            return
        time.sleep(min(0.2, remaining))


def get_domains(api_key=None):
    headers = {}
    key = api_key or get_duckmail_api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    resp = http_get(f"{DUCKMAIL_API_BASE}/domains", headers=headers)
    resp.raise_for_status()
    return resp.json().get("hydra:member", [])


def create_account(address, password, api_key=None, expires_in=0):
    headers = {"Content-Type": "application/json"}
    key = api_key or get_duckmail_api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = {"address": address, "password": password, "expiresIn": expires_in}
    resp = http_post(f"{DUCKMAIL_API_BASE}/accounts", json=data, headers=headers)
    resp.raise_for_status()
    return resp.json()


def get_token(address, password):
    data = {"address": address, "password": password}
    resp = http_post(f"{DUCKMAIL_API_BASE}/token", json=data)
    resp.raise_for_status()
    return resp.json().get("token")


def get_messages(token):
    headers = {"Authorization": f"Bearer {token}"}
    resp = http_get(f"{DUCKMAIL_API_BASE}/messages", headers=headers)
    resp.raise_for_status()
    return resp.json().get("hydra:member", [])


def get_message_detail(token, message_id):
    headers = {"Authorization": f"Bearer {token}"}
    resp = http_get(f"{DUCKMAIL_API_BASE}/messages/{message_id}", headers=headers)
    resp.raise_for_status()
    return resp.json()


def cloudflare_get_domains(api_base, api_key=None):
    headers = cloudflare_build_headers(content_type=False)
    if api_key and "Authorization" in headers:
        headers["Authorization"] = f"Bearer {api_key}"
    if api_key and "X-API-Key" in headers:
        headers["X-API-Key"] = api_key
    path = get_cloudflare_path("cloudflare_path_domains", "/domains")
    params = cloudflare_apply_auth_params()
    resp = http_get(f"{api_base}{path}", headers=headers, params=params)
    resp.raise_for_status()
    return _pick_list_payload(resp.json())


def cloudflare_create_account(api_base, address, password, api_key=None, expires_in=0):
    headers = cloudflare_build_headers(content_type=True)
    if api_key and "Authorization" in headers:
        headers["Authorization"] = f"Bearer {api_key}"
    if api_key and "X-API-Key" in headers:
        headers["X-API-Key"] = api_key
    payload = {"address": address, "password": password, "expiresIn": expires_in}
    path = get_cloudflare_path("cloudflare_path_accounts", "/accounts")
    params = cloudflare_apply_auth_params()
    resp = http_post(f"{api_base}{path}", json=payload, headers=headers, params=params)
    resp.raise_for_status()
    return resp.json()


def cloudflare_get_token(api_base, address, password, api_key=None):
    headers = cloudflare_build_headers(content_type=True)
    if api_key and "Authorization" in headers:
        headers["Authorization"] = f"Bearer {api_key}"
    if api_key and "X-API-Key" in headers:
        headers["X-API-Key"] = api_key
    path = get_cloudflare_path("cloudflare_path_token", "/token")
    resp = http_post(
        f"{api_base}{path}",
        json={"address": address, "password": password},
        headers=headers,
        params=cloudflare_apply_auth_params(),
    )
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict):
        if data.get("token"):
            return data.get("token")
        if isinstance(data.get("data"), dict) and data["data"].get("token"):
            return data["data"].get("token")
    return None


def cloudflare_get_messages(api_base, token):
    headers = {"Authorization": f"Bearer {token}"}
    path = get_cloudflare_path("cloudflare_path_messages", "/messages")
    params = {"limit": 20, "offset": 0}
    params = cloudflare_apply_auth_params(params)
    resp = http_get(f"{api_base}{path}", headers=headers, params=params)
    resp.raise_for_status()
    try:
        data = resp.json()
    except Exception:
        raise Exception(f"Cloudflare messages 返回非JSON: {resp.text[:300]}")
    return _pick_list_payload(data)


def cloudflare_get_message_detail(api_base, token, message_id):
    headers = {"Authorization": f"Bearer {token}"}
    candidates = [
        f"{api_base}/api/mail/{message_id}",
        f"{api_base}{get_cloudflare_path('cloudflare_path_messages', '/messages')}/{message_id}",
    ]
    last_err = None
    for url in candidates:
        try:
            resp = http_get(
                url,
                headers=headers,
                params=cloudflare_apply_auth_params(),
            )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict) and isinstance(data.get("data"), dict):
                return data["data"]
            return data
        except Exception as exc:
            last_err = exc
            continue
    raise Exception(f"Cloudflare 获取邮件详情失败: {last_err}")


YYDS_API_BASE = "https://maliapi.215.im/v1"


def get_yyds_api_key():
    return config.get("yyds_api_key", "")


def get_yyds_jwt():
    return config.get("yyds_jwt", "")


def yyds_get_domains(api_key=None, jwt=None):
    key = api_key or get_yyds_api_key()
    token = jwt or get_yyds_jwt()
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    elif key:
        headers["X-API-Key"] = key
    resp = http_get(f"{YYDS_API_BASE}/domains", headers=headers)
    resp.raise_for_status()
    data = resp.json()
    return data.get("data", []) if data.get("success") else []


def yyds_create_account(address=None, domain=None, api_key=None, jwt=None):
    key = api_key or get_yyds_api_key()
    token = jwt or get_yyds_jwt()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    elif key:
        headers["X-API-Key"] = key
    payload = {}
    if address:
        payload["address"] = address
    if domain:
        payload["domain"] = domain
    elif key or token:
        payload["autoDomainStrategy"] = "prefer_owned"
    resp = http_post(f"{YYDS_API_BASE}/accounts", json=payload, headers=headers)
    resp.raise_for_status()
    data = resp.json()
    if data.get("success"):
        return data.get("data", {})
    raise Exception(f"YYDS 鍒涘缓閭澶辫触: {data}")


def yyds_get_token(address, api_key=None, jwt=None):
    key = api_key or get_yyds_api_key()
    token = jwt or get_yyds_jwt()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    elif key:
        headers["X-API-Key"] = key
    resp = http_post(
        f"{YYDS_API_BASE}/token", json={"address": address}, headers=headers
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("success"):
        return data.get("data", {}).get("token")
    raise Exception(f"YYDS 鑾峰彇token澶辫触: {data}")


def yyds_get_messages(address, token=None, api_key=None, jwt=None):
    key = api_key or get_yyds_api_key()
    temp_token = token or jwt or get_yyds_jwt()
    headers = {}
    if temp_token:
        headers["Authorization"] = f"Bearer {temp_token}"
    elif key:
        headers["X-API-Key"] = key
    resp = http_get(
        f"{YYDS_API_BASE}/messages",
        params={"address": address},
        headers=headers,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("success"):
        return data.get("data", {}).get("messages", [])
    return []


def yyds_get_message_detail(message_id, token=None, api_key=None, jwt=None):
    key = api_key or get_yyds_api_key()
    temp_token = token or jwt or get_yyds_jwt()
    headers = {}
    if temp_token:
        headers["Authorization"] = f"Bearer {temp_token}"
    elif key:
        headers["X-API-Key"] = key
    resp = http_get(f"{YYDS_API_BASE}/messages/{message_id}", headers=headers)
    resp.raise_for_status()
    data = resp.json()
    if data.get("success"):
        return data.get("data", {})
    raise Exception(f"YYDS 鑾峰彇閭欢璇︽儏澶辫触: {data}")


def yyds_generate_username(length=10):
    chars = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(chars) for _ in range(length))


def yyds_pick_domain(api_key=None, jwt=None):
    domains = yyds_get_domains(api_key=api_key, jwt=jwt)
    if not domains:
        raise Exception("YYDS 没有返回任何可用域名")
    # 过滤掉已被 x.ai 拒绝的域名
    if _yyds_rejected_domains:
        domains = [d for d in domains if d.get("domain") not in _yyds_rejected_domains]
    if not domains:
        # 全部域名都被封了，清空黑名单重试一次
        _yyds_rejected_domains.clear()
        domains = yyds_get_domains(api_key=api_key, jwt=jwt)
        if not domains:
            raise Exception("YYDS 没有返回任何可用域名")
    # 随机选择，避免总是命中同一个被封的域名
    random.shuffle(domains)
    private = [d for d in domains if d.get("isVerified") and not d.get("isPublic")]
    if private:
        return private[0]["domain"]
    public = [d for d in domains if d.get("isVerified") and d.get("isPublic")]
    if public:
        return public[0]["domain"]
    verified = [d for d in domains if d.get("isVerified")]
    if verified:
        return verified[0]["domain"]
    raise Exception("YYDS 无已验证域名可用")


def yyds_get_email_and_token(api_key=None, jwt=None):
    key = api_key or get_yyds_api_key()
    token = jwt or get_yyds_jwt()
    if not token and not key:
        raise Exception("YYDS API Key 或 JWT 未配置")
    domain = yyds_pick_domain(api_key=key, jwt=token)
    username = yyds_generate_username(10)
    result = yyds_create_account(
        address=username, domain=domain, api_key=key, jwt=token
    )
    address = result.get("address") or f"{username}@{domain}"
    temp_token = result.get("token")
    if not temp_token:
        temp_token = yyds_get_token(address, api_key=key, jwt=token)
    if not temp_token:
        raise Exception("鑾峰彇 YYDS token 澶辫触")
    print(f"[*] 宸插垱寤?YYDS 閭: {address}")
    return address, temp_token


def yyds_get_oai_code(
    token,
    address,
    timeout=180,
    poll_interval=3,
    log_callback=None,
    jwt=None,
    cancel_callback=None,
):
    deadline = time.time() + timeout
    seen_ids = set()
    while time.time() < deadline:
        raise_if_cancelled(cancel_callback)
        try:
            messages = yyds_get_messages(address, token=token, jwt=jwt)
        except Exception as exc:
            if log_callback:
                log_callback(f"[Debug] YYDS 鎷夊彇閭欢鍒楄〃澶辫触: {exc}")
            sleep_with_cancel(poll_interval, cancel_callback)
            continue
        for msg in messages:
            msg_id = msg.get("id")
            if not msg_id or msg_id in seen_ids:
                continue
            seen_ids.add(msg_id)
            to_addrs = [t.get("address", "").lower() for t in (msg.get("to") or [])]
            if address.lower() not in to_addrs:
                continue
            try:
                detail = yyds_get_message_detail(msg_id, token=token, jwt=jwt)
            except Exception as exc:
                if log_callback:
                    log_callback(f"[Debug] YYDS 鑾峰彇閭欢璇︽儏澶辫触: {exc}")
                continue
            parts = []
            text_body = detail.get("text") or ""
            if text_body:
                parts.append(text_body)
            html_list = detail.get("html") or []
            for h in html_list:
                parts.append(re.sub(r"<[^>]+>", " ", h))
            combined = "\n".join(parts)
            subject = detail.get("subject", "")
            if log_callback:
                log_callback(f"[Debug] YYDS 鏀跺埌閭欢: {subject}")
            code = extract_verification_code(combined, subject)
            if code:
                if log_callback:
                    log_callback(f"[*] YYDS 浠庨偖浠朵腑鎻愬彇鍒伴獙璇佺爜: {code}")
                return code
        sleep_with_cancel(poll_interval, cancel_callback)
    raise Exception(f"YYDS 在 {timeout}s 内未收到验证码邮件")


def yyds_mark_domain_rejected(domain: str) -> None:
    """将指定域名加入运行期黑名单，后续 yyds_pick_domain 会自动跳过"""
    _yyds_rejected_domains.add(domain)


def yyds_get_rejected_domains() -> set[str]:
    return set(_yyds_rejected_domains)


def check_email_domain_rejected(log_callback=None):
    """检测页面是否出现域名被 x.ai 拒绝的提示。如果检测到则加入黑名单并抛出 AccountRetryNeeded"""
    try:
        # 等几秒让 x.ai 的拒绝页面加载出来
        time.sleep(3)
        # 轮询最多 8 秒，给页面足够时间渲染
        deadline = time.time() + 8
        while time.time() < deadline:
            result = page.run_js(r"""
const text = document.body ? document.body.innerText : '';
const keywords = ['已被拒绝', 'domain has been rejected', 'is not allowed', 'use another email'];
for (const kw of keywords) {
    if (text.includes(kw)) {
        const match = text.match(/[\w.-]+@([\w.-]+\.\w+)/);
        return {rejected: true, domain: match ? match[1] : ''};
    }
}
// 也检查是否有验证码输入框（说明没被拒，正常流程）
const codeInput = document.querySelector('input[data-testid="code"], input[name="code"], input[placeholder*="code" i], input[placeholder*="验证码"]');
if (codeInput) return {rejected: false, domain: '', hasCodeInput: true};
return {rejected: false, domain: ''};
""")
            if isinstance(result, dict):
                if result.get("hasCodeInput"):
                    return  # 正常流程，有验证码输入框
                if result.get("rejected"):
                    domain = result.get("domain", "")
                    if domain:
                        yyds_mark_domain_rejected(domain)
                    msg = f"域名 {domain or '未知'} 被 x.ai 拒绝，已加入黑名单"
                    if log_callback:
                        log_callback(f"[!] {msg}")
                    raise AccountRetryNeeded(msg)
                if result.get("domain") == "" and not result.get("rejected"):
                    # 页面还在加载中，继续等
                    sleep_with_cancel(1, None)
                    continue
    except AccountRetryNeeded:
        raise
    except Exception:
        pass  # 检测脚本失败不影响正常流程


def generate_username(length=10):
    chars = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(chars) for _ in range(length))


def pick_domain(api_key=None):
    domains = get_domains(api_key=api_key)
    if not domains:
        raise Exception("DuckMail 娌℃湁杩斿洖浠讳綍鍙敤鍩熷悕")
    private = [d for d in domains if d.get("ownerId")]
    verified_private = [d for d in private if d.get("isVerified")]
    if verified_private:
        return verified_private[0]["domain"]
    public = [d for d in domains if d.get("isVerified")]
    if public:
        return public[0]["domain"]
    raise Exception("DuckMail 鏃犲凡楠岃瘉鍩熷悕鍙敤")


def get_forward_domain():
    return str(config.get("forward_domain", "") or "").strip().lstrip("@")


def get_imap_port():
    try:
        return int(config.get("imap_port", 993) or 993)
    except Exception:
        return 993


def imap_decode_header(value):
    decoded = ""
    for part, charset in decode_header(value or ""):
        if isinstance(part, bytes):
            decoded += part.decode(charset or "utf-8", errors="ignore")
        else:
            decoded += part
    return decoded


def imap_get_body(message):
    body = ""
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() not in ("text/plain", "text/html"):
                continue
            payload = part.get_payload(decode=True)
            if payload:
                body += payload.decode(part.get_content_charset() or "utf-8", errors="ignore")
    else:
        payload = message.get_payload(decode=True)
        if payload:
            body += payload.decode(message.get_content_charset() or "utf-8", errors="ignore")
    return body


def imap_message_recipients(message):
    recipients = []
    for header in ("To", "Delivered-To", "X-Original-To", "Envelope-To"):
        value = message.get(header, "")
        if not value:
            continue
        for _, addr in getaddresses([value]):
            addr = (addr or "").strip().lower()
            if addr:
                recipients.append(addr)
    return recipients


def imap_message_matches(message, expected_email, body=""):
    expected = (expected_email or "").strip().lower()
    if not expected:
        return True
    if expected in imap_message_recipients(message):
        return True
    return expected in (body or "").lower()


def imap_message_timestamp(message):
    try:
        raw_date = message.get("Date", "")
        if not raw_date:
            return None
        dt = parsedate_to_datetime(raw_date)
        if dt is None:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def imap_connect():
    server = str(config.get("imap_server", "") or "").strip()
    account = str(config.get("imap_email", "") or "").strip()
    password = str(config.get("imap_password", "") or "")
    if not server or not account or not password:
        raise Exception("IMAP 转发邮箱需要配置 imap_server、imap_email、imap_password")
    port = get_imap_port()
    if port == 993:
        imap = imaplib.IMAP4_SSL(server, port)
    else:
        imap = imaplib.IMAP4(server, port)
        imap.starttls(ssl_context=ssl.create_default_context())
    imap.login(account, password)
    try:
        imap._simple_command(
            "ID",
            '("name" "GrokRegister" "version" "1.0.0" "vendor" "custom" "contact" "%s")' % account,
        )
    except Exception:
        pass
    return imap


def imap_select_inbox(imap):
    inbox = str(config.get("imap_inbox", "INBOX") or "INBOX")
    candidates = [inbox, "INBOX", "Inbox", "&UXZO1mWHTvZZOQ-", "&YBBBQQ-"]
    for name in candidates:
        try:
            status, _ = imap.select(name)
            if status == "OK":
                return name
        except Exception:
            continue
    raise Exception(f"无法选择 IMAP 收件箱: {inbox}")


def imap_forward_get_email_and_token():
    domain = get_forward_domain()
    if not domain:
        raise Exception("域名转发邮箱需要配置 forward_domain")
    return f"{generate_username(10)}@{domain}", "imap_forward"


def imap_forward_get_oai_code(
    dev_token,
    email,
    timeout=180,
    poll_interval=3,
    log_callback=None,
    cancel_callback=None,
):
    deadline = time.time() + timeout
    imap = None
    seen_ids = set()
    try:
        while time.time() < deadline:
            raise_if_cancelled(cancel_callback)
            try:
                if imap is None:
                    imap = imap_connect()
                    if log_callback:
                        log_callback("[*] IMAP 登录成功，开始等待转发验证码")
                imap_select_inbox(imap)
                checked = set()
                for query, tail_size in (("UNSEEN", 200), ("ALL", 200)):
                    _, nums = imap.search(None, query)
                    if not nums or not nums[0]:
                        continue
                    for msg_id in nums[0].split()[-tail_size:]:
                        if msg_id in checked or msg_id in seen_ids:
                            continue
                        checked.add(msg_id)
                        _, data = imap.fetch(msg_id, "(RFC822)")
                        raw = None
                        for item in data or []:
                            if isinstance(item, tuple) and len(item) >= 2 and item[1]:
                                raw = item[1]
                                break
                        if not raw:
                            continue
                        message = email_module.message_from_bytes(raw)
                        subject = imap_decode_header(message.get("Subject", ""))
                        body = imap_get_body(message)
                        if not imap_message_matches(message, email, body):
                            continue
                        seen_ids.add(msg_id)
                        if log_callback:
                            log_callback(f"[Debug] IMAP 收到邮件: {subject}")
                        code = extract_verification_code(body, subject)
                        if code:
                            try:
                                imap.store(msg_id, "+FLAGS", "\\Seen")
                            except Exception:
                                pass
                            if log_callback:
                                log_callback(f"[*] IMAP 从转发邮件中提取到验证码: {code}")
                            return code
                sleep_with_cancel(poll_interval, cancel_callback)
            except Exception as exc:
                msg = str(exc)
                if "LOGIN" in msg or "password" in msg.lower() or "authentication" in msg.lower():
                    raise Exception(
                        "IMAP 登录失败：请确认 IMAP 账号和授权码正确，163 邮箱通常需要开启 IMAP/SMTP 并使用客户端授权码，不是网页登录密码"
                    ) from exc
                if log_callback:
                    log_callback(f"[Debug] IMAP 拉取失败，准备重连: {exc}")
                try:
                    if imap:
                        imap.logout()
                except Exception:
                    pass
                imap = None
                sleep_with_cancel(poll_interval, cancel_callback)
    finally:
        try:
            if imap:
                imap.logout()
        except Exception:
            pass
    raise Exception(f"IMAP 转发邮箱在 {timeout}s 内未收到验证码邮件")


OUTLOOK_LINE_SEP = "----"
# 进程内消费状态：单线程注册循环写入，无并发。每次任务开始由 outlook_reset_run_state 清零。
_outlook_attempted = set()  # 本次运行已尝试过的 email（成败都算），避免重复取
_outlook_current = None     # 当前迭代绑定的账号 dict（email/password/client_id/refresh_token/raw_line）


def outlook_get_token_url():
    default = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
    return str(config.get("outlook_oauth_token_url", default) or default).strip()


def outlook_get_scope():
    default = "https://graph.microsoft.com/Mail.Read offline_access"
    return str(config.get("outlook_oauth_scope", default) or default).strip()


def outlook_get_accounts_file():
    return str(config.get("outlook_accounts_file", "") or "").strip()


def outlook_get_used_dir():
    used = str(config.get("outlook_used_dir", "") or "").strip()
    if used:
        return used
    src = outlook_get_accounts_file()
    if not src:
        return ""
    return os.path.join(os.path.dirname(os.path.abspath(src)), "outlook_used")


def outlook_get_used_file():
    used_dir = outlook_get_used_dir()
    if not used_dir:
        return ""
    return os.path.join(used_dir, "outlook_accounts.used.txt")


def outlook_parse_line(line):
    """解析 `email----password----client_id----refresh_token`，非法行返回 None。"""
    line = (line or "").strip()
    if not line or line.startswith("#"):
        return None
    # refresh_token 内部可能含 "----"，所以只在前 3 段切分，其余整体作为 token
    parts = line.split(OUTLOOK_LINE_SEP, 3)
    if len(parts) < 4:
        return None
    email_addr, password, client_id, refresh_token = (
        parts[0].strip(),
        parts[1].strip(),
        parts[2].strip(),
        parts[3].strip(),
    )
    if not email_addr or "@" not in email_addr:
        return None
    if not client_id or len(refresh_token) < 20:
        return None
    return {
        "email": email_addr,
        "password": password,
        "client_id": client_id,
        "refresh_token": refresh_token,
        "raw_line": line,
    }


def outlook_read_available_accounts():
    src = outlook_get_accounts_file()
    if not src or not os.path.isfile(src):
        return []
    accounts = []
    try:
        with open(src, "r", encoding="utf-8") as f:
            for line in f:
                parsed = outlook_parse_line(line)
                if parsed:
                    accounts.append(parsed)
    except Exception:
        return []
    return accounts


def outlook_reset_run_state():
    """每次任务开始前清空进程内消费状态。"""
    global _outlook_attempted, _outlook_current
    _outlook_attempted = set()
    _outlook_current = None


def outlook_current_email():
    if _outlook_current:
        return _outlook_current.get("email", "")
    return ""


def outlook_select_next_account(log_callback=None):
    """读取账户文件，挑出第一个本运行尚未尝试的账号，缓存到 _outlook_current。无可用则返回 False。"""
    global _outlook_current
    for acc in outlook_read_available_accounts():
        if acc["email"] in _outlook_attempted:
            continue
        _outlook_current = acc
        _outlook_attempted.add(acc["email"])
        return True
    _outlook_current = None
    return False


def outlook_get_email_and_token(api_key=None):
    if not _outlook_current:
        raise Exception("outlook 无可用账号（账户文件为空或已全部用完）")
    acc = _outlook_current
    dev_token = "outlook::{}::{}".format(acc["client_id"], acc["refresh_token"])
    return acc["email"], dev_token


def outlook_unpack_dev_token(dev_token):
    if not dev_token or not dev_token.startswith("outlook::"):
        raise Exception("outlook dev_token 格式错误")
    parts = dev_token[len("outlook::"):].split("::", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise Exception("outlook dev_token 缺少 client_id/refresh_token")
    return parts[0], parts[1]


def outlook_refresh_access_token(client_id, refresh_token, log_callback=None):
    """用 refresh_token 换 access_token。微软端点要求 application/x-www-form-urlencoded，必须用 data=。"""
    data = {
        "client_id": client_id,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "scope": outlook_get_scope(),
    }
    resp = http_post(outlook_get_token_url(), data=data, timeout=30)
    status = getattr(resp, "status_code", 0)
    try:
        payload = resp.json()
    except Exception:
        payload = {}
    if status != 200 or "access_token" not in payload:
        err = payload.get("error_description") or payload.get("error") or (resp.text[:300] if hasattr(resp, "text") else "未知错误")
        raise Exception("outlook 刷新 access_token 失败: {}".format(err))
    access_token = payload.get("access_token")
    new_refresh = payload.get("refresh_token") or refresh_token
    if log_callback:
        log_callback("[Debug] outlook access_token 已刷新, expires_in={}".format(payload.get("expires_in")))
    return access_token, new_refresh


def _outlook_rewrite_token_in_file(path, email_addr, new_refresh_token):
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception:
        return False
    changed = False
    for idx, raw in enumerate(lines):
        parsed = outlook_parse_line(raw)
        if not parsed:
            continue
        if parsed["email"].lower() == email_addr.lower():
            new_line = "{}----{}----{}----{}\n".format(
                parsed["email"], parsed["password"], parsed["client_id"], new_refresh_token
            )
            if not lines[idx].endswith("\n"):
                new_line = new_line.rstrip("\n")
            lines[idx] = new_line
            changed = True
    if not changed:
        return False
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(lines)
        os.replace(tmp, path)
    except Exception:
        return False
    return True


def outlook_persist_rotated_token(email_addr, new_refresh_token, log_callback=None):
    """微软可能下发新 refresh_token 并使旧 token 失效；立即把该 email 所在行的 token 原地改写。"""
    if not new_refresh_token:
        return
    src = outlook_get_accounts_file()
    if src and os.path.isfile(src) and _outlook_rewrite_token_in_file(src, email_addr, new_refresh_token):
        if log_callback:
            log_callback("[Debug] outlook refresh_token 已轮换并写回账户文件")
        return
    used_file = outlook_get_used_file()
    if used_file and os.path.isfile(used_file) and _outlook_rewrite_token_in_file(used_file, email_addr, new_refresh_token):
        if log_callback:
            log_callback("[Debug] outlook refresh_token 已轮换并写回 used 文件")


def _outlook_apply_rotation(email_addr, old_refresh, new_refresh, log_callback=None):
    """刷新返回新 refresh_token 时：回写文件并同步当前账号缓存，避免归档到 used 的是旧 token。

    返回后续应使用的 refresh_token。"""
    if not new_refresh or new_refresh == old_refresh:
        return old_refresh
    outlook_persist_rotated_token(email_addr, new_refresh, log_callback=log_callback)
    global _outlook_current
    if _outlook_current and _outlook_current.get("email", "").lower() == email_addr.lower():
        _outlook_current["refresh_token"] = new_refresh
    return new_refresh


OUTLOOK_GRAPH_BASE = "https://graph.microsoft.com/v1.0"


def outlook_graph_fetch_inbox(access_token, top=20):
    """通过 Microsoft Graph 拉取收件箱最近邮件（新→旧），返回 message dict 列表。"""
    resp = http_get(
        OUTLOOK_GRAPH_BASE + "/me/mailFolders/inbox/messages",
        headers={"Authorization": "Bearer " + access_token},
        params={
            "$top": str(top),
            "$orderby": "receivedDateTime desc",
            "$select": "id,subject,from,toRecipients,receivedDateTime,bodyPreview",
        },
        timeout=20,
    )
    status = getattr(resp, "status_code", 0)
    try:
        payload = resp.json()
    except Exception:
        payload = {}
    if status != 200:
        err_obj = payload.get("error") if isinstance(payload, dict) else None
        err = err_obj.get("message") if isinstance(err_obj, dict) else str(payload)[:200]
        raise Exception("Graph 读取收件箱失败 (status={}): {}".format(status, err))
    return payload.get("value", []) or []


def outlook_graph_body_text(message):
    """从 Graph message 里取出 (subject, bodyPreview)，供 extract_verification_code 用。"""
    return message.get("subject", "") or "", message.get("bodyPreview", "") or ""


def _outlook_pick_xai_code_from_existing(messages, within_seconds=180, log_callback=None):
    """在一批“已存在”邮件里挑出最近 within_seconds 内到达的 x.ai 验证码。

    修 outlook_get_oai_code 的时序竞争：x.ai 验证码投递通常只要 1~2 秒，邮件常常在基线快照
    建立之前就已落到收件箱，会被 baseline 集合当成旧邮件吞掉（表现为“一直等不到验证码”）。
    因此建立基线后，先在“刚刚到达”的已有邮件里找 x.ai 验证码，命中就直接返回。

    messages 应已按 receivedDateTime desc 排序，返回第一个能提取到码的（即最新一封）。
    within_seconds 取较宽松的窗口（默认 180 秒）以覆盖“提交注册→进入取码步骤”之间的页面耗时；
    outlook 账号是一次性使用的（注册成功即移入 used 文件），收件箱里不会存在更早的 x.ai 旧码，
    时间窗只是兜底，避免极端情况下吃到更早的残留邮件。
    """
    cutoff = datetime.datetime.now(timezone.utc) - datetime.timedelta(seconds=within_seconds)
    for m in messages:
        ts = m.get("receivedDateTime") or ""
        try:
            dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except Exception:
            dt = None
        if dt is not None and dt < cutoff:
            break  # 已按 desc 排序，碰到窗口外的旧邮件即可停止
        subject, body = outlook_graph_body_text(m)
        code = extract_verification_code(body, subject)
        if code:
            return code
    return None


def outlook_get_oai_code(
    dev_token,
    email,
    timeout=180,
    poll_interval=3,
    log_callback=None,
    cancel_callback=None,
):
    client_id, refresh_token = outlook_unpack_dev_token(dev_token)
    access_token, new_refresh = outlook_refresh_access_token(
        client_id, refresh_token, log_callback=log_callback
    )
    refresh_token = _outlook_apply_rotation(email, refresh_token, new_refresh, log_callback=log_callback)

    # 基线快照：记录开始轮询时已存在的邮件 id，只对"新到的"邮件做提取，避免读到旧验证码。
    baseline = set()
    try:
        existing = outlook_graph_fetch_inbox(access_token, top=50)
        baseline = {m.get("id") for m in existing if m.get("id")}
        if log_callback:
            log_callback("[*] outlook Graph 已连通，收件箱基线 {} 封，等待新验证码".format(len(baseline)))
        # 修时序竞争：x.ai 投递只要 1~2 秒，验证码邮件常常在基线快照建立之前就已到达，会被
        # baseline 当成旧邮件吞掉（曾导致“一直等不到验证码”）。建立基线后先在“刚刚到达
        # （180 秒内）”的已有邮件里找 x.ai 验证码，命中就直接返回，避免白等一个 timeout。
        existing_code = _outlook_pick_xai_code_from_existing(
            existing, within_seconds=180, log_callback=log_callback
        )
        if existing_code:
            if log_callback:
                log_callback("[*] outlook 从基线中已存在的 x.ai 邮件提取到验证码: {}".format(existing_code))
            return existing_code
    except Exception as exc:
        if log_callback:
            log_callback("[Debug] outlook Graph 基线拉取失败（忽略，按全新处理）: {}".format(exc))

    deadline = time.time() + timeout
    while time.time() < deadline:
        raise_if_cancelled(cancel_callback)
        try:
            messages = outlook_graph_fetch_inbox(access_token, top=20)
        except Exception as exc:
            low = str(exc).lower()
            if any(k in low for k in ("401", "unauthor", "expired", "invalid auth", "token")):
                if log_callback:
                    log_callback("[Debug] outlook Graph 鉴权失败，刷新 access_token 后重试: {}".format(exc))
                access_token, new_refresh = outlook_refresh_access_token(
                    client_id, refresh_token, log_callback=log_callback
                )
                refresh_token = _outlook_apply_rotation(email, refresh_token, new_refresh, log_callback=log_callback)
                sleep_with_cancel(poll_interval, cancel_callback)
                continue
            if log_callback:
                log_callback("[Debug] outlook Graph 拉取失败，重试: {}".format(exc))
            sleep_with_cancel(poll_interval, cancel_callback)
            continue
        for m in messages:
            mid = m.get("id")
            if not mid or mid in baseline:
                continue
            subject, body = outlook_graph_body_text(m)
            if log_callback:
                log_callback("[Debug] outlook 新邮件: {}".format(subject))
            code = extract_verification_code(body, subject)
            if code:
                if log_callback:
                    log_callback("[*] outlook 从邮件中提取到验证码: {}".format(code))
                return code
        sleep_with_cancel(poll_interval, cancel_callback)
    raise Exception("outlook 邮箱在 {}s 内未收到验证码邮件".format(timeout))


def outlook_commit_current(log_callback=None):
    """注册成功：把当前账号行追加到 used 文件，并从源文件删除该行。"""
    global _outlook_current
    acc = _outlook_current
    if not acc:
        return
    # 始终从字段重建行：refresh_token 可能在取码期间被轮换过，缓存里的 raw_line 已过期
    raw_line = "{}----{}----{}----{}\n".format(
        acc["email"], acc.get("password", ""), acc["client_id"], acc["refresh_token"]
    )
    used_file = outlook_get_used_file()
    if used_file:
        try:
            os.makedirs(os.path.dirname(used_file), exist_ok=True)
            with open(used_file, "a", encoding="utf-8") as f:
                f.write(raw_line)
        except Exception as exc:
            if log_callback:
                log_callback("[Debug] outlook 写 used 文件失败: {}".format(exc))
    remaining = None
    src = outlook_get_accounts_file()
    if src and os.path.isfile(src):
        try:
            with open(src, "r", encoding="utf-8") as f:
                lines = f.readlines()
            kept = []
            removed = False
            for raw in lines:
                parsed = outlook_parse_line(raw)
                if (not removed) and parsed and parsed["email"].lower() == acc["email"].lower():
                    removed = True
                    continue
                kept.append(raw)
            tmp = src + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(kept)
            os.replace(tmp, src)
            remaining = sum(1 for raw in kept if outlook_parse_line(raw))
        except Exception as exc:
            if log_callback:
                log_callback("[Debug] outlook 更新账户文件失败（该账号可能仍在源文件）: {}".format(exc))
    if log_callback:
        if remaining is None:
            log_callback("[*] outlook 已消费账号并移出账户文件: {}".format(acc["email"]))
        else:
            log_callback(
                "[*] outlook 已消费账号并移出账户文件: {}（剩余 {}）".format(acc["email"], remaining)
            )
    _outlook_current = None


def outlook_clear_current():
    """注册失败：仅清空当前缓存，行保留在源文件，下次运行还会重试。"""
    global _outlook_current
    _outlook_current = None


def get_email_provider():
    return config.get("email_provider", "duckmail")


def get_email_and_token(api_key=None):
    provider = get_email_provider()
    if provider == "outlook":
        return outlook_get_email_and_token()
    if provider == "imap_forward":
        return imap_forward_get_email_and_token()
    if provider == "yyds":
        return yyds_get_email_and_token(api_key=api_key, jwt=get_yyds_jwt())
    if provider == "cloudflare":
        api_base = get_cloudflare_api_base()
        if not api_base:
            raise Exception("Cloudflare API Base 未配置")
        try:
            # cloudflare_temp_email 专用模式
            return cloudflare_create_temp_address(api_base)
        except Exception as primary_exc:
            # 兜底回退到 Mail.tm 风格
            key = api_key or get_cloudflare_api_key()
            domains = cloudflare_get_domains(api_base, api_key=key)
            if not domains:
                raise Exception(f"Cloudflare 创建邮箱失败: {primary_exc}")
            verified = [d for d in domains if d.get("isVerified")]
            target = verified[0] if verified else domains[0]
            domain = target.get("domain")
            if not domain:
                raise Exception("Cloudflare 域名数据格式错误，缺少 domain 字段")
            username = generate_username(10)
            address = f"{username}@{domain}"
            password = secrets.token_urlsafe(12)
            cloudflare_create_account(
                api_base, address, password, api_key=key, expires_in=0
            )
            token = cloudflare_get_token(api_base, address, password, api_key=key)
            if not token:
                raise Exception("获取 Cloudflare 邮箱 token 失败")
            return address, token
    key = api_key or get_duckmail_api_key()
    domain = pick_domain(api_key=key)
    username = generate_username(10)
    address = f"{username}@{domain}"
    password = secrets.token_urlsafe(12)
    create_account(address, password, api_key=key, expires_in=0)
    token = get_token(address, password)
    if not token:
        raise Exception("鑾峰彇 DuckMail token 澶辫触")
    return address, token


def get_oai_code(
    dev_token,
    email,
    timeout=180,
    poll_interval=3,
    log_callback=None,
    cancel_callback=None,
    resend_callback=None,
):
    provider = get_email_provider()
    if provider == "outlook":
        return outlook_get_oai_code(
            dev_token,
            email,
            timeout=timeout,
            poll_interval=poll_interval,
            log_callback=log_callback,
            cancel_callback=cancel_callback,
        )
    if provider == "imap_forward":
        return imap_forward_get_oai_code(
            dev_token,
            email,
            timeout=timeout,
            poll_interval=poll_interval,
            log_callback=log_callback,
            cancel_callback=cancel_callback,
        )
    if provider == "yyds":
        return yyds_get_oai_code(
            dev_token,
            email,
            timeout=timeout,
            poll_interval=poll_interval,
            log_callback=log_callback,
            jwt=get_yyds_jwt(),
            cancel_callback=cancel_callback,
        )
    if provider == "cloudflare":
        return cloudflare_get_oai_code(
            dev_token,
            email,
            timeout=timeout,
            poll_interval=poll_interval,
            log_callback=log_callback,
            cancel_callback=cancel_callback,
            resend_callback=resend_callback,
        )
    return duckmail_get_oai_code(
        dev_token,
        email,
        timeout=timeout,
        poll_interval=poll_interval,
        log_callback=log_callback,
        cancel_callback=cancel_callback,
    )


def extract_verification_code(text, subject=""):
    if subject:
        match = re.search(r"^([A-Z0-9]{3}-[A-Z0-9]{3})\s+xAI", subject, re.IGNORECASE)
        if match:
            return match.group(1)
    match = re.search(r"\b([A-Z0-9]{3}-[A-Z0-9]{3})\b", text, re.IGNORECASE)
    if match:
        return match.group(1)
    patterns = [
        r"verification\s+code[:\s]+(\d{4,8})",
        r"your\s+code[:\s]+(\d{4,8})",
        r"confirm(?:ation)?\s+code[:\s]+(\d{4,8})",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1)
    return None


def duckmail_get_oai_code(
    dev_token,
    email,
    timeout=180,
    poll_interval=3,
    log_callback=None,
    cancel_callback=None,
):
    deadline = time.time() + timeout
    seen_ids = set()
    while time.time() < deadline:
        raise_if_cancelled(cancel_callback)
        try:
            messages = get_messages(dev_token)
        except Exception as exc:
            if log_callback:
                log_callback(f"[Debug] 鎷夊彇閭欢鍒楄〃澶辫触: {exc}")
            sleep_with_cancel(poll_interval, cancel_callback)
            continue
        for msg in messages:
            msg_id = msg.get("id") or msg.get("msgid")
            if not msg_id or msg_id in seen_ids:
                continue
            seen_ids.add(msg_id)
            recipients = [t.get("address", "").lower() for t in (msg.get("to") or [])]
            if email.lower() not in recipients:
                continue
            try:
                detail = get_message_detail(dev_token, msg_id)
            except Exception as exc:
                if log_callback:
                    log_callback(f"[Debug] 鑾峰彇閭欢璇︽儏澶辫触: {exc}")
                continue
            parts = []
            text_body = detail.get("text") or ""
            if text_body:
                parts.append(text_body)
            html_list = detail.get("html") or []
            for h in html_list:
                parts.append(re.sub(r"<[^>]+>", " ", h))
            combined = "\n".join(parts)
            subject = detail.get("subject", "")
            if log_callback:
                log_callback(f"[Debug] 鏀跺埌閭欢: {subject}")
            code = extract_verification_code(combined, subject)
            if code:
                if log_callback:
                    log_callback(f"[*] 浠庨偖浠朵腑鎻愬彇鍒伴獙璇佺爜: {code}")
                return code
        sleep_with_cancel(poll_interval, cancel_callback)
    raise Exception(f"在 {timeout}s 内未收到验证码邮件")


def cloudflare_get_oai_code(
    dev_token,
    email,
    timeout=180,
    poll_interval=3,
    log_callback=None,
    cancel_callback=None,
    resend_callback=None,
):
    api_base = get_cloudflare_api_base()
    if not api_base:
        raise Exception("Cloudflare API Base 未配置")
    deadline = time.time() + timeout
    # 同一封邮件正文可能延迟可读，允许多次重试解析，避免偶发漏码
    seen_attempts = {}
    next_resend_at = time.time() + 35
    while time.time() < deadline:
        raise_if_cancelled(cancel_callback)
        if resend_callback and time.time() >= next_resend_at:
            try:
                resend_callback()
                if log_callback:
                    log_callback("[*] 已触发重新发送验证码")
            except Exception as exc:
                if log_callback:
                    log_callback(f"[Debug] 触发重发验证码失败: {exc}")
            next_resend_at = time.time() + 35
        try:
            messages = cloudflare_get_messages(api_base, dev_token)
        except Exception as exc:
            if log_callback:
                log_callback(f"[Debug] Cloudflare 拉取邮件列表失败: {exc}")
            sleep_with_cancel(poll_interval, cancel_callback)
            continue
        if log_callback:
            log_callback(f"[Debug] Cloudflare 本轮邮件数量: {len(messages)}")

        for msg in messages:
            msg_id = msg.get("id") or msg.get("msgid")
            if not msg_id:
                continue
            attempt = int(seen_attempts.get(msg_id, 0))
            if attempt >= 5:
                continue
            seen_attempts[msg_id] = attempt + 1
            recipients = [t.get("address", "").lower() for t in (msg.get("to") or [])]
            msg_addr = str(msg.get("address", "")).lower()
            # 优先匹配目标邮箱；若结构不一致也允许继续解析，避免接口字段漂移导致漏码
            address_matched = True
            if recipients:
                address_matched = email.lower() in recipients
            elif msg_addr:
                address_matched = msg_addr == email.lower()
            if not address_matched and log_callback:
                log_callback(f"[Debug] 跳过疑似非目标邮件 id={msg_id} address={msg_addr} to={recipients}")
                continue
            parts = []
            # 先直接从列表项取内容，避免 detail 接口差异导致漏码
            for field in ("text", "raw", "content", "intro", "body", "snippet"):
                value = msg.get(field)
                if isinstance(value, str) and value.strip():
                    parts.append(value)
            html_list = msg.get("html") or []
            if isinstance(html_list, str):
                html_list = [html_list]
            for h in html_list:
                parts.append(re.sub(r"<[^>]+>", " ", h))
            subject = str(msg.get("subject", "") or "")
            combined = "\n".join(parts)
            # 再尝试 detail 接口补全内容
            try:
                detail = cloudflare_get_message_detail(api_base, dev_token, msg_id)
                for field in ("text", "raw", "content", "intro", "body", "snippet"):
                    value = detail.get(field)
                    if isinstance(value, str) and value.strip():
                        combined += "\n" + value
                html_list2 = detail.get("html") or []
                if isinstance(html_list2, str):
                    html_list2 = [html_list2]
                for h in html_list2:
                    combined += "\n" + re.sub(r"<[^>]+>", " ", h)
                if not subject:
                    subject = str(detail.get("subject", "") or "")
            except Exception as exc:
                if log_callback:
                    log_callback(f"[Debug] Cloudflare detail接口失败，改用列表内容解析: {exc}")
            if log_callback:
                log_callback(f"[Debug] Cloudflare 收到邮件: {subject}")
            code = extract_verification_code(combined, subject)
            if code:
                if log_callback:
                    log_callback(f"[*] Cloudflare 从邮件中提取到验证码: {code}")
                return code
            elif log_callback:
                log_callback(f"[Debug] 邮件已解析但未提取到验证码 id={msg_id} attempt={seen_attempts[msg_id]}")
        sleep_with_cancel(poll_interval, cancel_callback)
    raise Exception(f"Cloudflare 在 {timeout}s 内未收到验证码邮件")


def generate_random_birthdate():
    import datetime as dt

    today = dt.date.today()
    age = random.randint(20, 40)
    birth_year = today.year - age
    birth_month = random.randint(1, 12)
    birth_day = random.randint(1, 28)
    return f"{birth_year}-{birth_month:02d}-{birth_day:02d}T16:00:00.000Z"


def response_preview(res, limit=200):
    try:
        text = str(res.text or "")
    except Exception:
        text = ""
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def is_cloudflare_block_response(res):
    try:
        headers = {str(k).lower(): str(v).lower() for k, v in dict(res.headers).items()}
        text = str(res.text or "").lower()
        server = headers.get("server", "")
        content_type = headers.get("content-type", "")
        return (
            res.status_code in (403, 429, 503)
            and (
                "cloudflare" in server
                or "cloudflare" in text
                or "cf-error" in text
                or "__cf_chl" in text
                or "text/html" in content_type
            )
        )
    except Exception:
        return False


def set_birth_date(session, log_callback=None):
    url = "https://grok.com/rest/auth/set-birth-date"
    new_headers = {
        "content-type": "application/json",
        "origin": "https://grok.com",
        "referer": "https://grok.com/",
    }
    payload = {"birthDate": generate_random_birthdate()}
    try:
        res = session.post(url, json=payload, headers=new_headers, timeout=15)
        if log_callback:
            log_callback(
                f"[Debug] set_birth_date status: {res.status_code}, body: {response_preview(res)}"
            )
        if 200 <= res.status_code < 300:
            return True, "ok"
        if is_cloudflare_block_response(res):
            return (
                False,
                "set_birth_date 被 grok.com 的 Cloudflare 防护拦截，HTTP "
                f"{res.status_code}",
            )
        return False, f"set_birth_date HTTP {res.status_code}: {response_preview(res)}"
    except Exception as e:
        if log_callback:
            log_callback(f"[set_birth_date] 异常: {e}")
        return False, f"set_birth_date 异常: {e}"


def set_tos_accepted(session, log_callback=None):
    url = "https://accounts.x.ai/auth_mgmt.AuthManagement/SetTosAcceptedVersion"
    payload = struct.pack("B", (2 << 3) | 0) + struct.pack("B", 1)
    data = b"\x00" + struct.pack(">I", len(payload)) + payload
    new_headers = {
        "content-type": "application/grpc-web+proto",
        "x-grpc-web": "1",
        "x-user-agent": "connect-es/2.1.1",
        "origin": "https://accounts.x.ai",
        "referer": "https://accounts.x.ai/accept-tos",
    }
    try:
        res = session.post(url, data=data, headers=new_headers, timeout=15)
        if log_callback:
            log_callback(f"[Debug] set_tos_accepted status: {res.status_code}")
        if 200 <= res.status_code < 300:
            return True, "ok"
        if is_cloudflare_block_response(res):
            return (
                False,
                "set_tos_accepted 被 accounts.x.ai 的 Cloudflare 防护拦截，HTTP "
                f"{res.status_code}",
            )
        return False, f"set_tos_accepted HTTP {res.status_code}: {response_preview(res)}"
    except Exception as e:
        if log_callback:
            log_callback(f"[set_tos_accepted] 异常: {e}")
        return False, f"set_tos_accepted 异常: {e}"


def encode_grpc_nsfw_settings():
    field1_content = bytes([0x10, 0x01])
    field1 = bytes([0x0A, len(field1_content)]) + field1_content
    nsfw_string = b"always_show_nsfw_content"
    field2_inner = bytes([0x0A, len(nsfw_string)]) + nsfw_string
    field2 = bytes([0x12, len(field2_inner)]) + field2_inner
    payload = field1 + field2
    return b"\x00" + struct.pack(">I", len(payload)) + payload


def update_nsfw_settings(session, log_callback=None):
    url = "https://grok.com/auth_mgmt.AuthManagement/UpdateUserFeatureControls"
    data = encode_grpc_nsfw_settings()
    new_headers = {
        "content-type": "application/grpc-web+proto",
        "x-grpc-web": "1",
        "origin": "https://grok.com",
        "referer": "https://grok.com/",
    }
    try:
        res = session.post(url, data=data, headers=new_headers, timeout=15)
        if log_callback:
            log_callback(
                f"[Debug] update_nsfw status: {res.status_code}, body: {response_preview(res)}"
            )
        if 200 <= res.status_code < 300:
            return True, "ok"
        if is_cloudflare_block_response(res):
            return (
                False,
                "update_nsfw_settings 被 grok.com 的 Cloudflare 防护拦截，HTTP "
                f"{res.status_code}",
            )
        return False, f"update_nsfw_settings HTTP {res.status_code}: {response_preview(res)}"
    except Exception as e:
        if log_callback:
            log_callback(f"[update_nsfw] 异常: {e}")
        return False, f"update_nsfw_settings 异常: {e}"


def enable_nsfw_for_token(token, cf_clearance="", log_callback=None):
    proxies = get_proxies()
    user_agent = get_user_agent()
    try:
        with requests.Session(impersonate="chrome120", proxies=proxies, verify=DEFAULT_VERIFY) as session:
            cookie_parts = [f"sso={token}", f"sso-rw={token}"]
            if cf_clearance:
                cookie_parts.append(f"cf_clearance={cf_clearance}")
            session.headers.update(
                {
                    "user-agent": user_agent,
                    "cookie": "; ".join(cookie_parts),
                }
            )
            ok, message = set_tos_accepted(session, log_callback)
            if not ok:
                return False, message
            ok, message = set_birth_date(session, log_callback)
            if not ok:
                return False, message
            ok, message = update_nsfw_settings(session, log_callback)
            if not ok:
                return False, message
            return True, "成功开启 NSFW"
    except Exception as e:
        return False, f"异常: {str(e)}"


SIGNUP_URL = "https://accounts.x.ai/sign-up?redirect=grok-com"

browser = None
page = None


def setup_light_theme(root):
    try:
        root.option_add("*Background", UI_BG)
        root.option_add("*Foreground", UI_FG)
        root.option_add("*selectBackground", UI_ACTIVE_BG)
        root.option_add("*selectForeground", UI_FG)
        root.option_add("*insertBackground", UI_FG)
        root.option_add("*Entry.Background", UI_ENTRY_BG)
        root.option_add("*Text.Background", UI_ENTRY_BG)
        root.option_add("*Menu.Background", UI_ENTRY_BG)
        root.option_add("*Menu.Foreground", UI_FG)
        style = ttk.Style(root)
        available = set(style.theme_names())
        if "clam" in available:
            style.theme_use("clam")
        elif "default" in available:
            style.theme_use("default")
        root.configure(bg=UI_BG)
        style.configure(".", background=UI_BG, foreground=UI_FG, fieldbackground=UI_ENTRY_BG)
        style.configure("TFrame", background=UI_BG)
        style.configure("TLabelframe", background=UI_BG, foreground=UI_FG)
        style.configure("TLabelframe.Label", background=UI_BG, foreground=UI_FG)
        style.configure("TLabel", background=UI_BG, foreground=UI_FG)
        style.configure("TCheckbutton", background=UI_BG, foreground=UI_FG)
        style.configure("TButton", background=UI_BUTTON_BG, foreground=UI_FG)
        style.configure("TEntry", fieldbackground=UI_ENTRY_BG, foreground=UI_FG)
        style.configure("TCombobox", fieldbackground=UI_ENTRY_BG, foreground=UI_FG)
        style.configure("TSpinbox", fieldbackground=UI_ENTRY_BG, foreground=UI_FG)
    except Exception:
        pass


def tk_label(parent, text="", **kwargs):
    return tk.Label(parent, text=text, bg=kwargs.pop("bg", UI_BG), fg=kwargs.pop("fg", UI_FG), **kwargs)


def tk_entry(parent, textvariable=None, width=30, **kwargs):
    return tk.Entry(
        parent,
        textvariable=textvariable,
        width=width,
        bg=UI_ENTRY_BG,
        fg=UI_FG,
        insertbackground=UI_FG,
        disabledbackground="#2f2f2f",
        disabledforeground=UI_MUTED_FG,
        highlightthickness=1,
        highlightbackground="#555555",
        relief=tk.SOLID,
        **kwargs,
    )


def tk_button(parent, text="", command=None, state=tk.NORMAL, **kwargs):
    return tk.Button(
        parent,
        text=text,
        command=command,
        state=state,
        bg=UI_BUTTON_BG,
        fg=UI_FG,
        activebackground=UI_ACTIVE_BG,
        activeforeground=UI_FG,
        disabledforeground="#777777",
        relief=tk.RAISED,
        padx=10,
        pady=3,
        **kwargs,
    )


def tk_checkbutton(parent, text="", variable=None, **kwargs):
    return tk.Checkbutton(
        parent,
        text=text,
        variable=variable,
        bg=UI_BG,
        fg=UI_FG,
        activebackground=UI_BG,
        activeforeground=UI_FG,
        selectcolor="#3d7be0",
        **kwargs,
    )


def tk_option_menu(parent, variable, values, width=12):
    menu = tk.OptionMenu(parent, variable, *values)
    menu.configure(
        width=width,
        bg=UI_ENTRY_BG,
        fg=UI_FG,
        activebackground=UI_ACTIVE_BG,
        activeforeground=UI_FG,
        highlightthickness=1,
        highlightbackground="#555555",
        relief=tk.SOLID,
    )
    menu["menu"].configure(bg=UI_ENTRY_BG, fg=UI_FG, activebackground=UI_ACTIVE_BG, activeforeground=UI_FG)
    return menu


def start_browser(log_callback=None):
    global browser, page
    last_exc = None
    for attempt in range(1, 5):
        try:
            browser = Chromium(create_browser_options())
            tabs = browser.get_tabs()
            page = tabs[-1] if tabs else browser.new_tab()
            if log_callback and getattr(browser, "user_data_path", None):
                log_callback(f"[Debug] 当前浏览器资料目录: {browser.user_data_path}")
            if log_callback and attempt > 1:
                log_callback(f"[*] 浏览器第 {attempt} 次启动成功")
            return browser, page
        except Exception as exc:
            last_exc = exc
            if log_callback:
                log_callback(f"[Debug] 浏览器启动失败(第{attempt}/4次): {exc}")
            try:
                if browser is not None:
                    browser.quit(del_data=True)
            except Exception:
                pass
            browser = None
            page = None
            time.sleep(min(1.5 * attempt, 4))
    raise Exception(f"浏览器启动失败，已重试4次: {last_exc}")


def stop_browser():
    global browser, page
    if browser is not None:
        try:
            browser.quit(del_data=True)
        except Exception:
            pass
    browser = None
    page = None


def restart_browser(log_callback=None):
    stop_browser()
    return start_browser(log_callback=log_callback)


def cleanup_runtime_memory(log_callback=None, reason="定期清理"):
    if log_callback:
        log_callback(f"[*] {reason}: 关闭浏览器并清理内存")
    stop_browser()
    collected = gc.collect()
    if log_callback:
        log_callback(f"[*] Python GC 已回收对象数: {collected}")


def refresh_active_page():
    global browser, page
    if browser is None:
        restart_browser()
    try:
        tabs = browser.get_tabs()
        if tabs:
            page = tabs[-1]
        else:
            page = browser.new_tab()
    except Exception:
        restart_browser()
    return page


def click_email_signup_button(timeout=10, log_callback=None, cancel_callback=None):
    global page
    deadline = time.time() + timeout
    while time.time() < deadline:
        raise_if_cancelled(cancel_callback)
        if log_callback:
            log_callback("[Debug] 尝试查找“使用邮箱注册”按钮...")

        clicked = page.run_js(r"""
function isVisible(node) {
    if (!node) return false;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}
function nodeText(node) {
    return [
        node.innerText,
        node.textContent,
        node.getAttribute('aria-label'),
        node.getAttribute('title'),
        node.getAttribute('href'),
    ].filter(Boolean).join(' ').replace(/\s+/g, ' ').trim();
}
function scoreEntry(node) {
    const compact = nodeText(node).replace(/\s+/g, '');
    const lower = compact.toLowerCase();
    if (compact.includes('使用邮箱注册')) return 100;
    if (lower.includes('signupwithemail')) return 95;
    if (lower.includes('continuewithemail')) return 90;
    if (lower.includes('email') && (lower.includes('sign') || lower.includes('continue') || lower.includes('use') || lower.includes('with'))) return 80;
    if (lower === 'email' || lower.includes('邮箱')) return 70;
    return 0;
}
const candidates = Array.from(document.querySelectorAll('button, a, [role="button"]'))
    .filter((node) => isVisible(node) && !node.disabled && node.getAttribute('aria-disabled') !== 'true')
    .map((node) => ({ node, score: scoreEntry(node), text: nodeText(node) }))
    .filter((item) => item.score > 0)
    .sort((a, b) => b.score - a.score);
const target = candidates[0]?.node || null;
if (!target) {
    return false;
}
target.click();
return candidates[0].text || true;
        """)

        if clicked:
            if log_callback:
                detail = f": {clicked}" if isinstance(clicked, str) else ""
                log_callback(f"[*] 已点击「使用邮箱注册」按钮{detail}")
            sleep_with_cancel(2, cancel_callback)
            return True

        if log_callback:
            current_url = page.url if page else "none"
            log_callback(f"[Debug] 当前URL: {current_url}")

        sleep_with_cancel(1, cancel_callback)

    if log_callback:
        page_html = page.html[:500] if page else "no page"
        log_callback(f"[Debug] 页面内容片段: {page_html}")

    raise Exception("未找到「使用邮箱注册」按钮")


def open_signup_page(log_callback=None, cancel_callback=None):
    global browser, page
    raise_if_cancelled(cancel_callback)
    if browser is None:
        start_browser()
        if log_callback:
            log_callback("[*] 浏览器已启动")
    try:
        page = browser.get_tab(0)
        page.get(SIGNUP_URL)
    except Exception as e:
        if log_callback:
            log_callback(f"[Debug] 打开URL异常: {e}")
        try:
            page = browser.new_tab(SIGNUP_URL)
        except Exception as e2:
            if log_callback:
                log_callback(f"[Debug] 创建新标签页异常: {e2}")
            restart_browser()
            page = browser.new_tab(SIGNUP_URL)
    page.wait.doc_loaded()
    sleep_with_cancel(2, cancel_callback)
    if log_callback:
        log_callback(f"[*] 当前URL: {page.url}")
    click_email_signup_button(
        log_callback=log_callback, cancel_callback=cancel_callback
    )


def has_profile_form(log_callback=None):
    refresh_active_page()
    try:
        return bool(
            page.run_js(
                """
const givenInput = document.querySelector('input[data-testid="givenName"], input[name="givenName"], input[autocomplete="given-name"]');
const familyInput = document.querySelector('input[data-testid="familyName"], input[name="familyName"], input[autocomplete="family-name"]');
const passwordInput = document.querySelector('input[data-testid="password"], input[name="password"], input[type="password"]');
return !!(givenInput && familyInput && passwordInput);
            """
            )
        )
    except Exception:
        return False


def fill_email_and_submit(timeout=45, log_callback=None, cancel_callback=None):
    raise_if_cancelled(cancel_callback)
    email, dev_token = get_email_and_token()
    if not email or not dev_token:
        raise Exception("获取邮箱失败")
    if log_callback:
        log_callback(f"[*] 已创建邮箱: {email}")
    deadline = time.time() + timeout
    last_diag_time = 0
    last_reclick_time = 0
    last_snapshot = None
    while time.time() < deadline:
        raise_if_cancelled(cancel_callback)
        filled = page.run_js(
            """
const email = arguments[0];
function isVisible(node) {
    if (!node) return false;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}
function textOf(node) {
    return [
        node.innerText,
        node.textContent,
        node.getAttribute('aria-label'),
        node.getAttribute('title'),
        node.getAttribute('placeholder'),
        node.getAttribute('data-testid'),
        node.getAttribute('name'),
        node.getAttribute('id'),
        node.getAttribute('autocomplete'),
    ].filter(Boolean).join(' ').replace(/\s+/g, ' ').trim();
}
function describeInput(node) {
    return [
        `type=${node.getAttribute('type') || ''}`,
        `name=${node.getAttribute('name') || ''}`,
        `id=${node.getAttribute('id') || ''}`,
        `placeholder=${node.getAttribute('placeholder') || ''}`,
        `aria=${node.getAttribute('aria-label') || ''}`,
        `testid=${node.getAttribute('data-testid') || ''}`,
    ].join(' ').replace(/\s+/g, ' ').trim().slice(0, 160);
}
function describeAction(node) {
    return textOf(node).slice(0, 120);
}
function emailCandidates() {
    const direct = Array.from(document.querySelectorAll('input[data-testid="email"], input[name="email"], input[type="email"], input[autocomplete="email"], input[placeholder*="mail" i], input[aria-label*="mail" i]'));
    const all = Array.from(document.querySelectorAll('input, textarea'));
    for (const node of all) {
        const type = (node.getAttribute('type') || '').toLowerCase();
        if (['hidden', 'submit', 'button', 'checkbox', 'radio', 'file', 'search'].includes(type)) continue;
        const meta = textOf(node).toLowerCase();
        if (meta.includes('email') || meta.includes('e-mail') || meta.includes('mail') || meta.includes('邮箱') || meta.includes('电子邮件')) {
            direct.push(node);
        }
    }
    return Array.from(new Set(direct));
}
const visibleInputs = Array.from(document.querySelectorAll('input, textarea'))
    .filter((node) => isVisible(node) && !node.disabled && !node.readOnly)
    .map(describeInput)
    .slice(0, 8);
const visibleActions = Array.from(document.querySelectorAll('button, a, [role="button"]'))
    .filter((node) => isVisible(node) && !node.disabled && node.getAttribute('aria-disabled') !== 'true')
    .map(describeAction)
    .filter(Boolean)
    .slice(0, 10);
const input = emailCandidates().find((node) => isVisible(node) && !node.disabled && !node.readOnly) || null;
if (!input) {
    return {
        state: 'not-ready',
        url: location.href,
        title: document.title,
        inputs: visibleInputs,
        buttons: visibleActions,
    };
}
input.focus(); input.click();
const valueProto = input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
const valueSetter = Object.getOwnPropertyDescriptor(valueProto, 'value')?.set;
const tracker = input._valueTracker;
if (tracker) tracker.setValue('');
if (valueSetter) valueSetter.call(input, email); else input.value = email;
input.dispatchEvent(new InputEvent('beforeinput', { bubbles: true, data: email, inputType: 'insertText' }));
input.dispatchEvent(new InputEvent('input', { bubbles: true, data: email, inputType: 'insertText' }));
input.dispatchEvent(new Event('change', { bubbles: true }));
const inputType = (input.getAttribute('type') || '').toLowerCase();
const isValid = inputType !== 'email' || input.checkValidity();
if ((input.value || '').trim() !== email || !isValid) {
    return {
        state: 'fill-failed',
        value: input.value || '',
        valid: isValid,
        input: describeInput(input),
        url: location.href,
    };
}
input.blur();
return {
    state: 'filled',
    input: describeInput(input),
    url: location.href,
};
            """,
            email,
        )
        state = filled.get("state") if isinstance(filled, dict) else filled
        if isinstance(filled, dict):
            last_snapshot = filled
        if state == "not-ready":
            now = time.time()
            if now - last_reclick_time >= 3:
                reclicked = page.run_js(r"""
function isVisible(node) {
    if (!node) return false;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}
function nodeText(node) {
    return [
        node.innerText,
        node.textContent,
        node.getAttribute('aria-label'),
        node.getAttribute('title'),
        node.getAttribute('href'),
    ].filter(Boolean).join(' ').replace(/\s+/g, ' ').trim();
}
function scoreEntry(node) {
    const compact = nodeText(node).replace(/\s+/g, '');
    const lower = compact.toLowerCase();
    if (compact.includes('使用邮箱注册')) return 100;
    if (lower.includes('signupwithemail')) return 95;
    if (lower.includes('continuewithemail')) return 90;
    if (lower.includes('email') && (lower.includes('sign') || lower.includes('continue') || lower.includes('use') || lower.includes('with'))) return 80;
    if (lower === 'email' || lower.includes('邮箱')) return 70;
    return 0;
}
const candidates = Array.from(document.querySelectorAll('button, a, [role="button"]'))
    .filter((node) => isVisible(node) && !node.disabled && node.getAttribute('aria-disabled') !== 'true')
    .map((node) => ({ node, score: scoreEntry(node), text: nodeText(node) }))
    .filter((item) => item.score > 0)
    .sort((a, b) => b.score - a.score);
if (!candidates.length) return false;
candidates[0].node.click();
return candidates[0].text || true;
                """)
                last_reclick_time = now
                if reclicked and log_callback:
                    detail = f": {reclicked}" if isinstance(reclicked, str) else ""
                    log_callback(f"[Debug] 邮箱输入框未出现，已再次触发邮箱注册入口{detail}")
            if log_callback and now - last_diag_time >= 5:
                last_diag_time = now
                inputs = " | ".join((filled or {}).get("inputs", [])[:6]) if isinstance(filled, dict) else ""
                buttons = " | ".join((filled or {}).get("buttons", [])[:8]) if isinstance(filled, dict) else ""
                url = (filled or {}).get("url", page.url if page else "") if isinstance(filled, dict) else (page.url if page else "")
                log_callback(f"[Debug] 等待邮箱输入框: url={url}; inputs={inputs or 'none'}; buttons={buttons or 'none'}")
            sleep_with_cancel(0.5, cancel_callback)
            continue
        if state != "filled":
            if log_callback:
                log_callback(f"[Debug] 邮箱输入框已出现，但写入失败: {filled}")
            sleep_with_cancel(0.5, cancel_callback)
            continue
        sleep_with_cancel(0.8, cancel_callback)
        clicked = page.run_js(
            r"""
function isVisible(node) {
    if (!node) return false;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}
function textOf(node) {
    return [
        node.innerText,
        node.textContent,
        node.getAttribute('aria-label'),
        node.getAttribute('title'),
        node.getAttribute('placeholder'),
        node.getAttribute('data-testid'),
        node.getAttribute('name'),
        node.getAttribute('id'),
        node.getAttribute('autocomplete'),
    ].filter(Boolean).join(' ').replace(/\s+/g, ' ').trim();
}
function emailCandidates() {
    const direct = Array.from(document.querySelectorAll('input[data-testid="email"], input[name="email"], input[type="email"], input[autocomplete="email"], input[placeholder*="mail" i], input[aria-label*="mail" i]'));
    const all = Array.from(document.querySelectorAll('input, textarea'));
    for (const node of all) {
        const type = (node.getAttribute('type') || '').toLowerCase();
        if (['hidden', 'submit', 'button', 'checkbox', 'radio', 'file', 'search'].includes(type)) continue;
        const meta = textOf(node).toLowerCase();
        if (meta.includes('email') || meta.includes('e-mail') || meta.includes('mail') || meta.includes('邮箱') || meta.includes('电子邮件')) {
            direct.push(node);
        }
    }
    return Array.from(new Set(direct));
}
const input = emailCandidates().find((node) => isVisible(node) && !node.disabled && !node.readOnly) || null;
if (!input || !(input.value || '').trim()) return false;
const inputType = (input.getAttribute('type') || '').toLowerCase();
if (inputType === 'email' && !input.checkValidity()) return false;
const buttons = Array.from(document.querySelectorAll('button[type="submit"], button, [role="button"], input[type="submit"]'))
    .filter((node) => isVisible(node) && !node.disabled && node.getAttribute('aria-disabled') !== 'true');
const submitButton = buttons.find((node) => {
    const text = textOf(node).replace(/\s+/g, '');
    const lower = text.toLowerCase();
    return (
        text === '注册' ||
        text.includes('注册') ||
        text.includes('继续') ||
        text.includes('下一步') ||
        text.includes('确认') ||
        lower.includes('signup') ||
        lower.includes('sign up') ||
        lower.includes('continue') ||
        lower.includes('next') ||
        lower.includes('createaccount') ||
        lower.includes('submit')
    );
});
if (submitButton) {
    submitButton.click();
    return textOf(submitButton) || true;
}
const form = input.closest('form');
if (form) {
    if (form.requestSubmit) form.requestSubmit();
    else form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    return 'form-submit';
}
input.focus();
input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true, cancelable: true }));
input.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', bubbles: true, cancelable: true }));
return 'enter';
            """
        )
        if clicked:
            if log_callback:
                detail = f" ({clicked})" if isinstance(clicked, str) else ""
                log_callback(f"[*] 已填写邮箱并提交: {email}{detail}")
            return email, dev_token
        sleep_with_cancel(0.5, cancel_callback)
    if last_snapshot:
        inputs = " | ".join(last_snapshot.get("inputs", [])[:6])
        buttons = " | ".join(last_snapshot.get("buttons", [])[:8])
        url = last_snapshot.get("url", page.url if page else "")
        raise Exception(
            f"未找到邮箱输入框或注册按钮，最后页面: url={url}; inputs={inputs or 'none'}; buttons={buttons or 'none'}"
        )
    raise Exception("未找到邮箱输入框或注册按钮")


def fill_code_and_submit(email, dev_token, timeout=180, log_callback=None, cancel_callback=None):
    def _resend_code():
        page.run_js(
            r"""
const nodes = Array.from(document.querySelectorAll('button, a, [role="button"]'));
const target = nodes.find((node) => {
  const t = (node.innerText || node.textContent || '').replace(/\s+/g, '').toLowerCase();
  return t.includes('重新发送') || t.includes('resend') || t.includes('再次发送');
});
if (target && !target.disabled) { target.click(); return true; }
return false;
            """
        )

    code = get_oai_code(
        dev_token,
        email,
        log_callback=log_callback,
        cancel_callback=cancel_callback,
        resend_callback=_resend_code,
    )
    if not code:
        raise Exception("获取验证码失败")
    clean_code = str(code).replace("-", "").strip()
    deadline = time.time() + timeout

    while time.time() < deadline:
        raise_if_cancelled(cancel_callback)
        filled = page.run_js(
            """
const code = String(arguments[0] || '').trim();
if (!code) return 'empty-code';

function isVisible(node) {
    if (!node) return false;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}

function setInputValue(input, value) {
    const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
    const tracker = input._valueTracker;
    if (tracker) tracker.setValue('');
    if (nativeSetter) nativeSetter.call(input, value);
    else input.value = value;
    input.dispatchEvent(new InputEvent('beforeinput', { bubbles: true, data: value, inputType: 'insertText' }));
    input.dispatchEvent(new InputEvent('input', { bubbles: true, data: value, inputType: 'insertText' }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
}

const aggregate = Array.from(document.querySelectorAll(
  'input[data-input-otp=\"true\"], input[name=\"code\"], input[autocomplete=\"one-time-code\"], input[inputmode=\"numeric\"], input[inputmode=\"text\"]'
)).find((node) => isVisible(node) && !node.disabled && !node.readOnly && Number(node.maxLength || 6) > 1);

if (aggregate) {
    aggregate.focus();
    aggregate.click();
    setInputValue(aggregate, code);
    return String(aggregate.value || '').replace(/\\s+/g, '') ? 'filled-aggregate' : 'aggregate-failed';
}

const otpBoxes = Array.from(document.querySelectorAll('input')).filter((node) => {
    if (!isVisible(node) || node.disabled || node.readOnly) return false;
    const maxLength = Number(node.maxLength || 0);
    const ac = String(node.autocomplete || '').toLowerCase();
    return maxLength === 1 || ac === 'one-time-code';
});

if (otpBoxes.length >= code.length) {
    for (let i = 0; i < code.length; i += 1) {
        const ch = code[i] || '';
        const box = otpBoxes[i];
        box.focus();
        box.click();
        setInputValue(box, ch);
        box.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, key: ch }));
        box.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true, key: ch }));
    }
    const merged = otpBoxes.slice(0, code.length).map((x) => String(x.value || '').trim()).join('');
    return merged.length ? 'filled-boxes' : 'boxes-failed';
}

return 'not-ready';
            """,
            clean_code,
        )

        if filled == "not-ready":
            sleep_with_cancel(0.5, cancel_callback)
            continue
        if "failed" in str(filled):
            if log_callback:
                log_callback(f"[Debug] 验证码填写失败: {filled}")
            sleep_with_cancel(0.5, cancel_callback)
            continue

        clicked = page.run_js(
            r"""
function isVisible(node) {
    if (!node) return false;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}

const buttons = Array.from(document.querySelectorAll('button[type=\"submit\"], button')).filter((node) => {
    return isVisible(node) && !node.disabled && node.getAttribute('aria-disabled') !== 'true';
});

const btn = buttons.find((node) => {
    const t = (node.innerText || node.textContent || '').replace(/\\s+/g, '').toLowerCase();
    return (
        t.includes('确认邮箱') ||
        t.includes('继续') ||
        t.includes('下一步') ||
        t.includes('confirm') ||
        t.includes('continue') ||
        t.includes('next')
    );
});

if (!btn) return 'no-button';
btn.focus();
btn.click();
return 'clicked';
            """
        )

        if clicked == "clicked" or clicked == "no-button":
            if log_callback:
                log_callback(f"[*] 已填写验证码并提交: {code}")
            sleep_with_cancel(1.5, cancel_callback)
            return code

        sleep_with_cancel(0.5, cancel_callback)

    raise Exception("验证码已获取，但自动填写/提交失败")


def getTurnstileToken(log_callback=None, cancel_callback=None):
    global page
    if page is None:
        raise Exception("页面未就绪，无法执行 Turnstile")

    try:
        page.run_js(
            "try { if (window.turnstile && typeof turnstile.reset === 'function') turnstile.reset(); } catch(e) {}"
        )
    except Exception:
        pass

    for _ in range(0, 20):
        raise_if_cancelled(cancel_callback)
        try:
            token = page.run_js(
                """
try {
  const byInput = String((document.querySelector('input[name="cf-turnstile-response"]') || {}).value || '').trim();
  if (byInput) return byInput;
  if (window.turnstile && typeof turnstile.getResponse === 'function') {
    return String(turnstile.getResponse() || '').trim();
  }
  return '';
} catch(e) { return ''; }
                """
            )
            token = str(token or "").strip()
            if len(token) >= 80:
                if log_callback:
                    log_callback(f"[*] Turnstile 已通过，token长度={len(token)}")
                return token

            challenge_input = page.ele("@name=cf-turnstile-response")
            if challenge_input:
                wrapper = challenge_input.parent()
                iframe = None
                try:
                    iframe = wrapper.shadow_root.ele("tag:iframe")
                except Exception:
                    iframe = None
                if iframe:
                    try:
                        iframe.run_js(
                            """
window.dtp = 1;
function getRandomInt(min, max) { return Math.floor(Math.random() * (max - min + 1)) + min; }
let sx = getRandomInt(800, 1200);
let sy = getRandomInt(400, 700);
Object.defineProperty(MouseEvent.prototype, 'screenX', { value: sx });
Object.defineProperty(MouseEvent.prototype, 'screenY', { value: sy });
                            """
                        )
                    except Exception:
                        pass
                    try:
                        body_sr = iframe.ele("tag:body").shadow_root
                        btn = body_sr.ele("tag:input")
                        if btn:
                            btn.click()
                    except Exception:
                        pass
            else:
                # 兜底：尝试触发页面上可见的 Turnstile 容器
                page.run_js(
                    """
const nodes = Array.from(document.querySelectorAll('div,span,iframe')).filter((n) => {
  const txt = (n.className || '') + ' ' + (n.id || '') + ' ' + (n.getAttribute?.('src') || '');
  return String(txt).toLowerCase().includes('turnstile');
});
if (nodes.length && typeof nodes[0].click === 'function') nodes[0].click();
                    """
                )
        except Exception:
            pass
        sleep_with_cancel(1, cancel_callback)

    raise Exception("Turnstile 获取 token 失败")


def build_profile():
    given_name_pool = [
        "Neo", "Ethan", "Liam", "Noah", "Lucas", "Mason", "Ryan", "Leo",
        "Owen", "Aiden", "Elio", "Aron", "Ivan", "Nolan", "Evan", "Kai",
        "Caleb", "Adam", "Ezra", "Miles", "Logan", "Carter", "Hunter", "Jason",
        "Brian", "Dylan", "Alex", "Colin", "Blake", "Gavin", "Henry", "Julian",
        "Kevin", "Louis", "Marcus", "Nathan", "Oscar", "Peter", "Quinn", "Robin",
        "Simon", "Tristan", "Victor", "Wesley", "Xavier", "Yuri", "Zane", "Felix",
        "Aaron", "Damian",
    ]
    family_name_pool = [
        "Lin", "Wang", "Zhao", "Liu", "Chen", "Zhang", "Xu", "Sun",
        "Guo", "He", "Yang", "Wu", "Zhou", "Tang", "Qin", "Shi",
        "Fang", "Peng", "Cao", "Deng", "Fan", "Fu", "Gao", "Han",
        "Hu", "Jiang", "Kong", "Lu", "Ma", "Nie", "Pan", "Qiao",
        "Ren", "Shao", "Tian", "Xie", "Yan", "Yao", "Yu", "Zeng",
        "Bai", "Duan", "Hou", "Jin", "Kang", "Luo", "Mao", "Song",
        "Wei", "Xiong",
    ]
    given_name = random.choice(given_name_pool)
    family_name = random.choice(family_name_pool)
    password = "N" + secrets.token_hex(4) + "!a7#" + secrets.token_urlsafe(6)
    return given_name, family_name, password


def fill_profile_and_submit(timeout=120, log_callback=None, cancel_callback=None):
    given_name, family_name, password = build_profile()
    deadline = time.time() + timeout
    form_filled_once = False
    wait_cf_since = None
    last_cf_retry_at = 0.0

    while time.time() < deadline:
        raise_if_cancelled(cancel_callback)
        if not form_filled_once:
            filled = page.run_js(
                """
const givenName = arguments[0];
const familyName = arguments[1];
const password = arguments[2];

function isVisible(node) {
    if (!node) return false;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}

function pickInput(selector) {
    return Array.from(document.querySelectorAll(selector)).find((node) => {
        return isVisible(node) && !node.disabled && !node.readOnly;
    }) || null;
}

function setInputValue(input, value) {
    if (!input) return false;
    input.focus();
    input.click();
    const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
    const tracker = input._valueTracker;
    if (tracker) tracker.setValue('');
    if (nativeSetter) nativeSetter.call(input, value);
    else input.value = value;
    input.dispatchEvent(new InputEvent('beforeinput', { bubbles: true, data: value, inputType: 'insertText' }));
    input.dispatchEvent(new InputEvent('input', { bubbles: true, data: value, inputType: 'insertText' }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
    input.blur();
    return String(input.value || '').trim() === String(value || '').trim();
}

const givenInput = pickInput('input[data-testid="givenName"], input[name="givenName"], input[autocomplete="given-name"], input[aria-label*="名"]');
const familyInput = pickInput('input[data-testid="familyName"], input[name="familyName"], input[autocomplete="family-name"], input[aria-label*="姓"]');
const passwordInput = pickInput('input[data-testid="password"], input[name="password"], input[type="password"], input[autocomplete="new-password"]');

if (!givenInput || !familyInput || !passwordInput) return 'not-ready';

const ok1 = setInputValue(givenInput, givenName);
const ok2 = setInputValue(familyInput, familyName);
const ok3 = setInputValue(passwordInput, password);

if (!ok1 || !ok2 || !ok3) return 'fill-failed';

const buttons = Array.from(document.querySelectorAll('button[type="submit"], button, [role="button"], input[type="submit"]')).filter((node) => {
    return isVisible(node) && !node.disabled && node.getAttribute('aria-disabled') !== 'true';
});
const submitBtn = buttons.find((node) => {
    const t = (node.innerText || node.textContent || '').replace(/\\s+/g, '').toLowerCase();
    return t.includes('完成注册') || t.includes('创建账户') || t.includes('signup') || t.includes('createaccount');
});

// 必须等待 Cloudflare 校验通过后再提交
const cfInput = document.querySelector('input[name="cf-turnstile-response"]');
const cfPresent = !!cfInput
  || !!document.querySelector('iframe[src*="turnstile"], div.cf-turnstile, [data-sitekey], script[src*="turnstile"]');
if (cfPresent) {
    const token = String((cfInput && cfInput.value) || '').trim();
    const solvedByToken = token.length >= 80;
    if (!solvedByToken) return 'wait-cloudflare:' + token.length;
}

if (submitBtn) {
    return 'ready-to-submit';
}
return 'filled-no-submit';
            """,
                given_name,
                family_name,
                password,
            )

            if isinstance(filled, str) and filled.startswith("wait-cloudflare"):
                form_filled_once = True
                if log_callback:
                    token_len = filled.split(":", 1)[1] if ":" in filled else "0"
                    log_callback(f"[*] 资料已填写，等待 Cloudflare 人机验证通过... 当前token长度={token_len}")
                if token_len == "0":
                    pause_seconds = random.uniform(1, 3)
                    if log_callback:
                        log_callback(f"[*] Cloudflare token 为空，暂停 {pause_seconds:.1f}s 后继续检测")
                    sleep_with_cancel(pause_seconds, cancel_callback)
                now = time.time()
                if wait_cf_since is None:
                    wait_cf_since = now
                # 卡住后自动二次复用 Turnstile 组件
                if now - wait_cf_since >= 12 and now - last_cf_retry_at >= 8:
                    if log_callback:
                        log_callback("[*] Cloudflare 验证卡住，开始二次复用 Turnstile...")
                    try:
                        token = getTurnstileToken(log_callback=log_callback, cancel_callback=cancel_callback)
                        if token:
                            synced = page.run_js(
                                """
const token = String(arguments[0] || '').trim();
const cfInput = document.querySelector('input[name="cf-turnstile-response"]');
if (!cfInput || !token) return false;
const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
if (nativeSetter) nativeSetter.call(cfInput, token);
else cfInput.value = token;
cfInput.dispatchEvent(new Event('input', { bubbles: true }));
cfInput.dispatchEvent(new Event('change', { bubbles: true }));
return String(cfInput.value || '').trim().length;
                                """,
                                token,
                            )
                            if log_callback:
                                log_callback(f"[*] Turnstile 二次复用完成，回填长度={synced}")
                    except Exception as cf_exc:
                        if log_callback:
                            log_callback(f"[Debug] Turnstile 二次复用失败: {cf_exc}")
                    last_cf_retry_at = now
                sleep_with_cancel(0.8, cancel_callback)
                continue

            if filled in ("ready-to-submit", "filled-no-submit"):
                form_filled_once = True
            elif filled == "fill-failed" and log_callback:
                log_callback("[Debug] 资料输入失败，重试中...")
                sleep_with_cancel(0.5, cancel_callback)
                continue
            elif filled == "not-ready":
                sleep_with_cancel(0.5, cancel_callback)
                continue

        submit_state = page.run_js(
            r"""
function isVisible(node) {
    if (!node) return false;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}

const cfInput = document.querySelector('input[name="cf-turnstile-response"]');
const cfPresent = !!cfInput
  || !!document.querySelector('iframe[src*="turnstile"], div.cf-turnstile, [data-sitekey], script[src*="turnstile"]');
if (cfPresent) {
    const token = String((cfInput && cfInput.value) || '').trim();
    const solvedByToken = token.length >= 80;
    if (!solvedByToken) return 'wait-cloudflare:' + token.length;
}

function buttonText(node) {
    return [
        node.innerText,
        node.textContent,
        node.getAttribute('value'),
        node.getAttribute('aria-label'),
        node.getAttribute('title'),
    ].filter(Boolean).join(' ').replace(/\s+/g, ' ').trim();
}
const buttons = Array.from(document.querySelectorAll('button[type="submit"], button, [role="button"], input[type="submit"]')).filter((node) => {
    return isVisible(node) && !node.disabled && node.getAttribute('aria-disabled') !== 'true';
});
const submitBtn = buttons.find((node) => {
    const t = buttonText(node).replace(/\s+/g, '').toLowerCase();
    return t.includes('完成注册') || t.includes('创建账户') || t.includes('signup') || t.includes('createaccount');
});
if (!submitBtn) {
    const visibleTexts = buttons.map(buttonText).filter(Boolean).slice(0, 8).join(' | ');
    return 'no-submit-button:' + visibleTexts;
}
submitBtn.focus();
submitBtn.click();
return 'submitted';
            """
        )

        if isinstance(submit_state, str) and submit_state.startswith("wait-cloudflare"):
            if log_callback:
                token_len = submit_state.split(":", 1)[1] if ":" in submit_state else "0"
                log_callback(f"[*] 等待 Cloudflare 人机验证通过后再提交... 当前token长度={token_len}")
            now = time.time()
            if wait_cf_since is None:
                wait_cf_since = now
            if now - wait_cf_since >= 12 and now - last_cf_retry_at >= 8:
                if log_callback:
                    log_callback("[*] 提交前仍卡住，自动再次复用 Turnstile...")
                try:
                    token = getTurnstileToken(log_callback=log_callback, cancel_callback=cancel_callback)
                    if token:
                        synced = page.run_js(
                            """
const token = String(arguments[0] || '').trim();
const cfInput = document.querySelector('input[name="cf-turnstile-response"]');
if (!cfInput || !token) return false;
const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
if (nativeSetter) nativeSetter.call(cfInput, token);
else cfInput.value = token;
cfInput.dispatchEvent(new Event('input', { bubbles: true }));
cfInput.dispatchEvent(new Event('change', { bubbles: true }));
return String(cfInput.value || '').trim().length;
                            """,
                            token,
                        )
                        if log_callback:
                            log_callback(f"[*] Turnstile 二次复用完成，回填长度={synced}")
                except Exception as cf_exc:
                    if log_callback:
                        log_callback(f"[Debug] Turnstile 二次复用失败: {cf_exc}")
                last_cf_retry_at = now
            sleep_with_cancel(0.8, cancel_callback)
            continue

        if submit_state == "submitted":
            if log_callback:
                log_callback(f"[*] 已填写注册资料并提交: {given_name} {family_name}")
            return {"given_name": given_name, "family_name": family_name, "password": password}
        wait_cf_since = None
        if isinstance(submit_state, str) and submit_state.startswith("no-submit-button") and log_callback:
            visible_buttons = submit_state.split(":", 1)[1] if ":" in submit_state else ""
            suffix = f" 可见按钮: {visible_buttons}" if visible_buttons else ""
            log_callback(f"[Debug] 未找到提交按钮，继续等待页面稳定...{suffix}")

        sleep_with_cancel(0.5, cancel_callback)

    raise Exception("最终注册页资料填写失败")


def wait_for_sso_cookie(timeout=120, log_callback=None, cancel_callback=None):
    deadline = time.time() + timeout
    last_seen_names = set()
    last_submit_retry = 0.0
    last_cf_retry_at = 0.0
    final_no_submit_state = ""
    final_no_submit_since = None
    final_no_submit_timeout = 25

    while time.time() < deadline:
        raise_if_cancelled(cancel_callback)
        try:
            refresh_active_page()
            if page is None:
                sleep_with_cancel(1, cancel_callback)
                continue

            # 仍停留在“完成注册”页时，若 Cloudflare 已通过，周期性重试点击提交
            now = time.time()
            if now - last_submit_retry >= 2.5:
                retried = page.run_js(
                    r"""
function isVisible(node) {
    if (!node) return false;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}
const titleHit = !!Array.from(document.querySelectorAll('h1,h2,div,span')).find((el) => {
    const t = (el.textContent || '').replace(/\s+/g, '');
    const lower = t.toLowerCase();
    return t.includes('完成注册') || lower.includes('completeyoursignup') || lower.includes('completesignup');
});
if (!titleHit) return 'not-final-page';

const cfInput = document.querySelector('input[name="cf-turnstile-response"]');
const cfPresent = !!cfInput
  || !!document.querySelector('iframe[src*="turnstile"], div.cf-turnstile, [data-sitekey], script[src*="turnstile"]');
if (cfPresent) {
    const token = String((cfInput && cfInput.value) || '').trim();
    const solved = token.length >= 80;
    if (!solved) return 'final-page-wait-cf:' + token.length;
}

function buttonText(node) {
    return [
        node.innerText,
        node.textContent,
        node.getAttribute('value'),
        node.getAttribute('aria-label'),
        node.getAttribute('title'),
    ].filter(Boolean).join(' ').replace(/\s+/g, ' ').trim();
}
const buttons = Array.from(document.querySelectorAll('button[type="submit"], button, [role="button"], input[type="submit"]')).filter((node) => {
    return isVisible(node) && !node.disabled && node.getAttribute('aria-disabled') !== 'true';
});
const submitBtn = buttons.find((node) => {
    const t = buttonText(node).replace(/\s+/g, '').toLowerCase();
    return t.includes('完成注册') || t.includes('创建账户') || t.includes('signup') || t.includes('createaccount');
});
if (!submitBtn) {
    const visibleTexts = buttons.map(buttonText).filter(Boolean).slice(0, 8).join(' | ');
    return 'final-page-no-submit:' + visibleTexts;
}
submitBtn.focus();
submitBtn.click();
return 'final-page-clicked-submit';
                    """
                )
                last_submit_retry = now
                if log_callback and (retried == "final-page-clicked-submit" or (isinstance(retried, str) and retried.startswith("final-page-no-submit"))):
                    log_callback(f"[Debug] 最终页状态: {retried}")
                if isinstance(retried, str) and retried.startswith("final-page-no-submit"):
                    if retried != final_no_submit_state:
                        final_no_submit_state = retried
                        final_no_submit_since = now
                    elif final_no_submit_since and now - final_no_submit_since >= final_no_submit_timeout:
                        raise AccountRetryNeeded(
                            f"最终注册页状态 {final_no_submit_timeout}s 未变化且未找到提交按钮，重试当前账号: {retried}"
                        )
                else:
                    final_no_submit_state = ""
                    final_no_submit_since = None
                if log_callback and isinstance(retried, str) and retried.startswith("final-page-wait-cf"):
                    token_len = retried.split(":", 1)[1] if ":" in retried else "0"
                    log_callback(f"[Debug] 最终页状态: final-page-wait-cf, token长度={token_len}")
                    if now - last_cf_retry_at >= 10:
                        if log_callback:
                            log_callback("[*] 最终页 Cloudflare 卡住，自动二次复用 Turnstile...")
                        try:
                            token = getTurnstileToken(log_callback=log_callback, cancel_callback=cancel_callback)
                            if token:
                                synced = page.run_js(
                                    """
const token = String(arguments[0] || '').trim();
const cfInput = document.querySelector('input[name="cf-turnstile-response"]');
if (!cfInput || !token) return false;
const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
if (nativeSetter) nativeSetter.call(cfInput, token);
else cfInput.value = token;
cfInput.dispatchEvent(new Event('input', { bubbles: true }));
cfInput.dispatchEvent(new Event('change', { bubbles: true }));
return String(cfInput.value || '').trim().length;
                                    """,
                                    token,
                                )
                                if log_callback:
                                    log_callback(f"[*] 最终页 Turnstile 二次复用完成，回填长度={synced}")
                        except Exception as cf_exc:
                            if log_callback:
                                log_callback(f"[Debug] 最终页 Turnstile 二次复用失败: {cf_exc}")
                        last_cf_retry_at = now

            cookies = page.cookies(all_domains=True, all_info=True) or []
            for item in cookies:
                if isinstance(item, dict):
                    name = str(item.get("name", "")).strip()
                    value = str(item.get("value", "")).strip()
                else:
                    name = str(getattr(item, "name", "")).strip()
                    value = str(getattr(item, "value", "")).strip()

                if name:
                    last_seen_names.add(name)

                if name == "sso" and value:
                    if log_callback:
                        log_callback("[*] 已获取到 sso cookie")
                    return value
        except PageDisconnectedError:
            refresh_active_page()
        except AccountRetryNeeded:
            raise
        except Exception:
            pass

        sleep_with_cancel(1, cancel_callback)

    raise Exception(
        f"等待超时：未获取到 sso cookie。已看到 cookies: {sorted(last_seen_names)}"
    )


class GrokRegisterGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Grok 注册机")
        self.root.geometry("1120x900")
        self.root.minsize(960, 700)
        self.is_running = False
        self.batch_count = 0
        self.success_count = 0
        self.fail_count = 0
        self.results = []
        self.stop_requested = False
        self.ui_queue = queue.Queue()
        self.accounts_output_file = ""
        self.setup_ui()

    def setup_ui(self):
        load_config()
        main_frame = tk.Frame(self.root, bg=UI_BG, padx=10, pady=10)
        main_frame.pack(fill=tk.BOTH, expand=True)
        main_frame.grid_columnconfigure(0, weight=1)
        main_frame.grid_rowconfigure(3, weight=1)

        config_frame = tk.LabelFrame(
            main_frame,
            text="配置",
            bg=UI_PANEL_BG,
            fg=UI_FG,
            padx=10,
            pady=10,
            relief=tk.GROOVE,
            borderwidth=1,
        )
        config_frame.grid(row=0, column=0, sticky=tk.EW, pady=(0, 8))
        config_frame.grid_columnconfigure(1, weight=1, minsize=260)
        config_frame.grid_columnconfigure(3, weight=1, minsize=260)

        def add_label(row, column, text):
            tk_label(config_frame, text=text, bg=UI_PANEL_BG).grid(
                row=row,
                column=column,
                sticky=tk.W,
                padx=(0, 6),
                pady=3,
            )

        def add_field(widget, row, column, columnspan=1, sticky=tk.EW):
            widget.grid(
                row=row,
                column=column,
                columnspan=columnspan,
                sticky=sticky,
                padx=(0, 14),
                pady=3,
            )

        add_label(0, 0, "邮箱服务商:")
        self.email_provider_var = tk.StringVar(value=config.get("email_provider", "duckmail"))
        self.email_provider_combo = tk_option_menu(config_frame, self.email_provider_var, ["duckmail", "yyds", "cloudflare", "imap_forward", "outlook"], width=12)
        add_field(self.email_provider_combo, 0, 1, sticky=tk.W)

        add_label(0, 2, "注册数量:")
        self.count_var = tk.StringVar(value=str(config.get("register_count", 1)))
        self.count_spinbox = tk.Spinbox(
            config_frame,
            from_=1,
            to=2500,
            width=8,
            textvariable=self.count_var,
            bg=UI_ENTRY_BG,
            fg=UI_FG,
            insertbackground=UI_FG,
            buttonbackground=UI_BUTTON_BG,
            disabledbackground="#2f2f2f",
            disabledforeground=UI_MUTED_FG,
            relief=tk.SOLID,
        )
        add_field(self.count_spinbox, 0, 3, sticky=tk.W)

        add_label(1, 0, "注册选项:")
        self.nsfw_var = tk.BooleanVar(value=config.get("enable_nsfw", True))
        self.nsfw_check = tk_checkbutton(config_frame, text="注册后开启 NSFW", variable=self.nsfw_var)
        add_field(self.nsfw_check, 1, 1, sticky=tk.W)

        add_label(1, 2, "代理（可选）:")
        self.proxy_var = tk.StringVar(value=config.get("proxy", ""))
        self.proxy_entry = tk_entry(config_frame, textvariable=self.proxy_var, width=34)
        add_field(self.proxy_entry, 1, 3)

        add_label(2, 0, "DuckMail API Key:")
        self.api_key_var = tk.StringVar(value=config.get("duckmail_api_key", ""))
        self.api_key_entry = tk_entry(config_frame, textvariable=self.api_key_var, width=34)
        add_field(self.api_key_entry, 2, 1)

        add_label(2, 2, "Cloudflare 鉴权模式:")
        self.cloudflare_auth_mode_var = tk.StringVar(value=config.get("cloudflare_auth_mode", "none"))
        self.cloudflare_auth_mode_combo = tk_option_menu(
            config_frame, self.cloudflare_auth_mode_var, ["query-key", "bearer", "x-api-key", "x-admin-auth", "none"], width=12
        )
        add_field(self.cloudflare_auth_mode_combo, 2, 3, sticky=tk.W)

        add_label(3, 0, "Cloudflare API Base:")
        self.cloudflare_api_base_var = tk.StringVar(value=config.get("cloudflare_api_base", ""))
        self.cloudflare_api_base_entry = tk_entry(config_frame, textvariable=self.cloudflare_api_base_var, width=72)
        add_field(self.cloudflare_api_base_entry, 3, 1, columnspan=3)

        add_label(4, 0, "Cloudflare API Key:")
        self.cloudflare_api_key_var = tk.StringVar(value=config.get("cloudflare_api_key", ""))
        self.cloudflare_api_key_entry = tk_entry(config_frame, textvariable=self.cloudflare_api_key_var, width=34)
        add_field(self.cloudflare_api_key_entry, 4, 1)

        add_label(4, 2, "CF 路径:")
        self.cloudflare_paths_var = tk.StringVar(
            value=",".join(
                [
                    config.get("cloudflare_path_domains", "/api/domains"),
                    config.get("cloudflare_path_accounts", "/api/new_address"),
                    config.get("cloudflare_path_token", "/api/token"),
                    config.get("cloudflare_path_messages", "/api/mails"),
                ]
            )
        )
        self.cloudflare_paths_entry = tk_entry(config_frame, textvariable=self.cloudflare_paths_var, width=34)
        add_field(self.cloudflare_paths_entry, 4, 3)

        add_label(5, 0, "转发域名:")
        self.forward_domain_var = tk.StringVar(value=config.get("forward_domain", ""))
        self.forward_domain_entry = tk_entry(config_frame, textvariable=self.forward_domain_var, width=34)
        add_field(self.forward_domain_entry, 5, 1)

        add_label(5, 2, "IMAP 服务器:")
        self.imap_server_var = tk.StringVar(value=config.get("imap_server", ""))
        self.imap_server_entry = tk_entry(config_frame, textvariable=self.imap_server_var, width=34)
        add_field(self.imap_server_entry, 5, 3)

        add_label(6, 0, "IMAP 账号:")
        self.imap_email_var = tk.StringVar(value=config.get("imap_email", ""))
        self.imap_email_entry = tk_entry(config_frame, textvariable=self.imap_email_var, width=34)
        add_field(self.imap_email_entry, 6, 1)

        add_label(6, 2, "IMAP 密码:")
        self.imap_password_var = tk.StringVar(value=config.get("imap_password", ""))
        self.imap_password_entry = tk_entry(config_frame, textvariable=self.imap_password_var, width=34, show="*")
        add_field(self.imap_password_entry, 6, 3)

        add_label(7, 0, "IMAP 端口:")
        self.imap_port_var = tk.StringVar(value=str(config.get("imap_port", 993)))
        self.imap_port_entry = tk_entry(config_frame, textvariable=self.imap_port_var, width=10)
        add_field(self.imap_port_entry, 7, 1, sticky=tk.W)

        add_label(7, 2, "IMAP 收件箱:")
        self.imap_inbox_var = tk.StringVar(value=config.get("imap_inbox", "INBOX"))
        self.imap_inbox_entry = tk_entry(config_frame, textvariable=self.imap_inbox_var, width=34)
        add_field(self.imap_inbox_entry, 7, 3)

        add_label(8, 0, "代理地址:")
        # 唯一 proxy_url 来源：CPA 注入 / grok2api 上传 / 重登导出 JSON 共用
        self.cpa_cap_proxy_url_var = tk.StringVar(
            value=str(
                config.get("cpa_cap_proxy_url")
                or config.get("relogin_proxy_url")
                or ""
            )
        )
        self.cpa_cap_proxy_url_entry = tk_entry(config_frame, textvariable=self.cpa_cap_proxy_url_var, width=34)
        add_field(self.cpa_cap_proxy_url_entry, 8, 1)

        add_label(8, 2, "cap 优先级:")
        self.cpa_cap_priority_var = tk.StringVar(value=str(config.get("cpa_cap_priority", 0)))
        self.cpa_cap_priority_entry = tk_entry(config_frame, textvariable=self.cpa_cap_priority_var, width=10)
        add_field(self.cpa_cap_priority_entry, 8, 3, sticky=tk.W)

        add_label(9, 0, "推送目标:")
        self.cpa_upload_enabled_var = tk.BooleanVar(value=bool(config.get("cpa_upload_enabled", True)))
        self.cpa_upload_enabled_check = tk_checkbutton(
            config_frame, text="推送到 CPA", variable=self.cpa_upload_enabled_var
        )
        add_field(self.cpa_upload_enabled_check, 9, 1, sticky=tk.W)
        self.grok2api_upload_enabled_var = tk.BooleanVar(
            value=bool(config.get("grok2api_upload_enabled", True))
        )
        self.grok2api_upload_enabled_check = tk_checkbutton(
            config_frame, text="推送到 grok2api", variable=self.grok2api_upload_enabled_var
        )
        add_field(self.grok2api_upload_enabled_check, 9, 3, sticky=tk.W)

        add_label(10, 0, "CPA 接口地址:")
        self.cpa_import_grok_url_var = tk.StringVar(value=str(config.get("cpa_import_grok_url", "")))
        self.cpa_import_grok_url_entry = tk_entry(config_frame, textvariable=self.cpa_import_grok_url_var, width=72)
        add_field(self.cpa_import_grok_url_entry, 10, 1, columnspan=3)

        add_label(11, 0, "CPA 接口 Token:")
        self.cpa_import_grok_api_key_var = tk.StringVar(value=str(config.get("cpa_import_grok_api_key", "")))
        self.cpa_import_grok_api_key_entry = tk_entry(config_frame, textvariable=self.cpa_import_grok_api_key_var, width=72, show="*")
        add_field(self.cpa_import_grok_api_key_entry, 11, 1, columnspan=3)

        add_label(12, 0, "grok2api 接口地址:")
        self.grok2api_upload_url_var = tk.StringVar(value=str(config.get("grok2api_upload_url", "")))
        self.grok2api_upload_url_entry = tk_entry(config_frame, textvariable=self.grok2api_upload_url_var, width=72)
        add_field(self.grok2api_upload_url_entry, 12, 1, columnspan=3)

        add_label(13, 0, "grok2api Token(可选):")
        self.grok2api_upload_api_key_var = tk.StringVar(value=str(config.get("grok2api_upload_api_key", "")))
        self.grok2api_upload_api_key_entry = tk_entry(config_frame, textvariable=self.grok2api_upload_api_key_var, width=72, show="*")
        add_field(self.grok2api_upload_api_key_entry, 13, 1, columnspan=3)

        add_label(14, 0, "outlook 账户文件:")
        self.outlook_accounts_file_var = tk.StringVar(value=config.get("outlook_accounts_file", ""))
        self.outlook_accounts_file_entry = tk_entry(config_frame, textvariable=self.outlook_accounts_file_var, width=58)
        add_field(self.outlook_accounts_file_entry, 14, 1, columnspan=2)
        self.outlook_browse_btn = tk_button(config_frame, text="浏览...", command=self._browse_outlook_file)
        add_field(self.outlook_browse_btn, 14, 3)

        add_label(15, 0, "outlook used 目录:")
        self.outlook_used_dir_var = tk.StringVar(value=config.get("outlook_used_dir", ""))
        self.outlook_used_dir_entry = tk_entry(config_frame, textvariable=self.outlook_used_dir_var, width=58)
        add_field(self.outlook_used_dir_entry, 15, 1, columnspan=2)
        add_label(15, 3, "(留空=账户文件同目录 outlook_used/)")

        add_label(16, 0, "重登账户文件:")
        self.relogin_accounts_file_var = tk.StringVar(value=config.get("relogin_accounts_file", ""))
        self.relogin_accounts_file_entry = tk_entry(config_frame, textvariable=self.relogin_accounts_file_var, width=58)
        add_field(self.relogin_accounts_file_entry, 16, 1, columnspan=2)
        self.relogin_browse_btn = tk_button(config_frame, text="浏览...", command=self._browse_relogin_file)
        add_field(self.relogin_browse_btn, 16, 3)

        add_label(17, 0, "重登数量:")
        self.relogin_count_var = tk.StringVar(value=str(config.get("relogin_count", 1)))
        self.relogin_count_spinbox = tk.Spinbox(
            config_frame,
            from_=1,
            to=2500,
            width=8,
            textvariable=self.relogin_count_var,
            bg=UI_ENTRY_BG,
            fg=UI_FG,
            insertbackground=UI_FG,
            buttonbackground=UI_BUTTON_BG,
            disabledbackground="#2f2f2f",
            disabledforeground=UI_MUTED_FG,
            relief=tk.SOLID,
        )
        add_field(self.relogin_count_spinbox, 17, 1, sticky=tk.W)
        add_label(17, 2, "(proxy_url=上方代理地址)")

        add_label(18, 0, "重登 used 目录:")
        self.relogin_used_dir_var = tk.StringVar(value=config.get("relogin_used_dir", ""))
        self.relogin_used_dir_entry = tk_entry(config_frame, textvariable=self.relogin_used_dir_var, width=58)
        add_field(self.relogin_used_dir_entry, 18, 1, columnspan=2)
        add_label(18, 3, "(成功后移出池子)")

        btn_frame = tk.Frame(main_frame, bg=UI_BG)
        btn_frame.grid(row=1, column=0, sticky=tk.EW, pady=(0, 6))
        self.start_btn = tk_button(btn_frame, text="开始注册", command=self.start_registration)
        self.start_btn.pack(side=tk.LEFT, padx=5)
        self.relogin_btn = tk_button(btn_frame, text="重登导出", command=self.start_relogin_export)
        self.relogin_btn.pack(side=tk.LEFT, padx=5)
        self.stop_btn = tk_button(btn_frame, text="停止", command=self.stop_registration, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=5)
        self.clear_btn = tk_button(btn_frame, text="清空日志", command=self.clear_log)
        self.clear_btn.pack(side=tk.LEFT, padx=5)

        status_frame = tk.Frame(main_frame, bg=UI_BG)
        status_frame.grid(row=2, column=0, sticky=tk.EW, pady=(0, 6))
        self.status_var = tk.StringVar(value="就绪")
        tk_label(status_frame, text="状态: ").pack(side=tk.LEFT)
        self.status_label = tk.Label(status_frame, textvariable=self.status_var, bg=UI_BG, fg="green")
        self.status_label.pack(side=tk.LEFT)
        self.stats_var = tk.StringVar(value="成功: 0 | 失败: 0")
        tk.Label(status_frame, textvariable=self.stats_var, bg=UI_BG, fg=UI_FG).pack(side=tk.RIGHT)
        log_frame = tk.LabelFrame(
            main_frame,
            text="日志",
            bg=UI_PANEL_BG,
            fg=UI_FG,
            padx=5,
            pady=5,
            relief=tk.GROOVE,
            borderwidth=1,
        )
        log_frame.grid(row=3, column=0, sticky=tk.NSEW)
        log_frame.grid_columnconfigure(0, weight=1)
        log_frame.grid_rowconfigure(0, weight=1)
        self.log_text = scrolledtext.ScrolledText(
            log_frame,
            height=18,
            width=60,
            bg="#111111",
            fg="#f5f5f5",
            insertbackground="#f5f5f5",
            selectbackground="#345a8a",
            selectforeground="#ffffff",
            relief=tk.SOLID,
            borderwidth=1,
            highlightthickness=1,
            highlightbackground="#555555",
        )
        self.log_text.grid(row=0, column=0, sticky=tk.NSEW)
        self.log("[*] GUI 已就绪，配置已加载")
        self.log(f"[*] 当前邮箱服务商: {self.email_provider_var.get()} | 注册数量: {self.count_var.get()}")

    def log(self, message):
        timestamp = datetime.datetime.now().strftime("%H:%M:%S")
        line = f"[{timestamp}] {message}"
        print(line, flush=True)
        self.log_text.insert(tk.END, f"{line}\n")
        self.log_text.see(tk.END)

    def clear_log(self):
        self.log_text.delete(1.0, tk.END)

    def _browse_outlook_file(self):
        initial = self.outlook_accounts_file_var.get().strip()
        initial_dir = ""
        if initial:
            initial_dir = os.path.dirname(os.path.abspath(initial))
        else:
            pool_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "outlook_pool")
            if os.path.isdir(pool_dir):
                initial_dir = pool_dir
        path = filedialog.askopenfilename(
            title="选择 outlook 账户文件",
            initialdir=initial_dir or None,
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
        )
        if path:
            self.outlook_accounts_file_var.set(path)
            # 默认 used 目录：账户文件同级 used/（可手动改）
            if not self.outlook_used_dir_var.get().strip():
                self.outlook_used_dir_var.set(os.path.join(os.path.dirname(os.path.abspath(path)), "used"))

    def _browse_relogin_file(self):
        initial = self.relogin_accounts_file_var.get().strip()
        initial_dir = ""
        if initial:
            initial_dir = os.path.dirname(os.path.abspath(initial))
        else:
            pool_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "outlook_pool")
            if os.path.isdir(pool_dir):
                initial_dir = pool_dir
        path = filedialog.askopenfilename(
            title="选择重登账户文件 (email----password----sso)",
            initialdir=initial_dir or None,
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
        )
        if path:
            self.relogin_accounts_file_var.set(path)
            if not self.relogin_used_dir_var.get().strip():
                self.relogin_used_dir_var.set(
                    os.path.join(os.path.dirname(os.path.abspath(path)), "relogin_used")
                )

    def update_stats(self):
        self.stats_var.set(f"成功: {self.success_count} | 失败: {self.fail_count}")

    def _set_running_ui(self, running):
        self.is_running = running
        self.start_btn.config(state=tk.DISABLED if running else tk.NORMAL)
        if hasattr(self, "relogin_btn"):
            self.relogin_btn.config(state=tk.DISABLED if running else tk.NORMAL)
        self.stop_btn.config(state=tk.NORMAL if running else tk.DISABLED)
        self.status_var.set("运行中..." if running else "就绪")
        self.status_label.config(foreground="blue" if running else "green")

    def should_stop(self):
        return self.stop_requested or not self.is_running

    def start_registration(self):
        if self.is_running:
            self.log("[!] 当前已有任务在运行")
            return

        config["email_provider"] = self.email_provider_var.get().strip() or "duckmail"
        config["enable_nsfw"] = bool(self.nsfw_var.get())
        config["proxy"] = self.proxy_var.get().strip()
        config["duckmail_api_key"] = self.api_key_var.get().strip()
        config["cloudflare_api_base"] = self.cloudflare_api_base_var.get().strip()
        config["cloudflare_api_key"] = self.cloudflare_api_key_var.get().strip()
        config["cloudflare_auth_mode"] = self.cloudflare_auth_mode_var.get().strip() or "none"
        # 旧 grok2api SSO pool / cli 上传方式已移除；清理旧键避免写回
        for _k in (
            "grok2api_auto_add_local",
            "grok2api_local_token_file",
            "grok2api_pool_name",
            "grok2api_auto_add_remote",
            "grok2api_remote_base",
            "grok2api_remote_app_key",
            "cpa_upload_mode",
        ):
            config.pop(_k, None)
        raw_paths = [x.strip() for x in self.cloudflare_paths_var.get().split(",") if x.strip()]
        if len(raw_paths) >= 4:
            config["cloudflare_path_domains"] = raw_paths[0] if raw_paths[0].startswith("/") else ("/" + raw_paths[0])
            config["cloudflare_path_accounts"] = raw_paths[1] if raw_paths[1].startswith("/") else ("/" + raw_paths[1])
            config["cloudflare_path_token"] = raw_paths[2] if raw_paths[2].startswith("/") else ("/" + raw_paths[2])
            config["cloudflare_path_messages"] = raw_paths[3] if raw_paths[3].startswith("/") else ("/" + raw_paths[3])
        config["forward_domain"] = self.forward_domain_var.get().strip().lstrip("@")
        config["imap_server"] = self.imap_server_var.get().strip()
        try:
            config["imap_port"] = int(self.imap_port_var.get().strip() or "993")
        except Exception:
            self.log("[!] IMAP 端口无效，使用默认 993")
            config["imap_port"] = 993
        config["imap_email"] = self.imap_email_var.get().strip()
        config["imap_password"] = self.imap_password_var.get()
        config["imap_inbox"] = self.imap_inbox_var.get().strip() or "INBOX"
        cap_proxy = self.cpa_cap_proxy_url_var.get().strip()
        config["cpa_cap_proxy_url"] = cap_proxy
        # 与 cap 代理保持同一值（兼容旧 relogin_proxy_url 读取）
        config["relogin_proxy_url"] = cap_proxy
        try:
            config["cpa_cap_priority"] = int(self.cpa_cap_priority_var.get().strip() or "0")
        except Exception:
            self.log("[!] cap 优先级无效，使用默认 0")
            config["cpa_cap_priority"] = 0
        config["cpa_upload_enabled"] = bool(self.cpa_upload_enabled_var.get())
        config["cpa_import_grok_url"] = self.cpa_import_grok_url_var.get().strip()
        config["cpa_import_grok_api_key"] = self.cpa_import_grok_api_key_var.get().strip()
        config["grok2api_upload_enabled"] = bool(self.grok2api_upload_enabled_var.get())
        config["grok2api_upload_url"] = self.grok2api_upload_url_var.get().strip()
        config["grok2api_upload_api_key"] = self.grok2api_upload_api_key_var.get().strip()
        config["outlook_accounts_file"] = self.outlook_accounts_file_var.get().strip()
        config["outlook_used_dir"] = self.outlook_used_dir_var.get().strip()
        save_config()
        if config["email_provider"] == "cloudflare" and not config["cloudflare_api_base"]:
            self.log("[!] Cloudflare 模式需要先填写 Cloudflare API Base")
            return
        if config["email_provider"] == "imap_forward":
            missing = []
            if not config["forward_domain"]:
                missing.append("转发域名")
            if not config["imap_server"]:
                missing.append("IMAP 服务器")
            if not config["imap_email"]:
                missing.append("IMAP 账号")
            if not config["imap_password"]:
                missing.append("IMAP 密码")
            if missing:
                self.log(f"[!] imap_forward 模式需要先填写: {', '.join(missing)}")
                return
        outlook_available = 0
        if config["email_provider"] == "outlook":
            src = config["outlook_accounts_file"]
            if not src or not os.path.isfile(src):
                self.log("[!] outlook 模式需要先选择有效的账户文件")
                return
            outlook_available = len(outlook_read_available_accounts())
            if outlook_available <= 0:
                self.log("[!] outlook 账户文件没有可用账号（每行需 email----密码----client_id----refresh_token）")
                return
        try:
            count = int(self.count_var.get())
        except Exception:
            self.log("[!] 注册数量无效")
            return
        if count <= 0:
            self.log("[!] 注册数量必须大于 0")
            return
        config["register_count"] = count
        save_config()
        self.stop_requested = False
        self.success_count = 0
        self.fail_count = 0
        self.results = []
        now = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self.accounts_output_file = os.path.join(
            os.path.dirname(__file__), f"accounts_{now}.txt"
        )
        self.update_stats()
        self._set_running_ui(True)
        self.log(f"[*] 配置已保存，开始执行。目标数量: {count}")
        if config["email_provider"] == "outlook":
            self.log(f"[*] outlook 账户文件: {config['outlook_accounts_file']}")
            self.log(f"[*] outlook 可用账号: {outlook_available}")
            if count > outlook_available:
                self.log(f"[!] 目标 {count} 大于可用 {outlook_available}，最多注册 {outlook_available} 个后结束")
        self.log(f"[*] 成功账号将实时保存到: {self.accounts_output_file}")
        threading.Thread(
            target=self.run_registration,
            args=(count,),
            daemon=True,
        ).start()

    def stop_registration(self):
        self.stop_requested = True
        self.log("[!] 用户停止注册")

    def start_relogin_export(self):
        """已注册账号重新登录，导出 Build access/refresh + Web SSO JSON。"""
        if self.is_running:
            self.log("[!] 当前已有任务在运行")
            return

        accounts_file = self.relogin_accounts_file_var.get().strip()
        if not accounts_file or not os.path.isfile(accounts_file):
            self.log("[!] 请先选择有效的重登账户文件（email----password----sso）")
            return

        used_dir = self.relogin_used_dir_var.get().strip()
        if not used_dir:
            used_dir = os.path.join(os.path.dirname(os.path.abspath(accounts_file)), "relogin_used")
            self.relogin_used_dir_var.set(used_dir)

        try:
            count = int(self.relogin_count_var.get())
        except Exception:
            self.log("[!] 重登数量无效")
            return
        if count <= 0:
            self.log("[!] 重登数量必须大于 0")
            return

        # 导出 JSON / CPA 注入 / grok2api 上传 共用同一代理地址
        proxy_url = self.cpa_cap_proxy_url_var.get().strip() or "socks5://172.18.0.1:12091"
        browser_proxy = self.proxy_var.get().strip()

        # 同步到 config 并保存（含上传相关，重登后也会上传）
        config["relogin_accounts_file"] = accounts_file
        config["relogin_used_dir"] = used_dir
        config["cpa_cap_proxy_url"] = proxy_url
        config["relogin_proxy_url"] = proxy_url
        config["relogin_count"] = count
        config["proxy"] = browser_proxy
        config["cpa_proxy"] = self.proxy_var.get().strip()
        try:
            config["cpa_cap_priority"] = int(self.cpa_cap_priority_var.get().strip() or "0")
        except Exception:
            config["cpa_cap_priority"] = 0
        config["cpa_upload_enabled"] = bool(self.cpa_upload_enabled_var.get())
        config["cpa_import_grok_url"] = self.cpa_import_grok_url_var.get().strip()
        config["cpa_import_grok_api_key"] = self.cpa_import_grok_api_key_var.get().strip()
        config["grok2api_upload_enabled"] = bool(self.grok2api_upload_enabled_var.get())
        config["grok2api_upload_url"] = self.grok2api_upload_url_var.get().strip()
        config["grok2api_upload_api_key"] = self.grok2api_upload_api_key_var.get().strip()
        config.pop("cpa_upload_mode", None)
        export_dir = (config.get("relogin_export_dir") or "").strip()
        if not export_dir:
            export_dir = os.path.dirname(os.path.abspath(accounts_file))
        config["relogin_export_dir"] = export_dir
        save_config()

        try:
            from scripts.relogin_export import read_accounts
        except Exception as exc:
            self.log(f"[!] 无法导入 scripts.relogin_export: {exc}")
            return
        available = len(read_accounts(accounts_file))
        if available <= 0:
            self.log("[!] 重登账户文件没有可用账号")
            return

        now = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        export_path = os.path.join(export_dir, f"relogin_export_{now}.json")

        self.stop_requested = False
        self.success_count = 0
        self.fail_count = 0
        self.update_stats()
        self._set_running_ui(True)
        self.log(f"[*] 重登导出启动。目标: {count} | 池内可用: {available}")
        self.log(f"[*] 账户文件: {accounts_file}")
        self.log(f"[*] 导出文件: {export_path}")
        self.log(f"[*] proxy_url 字段: {proxy_url}")
        if count > available:
            self.log(f"[!] 目标 {count} 大于可用 {available}，最多处理 {available} 个")

        threading.Thread(
            target=self.run_relogin_export,
            args=(accounts_file, used_dir, export_path, count, proxy_url, browser_proxy),
            daemon=True,
        ).start()

    def run_relogin_export(self, accounts_file, used_dir, export_path, count, proxy_url, browser_proxy):
        try:
            from scripts.relogin_export import run_relogin_batch

            def _log(msg):
                self.log(msg)

            upload_config = {
                "cpa_import_grok_url": config.get("cpa_import_grok_url", ""),
                "cpa_import_grok_api_key": config.get("cpa_import_grok_api_key", ""),
                "cpa_import_grok_timeout_sec": config.get("cpa_import_grok_timeout_sec", 30),
                "cpa_cap_proxy_url": config.get("cpa_cap_proxy_url", ""),
                "cpa_cap_priority": config.get("cpa_cap_priority", 0),
                "grok2api_upload_url": config.get("grok2api_upload_url", ""),
                "grok2api_upload_api_key": config.get("grok2api_upload_api_key", ""),
                "grok2api_upload_timeout_sec": config.get("grok2api_upload_timeout_sec", 30),
                "grok_account_dir": config.get("grok_account_dir") or "grok_accounts",
            }
            summary = run_relogin_batch(
                accounts_file=accounts_file,
                count=count,
                export_path=export_path,
                used_dir=used_dir,
                proxy_url=proxy_url,
                browser_proxy=browser_proxy or None,
                headless=bool(config.get("cpa_headless", False)),
                timeout_sec=float(config.get("cpa_mint_timeout_sec", 240) or 240),
                probe=bool(config.get("cpa_probe_after_write", True)),
                auth_dir=config.get("cpa_auth_dir") or "cpa_auths",
                log=_log,
                cancel=self.should_stop,
                upload_config=upload_config,
            )
            self.success_count = int(summary.get("success") or 0)
            self.fail_count = int(summary.get("fail") or 0)
            self.update_stats()
            if summary.get("export_path"):
                self.log(f"[*] JSON 输出: {summary['export_path']}")
        except Exception as exc:
            self.log(f"[!] 重登导出异常: {exc}")
        finally:
            self._set_running_ui(False)
            self.log("[*] 重登导出任务结束")

    def run_registration(self, count):
        try:
            start_browser(log_callback=self.log)
            self.log("[*] 浏览器已启动")
            i = 0
            retry_count_for_slot = 0
            max_slot_retry = 3
            outlook_reset_run_state()
            while i < count:
                if self.should_stop():
                    break
                self.log(f"--- 开始第 {i + 1}/{count} 个账号 ---")
                if get_email_provider() == "outlook":
                    if not outlook_select_next_account(log_callback=self.log):
                        self.log("[*] outlook 账号已全部用完，提前结束")
                        break
                    self.log(f"[*] 本次使用 outlook 账号: {outlook_current_email()}")
                try:
                    email = ""
                    dev_token = ""
                    code = ""
                    mail_ok = False
                    max_mail_retry = 3
                    for mail_try in range(1, max_mail_retry + 1):
                        self.log(f"[*] 1. 打开注册页 (尝试 {mail_try}/{max_mail_retry})")
                        open_signup_page(
                            log_callback=self.log, cancel_callback=self.should_stop
                        )
                        self.log("[*] 2. 创建邮箱并提交")
                        email, dev_token = fill_email_and_submit(
                            log_callback=self.log, cancel_callback=self.should_stop
                        )
                        # 检测域名是否被 x.ai 拒绝（YYDS 等临时邮箱服务商常见）
                        check_email_domain_rejected(log_callback=self.log)
                        self.log(f"[*] 邮箱: {email}")
                        self.log(f"[Debug] 邮箱credential(jwt): {dev_token}")
                        try:
                            with open(
                                os.path.join(os.path.dirname(__file__), "mail_credentials.txt"),
                                "a",
                                encoding="utf-8",
                            ) as f:
                                f.write(f"{email}\t{dev_token}\n")
                        except Exception:
                            pass
                        self.log("[*] 3. 拉取验证码")
                        try:
                            code = fill_code_and_submit(
                                email,
                                dev_token,
                                log_callback=self.log,
                                cancel_callback=self.should_stop,
                            )
                            mail_ok = True
                            break
                        except Exception as mail_exc:
                            msg = str(mail_exc)
                            if ("未收到验证码" in msg or "验证码" in msg) and mail_try < max_mail_retry:
                                if get_email_provider() == "outlook":
                                    self.log(f"[!] 未取到验证码，重试同一 outlook 邮箱: {msg}")
                                else:
                                    self.log(f"[!] 本邮箱未取到验证码，自动更换新邮箱重试: {msg}")
                                restart_browser(log_callback=self.log)
                                sleep_with_cancel(1, self.should_stop)
                                continue
                            raise

                    if not mail_ok:
                        raise Exception("验证码阶段失败，已达到最大重试次数")
                    self.log(f"[*] 验证码: {code}")
                    self.log("[*] 4. 填写资料")
                    profile = fill_profile_and_submit(
                        log_callback=self.log, cancel_callback=self.should_stop
                    )
                    self.log(f"[*] 资料已填: {profile.get('given_name')} {profile.get('family_name')}")
                    self.log("[*] 5. 等待 sso cookie")
                    sso = wait_for_sso_cookie(
                        log_callback=self.log, cancel_callback=self.should_stop
                    )
                    cpa_thread = None
                    cpa_result_box = {}
                    _cpa_page = page if page is not None else None
                    if config.get("cpa_export_enabled", True):
                        self.log("[*] 6. CPA xAI 导出 (OIDC refreshToken) — 复用注册浏览器")
                        def _cpa_mint():
                            try:
                                cpa_result_box["result"] = export_cpa_xai_for_account(
                                    email, profile.get("password", ""), sso=sso, log_callback=self.log, page=_cpa_page
                                )
                            except Exception as e:
                                cpa_result_box["result"] = {"ok": False, "error": str(e)}
                        cpa_thread = threading.Thread(target=_cpa_mint, daemon=True)
                        cpa_thread.start()
                    if config.get("enable_nsfw", True):
                        self.log("[*] 6. 开启 NSFW")
                        nsfw_ok, nsfw_msg = enable_nsfw_for_token(
                            sso, log_callback=self.log
                        )
                        if nsfw_ok:
                            self.log(f"[+] NSFW 开启成功: {nsfw_msg}")
                        else:
                            self.log(f"[!] NSFW 未开启，继续保存账号: {nsfw_msg}")
                    if cpa_thread is not None:
                        self.log("[*] 等待 CPA xAI 导出完成...")
                        cpa_thread.join(timeout=float(config.get("cpa_mint_timeout_sec", 240) or 240))
                        cpa_result = cpa_result_box.get("result", {"ok": False, "error": "timeout"})
                        if cpa_result.get("ok"):
                            self.log(f"[+] CPA xAI 导出成功: {cpa_result.get('path', '')}")
                            save_grok_account_json_from_cpa(
                                email,
                                sso=sso,
                                cpa_result=cpa_result,
                                log_callback=self.log,
                            )
                        elif cpa_result.get("skipped"):
                            self.log(f"[cpa] CPA 导出已跳过")
                        else:
                            self.log(f"[!] CPA xAI 导出失败: {cpa_result.get('error', '未知错误')}")
                    self.results.append({"email": email, "sso": sso, "profile": profile})
                    try:
                        line = f"{email}----{profile.get('password','')}----{sso}\n"
                        with open(self.accounts_output_file, "a", encoding="utf-8") as f:
                            f.write(line)
                    except Exception as file_exc:
                        self.log(f"[Debug] 保存账号文件失败: {file_exc}")
                    add_token_to_token_only_file(sso, log_callback=self.log)
                    self.success_count += 1
                    retry_count_for_slot = 0
                    i += 1
                    self.log(f"[+] 注册成功: {email}")
                    if get_email_provider() == "outlook":
                        outlook_commit_current(log_callback=self.log)
                    if (
                        self.success_count > 0
                        and self.success_count % MEMORY_CLEANUP_INTERVAL == 0
                        and i < count
                    ):
                        cleanup_runtime_memory(
                            log_callback=self.log,
                            reason=f"已成功 {self.success_count} 个账号，执行定期清理",
                        )
                except RegistrationCancelled:
                    self.log("[!] 注册被用户停止")
                    break
                except AccountRetryNeeded as exc:
                    retry_count_for_slot += 1
                    if retry_count_for_slot <= max_slot_retry:
                        self.log(
                            f"[!] 当前账号流程卡住，重试第 {retry_count_for_slot}/{max_slot_retry} 次: {exc}"
                        )
                    else:
                        self.fail_count += 1
                        self.log(
                            f"[-] 当前账号已达到最大重试次数，跳过: {exc}"
                        )
                        retry_count_for_slot = 0
                        i += 1
                except Exception as exc:
                    self.fail_count += 1
                    retry_count_for_slot = 0
                    i += 1
                    if get_email_provider() == "outlook":
                        outlook_clear_current()
                    self.log(f"[-] 注册失败: {exc}")
                finally:
                    self.update_stats()
                    if self.should_stop():
                        break
                    if browser is None:
                        start_browser(log_callback=self.log)
                    else:
                        restart_browser(log_callback=self.log)
                    sleep_with_cancel(1, self.should_stop)
        except Exception as exc:
            self.log(f"[!] 任务异常: {exc}")
        finally:
            stop_browser()
            self._set_running_ui(False)
            self.log("[*] 任务结束")


class CliStopController:
    def __init__(self):
        self.stop_requested = False

    def should_stop(self):
        return self.stop_requested

    def stop(self):
        self.stop_requested = True


def cli_log(message):
    timestamp = datetime.datetime.now().strftime("%H:%M:%S")
    print(f"[{timestamp}] {message}", flush=True)


def run_registration_cli(count):
    controller = CliStopController()
    success_count = 0
    fail_count = 0
    retry_count_for_slot = 0
    max_slot_retry = 3
    outlook_reset_run_state()
    accounts_output_file = os.path.join(
        os.path.dirname(__file__),
        f"accounts_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
    )
    cli_log(f"[*] 终端模式启动，目标数量: {count}")
    if get_email_provider() == "outlook":
        available = len(outlook_read_available_accounts())
        cli_log(f"[*] outlook 账户文件: {outlook_get_accounts_file()}")
        cli_log(f"[*] outlook 可用账号: {available}")
        if available <= 0:
            cli_log("[!] outlook 账户文件没有可用账号，退出")
            return
        if count > available:
            cli_log(f"[!] 目标 {count} 大于可用 {available}，最多注册 {available} 个后结束")
    cli_log(f"[*] 成功账号将实时保存到: {accounts_output_file}")
    try:
        start_browser(log_callback=cli_log)
        cli_log("[*] 浏览器已启动")
        i = 0
        while i < count:
            if controller.should_stop():
                break
            cli_log(f"--- 开始第 {i + 1}/{count} 个账号 ---")
            if get_email_provider() == "outlook":
                if not outlook_select_next_account(log_callback=cli_log):
                    cli_log("[*] outlook 账号已全部用完，提前结束")
                    break
                cli_log(f"[*] 本次使用 outlook 账号: {outlook_current_email()}")
            try:
                email = ""
                dev_token = ""
                code = ""
                mail_ok = False
                max_mail_retry = 3
                for mail_try in range(1, max_mail_retry + 1):
                    cli_log(f"[*] 1. 打开注册页 (尝试 {mail_try}/{max_mail_retry})")
                    open_signup_page(
                        log_callback=cli_log, cancel_callback=controller.should_stop
                    )
                    cli_log("[*] 2. 创建邮箱并提交")
                    email, dev_token = fill_email_and_submit(
                        log_callback=cli_log, cancel_callback=controller.should_stop
                    )
                    # 检测域名是否被 x.ai 拒绝（YYDS 等临时邮箱服务商常见）
                    check_email_domain_rejected(log_callback=cli_log)
                    cli_log(f"[*] 邮箱: {email}")
                    cli_log(f"[Debug] 邮箱credential(jwt): {dev_token}")
                    try:
                        with open(
                            os.path.join(os.path.dirname(__file__), "mail_credentials.txt"),
                            "a",
                            encoding="utf-8",
                        ) as f:
                            f.write(f"{email}\t{dev_token}\n")
                    except Exception:
                        pass
                    cli_log("[*] 3. 拉取验证码")
                    try:
                        code = fill_code_and_submit(
                            email,
                            dev_token,
                            log_callback=cli_log,
                            cancel_callback=controller.should_stop,
                        )
                        mail_ok = True
                        break
                    except Exception as mail_exc:
                        msg = str(mail_exc)
                        if ("未收到验证码" in msg or "验证码" in msg) and mail_try < max_mail_retry:
                            if get_email_provider() == "outlook":
                                cli_log(f"[!] 未取到验证码，重试同一 outlook 邮箱: {msg}")
                            else:
                                cli_log(f"[!] 本邮箱未取到验证码，自动更换新邮箱重试: {msg}")
                            restart_browser(log_callback=cli_log)
                            sleep_with_cancel(1, controller.should_stop)
                            continue
                        raise

                if not mail_ok:
                    raise Exception("验证码阶段失败，已达到最大重试次数")
                cli_log(f"[*] 验证码: {code}")
                cli_log("[*] 4. 填写资料")
                profile = fill_profile_and_submit(
                    log_callback=cli_log, cancel_callback=controller.should_stop
                )
                cli_log(f"[*] 资料已填: {profile.get('given_name')} {profile.get('family_name')}")
                cli_log("[*] 5. 等待 sso cookie")
                sso = wait_for_sso_cookie(
                    log_callback=cli_log, cancel_callback=controller.should_stop
                )
                cpa_thread = None
                cpa_result_box = {}
                _cpa_page = page if page is not None else None
                if config.get("cpa_export_enabled", True):
                    cli_log("[*] 6. CPA xAI 导出 (OIDC refreshToken) — 复用注册浏览器")
                    def _cpa_mint_cli():
                        try:
                            cpa_result_box["result"] = export_cpa_xai_for_account(
                                email, profile.get("password", ""), sso=sso, log_callback=cli_log, page=_cpa_page
                            )
                        except Exception as e:
                            cpa_result_box["result"] = {"ok": False, "error": str(e)}
                    cpa_thread = threading.Thread(target=_cpa_mint_cli, daemon=True)
                    cpa_thread.start()
                if config.get("enable_nsfw", True):
                    cli_log("[*] 6. 开启 NSFW")
                    nsfw_ok, nsfw_msg = enable_nsfw_for_token(
                        sso, log_callback=cli_log
                    )
                    if nsfw_ok:
                        cli_log(f"[+] NSFW 开启成功: {nsfw_msg}")
                    else:
                        cli_log(f"[!] NSFW 未开启，继续保存账号: {nsfw_msg}")
                if cpa_thread is not None:
                    cli_log("[*] 等待 CPA xAI 导出完成...")
                    cpa_thread.join(timeout=float(config.get("cpa_mint_timeout_sec", 240) or 240))
                    cpa_result = cpa_result_box.get("result", {"ok": False, "error": "timeout"})
                    if cpa_result.get("ok"):
                        cli_log(f"[+] CPA xAI 导出成功: {cpa_result.get('path', '')}")
                        save_grok_account_json_from_cpa(
                            email,
                            sso=sso,
                            cpa_result=cpa_result,
                            log_callback=cli_log,
                        )
                    elif cpa_result.get("skipped"):
                        cli_log("[cpa] CPA 导出已跳过")
                    else:
                        cli_log(f"[!] CPA xAI 导出失败: {cpa_result.get('error', '未知错误')}")
                try:
                    line = f"{email}----{profile.get('password','')}----{sso}\n"
                    with open(accounts_output_file, "a", encoding="utf-8") as f:
                        f.write(line)
                except Exception as file_exc:
                    cli_log(f"[Debug] 保存账号文件失败: {file_exc}")
                add_token_to_token_only_file(sso, log_callback=cli_log)
                success_count += 1
                retry_count_for_slot = 0
                i += 1
                cli_log(f"[+] 注册成功: {email}")
                if get_email_provider() == "outlook":
                    outlook_commit_current(log_callback=cli_log)
                cli_log(f"[*] 当前统计: 成功 {success_count} | 失败 {fail_count}")
                if success_count > 0 and success_count % MEMORY_CLEANUP_INTERVAL == 0 and i < count:
                    cleanup_runtime_memory(
                        log_callback=cli_log,
                        reason=f"已成功 {success_count} 个账号，执行定期清理",
                    )
            except RegistrationCancelled:
                cli_log("[!] 注册被停止")
                break
            except AccountRetryNeeded as exc:
                retry_count_for_slot += 1
                if retry_count_for_slot <= max_slot_retry:
                    cli_log(
                        f"[!] 当前账号流程卡住，重试第 {retry_count_for_slot}/{max_slot_retry} 次: {exc}"
                    )
                else:
                    fail_count += 1
                    retry_count_for_slot = 0
                    i += 1
                    cli_log(f"[-] 当前账号已达到最大重试次数，跳过: {exc}")
            except Exception as exc:
                fail_count += 1
                retry_count_for_slot = 0
                i += 1
                if get_email_provider() == "outlook":
                    outlook_clear_current()
                cli_log(f"[-] 注册失败: {exc}")
            finally:
                if controller.should_stop():
                    break
                if browser is None:
                    start_browser(log_callback=cli_log)
                else:
                    restart_browser(log_callback=cli_log)
                sleep_with_cancel(1, controller.should_stop)
    except KeyboardInterrupt:
        controller.stop()
        cli_log("[!] 收到 Ctrl+C，正在停止并清理")
    except Exception as exc:
        cli_log(f"[!] 任务异常: {exc}")
    finally:
        cleanup_runtime_memory(log_callback=cli_log, reason="任务结束")
        cli_log(f"[*] 任务结束。成功 {success_count} | 失败 {fail_count}")


def main_cli():
    load_config()
    count = int(config.get("register_count", 1) or 1)
    cli_log("[*] CLI 已加载配置")
    cli_log(f"[*] 当前邮箱服务商: {config.get('email_provider', 'duckmail')} | 注册数量: {count}")
    cli_log("[*] 输入 start 后开始；按 Ctrl+C 可强制停止")
    try:
        command = input("> ").strip().lower()
    except KeyboardInterrupt:
        cli_log("[!] 已取消")
        return
    if command != "start":
        cli_log("[!] 未输入 start，已退出")
        return
    run_registration_cli(count)


def main():
    if len(sys.argv) > 1 and sys.argv[1].strip().lower() in ("start", "cli", "--cli"):
        main_cli()
        return
    root = tk.Tk()
    setup_light_theme(root)
    app = GrokRegisterGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
