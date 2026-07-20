#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""已注册 Grok 账号重新登录，导出 Build + SSO 组合 JSON。

账户文件格式（与 accounts_*.txt 相同）:
  email----password----sso(可选)

输出格式:
{
  "accounts": [
    {
      "email": "...",
      "access_token": "<Build Access Token>",
      "refresh_token": "<Build Refresh Token>",
      "sso_token": "<Web SSO Token>",
      "proxy_url": "socks5://..."
    }
  ]
}

成功后把该行从源文件移除，并追加到 used 目录。
可 CLI 运行，也可被 grok_register_ttk GUI 调用。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LogFn = Callable[[str], None]


def _noop_log(msg: str) -> None:
    print(msg, flush=True)


def parse_account_line(line: str) -> dict[str, str] | None:
    s = (line or "").strip()
    if not s or s.startswith("#"):
        return None
    parts = s.split("----")
    if len(parts) < 2:
        return None
    email = parts[0].strip()
    password = parts[1].strip().lstrip("-")
    sso = ""
    for part in reversed(parts[2:]):
        cand = part.strip().lstrip("-")
        if cand.lower().startswith("sso="):
            cand = cand[4:]
        elif cand.lower().startswith("sso-rw="):
            cand = cand[7:]
        if cand.startswith("eyJ") and cand.count(".") >= 2:
            sso = cand
            break
        if not sso and cand:
            sso = cand
    if not email or "@" not in email or not password:
        return None
    return {
        "email": email,
        "password": password,
        "sso": sso,
        "raw_line": s,
    }


def read_accounts(path: str | Path) -> list[dict[str, str]]:
    path = Path(path)
    if not path.is_file():
        return []
    out: list[dict[str, str]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parsed = parse_account_line(line)
        if parsed:
            out.append(parsed)
    return out


def remove_account_from_file(path: str | Path, email: str, log: LogFn | None = None) -> int:
    """从源文件删除指定 email 行，返回剩余可用账号数。"""
    path = Path(path)
    log = log or _noop_log
    if not path.is_file():
        return 0
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    kept: list[str] = []
    removed = False
    for raw in lines:
        parsed = parse_account_line(raw)
        if (not removed) and parsed and parsed["email"].lower() == email.lower():
            removed = True
            continue
        kept.append(raw)
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.writelines(kept)
    os.replace(tmp, path)
    remaining = sum(1 for raw in kept if parse_account_line(raw))
    if removed:
        log(f"[*] 已从账户池移除: {email}（剩余 {remaining}）")
    return remaining


def append_used_line(used_dir: str | Path, acc: dict[str, str], log: LogFn | None = None) -> None:
    used_dir = Path(used_dir)
    used_dir.mkdir(parents=True, exist_ok=True)
    used_file = used_dir / "grok_accounts.used.txt"
    # 始终按字段重建，避免 raw_line 丢失
    email = acc.get("email") or ""
    password = acc.get("password") or ""
    sso = acc.get("sso") or ""
    line = f"{email}----{password}----{sso}\n" if sso else f"{email}----{password}\n"
    with open(used_file, "a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
    if log:
        log(f"[*] 已归档到 used: {used_file}")


def extract_sso_from_page(page: Any) -> str:
    """从浏览器 cookie 中提取 sso / sso-rw。"""
    if page is None:
        return ""
    cookies = None
    for getter in (
        lambda: page.cookies(all_domains=True, all_info=True),
        lambda: page.cookies(all_domains=True),
        lambda: page.cookies(),
    ):
        try:
            cookies = getter()
            if cookies:
                break
        except TypeError:
            continue
        except Exception:
            continue
    if not cookies:
        try:
            browser = getattr(page, "browser", None)
            if browser is not None:
                cookies = browser.cookies()
        except Exception:
            cookies = None
    if not isinstance(cookies, list):
        return ""
    preferred = ""
    for name in ("sso", "sso-rw"):
        for c in cookies:
            if not isinstance(c, dict):
                continue
            if c.get("name") == name and c.get("value"):
                val = str(c.get("value")).strip()
                if val:
                    if name == "sso":
                        return val
                    preferred = preferred or val
    return preferred


def ensure_sso_cookie(
    page: Any,
    log: LogFn | None = None,
    timeout: float = 45.0,
    *,
    reject_sso: str | None = None,
) -> str:
    """登录后尽量落到 accounts/grok 拿 sso cookie。

    reject_sso: 若提取到的 sso 与该值相同，视为旧缓存，继续等待/刷新，
    避免把预注入或历史 cookie 当成“新登录成功”。
    """
    log = log or _noop_log
    reject = (reject_sso or "").strip()

    def _accept(val: str) -> str:
        val = (val or "").strip()
        if not val:
            return ""
        if reject and val == reject:
            return ""
        return val

    sso = _accept(extract_sso_from_page(page))
    if sso:
        return sso
    for url in (
        "https://accounts.x.ai/",
        "https://accounts.x.ai/account",
        "https://grok.com/",
    ):
        try:
            page.get(url)
            time.sleep(1.5)
        except Exception as exc:
            log(f"[Debug] 打开 {url} 失败: {exc}")
            continue
        deadline = time.time() + timeout
        while time.time() < deadline:
            sso = _accept(extract_sso_from_page(page))
            if sso:
                log(f"[*] 已从浏览器提取新 sso cookie（{url}）")
                return sso
            time.sleep(1.0)
    return _accept(extract_sso_from_page(page))



def _react_set_input(page: Any, selector: str, value: str, log: LogFn | None = None, label: str = "") -> bool:
    """Same style as register fill_email_and_submit: set React controlled input value."""
    log = log or _noop_log
    try:
        result = page.run_js(
            r"""
const selector = arguments[0];
const value = arguments[1];
function isVisible(node) {
    if (!node) return false;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}
let input = null;
try { input = document.querySelector(selector); } catch (e) { input = null; }
if (!input || !isVisible(input) || input.disabled) {
    return {ok:false, reason:'not-found', selector};
}
input.focus();
try { input.click(); } catch (e) {}
const valueProto = input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
const valueSetter = Object.getOwnPropertyDescriptor(valueProto, 'value')?.set;
const tracker = input._valueTracker;
if (tracker) tracker.setValue('');
if (valueSetter) valueSetter.call(input, value); else input.value = value;
input.dispatchEvent(new InputEvent('beforeinput', { bubbles: true, data: value, inputType: 'insertText' }));
input.dispatchEvent(new InputEvent('input', { bubbles: true, data: value, inputType: 'insertText' }));
input.dispatchEvent(new Event('change', { bubbles: true }));
return {ok: true, value: input.value || '', selector};
            """,
            selector,
            value,
        )
    except TypeError:
        # DrissionPage run_js may not accept positional args on some builds
        try:
            result = page.run_js(
                f"""
const selector = {selector!r};
const value = {value!r};
function isVisible(node) {{
    if (!node) return false;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}}
let input = document.querySelector(selector);
if (!input || !isVisible(input) || input.disabled) return {{ok:false, reason:'not-found'}};
input.focus();
try {{ input.click(); }} catch (e) {{}}
const valueProto = input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
const valueSetter = Object.getOwnPropertyDescriptor(valueProto, 'value')?.set;
const tracker = input._valueTracker;
if (tracker) tracker.setValue('');
if (valueSetter) valueSetter.call(input, value); else input.value = value;
input.dispatchEvent(new InputEvent('beforeinput', {{ bubbles: true, data: value, inputType: 'insertText' }}));
input.dispatchEvent(new InputEvent('input', {{ bubbles: true, data: value, inputType: 'insertText' }}));
input.dispatchEvent(new Event('change', {{ bubbles: true }}));
return {{ok: true, value: input.value || ''}};
                """
            )
        except Exception as exc:
            log(f"[login] react fill {label or selector} failed: {exc}")
            return False
    except Exception as exc:
        log(f"[login] react fill {label or selector} failed: {exc}")
        return False

    ok = bool(result.get("ok")) if isinstance(result, dict) else bool(result)
    if ok:
        log(f"[login] filled {label or selector} (react)")
    else:
        log(f"[login] fill {label or selector} not ready: {result}")
    return ok


def _click_by_testid_or_text(page: Any, *, testids: list[str], labels: list[str], log: LogFn | None = None) -> bool:
    log = log or _noop_log
    for tid in testids:
        try:
            el = page.ele(f"css:button[data-testid='{tid}']", timeout=0.4) or page.ele(
                f"css:[data-testid='{tid}']", timeout=0.2
            )
            if el is None:
                continue
            try:
                el.scroll.to_see()
            except Exception:
                pass
            try:
                el.click(by_js=False)
                log(f"[login] clicked REAL testid={tid}")
                return True
            except Exception:
                el.click(by_js=True)
                log(f"[login] clicked JS testid={tid}")
                return True
        except Exception as exc:
            log(f"[login] testid click fail {tid}: {exc}")

    # JS text match (same idea as register)
    try:
        labels_js = labels
        clicked = page.run_js(
            r"""
const labels = arguments[0];
function isVisible(node) {
    if (!node) return false;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}
function textOf(node) {
    return (node.innerText || node.textContent || '').replace(/\s+/g, ' ').trim();
}
const nodes = Array.from(document.querySelectorAll('button, a, [role="button"]'))
  .filter((n) => isVisible(n) && !n.disabled);
for (const label of labels) {
  const hit = nodes.find((n) => textOf(n) === label || textOf(n).includes(label));
  if (hit) { hit.click(); return textOf(hit) || label; }
}
// submit fallback
const submit = document.querySelector("button[data-testid='sign-in-submit'], button[type='submit']");
if (submit && isVisible(submit)) { submit.click(); return 'submit'; }
return '';
            """,
            labels_js,
        )
        if clicked:
            log(f"[login] clicked via JS text: {clicked}")
            return True
    except Exception as exc:
        log(f"[login] JS text click failed: {exc}")

    try:
        from cpa_xai.browser_confirm import _click_exact
        if _click_exact(page, labels, log, real=True):
            return True
    except Exception:
        pass
    return False


def _page_has_email(page: Any) -> bool:
    """Legacy helper — prefer _form_state (visibility-aware)."""
    return bool(_form_state(page).get("has_email"))


def _page_has_password(page: Any) -> bool:
    """Legacy helper — prefer _form_state (visibility-aware)."""
    return bool(_form_state(page).get("has_password"))


def _form_state(page: Any) -> dict[str, Any]:
    """Visibility-aware form probe shared with cpa_xai.browser_confirm."""
    try:
        from cpa_xai.browser_confirm import _login_form_state

        state = _login_form_state(page)
        if isinstance(state, dict):
            return state
    except Exception:
        pass
    # Fallback without visibility (best effort)
    has_email = False
    has_password = False
    for sel in (
        "css:input[data-testid='email']",
        "css:input[type='email']",
        "css:input[name='email']",
    ):
        try:
            if page.ele(sel, timeout=0.15) is not None:
                has_email = True
                break
        except Exception:
            continue
    for sel in (
        "css:input[data-testid='password']",
        "css:input[type='password']",
        "css:input[name='password']",
    ):
        try:
            if page.ele(sel, timeout=0.15) is not None:
                has_password = True
                break
        except Exception:
            continue
    return {
        "has_email": has_email,
        "has_password": has_password,
        "email_selector": "",
        "password_selector": "",
    }


def _email_css_selectors(form: dict[str, Any] | None = None) -> list[str]:
    preferred = ""
    if form:
        preferred = str(form.get("email_selector") or "").strip()
    sels = []
    if preferred:
        # JS probe returns bare CSS (no css: prefix)
        sels.append(preferred if not preferred.startswith("css:") else preferred[4:])
    for sel in (
        "input[data-testid='email']",
        "input[type='email']",
        "input[name='email']",
        "input[autocomplete='username']",
        "input[autocomplete='email']",
    ):
        if sel not in sels:
            sels.append(sel)
    return sels


def _password_css_selectors(form: dict[str, Any] | None = None) -> list[str]:
    preferred = ""
    if form:
        preferred = str(form.get("password_selector") or "").strip()
    sels = []
    if preferred:
        sels.append(preferred if not preferred.startswith("css:") else preferred[4:])
    for sel in (
        "input[data-testid='password']",
        "input[type='password']",
        "input[name='password']",
        "input[autocomplete='current-password']",
    ):
        if sel not in sels:
            sels.append(sel)
    return sels


def password_login(
    page: Any,
    *,
    email: str,
    password: str,
    timeout_sec: float = 180.0,
    log: LogFn | None = None,
    cancel: Callable[[], bool] | None = None,
) -> str:
    """邮箱密码登录（对齐注册机同站表单交互：React 填值 + data-testid 提交）。

    不接验证码；不依赖选择页按钮。直接 sign-in?email=true。

    关键：用可见性判断表单阶段。xAI 邮箱页 DOM 里可能残留隐藏 password
    input；若按 DOM 存在判断，会误进密码分支并空等 Turnstile 45s。
    """
    from cpa_xai.browser_confirm import (
        BrowserConfirmError,
        _detect_auth_error,
        _dismiss_cookie_banner,
        _cookie_banner_visible,
        _page_url,
        _visible_text,
        _wait_turnstile,
    )

    log = log or _noop_log
    email = (email or "").strip()
    password = password or ""
    if not email or not password:
        raise RuntimeError("email/password required for password login")

    # 1) 直接进邮箱表单（与注册一样是 accounts.x.ai 表单页）
    open_urls = (
        "https://accounts.x.ai/sign-in?email=true",
        "https://accounts.x.ai/sign-in?email=true&redirect=grok-com",
    )
    for url in open_urls:
        try:
            log(f"[*] 打开邮箱登录页: {url}")
            page.get(url)
            time.sleep(2.0)
            form = _form_state(page)
            if form.get("has_email"):
                log("[login] 邮箱输入框已出现")
                break
        except Exception as exc:
            log(f"[Debug] 打开登录页失败: {exc}")

    deadline = time.time() + timeout_sec
    login_attempts = 0
    email_submit_attempts = 0
    last_url = ""
    last_diag = 0.0
    last_email_submit_at = 0.0

    while time.time() < deadline:
        if cancel and cancel():
            raise RuntimeError("cancelled")

        url = _page_url(page)
        text = _visible_text(page)
        if url != last_url:
            log(f"[login] url: {url[:220]}")
            last_url = url

        auth_err = _detect_auth_error(text, url)
        if auth_err:
            raise RuntimeError(f"auth failed: {auth_err}")

        if _cookie_banner_visible(text):
            _dismiss_cookie_banner(page, log)
            time.sleep(0.4)
            continue

        form = _form_state(page)
        has_password = bool(form.get("has_password"))
        has_email = bool(form.get("has_email"))

        # 成功态
        if (not has_password) and (not has_email) and (
            "/account" in url
            or "grok.com" in url
            or "Sign out" in text
            or "退出登录" in text
            or "已登录" in text
        ):
            sso = ensure_sso_cookie(page, log=log, timeout=20.0)
            if sso:
                log("[*] 密码登录后已拿到 sso")
                return sso

        # 选择页：不要停着，再进 email=true
        if (not has_email) and (not has_password):
            if (
                "使用 Google 登录" in text
                or "Continue with Google" in text
                or "使用邮箱登录" in text
                or "Continue with email" in text
                or "登录您的账户" in text
            ):
                log("[login] 检测到选择页，重新打开 email=true")
                try:
                    page.get("https://accounts.x.ai/sign-in?email=true")
                    time.sleep(1.5)
                except Exception as exc:
                    log(f"[login] reopen failed: {exc}")
                continue
            now = time.time()
            if now - last_diag >= 3:
                last_diag = now
                log(f"[login] 等待表单 url={url[:120]} text={(text or '')[:120]!r}")
            time.sleep(0.6)
            continue

        # 邮箱步骤（注册同款 React 填值）。关键：只看可见 password。
        if has_email and not has_password:
            # 节流：避免 下一步 还没跳转就狂点
            now = time.time()
            if now - last_email_submit_at < 1.2 and email_submit_attempts > 0:
                time.sleep(0.4)
                continue
            if email_submit_attempts >= 10:
                raise RuntimeError("email step stuck: cannot proceed to password")
            email_submit_attempts += 1
            last_email_submit_at = now
            log(f"[login] 邮箱步骤 attempt {email_submit_attempts}")
            filled = False
            for sel in _email_css_selectors(form):
                if _react_set_input(page, sel, email, log, "email"):
                    filled = True
                    break
            if not filled:
                time.sleep(0.6)
                continue
            time.sleep(0.35)
            # 邮箱步骤不强制等 Turnstile（通常还没出现）；有就顺手点
            try:
                _wait_turnstile(page, log, timeout=3.0, email=email, raise_on_timeout=False)
            except BrowserConfirmError:
                pass
            if not _click_by_testid_or_text(
                page,
                testids=["sign-in-submit"],
                labels=["下一步", "Next", "Continue", "继续"],
                log=log,
            ):
                log("[login] 下一步点击失败，稍后重试")
            # 给 SPA 跳转到密码页一点时间
            time.sleep(1.6)
            continue

        # 密码步骤
        if has_password:
            if login_attempts >= 3:
                raise RuntimeError("login failed after retries (still on password page)")
            login_attempts += 1
            log(f"[*] 密码登录 attempt {login_attempts}")
            if has_email:
                for sel in _email_css_selectors(form):
                    if _react_set_input(page, sel, email, log, "email"):
                        break
            # 只有真正存在 challenge 时才硬等；absent 会立即返回
            try:
                _wait_turnstile(page, log, timeout=45.0, email=email, raise_on_timeout=True)
            except BrowserConfirmError as exc:
                raise RuntimeError(str(exc)) from exc
            filled_pw = False
            for sel in _password_css_selectors(form):
                if _react_set_input(page, sel, password, log, "password"):
                    filled_pw = True
                    break
            if not filled_pw:
                log("[login] 密码框填写失败")
                time.sleep(0.8)
                continue
            time.sleep(0.3)
            # 密码提交前再确认一次 turnstile（若已 ready 立即返回）
            try:
                _wait_turnstile(page, log, timeout=12.0, email=email, raise_on_timeout=False)
            except BrowserConfirmError:
                pass
            if not _click_by_testid_or_text(
                page,
                testids=["sign-in-submit"],
                labels=["登录", "Sign in", "Log in", "下一步", "Next"],
                log=log,
            ):
                log("[login] 登录按钮点击失败")
            # 等跳转 / 错误条
            for _ in range(16):
                if cancel and cancel():
                    raise RuntimeError("cancelled")
                time.sleep(0.5)
                post_url = _page_url(page)
                post_text = _visible_text(page)
                auth_err = _detect_auth_error(post_text, post_url)
                if auth_err:
                    raise RuntimeError(f"auth failed: {auth_err}")
                post_form = _form_state(page)
                if not post_form.get("has_password"):
                    break
                if "sign-in" not in post_url:
                    break
            sso = ensure_sso_cookie(page, log=log, timeout=25.0)
            if sso:
                return sso
            continue

        time.sleep(0.6)

    raise RuntimeError("password login timeout")



def load_tokens_from_cpa_path(path: str | Path) -> dict[str, str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {
        "access_token": str(data.get("access_token") or "").strip(),
        "refresh_token": str(data.get("refresh_token") or "").strip(),
        "email": str(data.get("email") or "").strip(),
    }


def append_export_account(export_path: str | Path, account: dict[str, str]) -> None:
    """原子追加一个 account 到 {accounts:[...]} JSON。"""
    export_path = Path(export_path)
    export_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"accounts": []}
    if export_path.is_file():
        try:
            payload = json.loads(export_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                payload = {"accounts": []}
            if not isinstance(payload.get("accounts"), list):
                payload["accounts"] = []
        except Exception:
            payload = {"accounts": []}
    # 同 email 覆盖
    accounts = [a for a in payload["accounts"] if str(a.get("email", "")).lower() != account["email"].lower()]
    accounts.append(account)
    payload["accounts"] = accounts
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix="relogin_", suffix=".json", dir=str(export_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, export_path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def relogin_one(
    acc: dict[str, str],
    *,
    proxy_url: str,
    browser_proxy: str | None = None,
    headless: bool = False,
    timeout_sec: float = 240.0,
    probe: bool = True,
    auth_dir: str | Path | None = None,
    log: LogFn | None = None,
    cancel: Callable[[], bool] | None = None,
    upload_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """对单个账号：强制密码登录 → 新 SSO → device OIDC mint Build token。

    明确不做的事：
    - 不预注入旧 sso cookie（否则会跳过登录、读到缓存会话）
    - 不回退账户文件里的旧 sso

    mint 只写本地 cpa 文件；完整 account（含 sso）组装后再按 upload_config
    同时尝试 CPA(cap) + grok2api 上传。上传失败只记日志。
    """
    log = log or _noop_log
    email = acc["email"]
    password = acc["password"]
    old_sso = (acc.get("sso") or "").strip()
    upload_cfg = dict(upload_config or {})

    from cpa_export import export_cpa_xai_for_account
    from cpa_xai.browser_confirm import (
        clear_page_session,
        close_standalone,
        create_standalone_page,
    )

    auth_dir = Path(auth_dir or (ROOT / "cpa_auths"))
    auth_dir.mkdir(parents=True, exist_ok=True)

    browser = None
    page = None
    try:
        browser, page = create_standalone_page(
            proxy=browser_proxy or None,
            headless=headless,
            log=lambda m: log(f"[browser] {m}"),
        )
        # 干净会话：避免任何历史 cookie / 本地存储导致“看起来已登录”
        clear_page_session(page, browser=browser, log=lambda m: log(f"[browser] {m}"))
        log("[*] 已清空浏览器会话，开始强制密码登录（不使用旧 sso）")

        try:
            fresh_sso = password_login(
                page,
                email=email,
                password=password,
                timeout_sec=min(timeout_sec, 180.0),
                log=log,
                cancel=cancel,
            )
        except Exception as login_exc:
            return {"ok": False, "email": email, "error": f"password login failed: {login_exc}"}

        if not fresh_sso:
            return {"ok": False, "email": email, "error": "password login ok but sso missing"}
        if old_sso and fresh_sso == old_sso:
            # 极少数情况下服务端复用 session_id；再清一次并重登确认
            log("[!] 登录后 sso 与旧值相同，清空会话后重试一次密码登录")
            clear_page_session(page, browser=browser, log=lambda m: log(f"[browser] {m}"))
            try:
                fresh_sso = password_login(
                    page,
                    email=email,
                    password=password,
                    timeout_sec=min(timeout_sec, 180.0),
                    log=log,
                    cancel=cancel,
                )
            except Exception as login_exc:
                return {"ok": False, "email": email, "error": f"password re-login failed: {login_exc}"}
            if not fresh_sso:
                return {"ok": False, "email": email, "error": "password re-login ok but sso missing"}
            if old_sso and fresh_sso == old_sso:
                log("[!] 两次登录 sso 仍与旧值相同（可能服务端复用 session），继续 mint Build token")

        log(f"[*] 密码登录成功，sso 前缀: {fresh_sso[:28]}...")

        # mint 阶段故意不带上传 URL/key，避免半包（缺 sso）时上传；
        # 完整 account 组装后再 maybe_upload_exported_account。
        cfg = {
            "cpa_export_enabled": True,
            "cpa_auth_dir": str(auth_dir),
            "cpa_proxy": browser_proxy or "",
            "proxy": browser_proxy or "",
            "cpa_headless": headless,
            "cpa_probe_after_write": probe,
            "cpa_mint_timeout_sec": timeout_sec,
            # 复用刚登录成功的同一浏览器标签，不再注入旧 cookie
            "cpa_force_standalone": False,
            "cpa_mint_cookie_inject": False,
            "cpa_mint_browser_reuse": True,
            # 注入 cap 字段到本地文件；上传在 mint 后单独做
            "cpa_cap_proxy_url": str(upload_cfg.get("cpa_cap_proxy_url") or "").strip(),
            "cpa_cap_priority": upload_cfg.get("cpa_cap_priority") or 0,
            "cpa_import_grok_url": "",
            "cpa_import_grok_api_key": "",
            "grok2api_upload_url": "",
            "grok2api_upload_api_key": "",
        }
        log(f"[*] 开始 mint Build token: {email}")
        mint_result = export_cpa_xai_for_account(
            email,
            password,
            sso=fresh_sso,  # 仅供日志/兼容，cookie_inject 已关
            page=page,
            config=cfg,
            log_callback=log,
        )
        if not mint_result.get("ok"):
            return {
                "ok": False,
                "email": email,
                "error": mint_result.get("error") or mint_result.get("reason") or "mint failed",
            }

        cpa_path = mint_result.get("path")
        if not cpa_path or not Path(cpa_path).is_file():
            return {"ok": False, "email": email, "error": "mint ok but auth file missing"}

        tokens = load_tokens_from_cpa_path(cpa_path)
        access_token = tokens.get("access_token") or ""
        refresh_token = tokens.get("refresh_token") or ""
        if not access_token or not refresh_token:
            return {"ok": False, "email": email, "error": "cpa file missing access/refresh token"}

        # mint 过程可能刷新会话；再取一次 sso，拒绝回到旧值
        sso = ensure_sso_cookie(page, log=log, timeout=30.0, reject_sso=old_sso or None) or fresh_sso
        if not sso:
            return {"ok": False, "email": email, "error": "mint ok but sso cookie missing"}
        if old_sso and sso == old_sso:
            log("[!] 最终 sso 仍等于旧值；使用密码登录阶段拿到的 sso")
            sso = fresh_sso

        # 本地 export JSON 与上传 payload 共用同一 proxy_url（= cap 代理地址）
        account = {
            "email": email,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "sso_token": sso,
            "proxy_url": proxy_url,
        }

        # 与 CPA 同规则：独立目录、一账号一文件 grok-<email>.json
        grok_json_path = None
        try:
            from grok_register_ttk import write_grok_account_json

            # upload_cfg 可能带 grok_account_dir；否则走 DEFAULT_CONFIG
            grok_json_path = write_grok_account_json(
                account,
                log_callback=log,
                cfg=upload_cfg or None,
            )
        except Exception as save_exc:  # noqa: BLE001
            log(f"[!] 重登后保存 Grok 账号 JSON 异常: {save_exc}")

        upload_results = None
        if upload_cfg:
            try:
                from grok_register_ttk import maybe_upload_exported_account

                upload_results = maybe_upload_exported_account(
                    account=account,
                    cpa_path=str(cpa_path),
                    log_callback=log,
                    cfg=upload_cfg,
                )
            except Exception as upload_exc:  # noqa: BLE001
                log(f"[!] 重登后上传异常: {upload_exc}")

        return {
            "ok": True,
            "email": email,
            "account": account,
            "cpa_path": str(cpa_path),
            "grok_json_path": grok_json_path,
            "sso_changed": (not old_sso) or (sso != old_sso),
            "upload": upload_results,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "email": email, "error": str(exc)}
    finally:
        try:
            if page is not None:
                clear_page_session(page, browser=browser, log=lambda m: log(f"[browser] {m}"))
        except Exception:
            pass
        if browser is not None:
            close_standalone(browser)


def run_relogin_batch(
    *,
    accounts_file: str | Path,
    count: int,
    export_path: str | Path,
    used_dir: str | Path,
    proxy_url: str,
    browser_proxy: str | None = None,
    headless: bool = False,
    timeout_sec: float = 240.0,
    probe: bool = True,
    auth_dir: str | Path | None = None,
    log: LogFn | None = None,
    cancel: Callable[[], bool] | None = None,
    upload_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    log = log or _noop_log
    accounts_file = Path(accounts_file)
    export_path = Path(export_path)
    used_dir = Path(used_dir)
    upload_cfg = dict(upload_config or {})

    if count <= 0:
        return {"ok": False, "error": "count must be > 0", "success": 0, "fail": 0}

    available = read_accounts(accounts_file)
    if not available:
        return {"ok": False, "error": f"no accounts in {accounts_file}", "success": 0, "fail": 0}

    target = min(count, len(available))
    log(f"[*] 重登导出启动：目标 {target} / 池内 {len(available)}")
    log(f"[*] 账户文件: {accounts_file}")
    log(f"[*] 导出文件: {export_path}")
    log(f"[*] proxy_url: {proxy_url}")
    if upload_cfg.get("cpa_import_grok_url") and upload_cfg.get("cpa_import_grok_api_key"):
        log("[*] 重登后将上传 CPA(cap)")
    if upload_cfg.get("grok2api_upload_url"):
        log("[*] 重登后将上传 grok2api")
    if count > len(available):
        log(f"[!] 目标 {count} 大于可用 {len(available)}，实际处理 {target} 个")

    success = 0
    fail = 0
    results: list[dict[str, Any]] = []
    attempted: set[str] = set()

    i = 0
    while success + fail < target:
        if cancel and cancel():
            log("[!] 用户停止")
            break
        # 每次从文件重读，避免并发/外部修改；跳过本轮已尝试
        pool = [a for a in read_accounts(accounts_file) if a["email"].lower() not in attempted]
        if not pool:
            log("[*] 账户池已空，结束")
            break
        acc = pool[0]
        attempted.add(acc["email"].lower())
        i += 1
        log(f"--- 重登 {i}/{target}: {acc['email']} ---")
        one = relogin_one(
            acc,
            proxy_url=proxy_url,
            browser_proxy=browser_proxy,
            headless=headless,
            timeout_sec=timeout_sec,
            probe=probe,
            auth_dir=auth_dir,
            log=log,
            cancel=cancel,
            upload_config=upload_cfg or None,
        )
        results.append(one)
        if one.get("ok") and one.get("account"):
            append_export_account(export_path, one["account"])
            append_used_line(used_dir, acc, log=log)
            remove_account_from_file(accounts_file, acc["email"], log=log)
            success += 1
            log(f"[+] 导出成功: {acc['email']}  (成功 {success} / 失败 {fail})")
        else:
            fail += 1
            log(f"[-] 导出失败: {acc['email']}: {one.get('error')}")
            # 失败保留在池中，但本轮不再重试该号
        time.sleep(1.0)

    summary = {
        "ok": success > 0,
        "success": success,
        "fail": fail,
        "export_path": str(export_path),
        "results": results,
    }
    log(f"[*] 重登导出结束：成功 {success} | 失败 {fail} | 文件 {export_path}")
    return summary


def _default_paths() -> dict[str, Path]:
    pool = ROOT / "outlook_pool"
    return {
        "accounts_file": pool / "grok_accounts.txt",
        "used_dir": pool / "relogin_used",
        "export_path": pool / f"relogin_export_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.json",
        "auth_dir": ROOT / "cpa_auths",
    }


def main(argv: list[str] | None = None) -> int:
    defaults = _default_paths()
    # 尝试从 config.json 读 proxy 与上传配置
    proxy_url = "socks5://172.18.0.1:12091"
    browser_proxy = ""
    upload_config: dict[str, Any] = {}
    try:
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        proxy_url = (
            (cfg.get("cpa_cap_proxy_url") or cfg.get("relogin_proxy_url") or proxy_url).strip()
            or proxy_url
        )
        browser_proxy = (cfg.get("cpa_proxy") or cfg.get("proxy") or "").strip()
        for k in (
            "cpa_import_grok_url",
            "cpa_import_grok_api_key",
            "cpa_import_grok_timeout_sec",
            "cpa_cap_proxy_url",
            "cpa_cap_priority",
            "grok2api_upload_url",
            "grok2api_upload_api_key",
            "grok2api_upload_timeout_sec",
            "grok_account_dir",
        ):
            if k in cfg:
                upload_config[k] = cfg.get(k)
        # 导出 JSON 与上传共用同一代理（CLI --proxy-url 也会覆盖 batch 入参）
        upload_config["cpa_cap_proxy_url"] = proxy_url
    except Exception:
        pass

    p = argparse.ArgumentParser(description="已注册账号重登并导出 Build+SSO JSON")
    p.add_argument("--accounts-file", default=str(defaults["accounts_file"]))
    p.add_argument("--used-dir", default=str(defaults["used_dir"]))
    p.add_argument("--export", default=str(defaults["export_path"]))
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--proxy-url", default=proxy_url, help="写入 JSON 的 proxy_url 字段")
    p.add_argument("--browser-proxy", default=browser_proxy, help="浏览器/HTTP 代理，可空")
    p.add_argument("--headless", action="store_true")
    p.add_argument("--no-probe", action="store_true")
    p.add_argument("--timeout", type=float, default=240.0)
    p.add_argument("--auth-dir", default=str(defaults["auth_dir"]))
    p.add_argument("--no-upload", action="store_true", help="跳过 CPA/grok2api 上传")
    args = p.parse_args(argv)

    summary = run_relogin_batch(
        accounts_file=args.accounts_file,
        count=args.count,
        export_path=args.export,
        used_dir=args.used_dir,
        proxy_url=args.proxy_url,
        browser_proxy=args.browser_proxy or None,
        headless=args.headless,
        timeout_sec=args.timeout,
        probe=not args.no_probe,
        auth_dir=args.auth_dir,
        log=_noop_log,
        upload_config=None if args.no_upload else (upload_config or None),
    )
    return 0 if summary.get("success", 0) > 0 or summary.get("fail", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
