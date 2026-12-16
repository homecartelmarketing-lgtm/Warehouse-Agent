#!/usr/bin/env python3
"""
Warehouse Agent Local Operations Dashboard Server (loopback-only: 127.0.0.1:8787).

Zero external dependencies (Python stdlib ThreadingHTTPServer).
Reads live Hermes cron schedules (jobs.json + ticker_heartbeat), Chrome CDP :9225,
proxy bridge status (masked), suppliers_shortlist.csv, learned_playbook.md,
warehouse_state.json, and warehouse_live.log.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import datetime
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import alibaba_agent
import warehouse_jobs
import warehouse_paths
import warehouse_proxy
import warehouse_quotes
import warehouse_safety
import warehouse_specs
import warehouse_state
import warehouse_telegram

BASE_DIR = warehouse_paths.get_app_dir()
UI_DIR = warehouse_paths.get_bundle_dir() / 'ui'
DEFAULT_HOST = '127.0.0.1'
DEFAULT_PORT = 8787
DEFAULT_DAILY_CAP = 15

JOB_META: dict[str, tuple[str, str]] = {
    'warehouse-autopilot': (
        'Autopilot Dispatch',
        'Tops up verified factories & sends personalized drawing RFQs (configurable daily cap)',
    ),
    'warehouse-inbox-watch': (
        'Inbox Auto-Reply',
        'Checks Alibaba Message Center, extracts $/ton quotes & answers Q&A',
    ),
    'warehouse-health-watchdog': (
        'Health Watchdog',
        'Checks Chrome :9225 status, cooldown locks & pipeline totals',
    ),
    'warehouse-harness2-optimize': (
        'Harness² Optimizer',
        'Offline prompt optimization (WSL + Qwen prober + Antigravity coach)',
    ),
    'warehouse-daily-learning': (
        'Hermes Daily Digest',
        'Summarizes daily sourcing progress & quotes into data/daily_digests/',
    ),
    'warehouse-harvest': (
        'Legacy Harvest',
        'Paused — superseded by Autopilot Dispatch',
    ),
    'warehouse-rfq-send': (
        'Legacy RFQ Batch',
        'Paused — superseded by Autopilot Dispatch',
    ),
}

ALLOWED_HOSTS = {'127.0.0.1', 'localhost'}


def default_hermes_profile_dir() -> Path:
    local_app = os.environ.get('LOCALAPPDATA') or str(Path.home())
    return Path(local_app) / 'hermes' / 'profiles' / 'warehouse-agent'


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    s = re.sub(r'[^0-9.\-]', '', str(val).strip())
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _grade_quote(row: dict[str, str]) -> str:
    status = (row.get('Outreach_Status') or '').strip()
    if status == 'Quoted (Ref Only)' or str(row.get('Rank') or '').strip() == '0':
        return 'benchmark'
    all_in = _safe_float(row.get('All_In_USD_per_Ton'))
    q355b = _safe_float(row.get('Q355B_USD_per_Ton'))
    if all_in is not None:
        if all_in <= 900:
            return 'green'
        if all_in <= 950:
            return 'yellow'
        return 'red'
    if q355b is not None:
        if q355b <= 820:
            return 'green'
        if q355b <= 860:
            return 'yellow'
        return 'red'
    return 'none'


def _read_json_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _read_log_tail(log_path: Path, max_lines: int = 80) -> list[str]:
    if not log_path.exists():
        return []
    try:
        lines = log_path.read_text(encoding='utf-8', errors='replace').splitlines()
        return lines[-max_lines:]
    except Exception:
        return []


def _parse_playbook_sections(playbook_path: Path) -> dict[str, Any]:
    if not playbook_path.exists():
        return {'approved_count': 0, 'pending_rules': []}
    try:
        text = playbook_path.read_text(encoding='utf-8', errors='replace')
    except Exception:
        return {'approved_count': 0, 'pending_rules': []}

    approved_count = 0
    pending_rules: list[str] = []
    section = ''
    for raw in text.splitlines():
        line = raw.strip()
        low = line.lower()
        if low.startswith('### approved rules'):
            section = 'approved'
            continue
        if low.startswith('### pending human review'):
            section = 'pending'
            continue
        if line.startswith('##'):
            section = ''
            continue
        if not line.startswith('- '):
            continue
        item = line[2:].strip()
        if not item or item.startswith('(') or 'no pending' in item.lower():
            continue
        if section == 'approved':
            approved_count += 1
        elif section == 'pending':
            pending_rules.append(item)
    return {'approved_count': approved_count, 'pending_rules': pending_rules}


def _read_hermes_schedule(profile_dir: Path, base_dir: Path | None = None) -> dict[str, Any]:
    cron_dir = profile_dir / 'cron'
    jobs_path = cron_dir / 'jobs.json'
    hb_path = cron_dir / 'ticker_heartbeat'

    ticker_heartbeat = ''
    ticker_alive = False
    if hb_path.exists():
        try:
            ticker_heartbeat = hb_path.read_text(encoding='utf-8', errors='replace').strip()
            age_s = time.time() - hb_path.stat().st_mtime
            ticker_alive = age_s <= 180.0
        except Exception:
            ticker_alive = False

    scheduler_kind = 'hermes'
    raw = _read_json_file(jobs_path)
    raw_jobs = raw.get('jobs') if isinstance(raw.get('jobs'), list) else []

    # Prefer freshly-ticking built-in scheduler (e.g. standalone WarehouseAgent.exe)
    # or fall back to it whenever Hermes ticker is not active.
    root = Path(base_dir) if base_dir else BASE_DIR
    builtin_path = root / 'data' / 'scheduler_jobs.json'
    if builtin_path.exists():
        braw = _read_json_file(builtin_path)
        bjobs = braw.get('jobs') if isinstance(braw.get('jobs'), list) else []
        try:
            builtin_alive = (time.time() - builtin_path.stat().st_mtime) <= 180.0
        except OSError:
            builtin_alive = False
        if bjobs and (builtin_alive or not ticker_alive):
            scheduler_kind = 'built-in'
            raw_jobs = bjobs
            ticker_heartbeat = str(braw.get('ticker_heartbeat') or '')
            ticker_alive = builtin_alive

    jobs: list[dict[str, Any]] = []
    for item in raw_jobs:
        if not isinstance(item, dict):
            continue
        name = str(item.get('name') or item.get('id') or 'unnamed')
        label, desc = JOB_META.get(name, (name, ''))
        sched = item.get('schedule_display') or ''
        if not sched and isinstance(item.get('schedule'), dict):
            sched = str(item['schedule'].get('display') or item['schedule'].get('expr') or '')
        jobs.append({
            'id': str(item.get('id') or ''),
            'name': name,
            'label': label,
            'description': desc,
            'schedule': str(sched),
            'state': str(item.get('state') or ('active' if item.get('enabled') else 'paused')),
            'enabled': bool(item.get('enabled', False)),
            'next_run_at': item.get('next_run_at'),
            'last_run_at': item.get('last_run_at'),
            'last_status': item.get('last_status'),
            'last_error': item.get('last_error'),
            'failure_streak': int(item.get('failure_streak') or 0),
            'no_agent': bool(item.get('no_agent', False)),
        })

    # Active jobs sorted by soonest next_run_at first, paused jobs at bottom
    jobs.sort(key=lambda j: (0 if j['enabled'] else 1, str(j.get('next_run_at') or '9999')))
    return {
        'scheduler_kind': scheduler_kind,
        'jobs_file_found': bool(jobs),
        'ticker_alive': ticker_alive,
        'ticker_heartbeat': ticker_heartbeat,
        'jobs': jobs,
    }


def _probe_chrome(cdp_port: int) -> dict[str, Any]:
    try:
        ver = alibaba_agent.cdp_get_json(cdp_port, '/json/version', timeout=0.8)
        tabs = alibaba_agent.cdp_get_json(cdp_port, '/json/list', timeout=0.8)
        pages = [t for t in tabs if t.get('type') == 'page']
        tab_list = [
            {'title': str(t.get('title') or '')[:80], 'url': str(t.get('url') or '')}
            for t in pages[:6]
        ]
        login_required = any(alibaba_agent.is_login_url(t['url']) for t in tab_list)
        restricted = any(warehouse_safety.is_account_restricted_url(t['url']) for t in tab_list)
        active_url = tab_list[0]['url'] if tab_list else ''
        return {
            'online': True,
            'port': cdp_port,
            'browser': str(ver.get('Browser') or 'Chrome'),
            'tab_count': len(pages),
            'tabs': tab_list,
            'active_url': active_url,
            'login_required': login_required,
            'restricted': restricted,
        }
    except Exception:
        return {
            'online': False,
            'port': cdp_port,
            'browser': '',
            'tab_count': 0,
            'tabs': [],
            'active_url': '',
            'login_required': False,
            'restricted': False,
        }


def _probe_proxy(base_dir: Path) -> dict[str, Any]:
    raw = warehouse_proxy.resolve_proxy_url(base_dir=base_dir)
    if not raw:
        return {
            'mode': 'direct',
            'bridge_online': False,
            'bridge_port': warehouse_proxy.resolve_bridge_port(base_dir=base_dir),
            'upstream_masked': '',
        }
    try:
        cfg = warehouse_proxy.parse_proxy_url(raw)
        bport = warehouse_proxy.resolve_bridge_port(base_dir=base_dir)
        up = warehouse_proxy.is_bridge_listening(bport, timeout=0.35)
        return {
            'mode': 'proxy',
            'bridge_online': up,
            'bridge_port': bport,
            'upstream_masked': cfg.masked_display() if cfg else '',
        }
    except Exception as exc:
        return {
            'mode': 'error',
            'bridge_online': False,
            'bridge_port': warehouse_proxy.DEFAULT_BRIDGE_PORT,
            'upstream_masked': str(exc),
        }


class ActionRunner:
    """Runs one whitelisted Warehouse Agent subprocess at a time for the local UI."""

    def __init__(self, base_dir: Path):
        self.base_dir = Path(base_dir)
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {
            'running': False,
            'action': '',
            'label': '',
            'started_at': '',
            'finished_at': '',
            'exit_code': None,
            'output_lines': [],
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self._state,
                'output_lines': list(self._state['output_lines'][-40:]),
            }

    def _python_exe(self) -> str:
        venv_py = self.base_dir / '.venv' / 'Scripts' / 'python.exe'
        if venv_py.exists():
            return str(venv_py)
        return sys.executable

    def build_command(self, action: str) -> tuple[str, list[str]]:
        specs = warehouse_specs.load_specs(self.base_dir)
        cap = str(specs.get('daily_cap') or DEFAULT_DAILY_CAP)
        delay = str(specs.get('delay_seconds') or 30)
        mapping: dict[str, tuple[str, list[str]]] = {
            'launch': ('Launch Chrome :9225', warehouse_paths.build_subcommand('agent', 'launch', base_dir=self.base_dir)),
            'check-login': ('Check Alibaba Login', warehouse_paths.build_subcommand('agent', 'check-login', base_dir=self.base_dir)),
            'dry-drive': ('Dry-Run Autopilot (No Send)', warehouse_paths.build_subcommand('jobs', 'drive', '--no-harvest', base_dir=self.base_dir)),
            'inbox-dry': ('Check Inbox (Dry-Run)', warehouse_paths.build_subcommand('agent', 'inbox', '--limit', '15', base_dir=self.base_dir)),
            'inbox-live': (
                'Check & Reply Inbox (LIVE)',
                warehouse_paths.build_subcommand('jobs', 'watch', '--limit', '15', '--max-replies', '6', '--backend', 'qwen', '--send', base_dir=self.base_dir),
            ),
            'drive-live-1': (
                'Send 1 Live RFQ',
                warehouse_paths.build_subcommand('jobs', 'drive', '--send', '--no-harvest', '--batch', '1', '--daily-cap', cap, '--delay', delay, base_dir=self.base_dir),
            ),
            'followup-live': (
                'Send 72h Follow-Up Nudges (up to 3)',
                warehouse_paths.build_subcommand('jobs', 'followup', '--send', '--limit', '3', base_dir=self.base_dir),
            ),
        }
        if action not in mapping:
            raise ValueError(f'Unknown action: {action}')
        return mapping[action]

    def start(self, action: str) -> tuple[bool, str]:
        label, cmd = self.build_command(action)
        with self._lock:
            if self._state['running']:
                return False, f'Another action is already running: {self._state["label"]}'
            self._state = {
                'running': True,
                'action': action,
                'label': label,
                'started_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'finished_at': '',
                'exit_code': None,
                'output_lines': [f'Starting {label}...'],
            }

        def _worker():
            exit_code = -1
            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(self.base_dir),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                )
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    line = raw_line.rstrip('\r\n')
                    with self._lock:
                        self._state['output_lines'].append(line)
                        if len(self._state['output_lines']) > 120:
                            self._state['output_lines'] = self._state['output_lines'][-120:]
                exit_code = proc.wait()
            except Exception as exc:
                with self._lock:
                    self._state['output_lines'].append(f'[ERROR] {exc}')
                exit_code = 1
            finally:
                with self._lock:
                    self._state['running'] = False
                    self._state['exit_code'] = exit_code
                    self._state['finished_at'] = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        return True, f'Started {label}'


def collect_dashboard_state(
    base_dir: Path | None = None,
    hermes_profile_dir: Path | None = None,
    cdp_port: int = alibaba_agent.DEFAULT_PORT,
    runner: ActionRunner | None = None,
) -> dict[str, Any]:
    root = Path(base_dir) if base_dir else BASE_DIR
    profile_dir = Path(hermes_profile_dir) if hermes_profile_dir else default_hermes_profile_dir()
    data_dir = root / 'data'

    csv_path = root / 'suppliers_shortlist.csv'
    rows = alibaba_agent.load_csv(csv_path)
    counts: dict[str, int] = {
        'total': len(rows),
        'quoted': 0,
        'sent': 0,
        'pending': 0,
        'skipped': 0,
        'benchmark': 0,
    }
    normalized_rows: list[dict[str, Any]] = []
    sent_companies: list[str] = []
    for r in rows:
        st = (r.get('Outreach_Status') or '').strip()
        if st in ('Sent', 'Sent (Verify)', 'Quoted', 'Replied - Clarifying'):
            sent_companies.append(str(r.get('Company_Name') or ''))

    pending_candidates: list[tuple[int, int, int, dict[str, str]]] = []
    for idx_r, r in enumerate(rows):
        st = (r.get('Outreach_Status') or 'Unknown').strip()
        rank = str(r.get('Rank') or '').strip()
        company = str(r.get('Company_Name') or '').strip()
        fit_score, _ = warehouse_safety.score_factory(r)
        if st == 'Quoted (Ref Only)' or rank == '0':
            counts['benchmark'] += 1
            bucket = 'benchmark'
        elif st.startswith('Quoted') or st.startswith('Replied'):
            counts['quoted'] += 1
            bucket = 'quoted'
        elif st in ('Sent', 'Sent (Verify)'):
            counts['sent'] += 1
            bucket = 'sent'
        elif st == 'Pending':
            counts['pending'] += 1
            bucket = 'pending'
            is_dup = any(warehouse_safety.is_duplicate_company(company, existing) for existing in sent_companies)
            if not is_dup:
                tier_pri = 0 if str(r.get('Tier') or '').strip().lower() == 'tier 1' else 1
                pending_candidates.append((tier_pri, -fit_score, idx_r, {'rank': rank, 'company': company, 'tier': str(r.get('Tier') or ''), 'fit_score': fit_score}))
        else:
            counts['skipped'] += 1
            bucket = 'skipped'

        normalized_rows.append({
            'rank': rank,
            'tier': str(r.get('Tier') or '').strip(),
            'fit_score': fit_score,
            'company': company,
            'location': str(r.get('Location') or '').strip(),
            'port': str(r.get('Nearest_FOB_Port') or '').strip(),
            'audit': str(r.get('Verified_Audit') or '').strip(),
            'area_m2': str(r.get('Factory_Area_m2') or '').strip(),
            'status': st,
            'bucket': bucket,
            'date_sent': str(r.get('Date_Sent') or '').strip(),
            'q355b_usd_t': str(r.get('Q355B_USD_per_Ton') or '').strip(),
            'total_tons': str(r.get('Total_Steel_Tons') or '').strip(),
            'base_fob_usd': str(r.get('Base_Steel_FOB_USD') or '').strip(),
            'all_in_usd_t': str(r.get('All_In_USD_per_Ton') or '').strip(),
            'mezz_a_usd': str(r.get('Mezzanine_OptA_USD') or '').strip(),
            'mezz_b_usd': str(r.get('Mezzanine_OptB_USD') or '').strip(),
            'containers_40hq': str(r.get('Containers_40HQ') or '').strip(),
            'lead_days': str(r.get('Lead_Time_Days') or '').strip(),
            'notes': str(r.get('Notes') or '').strip(),
            'profile_url': str(r.get('Profile_URL') or '').strip(),
            'grade': _grade_quote(r),
        })

    pending_candidates.sort(key=lambda t: (t[0], t[1], t[2]))
    next_pending = pending_candidates[0][3] if pending_candidates else None

    specs = warehouse_specs.load_specs(root)
    daily_cap = int(specs.get('daily_cap') or DEFAULT_DAILY_CAP)
    today_str = datetime.date.today().isoformat()
    sent_today = warehouse_jobs.count_sent_on_day(rows, today_str)

    state_path = data_dir / 'warehouse_state.json'
    wstate = warehouse_state.load_state(state_path)
    cooldown_active, cooldown_msg = warehouse_state.is_cooldown_active(wstate)
    pause_reason = str(wstate.get('pause_reason') or '')
    kill_switch = (data_dir / 'PAUSE_AUTOMATION').exists()
    is_restricted = cooldown_active and pause_reason == 'alibaba_account_restricted'

    needs_human = wstate.get('needs_human') if isinstance(wstate.get('needs_human'), list) else []
    transcripts = wstate.get('transcripts') if isinstance(wstate.get('transcripts'), list) else []
    playbook_info = _parse_playbook_sections(root / 'docs' / 'learned_playbook.md')
    followup_list = warehouse_jobs.find_followup_candidates(
        rows, wstate, min_days=int(specs.get('followup_after_days') or 3)
    )

    chrome = _probe_chrome(cdp_port)
    proxy = _probe_proxy(root)
    schedule = _read_hermes_schedule(profile_dir, base_dir=root)
    drive_status = _read_json_file(data_dir / 'drive_status.json')
    watchdog_status = _read_json_file(data_dir / 'watchdog_status.json')
    logs = _read_log_tail(data_dir / 'warehouse_live.log', max_lines=80)
    scorecard = warehouse_quotes.build_scorecard_rows(rows, specs)

    return {
        'server_time': datetime.datetime.now().astimezone().isoformat(timespec='seconds'),
        'project_dir': str(root),
        'profile_dir': str(alibaba_agent.resolve_profile_dir()),
        'chrome': chrome,
        'proxy': proxy,
        'telegram': {
            'configured': warehouse_telegram.is_configured(root),
        },
        'specs': specs,
        'pause': {
            'kill_switch': kill_switch,
            'cooldown_active': cooldown_active,
            'cooldown_message': cooldown_msg,
            'pause_reason': pause_reason,
            'pause_until': float(wstate.get('pause_until') or 0.0),
            'is_account_restricted': is_restricted,
            'live_sends_blocked': kill_switch or cooldown_active or chrome['restricted'],
        },
        'quota': {
            'today': today_str,
            'sent_today': sent_today,
            'daily_cap': daily_cap,
            'remaining': max(0, daily_cap - sent_today),
            'batch_max': int(specs.get('batch_size') or 3),
            'delay_seconds': int(specs.get('delay_seconds') or 30),
        },
        'followup': {
            'eligible_count': len(followup_list),
            'after_days': int(specs.get('followup_after_days') or 3),
            'candidates': [{'rank': r.get('Rank', ''), 'company': r.get('Company_Name', ''), 'date_sent': r.get('Date_Sent', '')} for r in followup_list[:10]],
        },
        'schedule': schedule,
        'pipeline': {
            'counts': counts,
            'next_pending': next_pending,
            'rows': normalized_rows,
        },
        'scorecard': scorecard,
        'attention': {
            'needs_human': needs_human[-20:],
            'needs_human_count': len(needs_human),
            'transcripts_count': len(transcripts),
            'playbook_approved_count': playbook_info['approved_count'],
            'playbook_pending_rules': playbook_info['pending_rules'],
        },
        'drive_last': drive_status,
        'watchdog_last': watchdog_status,
        'logs': logs,
        'manual_job': runner.snapshot() if runner else {'running': False, 'output_lines': []},
    }


def _is_local_request(headers) -> bool:
    host = (headers.get('Host') or '').split(':', 1)[0].strip().lower()
    if host and host not in ALLOWED_HOSTS:
        return False
    origin = (headers.get('Origin') or '').strip()
    if origin:
        parsed = urllib.parse.urlsplit(origin)
        if (parsed.hostname or '').lower() not in ALLOWED_HOSTS:
            return False
    return True


def make_handler(
    base_dir: Path = BASE_DIR,
    hermes_profile_dir: Path | None = None,
    cdp_port: int = alibaba_agent.DEFAULT_PORT,
    runner: ActionRunner | None = None,
):
    root = Path(base_dir)
    ui_root = (root / 'ui').resolve() if (root / 'ui').exists() else UI_DIR.resolve()
    action_runner = runner or ActionRunner(root)

    class DashboardHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_static(self, rel_path: str) -> None:
            clean = rel_path.lstrip('/') or 'index.html'
            target = (ui_root / clean).resolve()
            if ui_root not in target.parents and target != ui_root:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            if not target.exists() or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header('Content-Type', f'{mime or "application/octet-stream"}; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self, max_bytes: int = 20 * 1024 * 1024) -> dict[str, Any]:
            length = int(self.headers.get('Content-Length') or 0)
            if length <= 0 or length > max_bytes:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode('utf-8'))
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            if path == '/api/state':
                state = collect_dashboard_state(
                    base_dir=root,
                    hermes_profile_dir=hermes_profile_dir,
                    cdp_port=cdp_port,
                    runner=action_runner,
                )
                self._send_json(HTTPStatus.OK, state)
                return
            if path == '/api/export/quotes.xlsx':
                rows = alibaba_agent.load_csv(root / 'suppliers_shortlist.csv')
                specs = warehouse_specs.load_specs(root)
                blob = warehouse_quotes.export_comparison_xlsx(rows, specs)
                self.send_response(HTTPStatus.OK)
                self.send_header('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
                self.send_header('Content-Disposition', 'attachment; filename="warehouse_quotes_comparison.xlsx"')
                self.send_header('Content-Length', str(len(blob)))
                self.end_headers()
                self.wfile.write(blob)
                return
            if path in ('/', '/index.html', '/styles.css', '/app.js'):
                self._send_static(path)
                return
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            if not _is_local_request(self.headers):
                self._send_json(HTTPStatus.FORBIDDEN, {'ok': False, 'error': 'Localhost origin required'})
                return

            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            body = self._read_json_body()
            data_dir = root / 'data'
            pause_file = data_dir / 'PAUSE_AUTOMATION'
            state_path = data_dir / 'warehouse_state.json'

            if path == '/api/action/pause':
                data_dir.mkdir(parents=True, exist_ok=True)
                pause_file.write_text('paused via dashboard\n', encoding='utf-8')
                self._send_json(HTTPStatus.OK, {'ok': True, 'message': 'Kill switch enabled (PAUSE_AUTOMATION created).'})
                return

            if path == '/api/action/resume':
                if pause_file.exists():
                    pause_file.unlink()
                wstate = warehouse_state.load_state(state_path)
                cd_active, cd_msg = warehouse_state.is_cooldown_active(wstate)
                if cd_active and wstate.get('pause_reason') == 'alibaba_account_restricted':
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            'ok': True,
                            'warning': True,
                            'message': f'Kill switch removed, but 24h account restriction lock remains active ({cd_msg}).',
                        },
                    )
                    return
                self._send_json(HTTPStatus.OK, {'ok': True, 'message': 'Live automation resumed.'})
                return

            if path == '/api/action/clear-cooldown':
                force = bool(body.get('force', False))
                wstate = warehouse_state.load_state(state_path)
                ok, msg = warehouse_state.clear_cooldown_safe(wstate, force=force)
                if ok:
                    warehouse_state.save_state(wstate, state_path)
                    self._send_json(HTTPStatus.OK, {'ok': True, 'message': msg})
                else:
                    self._send_json(HTTPStatus.CONFLICT, {'ok': False, 'message': msg})
                return

            if path == '/api/action/run':
                action = str(body.get('action') or '').strip()
                try:
                    action_runner.build_command(action)
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': f'Unsupported action: {action}'})
                    return

                # Enforce safety locks on live-send actions at the API boundary too
                if action in ('drive-live-1', 'inbox-live', 'followup-live'):
                    if pause_file.exists():
                        self._send_json(HTTPStatus.CONFLICT, {'ok': False, 'error': 'Kill switch PAUSE_AUTOMATION is active.'})
                        return
                    wstate = warehouse_state.load_state(state_path)
                    cd_active, cd_msg = warehouse_state.is_cooldown_active(wstate)
                    if cd_active:
                        self._send_json(HTTPStatus.CONFLICT, {'ok': False, 'error': f'Cooldown active: {cd_msg}'})
                        return
                    if action in ('drive-live-1', 'followup-live'):
                        specs = warehouse_specs.load_specs(root)
                        cap = int(specs.get('daily_cap') or DEFAULT_DAILY_CAP)
                        rows = alibaba_agent.load_csv(root / 'suppliers_shortlist.csv')
                        sent_today = warehouse_jobs.count_sent_on_day(rows, datetime.date.today().isoformat())
                        if sent_today >= cap:
                            self._send_json(
                                HTTPStatus.CONFLICT,
                                {'ok': False, 'error': f'Daily cap reached ({sent_today}/{cap}).'},
                            )
                            return

                started, msg = action_runner.start(action)
                code = HTTPStatus.ACCEPTED if started else HTTPStatus.CONFLICT
                self._send_json(code, {'ok': started, 'message': msg})
                return

            if path == '/api/specs':
                try:
                    updated = warehouse_specs.save_specs(body, base_dir=root, sync_template=True)
                    self._send_json(HTTPStatus.OK, {'ok': True, 'message': 'Project specs & daily cap saved (rfq_template.txt synced).', 'specs': updated})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': str(exc)})
                return

            if path == '/api/upload/drawing':
                filename = Path(str(body.get('filename') or '')).name
                b64 = str(body.get('content_base64') or '')
                ok, err = warehouse_specs.validate_drawing_filename(filename)
                if not ok:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': err})
                    return
                try:
                    raw_bytes = base64.b64decode(b64, validate=True)
                    if not raw_bytes or len(raw_bytes) > 15 * 1024 * 1024:
                        raise ValueError('Drawing file must be non-empty and <= 15 MB.')
                    safe_name = re.sub(r'[^A-Za-z0-9._\-]', '_', filename)
                    dest = root / 'assets' / safe_name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(raw_bytes)
                    updated = warehouse_specs.save_specs({'drawing_file': f'assets/{safe_name}'}, base_dir=root, sync_template=False)
                    self._send_json(HTTPStatus.OK, {'ok': True, 'message': f'Uploaded active drawing: assets/{safe_name}', 'specs': updated})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': str(exc)})
                return

            if path == '/api/quote/parse':
                company = str(body.get('company') or '').strip()
                filename = Path(str(body.get('filename') or '')).name
                b64 = str(body.get('content_base64') or '')
                ext = Path(filename).suffix.lower()
                if ext not in ('.pdf', '.xlsx', '.xlsm', '.csv', '.txt'):
                    self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': 'Upload a .pdf, .xlsx, .csv, or .txt supplier quote.'})
                    return
                if not company:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': 'Select the supplier company for this quote.'})
                    return
                try:
                    raw_bytes = base64.b64decode(b64, validate=True)
                    safe_co = re.sub(r'[^A-Za-z0-9._\-]', '_', company)[:48] or 'supplier'
                    safe_fn = re.sub(r'[^A-Za-z0-9._\-]', '_', filename)
                    dest = data_dir / 'quotes' / safe_co / safe_fn
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(raw_bytes)
                    specs = warehouse_specs.load_specs(root)
                    parsed_q = warehouse_quotes.parse_quote_file(dest, company=company, specs=specs, use_llm=bool(body.get('use_llm', True)))
                    csv_path = root / 'suppliers_shortlist.csv'
                    rows = alibaba_agent.load_csv(csv_path)
                    merged_ok = False
                    for r in rows:
                        if (r.get('Company_Name') or '').strip().lower() == company.lower():
                            if parsed_q['fields']:
                                alibaba_agent.merge_quote_into_row(r, parsed_q['fields'])
                            if parsed_q['red_flags']:
                                prev = (r.get('Notes') or '').strip()
                                flag_note = 'Flags: ' + '; '.join(parsed_q['red_flags'])
                                r['Notes'] = f'{prev} | {flag_note}' if prev else flag_note
                            merged_ok = True
                            break
                    if merged_ok:
                        alibaba_agent.save_csv(csv_path, rows)
                    self._send_json(HTTPStatus.OK, {
                        'ok': True,
                        'message': f'Parsed {safe_fn} for {company} ({len(parsed_q["fields"])} fields extracted, {len(parsed_q["red_flags"])} flags).',
                        'parsed': parsed_q,
                        'csv_updated': merged_ok,
                    })
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': str(exc)})
                return

            if path == '/api/action/switch-account':
                try:
                    data_dir.mkdir(parents=True, exist_ok=True)
                    pause_file.write_text('paused for account switch\n', encoding='utf-8')
                    # Close ONLY dedicated Alibaba Chrome :9225 (never personal Chrome or Freight :9223)
                    if sys.platform == 'win32':
                        subprocess.run(
                            [
                                'powershell', '-NoProfile', '-Command',
                                "$p = Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | Where-Object { $_.CommandLine -match '--remote-debugging-port=9225' }; foreach ($x in $p) { Stop-Process -Id $x.ProcessId -Force -ErrorAction SilentlyContinue }",
                            ],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=8,
                        )
                    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
                    local_app = os.environ.get('LOCALAPPDATA') or str(Path.home())
                    new_profile = Path(local_app) / 'hermes' / 'cache' / f'chrome-alibaba-acct-{stamp}'
                    new_profile.mkdir(parents=True, exist_ok=True)

                    # Update ALIBABA_CHROME_PROFILE inside local .env cleanly
                    env_file = root / '.env'
                    lines = env_file.read_text(encoding='utf-8').splitlines() if env_file.exists() else []
                    new_lines = []
                    replaced = False
                    for ln in lines:
                        if ln.strip().startswith('ALIBABA_CHROME_PROFILE='):
                            new_lines.append(f'ALIBABA_CHROME_PROFILE={new_profile}')
                            replaced = True
                        else:
                            new_lines.append(ln)
                    if not replaced:
                        new_lines.append(f'ALIBABA_CHROME_PROFILE={new_profile}')
                    env_file.write_text('\n'.join(new_lines).rstrip() + '\n', encoding='utf-8')
                    os.environ['ALIBABA_CHROME_PROFILE'] = str(new_profile)

                    # Launch fresh blank Chrome :9225 at Alibaba login
                    chrome = alibaba_agent.find_chrome_exe()
                    bridge_url, _ = warehouse_proxy.ensure_proxy_bridge_running(base_dir=root)
                    cmd = alibaba_agent._build_chrome_launch_cmd(
                        chrome, new_profile, cdp_port, 'https://login.alibaba.com/', proxy_bridge_url=bridge_url,
                    )
                    alibaba_agent._spawn_detached_chrome(cmd)
                    self._send_json(HTTPStatus.OK, {
                        'ok': True,
                        'profile_dir': str(new_profile),
                        'message': f'Paused sends & opened fresh Chrome :9225 ({new_profile.name}). Sign in manually, then click Verify & Activate.',
                    })
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {'ok': False, 'error': str(exc)})
                return

            if path == '/api/action/activate-account':
                try:
                    # Verify BOTH dashboard and Message Center are logged in & unrestricted before unlocking
                    tab = alibaba_agent.get_active_tab(cdp_port)
                    async def _verify_both():
                        async with alibaba_agent.CDPSession(tab['webSocketDebuggerUrl']) as cdp:
                            await cdp.goto('https://i.alibaba.com/', wait_s=4.0)
                            u1 = str(await cdp.eval_js('location.href') or '')
                            if warehouse_safety.is_account_restricted_url(u1):
                                return False, f'Account restricted on dashboard ({u1})'
                            if alibaba_agent.is_login_url(u1):
                                return False, 'Still on Alibaba login page — sign in inside Chrome :9225 first.'
                            await cdp.goto(alibaba_agent.MESSENGER_URL, wait_s=4.5)
                            u2 = str(await cdp.eval_js('location.href') or '')
                            if warehouse_safety.is_account_restricted_url(u2):
                                return False, f'Account restricted on Message Center ({u2})'
                            if alibaba_agent.is_login_url(u2):
                                return False, 'Message Center still requires sign-in.'
                            return True, 'Verified clean Alibaba dashboard + Message Center!'

                    ok, msg = asyncio.run(_verify_both())
                    if not ok:
                        self._send_json(HTTPStatus.CONFLICT, {'ok': False, 'error': msg})
                        return
                    wstate = warehouse_state.load_state(state_path)
                    warehouse_state.clear_cooldown_safe(wstate, force=True)
                    warehouse_state.save_state(wstate, state_path)
                    if pause_file.exists():
                        pause_file.unlink()
                    self._send_json(HTTPStatus.OK, {'ok': True, 'message': f'{msg} Cleared old locks & resumed automation.'})
                except Exception as exc:
                    self._send_json(HTTPStatus.CONFLICT, {'ok': False, 'error': f'Verification failed: {exc}'})
                return

            if path == '/api/telegram/test':
                ok, detail = warehouse_telegram.send_message(
                    'Warehouse Agent test alert: Telegram Bot is connected and ready!',
                    base_dir=root,
                )
                if ok:
                    self._send_json(HTTPStatus.OK, {'ok': True, 'message': 'Sent test message to Telegram!'})
                else:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'ok': False, 'error': f'Telegram send failed: {detail}'})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {'ok': False, 'error': 'Unknown endpoint'})

    return DashboardHandler


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    base_dir: Path = BASE_DIR,
    hermes_profile_dir: Path | None = None,
    cdp_port: int = alibaba_agent.DEFAULT_PORT,
    runner: ActionRunner | None = None,
) -> ThreadingHTTPServer:
    if host not in ALLOWED_HOSTS:
        raise ValueError(f'Refusing to bind non-loopback host "{host}". Use 127.0.0.1.')
    handler = make_handler(
        base_dir=base_dir,
        hermes_profile_dir=hermes_profile_dir,
        cdp_port=cdp_port,
        runner=runner,
    )
    return ThreadingHTTPServer((host, port), handler)


def main() -> int:
    parser = argparse.ArgumentParser(description='Warehouse Agent Local Operations Dashboard')
    parser.add_argument('--host', default=DEFAULT_HOST)
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--cdp-port', type=int, default=alibaba_agent.DEFAULT_PORT)
    parser.add_argument('--open', action='store_true', help='Open dashboard URL in default browser')
    args = parser.parse_args()

    srv = create_server(host=args.host, port=args.port, cdp_port=args.cdp_port)
    url = f'http://{args.host}:{srv.server_address[1]}'
    print(f'Warehouse Agent Operations UI listening on {url}')
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
