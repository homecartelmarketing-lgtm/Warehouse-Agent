import datetime
import json
import sys
from pathlib import Path

import warehouse_launcher
import warehouse_paths
import warehouse_scheduler
import warehouse_ui


def test_warehouse_paths_frozen_and_dev_subcommands(tmp_path, monkeypatch):
    # Dev mode
    monkeypatch.setattr(sys, 'frozen', False, raising=False)
    cmd_dev = warehouse_paths.build_subcommand('agent', 'status', base_dir=tmp_path)
    assert cmd_dev[1].endswith('alibaba_agent.py')
    assert cmd_dev[2] == 'status'

    # Frozen mode
    fake_exe = tmp_path / 'portable' / 'WarehouseAgent.exe'
    fake_meipass = tmp_path / '_mei123'
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(fake_exe))
    monkeypatch.setattr(sys, '_MEIPASS', str(fake_meipass), raising=False)

    assert warehouse_paths.get_app_dir() == fake_exe.resolve().parent
    assert warehouse_paths.get_bundle_dir() == fake_meipass.resolve()
    cmd_frozen = warehouse_paths.build_subcommand('jobs', 'drive', '--send')
    assert cmd_frozen == [str(fake_exe), '--run-jobs', 'drive', '--send']


def test_builtin_scheduler_next_times_and_ui_fallback(tmp_path, monkeypatch):
    tz = datetime.timezone(datetime.timedelta(hours=8))
    t_mid = datetime.datetime(2026, 12, 15, 10, 12, 30, tzinfo=tz)

    assert warehouse_scheduler.next_scheduled_time('warehouse-autopilot', t_mid) == datetime.datetime(2026, 12, 15, 11, 0, tzinfo=tz)
    assert warehouse_scheduler.next_scheduled_time('warehouse-inbox-watch', t_mid) == datetime.datetime(2026, 12, 15, 10, 20, tzinfo=tz)
    assert warehouse_scheduler.next_scheduled_time('warehouse-health-watchdog', t_mid) == datetime.datetime(2026, 12, 15, 10, 15, tzinfo=tz)

    # After 19:00, next autopilot wraps to 09:00 next day
    t_late = datetime.datetime(2026, 12, 15, 19, 5, tzinfo=tz)
    assert warehouse_scheduler.next_scheduled_time('warehouse-autopilot', t_late) == datetime.datetime(2026, 12, 16, 9, 0, tzinfo=tz)
    # At 19:45, next inbox watch is 20:00; at 20:05 it wraps to 09:00 next day
    assert warehouse_scheduler.next_scheduled_time('warehouse-inbox-watch', datetime.datetime(2026, 12, 15, 19, 45, tzinfo=tz)) == datetime.datetime(2026, 12, 15, 20, 0, tzinfo=tz)
    assert warehouse_scheduler.next_scheduled_time('warehouse-inbox-watch', datetime.datetime(2026, 12, 15, 20, 5, tzinfo=tz)) == datetime.datetime(2026, 12, 16, 9, 0, tzinfo=tz)

    # Tick execution + UI fallback when Hermes profile is missing
    executed: list[str] = []
    sched = warehouse_scheduler.BuiltInScheduler(
        base_dir=tmp_path,
        executor=lambda j: (executed.append(j['name']) or 0, 'ok'),
    )
    # Force one job due immediately
    sched._jobs[2]['next_run_at'] = datetime.datetime(2026, 12, 15, 10, 0, tzinfo=tz).isoformat(timespec='seconds')
    ran = sched.tick(now=datetime.datetime(2026, 12, 15, 10, 1, tzinfo=tz))
    assert 'warehouse-health-watchdog' in ran
    assert 'warehouse-health-watchdog' in executed
    assert (tmp_path / 'data' / 'scheduler_jobs.json').exists()

    monkeypatch.setattr(warehouse_ui, '_probe_chrome', lambda _port: {
        'online': False, 'port': 9225, 'browser': '', 'tab_count': 0,
        'tabs': [], 'active_url': '', 'login_required': False, 'restricted': False,
    })
    state = warehouse_ui.collect_dashboard_state(
        base_dir=tmp_path,
        hermes_profile_dir=tmp_path / 'no_hermes_here',
    )
    assert state['schedule']['scheduler_kind'] == 'built-in'
    assert state['schedule']['ticker_alive'] is True
    assert len(state['schedule']['jobs']) == 3


def test_launcher_dispatch_subcommand_routes_cleanly(monkeypatch):
    seen: list[list[str]] = []

    def fake_proxy_main():
        seen.append(list(sys.argv))
        return 0

    monkeypatch.setattr(warehouse_launcher.warehouse_proxy, 'main', fake_proxy_main)
    rc = warehouse_launcher.dispatch_subcommand(['WarehouseAgent.exe', '--run-proxy', 'status'])
    assert rc == 0
    assert seen == [['WarehouseAgent.exe', 'status']]
    assert warehouse_launcher.dispatch_subcommand(['WarehouseAgent.exe']) is None


def test_qwen_credentials_skip_empty_dotenv_values(tmp_path, monkeypatch):
    import warehouse_llm

    blank_env = tmp_path / 'blank.env'
    blank_env.write_text('ALIBABA_TOKEN_PLAN_API_KEY=\nDASHSCOPE_API_KEY=\n', encoding='utf-8')
    real_env = tmp_path / 'real.env'
    real_env.write_text('ALIBABA_TOKEN_PLAN_API_KEY=sk-test-fallback-123\n', encoding='utf-8')

    monkeypatch.delenv('ALIBABA_TOKEN_PLAN_API_KEY', raising=False)
    monkeypatch.delenv('DASHSCOPE_API_KEY', raising=False)
    monkeypatch.setattr(warehouse_llm, '_default_hermes_env_candidates', lambda: [blank_env, real_env])

    key, _ = warehouse_llm.load_qwen_credentials()
    assert key == 'sk-test-fallback-123'


def test_check_login_catches_restricted_messenger_even_when_dashboard_loads(tmp_path, monkeypatch):
    import argparse
    import asyncio
    from contextlib import contextmanager
    import alibaba_agent as aa

    @contextmanager
    def fake_lock(*a, **kw):
        yield True

    class FakeCDP:
        def __init__(self, ws_url):
            self._url = ''

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def goto(self, url, wait_s=4.0):
            if 'message.alibaba.com' in url:
                self._url = 'https://login.alibaba.com/ac/disable_account_appeal.htm#/'
            else:
                self._url = 'https://i.alibaba.com/buyer/home'

        async def eval_js(self, expr):
            return self._url

    saved_states = []
    monkeypatch.setattr(aa.warehouse_lock, 'cdp_lock', fake_lock)
    monkeypatch.setattr(aa, 'ensure_chrome_online', lambda *a, **kw: {'webSocketDebuggerUrl': 'ws://fake'})
    monkeypatch.setattr(aa, 'CDPSession', FakeCDP)
    monkeypatch.setattr(aa.warehouse_state, 'load_state', lambda *a, **kw: dict(aa.warehouse_state._default_state()))
    monkeypatch.setattr(aa.warehouse_state, 'save_state', lambda st, *a, **kw: saved_states.append(dict(st)))

    rc = asyncio.run(aa.run_check_login(argparse.Namespace(port=9225, profile_dir='')))
    assert rc == 3
    assert saved_states and saved_states[-1]['pause_reason'] == 'alibaba_account_restricted'


def test_builtin_scheduler_runs_initial_watchdog(tmp_path):
    import time

    ran = []
    sched = warehouse_scheduler.BuiltInScheduler(
        base_dir=tmp_path,
        executor=lambda j: (ran.append(j['name']) or 0, 'ok'),
        poll_seconds=60.0,
    )
    sched.start(run_initial_watchdog=True)
    try:
        deadline = time.time() + 3.0
        wd = {}
        while time.time() < deadline:
            snap_file = tmp_path / 'data' / 'scheduler_jobs.json'
            if snap_file.exists():
                snap = json.loads(snap_file.read_text(encoding='utf-8'))
                wd = next(j for j in snap['jobs'] if j['name'] == 'warehouse-health-watchdog')
                if wd.get('last_status') == 'ok':
                    break
            time.sleep(0.05)
        assert 'warehouse-health-watchdog' in ran
        assert wd.get('last_status') == 'ok'
        assert wd.get('last_run_at') is not None
    finally:
        sched.stop()
