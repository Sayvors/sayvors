"""Command-line entry point for the Sayvors local E2E suite.

    python e2e                      run every check
    python e2e --mcp                run the MCP checks only
    python e2e --list               list check names
    python e2e --only mcp-oauth-flow,reviews-management
    python e2e --skip inbox-ws-realtime --headed --slow-mo 300
"""
from __future__ import annotations
import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from . import core

from .e2e_surfaces import (
    _check_api_ready,
    _check_web_feature_surfaces,
)
from .e2e_sweep import _check_dashboard_sweep
from .e2e_auth import (
    _check_web_auth_flow,
    _check_web_onboarding_flow,
    _check_auth_lifecycle,
    _check_oauth_callbacks,
)
from .e2e_admin import (
    _check_admin_login_flow,
)
from .e2e_mcp import (
    _check_mcp_oauth_flow,
    _check_mcp_pat_tokens,
    _check_mcp_read_tools,
)
from .e2e_guard import (
    _check_guard_brand_protection,
    _check_guard_changes,
    _check_guard_ui,
)
from .e2e_inbox import (
    _check_inbox_thread_actions,
    _check_inbox_ws_realtime,
)
from .e2e_reports import _check_reports_media
from .e2e_reviews import (
    _check_reviews_management,
    _check_review_requests,
)
from .e2e_backfill import _check_review_backfill_policy
from .e2e_account import (
    _check_account_export,
    _check_account_settings,
)
from .e2e_posts import (
    _check_posts_drafts,
)
from .e2e_ai_visibility import _check_ai_visibility_prompts
from .e2e_assistant import _check_ask_sayvors_chat
from .e2e_rag import (
    _check_databank_upload,
)
from .e2e_settings import _check_settings_tabs
from .e2e_workspace import (
    _check_billing_profile,
    _check_memory_queue,
    _check_notifications,
    _check_profile_settings,
    _check_services_crud,
    _check_tickets_queue,
)
from .e2e_team import (
    _check_team_invite_accept,
    _check_team_members,
    _check_team_roles_and_owner_gate,
    _check_web_forms,
)
from .e2e_isolation import (
    _check_tenant_isolation,
)
from .e2e_validation import (
    _check_validation_contract,
)
from .e2e_tenant import (
    _check_tenant_feature_mutations,
)
from .core import (
    CHECK_HELP,
    FixtureError,
    REPO_ROOT,
    SCRIPT_DIR,
    _AsyncRuntime,
    _cleanup_fixtures,
    _close_run_log,
    _filter_checks,
    _http_get,
    _load_api_environment,
    _log,
    _open_run_log,
    _run_with_progress,
    _seed_fixtures,
    _split_names,
    _start_admin_server,
    _stop_process_tree,
    _wait_for_http,
    _write_results_artifact,
)

SUITE_CHECKS = {
    "surfaces": ["api-readyz", "web-feature-surfaces", "dashboard-sweep"],
    "auth": [
        "web-auth-flow",
        "web-onboarding-flow",
        "auth-lifecycle-flow",
        "oauth-callbacks",
    ],
    "admin": ["admin-console-flow"],
    "mcp": ["mcp-oauth-flow", "mcp-pat-tokens", "mcp-read-tools"],
    "inbox": ["inbox-thread-actions", "inbox-ws-realtime"],
    "reviews": ["reviews-management", "review-requests", "review-backfill-policy"],
    "account": ["account-export", "account-settings"],
    "posts": ["posts-drafts"],
    "rag": ["databank-upload"],
    "settings": ["settings-tabs", "profile-settings"],
    "assistant": ["ask-sayvors-chat"],
    "ai-visibility": ["ai-visibility-prompts"],
    "workspace": [
        "notifications-center",
        "services-crud",
        "tickets-queue",
        "memory-queue",
        "billing-profile",
    ],
    "team": ["team-role-crud", "web-forms", "team-members", "team-invite-accept"],
    "isolation": ["tenant-isolation"],
    "validation": ["validation-contract"],
    "tenant": ["tenant-feature-mutations"],
    "guard": ["guard-changes", "guard-brand-protection", "guard-ui"],
    "reports": ["reports-media"],
}


def main() -> int:
    try:
        sys.stdout.reconfigure(line_buffering=True, errors="replace")
        sys.stderr.reconfigure(line_buffering=True, errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="Local-only Playwright E2E smoke tests")
    parser.add_argument(
        "--web-url",
        default=os.environ.get("E2E_WEB_URL"),
        help="Web URL (default: E2E_WEB_URL, else https://dev-web.sayvors.com "
        "when COOKIE_DOMAIN is shared, else http://localhost:3000)",
    )
    parser.add_argument("--api-url", default=os.environ.get("E2E_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--admin-url", default=os.environ.get("E2E_ADMIN_URL", "http://localhost:3001"))
    parser.add_argument("--headed", action="store_true")
    parser.add_argument(
        "--slow-mo",
        type=int,
        default=int(os.environ.get("E2E_SLOW_MO_MS", "0")),
        metavar="MS",
        help="Delay each Playwright action by MS milliseconds "
        "(use with --headed to watch the browser)",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Also print step-by-step log lines to stdout (full run log is always written)",
    )
    parser.add_argument(
        "--artifacts-dir",
        default=os.environ.get("E2E_ARTIFACTS_DIR", str(SCRIPT_DIR / "artifacts")),
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="Record a Playwright trace per browser context "
        "(open with: playwright show-trace <file>.zip)",
    )
    parser.add_argument(
        "--video",
        action="store_true",
        help="Record browser video per context (WebM files in the artifacts dir)",
    )
    parser.add_argument(
        "--only",
        default="",
        metavar="NAMES",
        help="Comma-separated check names to run (see --list)",
    )
    parser.add_argument(
        "--skip",
        default="",
        metavar="NAMES",
        help="Comma-separated check names to skip (see --list)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List check names and exit",
    )
    flag_names = {area: area.replace("-", "_") for area in SUITE_CHECKS}
    for area in SUITE_CHECKS:
        parser.add_argument(
            f"--{area}",
            dest=flag_names[area],
            action="store_true",
            help=f"Run only the {area} checks (see --list)",
        )
    args = parser.parse_args()
    selected_areas = {
        area for area in SUITE_CHECKS if getattr(args, flag_names[area])
    }
    if selected_areas:
        area_names = ",".join(
            name for area in selected_areas for name in SUITE_CHECKS[area]
        )
        args.only = ",".join(filter(None, [args.only, area_names]))
    if args.list:
        for name, description in CHECK_HELP.items():
            print(f"{name:26} {description}")
        return 0
    artifacts_dir = Path(args.artifacts_dir)
    if not artifacts_dir.is_absolute():
        artifacts_dir = REPO_ROOT / artifacts_dir
    core._VERBOSE = args.verbose
    if args.trace:
        core._TRACE_DIR = artifacts_dir / "traces"
        core._TRACE_DIR.mkdir(parents=True, exist_ok=True)
    if args.video:
        core._VIDEO_DIR = artifacts_dir / "videos"
        core._VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    log_path = _open_run_log(artifacts_dir)

    started_admin = None
    admin_log_file = None
    env = None
    fixtures = None
    cleanup_ok = False
    runtime = None
    runtime_loop = None
    results: list[tuple[str, bool, str]] = []

    try:
        print(f"Run log: {log_path}")
        _log(f"local E2E run started; artifacts={artifacts_dir}")
        # Preflight: API readiness (direct local API).
        env = _load_api_environment()
        if not args.web_url:
            # This repo's local .env uses shared-domain cookies
            # (COOKIE_DOMAIN=.sayvors.com) and the documented dev tunnel
            # dev-web.sayvors.com. With COOKIE_DOMAIN cleared (host-only),
            # http://localhost:3000 works directly.
            args.web_url = (
                "https://dev-web.sayvors.com"
                if env["settings"].COOKIE_DOMAIN
                else "http://localhost:3000"
            )
        print(f"API:   {args.api_url}")
        print(f"Web:   {args.web_url}")
        print(f"Admin: {args.admin_url}")
        print(f"DB fixture environment: {env['settings'].ENVIRONMENT} ({urlsplit(env['settings'].DATABASE_URL).hostname})")
        _log(
            f"config api={args.api_url} web={args.web_url} admin={args.admin_url} "
            f"env={env['settings'].ENVIRONMENT} db_host={urlsplit(env['settings'].DATABASE_URL).hostname}"
        )
        if not _wait_for_http(f"{args.web_url.rstrip('/')}/login", timeout=30):
            raise FixtureError(
                f"Web app is not reachable at {args.web_url}/login. "
                "Start it (or fix E2E_WEB_URL) before running."
            )

        # Dedicated background event loop for DB/Redis helpers so they can run
        # while Playwright's sync API owns its own loop in the main thread.
        runtime_loop = _AsyncRuntime()
        runtime = {"env": env, "run": runtime_loop.run}
        run_id = uuid.uuid4().hex[:10]
        fixtures = runtime["run"](_seed_fixtures(env, run_id))
        print(f"Created temporary user {fixtures['user_email']} and admin {fixtures['admin_username']}")
        _log(
            f"seeded fixtures run_id={run_id} user={fixtures['user_email']} "
            f"admin={fixtures['admin_username']}"
        )

        # Admin dev server: only needed by the admin check. Reuse if already
        # up, otherwise start it temporarily and stop it after the run.
        selected_only = _split_names(args.only)
        selected_skip = _split_names(args.skip)
        runs_admin_check = (
            ("admin-console-flow" in selected_only or not selected_only)
            and "admin-console-flow" not in selected_skip
        )
        if not runs_admin_check:
            _log("admin-console-flow not selected; not starting the admin dev server")
        else:
            admin_ready = False
            try:
                status, _ = _http_get(f"{args.admin_url.rstrip('/')}/login", timeout=3)
                admin_ready = 200 <= status < 500
            except Exception:
                admin_ready = False
            if not admin_ready:
                if os.environ.get("E2E_NO_START_ADMIN") == "1":
                    raise FixtureError(
                        f"Admin app is not reachable at {args.admin_url} and "
                        "E2E_NO_START_ADMIN=1 is set."
                    )
                print("Starting admin dev server (temporary, stopped after run)...")
                started_admin, admin_log_file = _start_admin_server(
                    args.admin_url, artifacts_dir
                )
            else:
                _log(f"reusing existing admin server at {args.admin_url}")

        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=not args.headed, slow_mo=args.slow_mo
            )

            checks = [
                ("api-readyz", lambda: _check_api_ready(args.api_url)),
                (
                    "web-auth-flow",
                    lambda: _check_web_auth_flow(browser, args.web_url, fixtures, artifacts_dir),
                ),
                (
                    "web-feature-surfaces",
                    lambda: _check_web_feature_surfaces(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "dashboard-sweep",
                    lambda: _check_dashboard_sweep(
                        browser,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "web-onboarding-flow",
                    lambda: _check_web_onboarding_flow(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "auth-lifecycle-flow",
                    lambda: _check_auth_lifecycle(
                        browser, args.web_url, runtime, fixtures, artifacts_dir
                    ),
                ),
                (
                    "tenant-feature-mutations",
                    lambda: _check_tenant_feature_mutations(
                        browser, args.web_url, runtime, fixtures, artifacts_dir
                    ),
                ),
                (
                    "mcp-oauth-flow",
                    lambda: _check_mcp_oauth_flow(
                        browser,
                        args.api_url,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "mcp-pat-tokens",
                    lambda: _check_mcp_pat_tokens(
                        browser,
                        args.api_url,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "mcp-read-tools",
                    lambda: _check_mcp_read_tools(
                        browser,
                        args.api_url,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "inbox-thread-actions",
                    lambda: _check_inbox_thread_actions(
                        browser,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "reviews-management",
                    lambda: _check_reviews_management(
                        browser,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "review-requests",
                    lambda: _check_review_requests(
                        browser,
                        args.api_url,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "review-backfill-policy",
                    lambda: _check_review_backfill_policy(
                        browser,
                        args.api_url,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "account-export",
                    lambda: _check_account_export(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "account-settings",
                    lambda: _check_account_settings(
                        browser,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "posts-drafts",
                    lambda: _check_posts_drafts(
                        browser,
                        args.api_url,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "databank-upload",
                    lambda: _check_databank_upload(
                        browser,
                        args.api_url,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "team-role-crud",
                    lambda: _check_team_roles_and_owner_gate(
                        browser,
                        args.api_url,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "inbox-ws-realtime",
                    lambda: _check_inbox_ws_realtime(
                        browser,
                        args.api_url,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "tenant-isolation",
                    lambda: _check_tenant_isolation(
                        browser,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "validation-contract",
                    lambda: _check_validation_contract(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "web-forms",
                    lambda: _check_web_forms(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "team-members",
                    lambda: _check_team_members(
                        browser,
                        args.api_url,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "team-invite-accept",
                    lambda: _check_team_invite_accept(
                        browser,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "guard-changes",
                    lambda: _check_guard_changes(
                        browser,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "guard-brand-protection",
                    lambda: _check_guard_brand_protection(
                        browser,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "guard-ui",
                    lambda: _check_guard_ui(
                        browser,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "reports-media",
                    lambda: _check_reports_media(
                        browser,
                        args.api_url,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "settings-tabs",
                    lambda: _check_settings_tabs(
                        browser,
                        args.api_url,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "ask-sayvors-chat",
                    lambda: _check_ask_sayvors_chat(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "ai-visibility-prompts",
                    lambda: _check_ai_visibility_prompts(
                        browser,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "notifications-center",
                    lambda: _check_notifications(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "services-crud",
                    lambda: _check_services_crud(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "tickets-queue",
                    lambda: _check_tickets_queue(
                        browser,
                        args.api_url,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "memory-queue",
                    lambda: _check_memory_queue(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "billing-profile",
                    lambda: _check_billing_profile(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "profile-settings",
                    lambda: _check_profile_settings(
                        browser,
                        args.api_url,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "oauth-callbacks",
                    lambda: _check_oauth_callbacks(
                        browser, args.api_url, artifacts_dir
                    ),
                ),
                (
                    "admin-console-flow",
                    lambda: _check_admin_login_flow(browser, args.admin_url, fixtures, artifacts_dir),
                ),
            ]
            checks = _filter_checks(checks, args.only, args.skip)
            for name, fn in checks:
                started = time.time()
                core._CURRENT_CHECK = name
                _log(f"START {name}")
                try:
                    _run_with_progress(name, fn)
                    elapsed = time.time() - started
                    results.append((name, True, f"{elapsed:.1f}s"))
                    print(f"[PASS] {name} ({elapsed:.1f}s)")
                    _log(f"PASS {name} ({elapsed:.1f}s)")
                except Exception as exc:  # noqa: BLE001 - report every check result
                    elapsed = time.time() - started
                    results.append((name, False, f"{elapsed:.1f}s: {exc}"))
                    print(f"[FAIL] {name} ({elapsed:.1f}s): {exc}")
                    _log(
                        f"FAIL {name} ({elapsed:.1f}s): {exc}\n"
                        + traceback.format_exc()
                    )
            browser.close()

        cleanup_ok = True
    except Exception as exc:  # noqa: BLE001
        print(f"[ERROR] {exc}", file=sys.stderr)
        _log(f"ERROR setup: {exc}\n" + traceback.format_exc())
        results.append(("setup", False, str(exc)))
    finally:
        if env is not None and fixtures is not None:
            try:
                assert runtime is not None and runtime_loop is not None
                runtime_loop.run(_cleanup_fixtures(env, fixtures))
                runtime_loop.run(env["engine"].dispose())
                print("Removed temporary E2E fixtures.")
                _log("removed temporary DB/Redis fixtures and disposed engine")
                cleanup_ok = True
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] Fixture cleanup failed: {exc}", file=sys.stderr)
                _log(f"fixture cleanup failed: {exc}\n" + traceback.format_exc())
        if runtime_loop is not None:
            try:
                runtime_loop.stop()
            except Exception:
                pass
        if env is not None:
            try:
                os.chdir(env["original_cwd"])
            except Exception:
                pass
        if started_admin is not None:
            _stop_process_tree(started_admin)
            print("Stopped temporary admin dev server.")
            _log("stopped temporary admin dev server")
        if admin_log_file is not None:
            try:
                admin_log_file.close()
            except Exception:
                pass

    failed = [name for name, ok, _ in results if not ok]
    print("\nSummary:")
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}: {detail}")
    if not cleanup_ok:
        print("Note: fixture cleanup did not complete cleanly.")
    _log(
        "summary: "
        + ", ".join(f"{'PASS' if ok else 'FAIL'} {name} ({detail})" for name, ok, detail in results)
    )
    try:
        results_path = _write_results_artifact(results, log_path)
        print(f"Results: {results_path}")
    except Exception as exc:  # noqa: BLE001 - the log is the primary artifact
        print(f"[WARN] Could not write results artifact: {exc}", file=sys.stderr)
    _close_run_log()
    print(f"Log:   {log_path}")
    return 1 if failed else 0

