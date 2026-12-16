"""Free PC-hosted Telegram Bot alerts + remote phone controls for Warehouse Agent.

Runs strictly over outbound HTTPS (`https://api.telegram.org`) using Python stdlib
(zero extra packages, zero cloud hosting, zero port forwarding).

Setup in `.env`:
  TELEGRAM_BOT_TOKEN=<token from @BotFather>
  TELEGRAM_CHAT_ID=<your numeric Telegram chat id>

Security:
  - Ignores any Telegram message whose chat.id does NOT match TELEGRAM_CHAT_ID.
  - Never exposes `.env` secrets, proxy credentials, or internal Sherry PDF benchmark details.
"""
from __future__ import annotations

import datetime
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

import warehouse_llm
import warehouse_paths
import warehouse_quotes
import warehouse_safety
import warehouse_specs
import warehouse_state

API_BASE = 'https://api.telegram.org'
_ALERT_DEDUPE_LOCK = threading.Lock()
_LAST_ALERT_AT: dict[str, float] = {}


def load_telegram_config(base_dir: Path | None = None) -> tuple[str, str]:
    root = Path(base_dir) if base_dir else warehouse_paths.get_app_dir()
    token = (os.environ.get('TELEGRAM_BOT_TOKEN') or '').strip()
    chat_id = (os.environ.get('TELEGRAM_CHAT_ID') or '').strip()
    env_file = root / '.env'
    if env_file.exists() and (not token or not chat_id):
        parsed = warehouse_llm._parse_dotenv(env_file)
        token = token or (parsed.get('TELEGRAM_BOT_TOKEN') or '').strip()
        chat_id = chat_id or (parsed.get('TELEGRAM_CHAT_ID') or '').strip()
    return token, chat_id


def is_configured(base_dir: Path | None = None) -> bool:
    token, chat_id = load_telegram_config(base_dir)
    return bool(token and chat_id)


def _api_call(token: str, method: str, payload: dict[str, Any] | None = None, timeout: float = 15.0) -> dict[str, Any]:
    url = f'{API_BASE}/bot{token}/{method}'
    data = json.dumps(payload or {}).encode('utf-8')
    req = urllib.request.Request(
        url,
        data=data,
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = json.loads(resp.read().decode('utf-8'))
        return raw if isinstance(raw, dict) else {}


def send_message(
    text: str,
    *,
    base_dir: Path | None = None,
    token: str | None = None,
    chat_id: str | None = None,
    timeout: float = 12.0,
) -> tuple[bool, str]:
    tok, cid = (token, chat_id) if (token and chat_id) else load_telegram_config(base_dir)
    if not tok or not cid:
        return False, 'Telegram not configured'
    clean_text = (text or '').strip()[:3900]
    if not clean_text:
        return False, 'Empty message'
    try:
        res = _api_call(tok, 'sendMessage', {'chat_id': cid, 'text': clean_text}, timeout=timeout)
        if res.get('ok'):
            return True, 'sent'
        return False, str(res.get('description') or 'Telegram API error')
    except Exception as exc:
        return False, str(exc)


def notify_event(
    kind: str,
    message: str,
    *,
    base_dir: Path | None = None,
    cooldown_seconds: float = 600.0,
) -> bool:
    """Send a deduplicated Telegram alert for high-signal events (quotes, login/CAPTCHA, restriction)."""
    if not is_configured(base_dir):
        return False
    now = time.time()
    key = f'{kind}:{message[:80]}'
    with _ALERT_DEDUPE_LOCK:
        last = _LAST_ALERT_AT.get(key, 0.0)
        if now - last < cooldown_seconds:
            return False
        _LAST_ALERT_AT[key] = now
    prefixes = {
        'quote': '[QUOTE RECEIVED]',
        'restricted': '[ACCOUNT RESTRICTED - 24H LOCK]',
        'login': '[LOGIN REQUIRED]',
        'captcha': '[CAPTCHA DETECTED]',
        'daily': '[DAILY SUMMARY]',
        'info': '[WAREHOUSE AGENT]',
    }
    head = prefixes.get(kind, '[WAREHOUSE AGENT]')
    ok, _ = send_message(f'{head}\n{message}', base_dir=base_dir)
    return ok


def handle_bot_command(
    text: str,
    *,
    base_dir: Path | None = None,
    state_collector: Callable[[], dict[str, Any]] | None = None,
    action_starter: Callable[[str], tuple[bool, str]] | None = None,
) -> str:
    """Process one authorized Telegram command and return plain-text reply."""
    root = Path(base_dir) if base_dir else warehouse_paths.get_app_dir()
    cmd = (text or '').strip().split()[0].lower() if (text or '').strip() else ''
    cmd = cmd.split('@')[0]

    data_dir = root / 'data'
    pause_file = data_dir / 'PAUSE_AUTOMATION'
    state_path = data_dir / 'warehouse_state.json'

    if cmd in ('/start', '/help'):
        return (
            'Warehouse Agent Telegram Controls:\n'
            '/status - Live Chrome, quota, pause & pipeline counts\n'
            '/quotes - Show received quotes ($/ton & PH landed)\n'
            '/pause  - Pause all live sends immediately\n'
            '/resume - Resume live sends (respects 24h restriction lock)\n'
            '/check  - Verify Alibaba login & Message Center\n'
            '/send1  - Trigger 1 live RFQ now (respects daily cap)'
        )

    if cmd == '/pause':
        data_dir.mkdir(parents=True, exist_ok=True)
        pause_file.write_text('paused via telegram\n', encoding='utf-8')
        return '[PAUSED] Kill switch enabled. All live outbound sends are stopped.'

    if cmd == '/resume':
        if pause_file.exists():
            pause_file.unlink()
        wstate = warehouse_state.load_state(state_path)
        cd_active, cd_msg = warehouse_state.is_cooldown_active(wstate)
        if cd_active and wstate.get('pause_reason') == 'alibaba_account_restricted':
            return f'[WARNING] Removed PAUSE_AUTOMATION, but 24h account restriction lock is still active ({cd_msg}).'
        return '[RESUMED] Live automation is active.'

    if cmd == '/status':
        if state_collector is not None:
            st = state_collector()
            ch = st.get('chrome', {})
            qt = st.get('quota', {})
            pp = st.get('pipeline', {}).get('counts', {})
            ps = st.get('pause', {})
            sch = st.get('schedule', {})
            chrome_lbl = 'ONLINE' if ch.get('online') else 'OFFLINE'
            if ch.get('restricted'):
                chrome_lbl += ' (RESTRICTED)'
            elif ch.get('login_required'):
                chrome_lbl += ' (LOGIN NEEDED)'
            pause_lbl = 'PAUSED' if ps.get('kill_switch') else (ps.get('cooldown_message') or 'ACTIVE')
            return (
                f'Warehouse Agent Status\n'
                f'Chrome :9225: {chrome_lbl}\n'
                f'Scheduler: {sch.get("scheduler_kind", "hermes")} ({"alive" if sch.get("ticker_alive") else "stale"})\n'
                f'State: {pause_lbl}\n'
                f'Today Quota: {qt.get("sent_today", 0)} / {qt.get("daily_cap", 15)}\n'
                f'Pipeline: {pp.get("quoted", 0)} Quoted | {pp.get("sent", 0)} Sent | {pp.get("pending", 0)} Pending'
            )
        wstate = warehouse_state.load_state(state_path)
        cd_active, cd_msg = warehouse_state.is_cooldown_active(wstate)
        return f'Paused={pause_file.exists()} | Cooldown={cd_msg if cd_active else "none"}'

    if cmd == '/quotes':
        import alibaba_agent

        rows = alibaba_agent.load_csv(root / 'suppliers_shortlist.csv')
        specs = warehouse_specs.load_specs(root)
        sc = [x for x in warehouse_quotes.build_scorecard_rows(rows, specs) if not x['is_benchmark']]
        if not sc:
            return 'No supplier quotations logged yet. Quoted factories will appear here automatically.'
        lines = ['Received Quotations (FOB & Est. PH Landed):']
        for item in sc[:10]:
            fob_t = f'${item["all_in_usd_t"]:,.0f}/T' if item['all_in_usd_t'] is not None else 'pending'
            land = f'${item["est_landed_ph_usd"]:,.0f}' if item['est_landed_ph_usd'] is not None else '—'
            lines.append(f'- #{item["rank"]} {item["company"][:36]} | {fob_t} | Landed {land} | {item["verdict"]}')
        return '\n'.join(lines)

    if cmd == '/check':
        if action_starter is None:
            return 'Action runner unavailable.'
        ok, msg = action_starter('check-login')
        return f'[{"OK" if ok else "BUSY"}] {msg}'

    if cmd == '/send1':
        if pause_file.exists():
            return '[BLOCKED] PAUSE_AUTOMATION is active. Send /resume first.'
        wstate = warehouse_state.load_state(state_path)
        cd_active, cd_msg = warehouse_state.is_cooldown_active(wstate)
        if cd_active:
            return f'[BLOCKED] Cooldown active: {cd_msg}'
        if action_starter is None:
            return 'Action runner unavailable.'
        ok, msg = action_starter('drive-live-1')
        return f'[{"STARTED" if ok else "BUSY"}] {msg}'

    return 'Unknown command. Send /help to see available commands.'


class TelegramBotPoller:
    """Background long-polling thread for interactive Telegram phone commands."""

    def __init__(
        self,
        base_dir: Path | None = None,
        *,
        state_collector: Callable[[], dict[str, Any]] | None = None,
        action_starter: Callable[[str], tuple[bool, str]] | None = None,
    ):
        self.base_dir = Path(base_dir) if base_dir else warehouse_paths.get_app_dir()
        self._state_collector = state_collector
        self._action_starter = action_starter
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._offset = 0

    def start(self) -> bool:
        if not is_configured(self.base_dir):
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name='warehouse-telegram-bot', daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            token, allowed_chat = load_telegram_config(self.base_dir)
            if not token or not allowed_chat:
                self._stop.wait(15.0)
                continue
            try:
                res = _api_call(
                    token,
                    'getUpdates',
                    {'offset': self._offset, 'timeout': 20, 'allowed_updates': ['message']},
                    timeout=28.0,
                )
                for upd in res.get('result') or []:
                    uid = int(upd.get('update_id') or 0)
                    if uid >= self._offset:
                        self._offset = uid + 1
                    msg = upd.get('message') or {}
                    chat_id = str((msg.get('chat') or {}).get('id') or '')
                    text = str(msg.get('text') or '').strip()
                    if not text or chat_id != allowed_chat:
                        continue
                    reply = handle_bot_command(
                        text,
                        base_dir=self.base_dir,
                        state_collector=self._state_collector,
                        action_starter=self._action_starter,
                    )
                    send_message(reply, token=token, chat_id=allowed_chat)
            except Exception:
                self._stop.wait(5.0)
