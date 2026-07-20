#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 cpa_auths 目录下的 xai-<email>.json 凭据批量上传到 CLIProxyAPI 管理中心。

固定 cap 模式：body 为原始 JSON 文件内容，
POST 到 <url>?name=<filename>，--url 指向 .../v0/management/auth-files。

接口地址 / token 优先从 config.json 读取
(cpa_import_grok_url / cpa_import_grok_api_key / cpa_auth_dir)，
命令行参数可覆盖。
脚本只读：成功后不删除、不移动 cpa_auths 文件。

用法:
  python scripts/upload_cpa_to_admin.py                                  # 上传目录下全部
  python scripts/upload_cpa_to_admin.py xai-foo@bar.json                 # 仅上传指定文件(可多个)
  python scripts/upload_cpa_to_admin.py --dry-run                        # 预览,不发请求
  python scripts/upload_cpa_to_admin.py --url ... --api-key ...
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any

try:
    from curl_cffi import requests as _requests
except ImportError:  # pragma: no cover
    _requests = None

_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
_DEFAULT_CONFIG = _REPO_ROOT / "config.json"

# auth-files 接口:200 = updated,201 = created,二者都算成功
_SUCCESS_STATUS = (200, 201)


def load_config(path: pathlib.Path = _DEFAULT_CONFIG) -> dict[str, Any]:
    """读取 config.json;不存在或损坏则返回空 dict(脚本仍可纯靠 CLI 参数运行)。"""
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"[!] 读取 config 失败({path}):{e} —— 改用命令行参数", file=sys.stderr)
        return {}


def resolve_files(dir_path: pathlib.Path, explicit: list[str]) -> list[pathlib.Path]:
    """确定要上传的文件列表:显式指定的优先,否则取目录下全部 xai-*.json。"""
    if explicit:
        files: list[pathlib.Path] = []
        for item in explicit:
            p = pathlib.Path(item)
            if not p.is_absolute():
                p = dir_path / p if not p.exists() else p
            if not p.exists():
                print(f"[!] 文件不存在,跳过:{p}", file=sys.stderr)
                continue
            files.append(p)
        return files
    return sorted(dir_path.glob("xai-*.json"))


def upload_one_cap(
    sess,
    base_url: str,
    headers: dict[str, str],
    f: pathlib.Path,
    insecure: bool,
    timeout: int,
) -> tuple[bool, str]:
    """把原始 JSON 文件内容 POST 到 <base_url>?name=<filename>。"""
    raw_text = f.read_text(encoding="utf-8")
    try:
        json.loads(raw_text)  # 校验合法 JSON，避免推送坏文件
    except json.JSONDecodeError as e:
        return False, f"BADJSON {type(e).__name__}: {str(e)[:120]}"
    sep = "&" if "?" in base_url else "?"
    url = f"{base_url}{sep}name={f.name}"
    r = sess.post(url, data=raw_text.encode("utf-8"), headers=headers, verify=not insecure, timeout=timeout)
    text = r.text or ""
    ok = r.status_code in _SUCCESS_STATUS
    if not ok:
        detail = text.strip().replace("\n", " ")[:160]
        return False, f"HTTP {r.status_code} {detail}".strip()
    return True, f"HTTP {r.status_code} ok"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="批量上传 cpa_auths 凭据到 CLIProxyAPI 管理中心 (cap)")
    ap.add_argument("files", nargs="*", help="指定要上传的 xai-*.json(留空则上传目录下全部)")
    ap.add_argument("--dir", default=None, help="cpa_auths 目录(默认读 config 的 cpa_auth_dir,再退到 ./cpa_auths)")
    ap.add_argument("--url", default=None, help="auth-files 接口地址")
    ap.add_argument("--api-key", default=None, help="Authorization: Bearer <token>")
    ap.add_argument("--config", default=str(_DEFAULT_CONFIG), help="config.json 路径")
    ap.add_argument("--insecure", action=argparse.BooleanOptionalAction, default=True, help="跳过 TLS 校验(默认开,对应 curl --insecure)")
    ap.add_argument("--timeout", type=int, default=30, help="单请求超时秒数")
    ap.add_argument("--dry-run", action="store_true", help="只打印将要上传的文件,不发请求")
    args = ap.parse_args(argv)

    # 强制 UTF-8 输出,避免在 GBK 控制台/管道捕获下中文乱码
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

    cfg = load_config(pathlib.Path(args.config))
    dir_path = pathlib.Path(args.dir or cfg.get("cpa_auth_dir") or "cpa_auths")
    if not dir_path.is_absolute():
        dir_path = _REPO_ROOT / dir_path
    url = args.url or cfg.get("cpa_import_grok_url") or ""
    api_key = args.api_key or cfg.get("cpa_import_grok_api_key") or ""

    files = resolve_files(dir_path, args.files)
    if not files:
        print(f"[!] 没有可上传的文件:目录 {dir_path} 下无 xai-*.json", file=sys.stderr)
        return 1

    print(f"[*] 目标目录:{dir_path}")
    print(f"[*] 文件数量:{len(files)}")
    print("[*] 上传模式:cap")
    if args.dry_run:
        for f in files:
            print(f"  [dry-run] {f.name}")
        print("[*] dry-run 结束,未发送请求")
        return 0

    if not url or not api_key:
        print(
            "[!] 缺少 url 或 api-key。请在 config.json 设置 cpa_import_grok_url / "
            "cpa_import_grok_api_key,或用 --url / --api-key 传入。",
            file=sys.stderr,
        )
        return 1
    if _requests is None:
        print("[!] 未安装 curl_cffi,请先 pip install -r requirements.txt", file=sys.stderr)
        return 1

    common_ua = cfg.get("user_agent") or "upload_cpa_to_admin/1.0"
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": common_ua,
    }

    sess = _requests.Session()
    ok = fail = 0
    print(f"[*] 开始上传 -> {url} (mode=cap)")
    for f in files:
        try:
            success, info = upload_one_cap(sess, url, headers, f, args.insecure, args.timeout)
        except Exception as e:  # 网络异常等
            success, info = False, f"ERR {type(e).__name__}: {str(e)[:140]}"
        tag = "OK  " if success else "FAIL"
        print(f"  {tag} | {f.name:42} | {info}")
        if success:
            ok += 1
        else:
            fail += 1

    print(f"\n[*] 完成:成功 {ok} / 失败 {fail} / 共 {len(files)}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
