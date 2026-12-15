"""Frozen-safe path & subcommand helpers for both Python dev and PyInstaller WarehouseAgent.exe."""
from __future__ import annotations

import sys
from pathlib import Path

_SCRIPT_BY_MODE = {
    'agent': 'alibaba_agent.py',
    'jobs': 'warehouse_jobs.py',
    'proxy': 'warehouse_proxy.py',
    'ui': 'warehouse_ui.py',
}


def is_frozen() -> bool:
    return bool(getattr(sys, 'frozen', False))


def get_app_dir() -> Path:
    """Writable project/portable directory (folder containing WarehouseAgent.exe or repo root)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_bundle_dir() -> Path:
    """Read-only bundled asset directory (PyInstaller _MEIPASS when frozen, else repo root)."""
    if is_frozen():
        meipass = getattr(sys, '_MEIPASS', None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_python_exe(base_dir: Path | None = None, *, windowless: bool = False) -> str:
    """Return executable for spawning subcommands (WarehouseAgent.exe when frozen, else venv python)."""
    if is_frozen():
        return sys.executable
    root = Path(base_dir) if base_dir else get_app_dir()
    names = ('pythonw.exe', 'python.exe') if (windowless and sys.platform == 'win32') else ('python.exe',)
    for name in names:
        cand = root / '.venv' / 'Scripts' / name
        if cand.exists():
            return str(cand)
    exe = Path(sys.executable)
    if windowless and sys.platform == 'win32':
        pyw = exe.with_name('pythonw.exe')
        if pyw.exists():
            return str(pyw)
    return str(exe)


def build_subcommand(
    mode: str,
    *args: str,
    base_dir: Path | None = None,
    windowless: bool = False,
) -> list[str]:
    """Build a portable CLI command list for `agent`, `jobs`, `proxy`, or `ui`."""
    if mode not in _SCRIPT_BY_MODE:
        raise ValueError(f'Unknown subcommand mode: {mode}')
    if is_frozen():
        return [sys.executable, f'--run-{mode}', *[str(a) for a in args]]
    root = Path(base_dir) if base_dir else get_app_dir()
    py = get_python_exe(root, windowless=windowless)
    script = str(root / _SCRIPT_BY_MODE[mode])
    return [py, script, *[str(a) for a in args]]
