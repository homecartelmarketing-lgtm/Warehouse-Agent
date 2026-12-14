#!/usr/bin/env python3
"""
Loopback HTTP/HTTPS CONNECT proxy bridge for Warehouse Agent's dedicated Chrome (:9225).

Why a local bridge instead of passing user:pass@host:port directly to Chrome:
- Chrome's `--proxy-server` flag ignores/rejects inline credentials and pops up auth dialogs.
- Branded Chrome 137+ disables `--load-extension`, so unpacked proxy-auth extensions fail.
- This loopback-only bridge (`127.0.0.1:9226`) reads `ALIBABA_PROXY_URL` from env/`.env`
  (never via CLI args, so credentials never appear in Task Manager / process lists),
  injects `Proxy-Authorization: Basic ...`, and forwards HTTP + HTTPS CONNECT traffic.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

import warehouse_llm

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / 'data'
BRIDGE_STATE_FILE = DATA_DIR / 'proxy_bridge.json'
DEFAULT_BRIDGE_HOST = '127.0.0.1'
DEFAULT_BRIDGE_PORT = 9226


@dataclass(frozen=True)
class ProxyConfig:
    scheme: str
    host: str
    port: int
    username: str = ''
    password: str = ''

    def masked_display(self) -> str:
        auth = '***@' if (self.username or self.password) else ''
        return f'{self.scheme}://{auth}{self.host}:{self.port}'

    def auth_header_value(self) -> str | None:
        if not (self.username or self.password):
            return None
        token = base64.b64encode(f'{self.username}:{self.password}'.encode('utf-8')).decode('ascii')
        return f'Basic {token}'

    def fingerprint(self) -> str:
        raw = f'{self.scheme}|{self.host}|{self.port}|{self.username}|{self.password}'
        return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]


def parse_proxy_url(raw: str | None) -> ProxyConfig | None:
    """Parse `http://user:pass@host:port` or bare `user:pass@host:port` into ProxyConfig."""
    text = (raw or '').strip()
    if not text:
        return None
    if '://' not in text:
        text = 'http://' + text
    parsed = urllib.parse.urlsplit(text)
    scheme = (parsed.scheme or 'http').lower()
    if scheme not in ('http', 'https'):
        raise ValueError(f'Unsupported proxy scheme "{scheme}". Use http://user:pass@host:port.')
    host = (parsed.hostname or '').strip()
    if not host:
        raise ValueError('Proxy URL missing hostname.')
    port = parsed.port
    if not port or port <= 0 or port > 65535:
        raise ValueError('Proxy URL missing valid port.')
    username = urllib.parse.unquote(parsed.username or '')
    password = urllib.parse.unquote(parsed.password or '')
    return ProxyConfig(scheme=scheme, host=host, port=port, username=username, password=password)


def _read_dotenv_key(key: str, base_dir: Path | None = None) -> str:
    env_val = (os.environ.get(key) or '').strip()
    if env_val:
        return env_val
    root = Path(base_dir) if base_dir else BASE_DIR
    env_file = root / '.env'
    if env_file.exists():
        return (warehouse_llm._parse_dotenv(env_file).get(key) or '').strip()
    return ''


def resolve_proxy_url(explicit: str | None = None, base_dir: Path | None = None) -> str:
    if explicit and explicit.strip():
        return explicit.strip()
    return _read_dotenv_key('ALIBABA_PROXY_URL', base_dir=base_dir)


def resolve_bridge_port(explicit: int | None = None, base_dir: Path | None = None) -> int:
    if explicit is not None and int(explicit) > 0:
        return int(explicit)
    raw = _read_dotenv_key('ALIBABA_PROXY_BRIDGE_PORT', base_dir=base_dir)
    if raw:
        try:
            port = int(raw)
            if 1024 <= port <= 65535:
                return port
        except ValueError:
            pass
    return DEFAULT_BRIDGE_PORT


def build_chrome_proxy_flags(bridge_url: str | None) -> list[str]:
    if not bridge_url:
        return []
    return [
        f'--proxy-server={bridge_url}',
        '--proxy-bypass-list=127.0.0.1;localhost;<-loopback>',
    ]


def is_bridge_listening(port: int = DEFAULT_BRIDGE_PORT, host: str = DEFAULT_BRIDGE_HOST, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _load_bridge_state(state_path: Path = BRIDGE_STATE_FILE) -> dict:
    if not state_path.exists():
        return {}
    try:
        return json.loads(state_path.read_text(encoding='utf-8'))
    except Exception:
        return {}


def _save_bridge_state(data: dict, state_path: Path = BRIDGE_STATE_FILE) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2), encoding='utf-8')
    os.replace(tmp, state_path)


def _terminate_pid(pid: int) -> None:
    if not pid or pid <= 0 or pid == os.getpid():
        return
    try:
        if sys.platform == 'win32':
            subprocess.run(
                ['taskkill', '/PID', str(pid), '/F'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
            )
        else:
            os.kill(pid, signal.SIGTERM)
    except Exception:
        pass


def _spawn_detached_bridge(port: int, base_dir: Path) -> None:
    exe = Path(sys.executable)
    if sys.platform == 'win32':
        pythonw = exe.with_name('pythonw.exe')
        if pythonw.exists():
            exe = pythonw
    cmd = [
        str(exe),
        str(Path(__file__).resolve()),
        'serve',
        '--port', str(port),
        '--base-dir', str(base_dir),
    ]
    kwargs: dict = {
        'stdin': subprocess.DEVNULL,
        'stdout': subprocess.DEVNULL,
        'stderr': subprocess.DEVNULL,
    }
    if sys.platform == 'win32':
        # Note: DETACHED_PROCESS and CREATE_NO_WINDOW are mutually exclusive on Windows;
        # pythonw.exe has no console window and DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        # ensures closing run_automation.bat never kills the background proxy bridge.
        kwargs['creationflags'] = (
            getattr(subprocess, 'DETACHED_PROCESS', 0)
            | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
        )
        kwargs['close_fds'] = True
    subprocess.Popen(cmd, **kwargs)


def ensure_proxy_bridge_running(
    proxy_url: str | None = None,
    bridge_port: int | None = None,
    base_dir: Path | None = None,
    wait_s: float = 4.0,
) -> tuple[str | None, str]:
    """Ensure loopback proxy bridge is running when ALIBABA_PROXY_URL is set.

    Returns `(bridge_url, masked_upstream)` or `(None, '')` if no proxy is configured.
    """
    root = Path(base_dir) if base_dir else BASE_DIR
    raw = resolve_proxy_url(explicit=proxy_url, base_dir=root)
    if not raw:
        return None, ''
    cfg = parse_proxy_url(raw)
    assert cfg is not None
    port = resolve_bridge_port(explicit=bridge_port, base_dir=root)
    state_path = root / 'data' / 'proxy_bridge.json'

    if is_bridge_listening(port):
        st = _load_bridge_state(state_path)
        if st.get('upstream_hash') == cfg.fingerprint() and int(st.get('port') or 0) == port:
            return f'http://{DEFAULT_BRIDGE_HOST}:{port}', cfg.masked_display()
        # Proxy config changed in .env -> recycle old bridge if we own its PID
        old_pid = int(st.get('pid') or 0)
        if old_pid:
            _terminate_pid(old_pid)
            deadline = time.time() + 2.0
            while time.time() < deadline and is_bridge_listening(port, timeout=0.2):
                time.sleep(0.15)

    _spawn_detached_bridge(port=port, base_dir=root)
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if is_bridge_listening(port, timeout=0.3):
            return f'http://{DEFAULT_BRIDGE_HOST}:{port}', cfg.masked_display()
        time.sleep(0.15)
    raise RuntimeError(f'Local proxy bridge failed to start on {DEFAULT_BRIDGE_HOST}:{port}.')


async def _pipe_stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            if writer.can_write_eof():
                writer.write_eof()
        except Exception:
            pass


def _rewrite_http_headers(header_block: bytes, auth_value: str | None) -> bytes:
    """Inject Proxy-Authorization and close-connection headers on an HTTP proxy request."""
    lines = header_block.split(b'\r\n')
    if not lines:
        return header_block
    request_line = lines[0]
    out_lines = [request_line]
    for line in lines[1:]:
        if not line:
            continue
        low = line.lower()
        if low.startswith((b'proxy-authorization:', b'proxy-connection:', b'connection:')):
            continue
        out_lines.append(line)
    if auth_value:
        out_lines.append(f'Proxy-Authorization: {auth_value}'.encode('ascii'))
    out_lines.append(b'Proxy-Connection: close')
    out_lines.append(b'Connection: close')
    return b'\r\n'.join(out_lines) + b'\r\n\r\n'


async def _handle_client(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    cfg: ProxyConfig,
    connect_timeout: float = 20.0,
) -> None:
    upstream_writer: asyncio.StreamWriter | None = None
    try:
        try:
            raw_head = await asyncio.wait_for(client_reader.readuntil(b'\r\n\r\n'), timeout=15.0)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
            return

        header_block = raw_head[:-4]
        first_line = header_block.split(b'\r\n', 1)[0].decode('latin-1', errors='replace')
        parts = first_line.split(' ')
        if len(parts) < 3:
            client_writer.write(b'HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n')
            await client_writer.drain()
            return

        method, target, _version = parts[0].upper(), parts[1], parts[2]
        auth_value = cfg.auth_header_value()

        try:
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(cfg.host, cfg.port),
                timeout=connect_timeout,
            )
        except Exception:
            client_writer.write(b'HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n')
            await client_writer.drain()
            return

        if method == 'CONNECT':
            connect_lines = [
                f'CONNECT {target} HTTP/1.1',
                f'Host: {target}',
                'Proxy-Connection: keep-alive',
            ]
            if auth_value:
                connect_lines.append(f'Proxy-Authorization: {auth_value}')
            upstream_writer.write(('\r\n'.join(connect_lines) + '\r\n\r\n').encode('ascii'))
            await upstream_writer.drain()

            try:
                up_resp = await asyncio.wait_for(upstream_reader.readuntil(b'\r\n\r\n'), timeout=connect_timeout)
            except Exception:
                client_writer.write(b'HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n')
                await client_writer.drain()
                return

            client_writer.write(up_resp)
            await client_writer.drain()
            status_line = up_resp.split(b'\r\n', 1)[0]
            if b' 200' not in status_line:
                return

            await asyncio.gather(
                _pipe_stream(client_reader, upstream_writer),
                _pipe_stream(upstream_reader, client_writer),
                return_exceptions=True,
            )
        else:
            rewritten = _rewrite_http_headers(header_block, auth_value)
            upstream_writer.write(rewritten)
            await upstream_writer.drain()
            await asyncio.gather(
                _pipe_stream(client_reader, upstream_writer),
                _pipe_stream(upstream_reader, client_writer),
                return_exceptions=True,
            )
    except Exception:
        pass
    finally:
        for w in (upstream_writer, client_writer):
            if w is not None:
                try:
                    w.close()
                except Exception:
                    pass


async def start_bridge_server(
    cfg: ProxyConfig,
    host: str = DEFAULT_BRIDGE_HOST,
    port: int = DEFAULT_BRIDGE_PORT,
) -> asyncio.AbstractServer:
    return await asyncio.start_server(
        lambda r, w: _handle_client(r, w, cfg),
        host=host,
        port=port,
        limit=128 * 1024,
    )


async def _serve_forever(cfg: ProxyConfig, port: int, base_dir: Path) -> None:
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _loop, _ctx: None)
    server = await start_bridge_server(cfg, host=DEFAULT_BRIDGE_HOST, port=port)
    _save_bridge_state(
        {
            'pid': os.getpid(),
            'host': DEFAULT_BRIDGE_HOST,
            'port': port,
            'upstream_masked': cfg.masked_display(),
            'upstream_hash': cfg.fingerprint(),
            'started_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        },
        state_path=base_dir / 'data' / 'proxy_bridge.json',
    )
    async with server:
        await server.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description='Warehouse Agent loopback proxy bridge for Chrome :9225')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_serve = sub.add_parser('serve', help='Run the loopback proxy bridge in the foreground')
    p_serve.add_argument('--port', type=int, default=None)
    p_serve.add_argument('--base-dir', default=str(BASE_DIR))

    p_status = sub.add_parser('status', help='Check loopback proxy bridge status')
    p_status.add_argument('--port', type=int, default=None)
    p_status.add_argument('--base-dir', default=str(BASE_DIR))

    args = parser.parse_args()
    base_dir = Path(args.base_dir)

    if args.cmd == 'status':
        raw = resolve_proxy_url(base_dir=base_dir)
        if not raw:
            print('Proxy: DIRECT (ALIBABA_PROXY_URL not configured)')
            return 0
        cfg = parse_proxy_url(raw)
        assert cfg is not None
        port = resolve_bridge_port(explicit=args.port, base_dir=base_dir)
        up = is_bridge_listening(port)
        print(f'Proxy Bridge: {"ONLINE" if up else "OFFLINE"} (http://{DEFAULT_BRIDGE_HOST}:{port} -> {cfg.masked_display()})')
        return 0 if up else 1

    if args.cmd == 'serve':
        raw = resolve_proxy_url(base_dir=base_dir)
        if not raw:
            print('ERROR: ALIBABA_PROXY_URL is not set in environment or .env', file=sys.stderr)
            return 1
        cfg = parse_proxy_url(raw)
        assert cfg is not None
        port = resolve_bridge_port(explicit=args.port, base_dir=base_dir)
        asyncio.run(_serve_forever(cfg, port=port, base_dir=base_dir))
        return 0

    return 0


if __name__ == '__main__':
    raise SystemExit(main())
