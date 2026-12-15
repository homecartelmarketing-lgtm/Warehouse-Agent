"""Single-instance PID-verified lock for dedicated Alibaba Chrome CDP (:9225)."""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import warehouse_paths

BASE_DIR = warehouse_paths.get_app_dir()
DEFAULT_LOCK_FILE = BASE_DIR / "data" / "alibaba_9225.lock"
DEFAULT_STALE_SECONDS = 20 * 60


def pid_alive(pid: int) -> bool:
    """Return True if process `pid` is currently alive."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform == "win32":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return True
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _clear_if_stale(lock_file: Path, stale_seconds: int = DEFAULT_STALE_SECONDS) -> bool:
    if not lock_file.exists():
        return True
    try:
        info = json.loads(lock_file.read_text(encoding="utf-8"))
        owner_pid = int(info.get("pid", 0))
        started = float(info.get("started_at", 0))
        if (time.time() - started) > stale_seconds or not pid_alive(owner_pid):
            lock_file.unlink(missing_ok=True)
            return True
        return False
    except Exception:
        lock_file.unlink(missing_ok=True)
        return True


def current_lock_owner(
    lock_file: Path = DEFAULT_LOCK_FILE,
    stale_seconds: int = DEFAULT_STALE_SECONDS,
) -> dict | None:
    if not lock_file.exists() or _clear_if_stale(lock_file, stale_seconds):
        return None
    try:
        return json.loads(lock_file.read_text(encoding="utf-8"))
    except Exception:
        return None


@contextmanager
def cdp_lock(
    job_name: str,
    wait_seconds: int = 0,
    lock_file: Path = DEFAULT_LOCK_FILE,
    stale_seconds: int = DEFAULT_STALE_SECONDS,
) -> Iterator[bool]:
    lock_file = Path(lock_file)
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + max(0, wait_seconds)
    acquired = False

    while True:
        _clear_if_stale(lock_file, stale_seconds)
        try:
            fd = os.open(str(lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            payload = json.dumps(
                {"job": job_name, "pid": os.getpid(), "started_at": time.time()}
            ).encode("utf-8")
            try:
                os.write(fd, payload)
            finally:
                os.close(fd)
            acquired = True
            break
        except FileExistsError:
            if time.time() >= deadline:
                break
            time.sleep(1.0)

    try:
        yield acquired
    finally:
        if acquired:
            try:
                info = json.loads(lock_file.read_text(encoding="utf-8"))
                if int(info.get("pid", 0)) == os.getpid():
                    lock_file.unlink(missing_ok=True)
            except Exception:
                lock_file.unlink(missing_ok=True)
