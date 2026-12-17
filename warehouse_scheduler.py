"""Built-in lightweight background scheduler for standalone WarehouseAgent.exe.

Runs the exact warm-up cadence without requiring Hermes CLI on the target PC:
- warehouse-autopilot:       hourly 09:00-19:00 (`0 9-19 * * *`)
- warehouse-inbox-watch:     every 20m 09:00-20:00 (`*/20 9-20 * * *`)
- warehouse-health-watchdog: every 15m (`*/15 * * * *`)

Writes live status + next_run_at timestamps to `data/scheduler_jobs.json` so the
local Operations Dashboard (`http://127.0.0.1:8787`) shows live countdowns even on
PCs without Hermes installed.
"""
from __future__ import annotations

import datetime
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

import warehouse_paths

BUILTIN_JOBS: list[dict[str, Any]] = [
    {
        'id': 'builtin-autopilot',
        'name': 'warehouse-autopilot',
        'schedule_display': '0 9-19 * * *',
        'mode': 'jobs',
        'args': ['drive', '--send'],
        'timeout_s': 420,
    },
    {
        'id': 'builtin-inbox-watch',
        'name': 'warehouse-inbox-watch',
        'schedule_display': '*/20 9-20 * * *',
        'mode': 'jobs',
        'args': ['watch', '--limit', '15', '--max-replies', '6', '--backend', 'qwen', '--send'],
        'timeout_s': 300,
    },
    {
        'id': 'builtin-watchdog',
        'name': 'warehouse-health-watchdog',
        'schedule_display': '*/15 * * * *',
        'mode': 'jobs',
        'args': ['watchdog'],
        'timeout_s': 60,
    },
]


def _matches_job(name: str, dt: datetime.datetime) -> bool:
    h, m = dt.hour, dt.minute
    if name == 'warehouse-autopilot':
        return 9 <= h <= 19 and m == 0
    if name == 'warehouse-inbox-watch':
        return (9 <= h <= 19 and m in (0, 20, 40)) or (h == 20 and m == 0)
    if name == 'warehouse-health-watchdog':
        return m in (0, 15, 30, 45)
    return False


def next_scheduled_time(name: str, after: datetime.datetime) -> datetime.datetime:
    """Compute the strictly-next scheduled minute matching `name` after `after`."""
    base = after.replace(second=0, microsecond=0) + datetime.timedelta(minutes=1)
    for step in range(60 * 48):
        cand = base + datetime.timedelta(minutes=step)
        if _matches_job(name, cand):
            return cand
    return base + datetime.timedelta(hours=1)


def is_hermes_ticker_alive(profile_dir: Path | None = None, max_age_s: float = 180.0) -> bool:
    if profile_dir is None:
        local_app = os.environ.get('LOCALAPPDATA') or str(Path.home())
        profile_dir = Path(local_app) / 'hermes' / 'profiles' / 'warehouse-agent'
    hb = Path(profile_dir) / 'cron' / 'ticker_heartbeat'
    if not hb.exists():
        return False
    try:
        return (time.time() - hb.stat().st_mtime) <= max_age_s
    except OSError:
        return False


class BuiltInScheduler:
    """Daemon thread scheduler that mirrors Hermes warm-up crons inside WarehouseAgent.exe."""

    def __init__(
        self,
        base_dir: Path | None = None,
        *,
        executor: Callable[[dict[str, Any]], tuple[int, str]] | None = None,
        poll_seconds: float = 15.0,
    ):
        self.base_dir = Path(base_dir) if base_dir else warehouse_paths.get_app_dir()
        self.state_path = self.base_dir / 'data' / 'scheduler_jobs.json'
        self.poll_seconds = poll_seconds
        self._executor = executor or self._default_execute
        self._stop_event = threading.Event()
        self._run_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._hb_thread: threading.Thread | None = None

        now = datetime.datetime.now().astimezone()
        self._jobs: list[dict[str, Any]] = []
        for spec in BUILTIN_JOBS:
            self._jobs.append({
                'id': spec['id'],
                'name': spec['name'],
                'schedule_display': spec['schedule_display'],
                'mode': spec['mode'],
                'args': list(spec['args']),
                'timeout_s': spec['timeout_s'],
                'enabled': True,
                'state': 'active',
                'no_agent': True,
                'next_run_at': next_scheduled_time(spec['name'], now).isoformat(timespec='seconds'),
                'last_run_at': None,
                'last_status': None,
                'last_error': None,
                'failure_streak': 0,
            })

    def _default_execute(self, job: dict[str, Any]) -> tuple[int, str]:
        cmd = warehouse_paths.build_subcommand(job['mode'], *job['args'], base_dir=self.base_dir)
        kwargs: dict[str, Any] = {
            'cwd': str(self.base_dir),
            'stdout': subprocess.PIPE,
            'stderr': subprocess.STDOUT,
            'text': True,
            'encoding': 'utf-8',
            'errors': 'replace',
            'timeout': int(job.get('timeout_s') or 300),
        }
        if os.name == 'nt':
            kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        try:
            res = subprocess.run(cmd, **kwargs)
            tail = (res.stdout or '').strip().splitlines()
            msg = tail[-1][:180] if tail else ''
            return res.returncode, msg
        except subprocess.TimeoutExpired:
            return 124, f'Timed out after {job.get("timeout_s")}s'
        except Exception as exc:
            return 1, str(exc)

    def write_snapshot(self, now: datetime.datetime | None = None) -> None:
        ts = (now or datetime.datetime.now().astimezone()).isoformat(timespec='seconds')
        payload = {
            'scheduler_kind': 'built-in',
            'updated_at': ts,
            'ticker_heartbeat': ts,
            'jobs': [
                {
                    'id': j['id'],
                    'name': j['name'],
                    'schedule_display': j['schedule_display'],
                    'enabled': j['enabled'],
                    'state': j['state'],
                    'no_agent': j['no_agent'],
                    'next_run_at': j['next_run_at'],
                    'last_run_at': j['last_run_at'],
                    'last_status': j['last_status'],
                    'last_error': j['last_error'],
                    'failure_streak': j['failure_streak'],
                }
                for j in self._jobs
            ],
        }
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(payload, indent=2)
        with self._write_lock:
            tmp = self.state_path.with_suffix('.tmp')
            tmp.write_text(text, encoding='utf-8')
            for attempt in range(5):
                try:
                    os.replace(tmp, self.state_path)
                    break
                except PermissionError:
                    if attempt == 4:
                        self.state_path.write_text(text, encoding='utf-8')
                    else:
                        time.sleep(0.03)

    def tick(self, now: datetime.datetime | None = None) -> list[str]:
        """Run any due jobs at `now` and update `data/scheduler_jobs.json`."""
        current = now or datetime.datetime.now().astimezone()
        ran: list[str] = []
        for job in self._jobs:
            if not job.get('enabled'):
                continue
            due = datetime.datetime.fromisoformat(job['next_run_at'])
            if current < due:
                continue
            job['next_run_at'] = next_scheduled_time(job['name'], current).isoformat(timespec='seconds')
            self.write_snapshot(current)
            with self._run_lock:
                rc, detail = self._executor(job)
            ran.append(job['name'])
            finished = now or datetime.datetime.now().astimezone()
            job['last_run_at'] = finished.isoformat(timespec='seconds')
            if rc == 0:
                job['last_status'] = 'ok'
                job['last_error'] = None
                job['failure_streak'] = 0
            else:
                job['last_status'] = 'error'
                job['last_error'] = detail or f'Exit code {rc}'
                job['failure_streak'] = int(job.get('failure_streak') or 0) + 1
            self.write_snapshot(finished)
        self.write_snapshot(current)
        return ran

    def start(self, *, run_initial_watchdog: bool = True) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self.write_snapshot()

        def _hb_loop():
            # Keep scheduler_jobs.json heartbeat fresh even while a multi-minute Autopilot job runs
            while not self._stop_event.wait(30.0):
                try:
                    self.write_snapshot()
                except Exception:
                    pass

        def _loop():
            if run_initial_watchdog:
                try:
                    wd = next((j for j in self._jobs if j['name'] == 'warehouse-health-watchdog'), None)
                    if wd is not None:
                        with self._run_lock:
                            rc, detail = self._executor(wd)
                        finished = datetime.datetime.now().astimezone()
                        wd['last_run_at'] = finished.isoformat(timespec='seconds')
                        wd['last_status'] = 'ok' if rc == 0 else 'error'
                        wd['last_error'] = None if rc == 0 else (detail or f'Exit code {rc}')
                        wd['failure_streak'] = 0 if rc == 0 else int(wd.get('failure_streak') or 0) + 1
                        self.write_snapshot(finished)
                except Exception:
                    pass
            while not self._stop_event.is_set():
                try:
                    self.tick()
                except Exception:
                    pass
                self._stop_event.wait(self.poll_seconds)

        self._hb_thread = threading.Thread(target=_hb_loop, name='warehouse-builtin-heartbeat', daemon=True)
        self._hb_thread.start()
        self._thread = threading.Thread(target=_loop, name='warehouse-builtin-scheduler', daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        if self._hb_thread and self._hb_thread.is_alive():
            self._hb_thread.join(timeout=1.0)
