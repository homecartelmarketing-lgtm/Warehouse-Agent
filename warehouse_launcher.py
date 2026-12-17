#!/usr/bin/env python3
"""Unified standalone entry point for WarehouseAgent.exe (PyInstaller bundle).

Default (double-click WarehouseAgent.exe):
  1. Ensures the portable data/ folder exists beside the EXE.
  2. If the dashboard is already running on 127.0.0.1:8787, opens the browser and exits.
  3. Starts the built-in background scheduler (auto-skipped if Hermes cron ticker is active).
  4. Starts the local Operations Dashboard server on http://127.0.0.1:8787 and opens it.

Internal subcommand dispatch (used by frozen subprocesses):
  WarehouseAgent.exe --run-agent <alibaba_agent args...>
  WarehouseAgent.exe --run-jobs  <warehouse_jobs args...>
  WarehouseAgent.exe --run-proxy <warehouse_proxy args...>
  WarehouseAgent.exe --run-ui    <warehouse_ui args...>
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import webbrowser
from pathlib import Path

import alibaba_agent
import warehouse_jobs
import warehouse_llm
import warehouse_paths
import warehouse_proxy
import warehouse_scheduler
import warehouse_specs
import warehouse_telegram
import warehouse_ui


def _port_open(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def dispatch_subcommand(argv: list[str]) -> int | None:
    """If argv starts with `--run-{agent|jobs|proxy|ui}`, invoke that module's main()."""
    if len(argv) < 2:
        return None
    flag = argv[1]
    targets = {
        '--run-agent': alibaba_agent.main,
        '--run-jobs': warehouse_jobs.main,
        '--run-proxy': warehouse_proxy.main,
        '--run-ui': warehouse_ui.main,
    }
    fn = targets.get(flag)
    if fn is None:
        return None
    saved = list(sys.argv)
    try:
        sys.argv = [argv[0], *argv[2:]]
        rc = fn()
        return int(rc) if isinstance(rc, int) else 0
    finally:
        sys.argv = saved


def _ensure_portable_scaffold(app_dir: Path) -> None:
    (app_dir / 'data').mkdir(parents=True, exist_ok=True)
    env_file = app_dir / '.env'
    env_example = app_dir / '.env.example'
    if not env_file.exists() and env_example.exists():
        try:
            env_file.write_text(env_example.read_text(encoding='utf-8'), encoding='utf-8')
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv if argv is None else argv)
    sub_rc = dispatch_subcommand(args_list)
    if sub_rc is not None:
        return sub_rc

    parser = argparse.ArgumentParser(description='Warehouse Agent Portable Launcher')
    parser.add_argument('--host', default=warehouse_ui.DEFAULT_HOST)
    parser.add_argument('--port', type=int, default=warehouse_ui.DEFAULT_PORT)
    parser.add_argument('--cdp-port', type=int, default=alibaba_agent.DEFAULT_PORT)
    parser.add_argument('--no-open', action='store_true', help='Do not auto-open browser tab')
    parser.add_argument('--no-scheduler', action='store_true', help='Disable built-in cron scheduler')
    parser.add_argument('--force-scheduler', action='store_true', help='Run built-in scheduler even if Hermes is active')
    opts = parser.parse_args(args_list[1:])

    app_dir = warehouse_paths.get_app_dir()
    os.chdir(app_dir)
    _ensure_portable_scaffold(app_dir)

    url = f'http://{opts.host}:{opts.port}'
    if _port_open(opts.host, opts.port):
        print(f'[OK] Warehouse Agent Dashboard is already running at {url}')
        if not opts.no_open:
            webbrowser.open(url)
        return 0

    scheduler: warehouse_scheduler.BuiltInScheduler | None = None
    if not opts.no_scheduler:
        hermes_alive = warehouse_scheduler.is_hermes_ticker_alive()
        # Frozen portable WarehouseAgent.exe runs its own self-contained folder; only defer to Hermes
        # when running from source inside a Hermes-managed workspace (or unless --force-scheduler).
        if hermes_alive and not warehouse_paths.is_frozen() and not opts.force_scheduler:
            print('[Scheduler] Hermes cron ticker is active on this PC — deferring schedule to Hermes.')
        else:
            scheduler = warehouse_scheduler.BuiltInScheduler(base_dir=app_dir)
            scheduler.start()
            print('[Scheduler] Built-in scheduler ACTIVE (Autopilot 9-19h, Inbox every 20m, Watchdog every 15m).')

    # Print clear preflight diagnostics so missing CSV/drawing/API keys are immediately visible
    csv_path = app_dir / 'suppliers_shortlist.csv'
    rows = alibaba_agent.load_csv(csv_path)
    pending_n = sum(1 for r in rows if (r.get('Outreach_Status') or '').strip().lower() == 'pending')
    sent_n = sum(1 for r in rows if (r.get('Outreach_Status') or '').strip().lower().startswith('sent'))
    specs = warehouse_specs.load_specs(app_dir)
    qwen_key, _ = warehouse_llm.load_qwen_credentials()
    draw_rel = str(specs.get('drawing_file') or 'assets/warehouse_drawing.png')
    draw_path = Path(draw_rel) if Path(draw_rel).is_absolute() else (app_dir / draw_rel)
    if not csv_path.exists():
        print('[WARN] suppliers_shortlist.csv not found beside WarehouseAgent.exe! Run from inside the WarehouseAgent-Portable folder.')
    if not draw_path.exists():
        print(f'[WARN] Drawing file missing: {draw_path}')
    if not qwen_key:
        print('[WARN] Qwen API key missing — paste ALIBABA_TOKEN_PLAN_API_KEY in .env beside WarehouseAgent.exe for AI personalization.')

    runner = warehouse_ui.ActionRunner(app_dir)
    srv = warehouse_ui.create_server(
        host=opts.host,
        port=opts.port,
        base_dir=app_dir,
        cdp_port=opts.cdp_port,
        runner=runner,
    )
    tg_bot = warehouse_telegram.TelegramBotPoller(
        base_dir=app_dir,
        state_collector=lambda: warehouse_ui.collect_dashboard_state(base_dir=app_dir, cdp_port=opts.cdp_port, runner=runner),
        action_starter=runner.start,
    )
    if tg_bot.start():
        print('[Telegram] Bot poller ACTIVE (listening for /status, /pause, /resume, /send1, /quotes).')

    actual_url = f'http://{opts.host}:{srv.server_address[1]}'
    print('============================================================')
    print(f'  Warehouse Agent Running: {actual_url}')
    print(f'  App Folder:              {app_dir}')
    print(f'  Pipeline CSV:            {len(rows)} rows ({pending_n} Pending, {sent_n} Sent)')
    print(f'  Daily Cap / Batch:       {specs.get("daily_cap", 15)}/day · batch {specs.get("batch_size", 3)} · {specs.get("delay_seconds", 30)}s delay')
    print(f'  Qwen AI Key:             {"READY" if qwen_key else "MISSING (edit .env)"}')
    print(f'  Chrome Profile:          {alibaba_agent.resolve_profile_dir()}')
    print('  Keep this window open (or minimize it) while running.')
    print('  Press Ctrl+C to stop.')
    print('============================================================', flush=True)

    if not opts.no_open:
        threading.Timer(0.7, lambda: webbrowser.open(actual_url)).start()

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('\nStopping Warehouse Agent...')
    finally:
        tg_bot.stop()
        if scheduler is not None:
            scheduler.stop()
        srv.server_close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
