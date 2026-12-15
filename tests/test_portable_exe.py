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
