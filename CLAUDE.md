# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this project is

A Python automation toolkit that batch-registers Grok (x.ai) accounts through a real Chromium browser, then exports each successful account's SSO cookie and (optionally) an xAI OAuth refresh token into downstream token pools. It ships as a single monolithic Tkinter GUI / CLI app plus a bundled `cpa_xai` package that mints CLIProxyAPI-compatible credentials.

The registration flow itself requires a real browser (Turnstile, SSO cookie) — even in CLI mode a Chromium window opens.

## Commands

```bash
# Install deps (curl_cffi + DrissionPage are the heavy ones; needs a C toolchain on Windows)
pip install -r requirements.txt

# Copy config (config.json is gitignored — never commit it)
cp config.example.json config.json

# GUI mode (Tkinter window)
python grok_register_ttk.py

# CLI mode (opens browser, no Tk) — type `start` at the prompt, Ctrl+C to stop
python grok_register_ttk.py cli

# Run the full test suite (from repo root — tests import `scripts.*` and `cf_mail_debug`)
python -m unittest discover -s tests

# Run a single test module / case
python -m unittest tests.test_cloudflare_admin_api
# Debug a Cloudflare temp-email endpoint standalone (create address + poll for code)
python cf_mail_debug.py --api-base <url> --auth-mode x-admin-auth --api-key <pw> --create-path /admin/new_address --domain <domain>

# Reduce an accounts file (email----password----token lines) to just the token column
python scripts/keep_last_token.py accounts_*.txt            # in place
python scripts/keep_last_token.py accounts_*.txt -o tokens.txt
```

There is no linter/formatter configured. Tests are plain `unittest` and **must be run from the repo root** because `tests/test_keep_last_token.py` does `from scripts.keep_last_token import ...`.

## Architecture

### `grok_register_ttk.py` (≈3200 lines) — the whole app
Module-level global state drives the flow: `browser` and `page` (DrissionPage `Chromium` + tab) are globals mutated by `start_browser` / `stop_browser` / `restart_browser`. `main()` dispatches: `sys.argv[1]` in `("start","cli","--cli")` → `main_cli()`, otherwise launches `GrokRegisterGUI`. GUI and CLI share the same step functions; only the orchestration and logging differ.

Per-account registration pipeline (see `run_registration_cli`):
`open_signup_page` → `fill_email_and_submit` → `fill_code_and_submit` → `fill_profile_and_submit` → `wait_for_sso_cookie` → (optional, parallel thread) `export_cpa_xai_for_account` + `enable_nsfw_for_token` → append to `accounts_<timestamp>.txt` → `add_token_to_token_only_file`.

Stability model: browser **restarts after every account** (`finally` block), and `cleanup_runtime_memory` (gc + `psutil`) runs every `MEMORY_CLEANUP_INTERVAL = 5` successes. Two control-flow exceptions — `RegistrationCancelled` (user stop) and `AccountRetryNeeded` (page stuck) — are raised from step functions and handled in the loop; `AccountRetryNeeded` retries the same slot up to `max_slot_retry = 3` times.

### Config
`DEFAULT_CONFIG` (top of the module) is the source of truth for keys. `config.json` is loaded by `load_config()` as `{**DEFAULT_CONFIG, **loaded}`. The GUI mutates and `save_config()`s the live `config` dict. Tests follow a save/restore pattern: stash `app.config` in `setUp`, restore in `tearDown`.

### HTTP client
The app uses **`curl_cffi.requests`** (imported as `requests`), not stdlib `requests` — it is what does TLS/JA3 impersonation against x.ai and the temp-mail APIs. All network calls in the main module go through the `http_get` / `http_post` wrappers, which is why tests patch `app.http_get`/`app.http_post` rather than `requests`.

### Email providers (`email_provider`)
Five providers. The three temp-mail providers each have a parallel set of functions (`*_get_domains`, `*_create_account`, `*_get_token`, `*_get_messages`, `*_get_message_detail`, `*_get_oai_code`); the two IMAP providers only implement `*_get_email_and_token` + `*_get_oai_code`:
- `duckmail` — original default.
- `yyds` — YYDS temp mail, uses `yyds_api_key` / `yyds_jwt`.
- `cloudflare` — **the documented default**. Targets `dreamhunter2333/cloudflare_temp_email`. Anonymous mode (`cloudflare_auth_mode: "none"`) hits `/api/new_address` with no key; admin mode (`x-admin-auth` + `cloudflare_api_key`) hits `/admin/new_address` with a `name`/`domain`/`enablePrefix` body. Reading mail always uses the per-address JWT returned at creation (`/api/mails`), never the admin key. `cloudflare_is_admin_create_path` + `cloudflare_build_headers` centralize this logic; `cf_mail_debug.py` is a standalone mirror of the same logic for debugging the endpoint in isolation.
- `imap_forward` — one catch-all mailbox (`imap_server`/`imap_email`/`imap_password`, basic-auth `imap.login`) receives mail for random addresses at `forward_domain`. `imap_connect` / `imap_select_inbox` / `imap_get_body` / `imap_message_matches` / `imap_message_timestamp` are the shared IMAP helpers.
- `outlook` — **real Microsoft outlook.com accounts via OAuth, read over Microsoft Graph** (not IMAP). Reads a single combined file (`outlook_accounts_file`), one account per line: `email----password----client_id----refresh_token` (the trailing `M.C531_...`/`MsaArtifacts` token is an MSA refresh token). `outlook_refresh_access_token` POSTs **form-encoded** (`data=`, never `json=`) to `outlook_oauth_token_url` (`consumers` tenant) with `outlook_oauth_scope` (default `https://graph.microsoft.com/Mail.Read offline_access`); `outlook_get_oai_code` then polls **Microsoft Graph** (`GET /me/mailFolders/inbox/messages`, newest first) for the x.ai code. It snapshots a baseline of existing message ids at poll start so only *new* mail is matched (avoids grabbing a stale code); on a 401 it re-refreshes the token. `scripts/test_outlook_mail.py` is a standalone mirror of the same Graph path for debugging one account in isolation. Consumption: `outlook_select_next_account` picks the next not-yet-attempted line into the module global `_outlook_current` (so mail retries reuse the same mailbox and don't burn the account); on success `outlook_commit_current` moves the line to `<outlook_used_dir>/outlook_accounts.used.txt` and deletes it from the source file; on failure `outlook_clear_current` leaves the line in place for the next run. MS may rotate the refresh token — `outlook_persist_rotated_token` rewrites it back to the source/used file immediately. The password field is archive-only; the x.ai account password is still the strong one from `build_profile`.

### Token sinks (after a successful registration)
- **token-only file** (`add_token_to_token_only_file` → `tokens.txt` or `token_only_file`).
- **Grok account JSON dir** (`write_grok_account_json` / `save_grok_account_json_from_cpa` → `grok_account_dir`, default `grok_accounts/`): after CPA mint succeeds on register (GUI+CLI) and after full account assembly on relogin, writes one file per account as `grok-<email>.json` with the same five fields as grok2api (`email`, `access_token`, `refresh_token`, `sso_token`, `proxy_url`). Same atomic write rules as CPA (`mkstemp` + `fsync` + `os.replace`, mode `0600`). Independent of the batch `relogin_export_*.json` aggregate file.
- **CPA cap upload** (`upload_cpa_to_cap_management`): when `cpa_import_grok_url` + `cpa_import_grok_api_key` are set, POSTs raw `xai-<email>.json` to `...?name=<filename>` (CLIProxyAPI auth-files). Injects `cpa_cap_proxy_url` / `cpa_cap_priority` into the file. Never deletes source files.
- **grok2api account-imports** (`upload_account_to_grok2api`): when `grok2api_upload_url` is set, POSTs `{"accounts":[{email,access_token,refresh_token,sso_token,proxy_url}]}`. `grok2api_upload_api_key` is optional — if non-empty, sends `Authorization: Bearer …`; if empty, no auth header (upstream may have disabled auth). `proxy_url` comes from `cpa_cap_proxy_url`. Both uploads can run together via `maybe_upload_exported_account` (registration mint path and relogin after full account assembly). Failures are log-only.

The old grok2api SSO pool (`/tokens/add`, local token file) has been removed — do not confuse it with the new account-imports API.

`_normalize_sso_token` strips a leading `sso=` / `sso-rw=` before token-only writes.

### `cpa_xai/` + `cpa_export.py` — post-registration xAI OIDC mint
`cpa_export.py` (`export_cpa_xai_for_account` in the main module delegates to it) is the hook that turns a fresh account into a CLIProxyAPI credential. It **reuses the registration browser/tab** by default (`cpa_mint_browser_reuse`) rather than launching a standalone one. The `cpa_xai` package:
- `oauth_device.py` — xAI OAuth2 device-code grant (`auth.x.ai`). `poll_device_token` treats transient proxy/TLS errors as retriable so an approved browser consent isn't wasted by a flaky poll.
- `browser_confirm.py` (largest file) — drives the device-code approval clicks in Chromium via DrissionPage. Its module docstring is the canonical record of the proven approval flow and the hard rules (exact-text button matching, dismiss cookie modal before consent, consent Allow must be a real click not `by_js`).
- `schema.py` — builds the auth JSON matching CLIProxyAPI's Go `TokenStorage` struct; `DEFAULT_BASE_URL` is the free-Build proxy `https://cli-chat-proxy.grok.com/v1` (not `api.x.ai`).
- `writer.py` — atomic `0600` write of `xai-<email>.json`.
- `mint.py` — orchestrates: device-auth → write file → optional probe (`probe_models` checks `grok-4.5` is listed; a token without it is treated as failure).

The `cpa_xai` package path is resolved by `_ensure_cpa_xai_on_path`; `api_reverse_tools` / `API_REVERSE_TOOLS` can point at a parent dir containing a different `cpa_xai`. `cpa_xai` uses `from __future__ import annotations` plus `X | None` annotations throughout.

## Conventions

- **`----` (four dashes) is the account-line delimiter**: `email----password----sso` in `accounts_*.txt`, and `cpa_xai/accounts.py` parses the same shape.
- **Log/UI strings are Chinese** (`cli_log`, messagebox, tkinter labels). Match the surrounding language when adding messages.
- **Output files are sensitive and gitignored**: `accounts_*.txt`, `mail_credentials.txt`, `*.log`, `tokens.txt`, `cpa_auths/`, `grok_accounts/`. Never print full SSO tokens in non-`[Debug]` lines.
- `.gitignore` blanket-ignores `*.txt` with an allowlist of `requirements.txt` — be aware new `.txt` reference files won't track unless explicitly forced.
