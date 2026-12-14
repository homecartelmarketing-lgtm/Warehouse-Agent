import asyncio
import base64
from pathlib import Path

import pytest

import alibaba_agent
import warehouse_proxy


def test_parse_proxy_url_supports_bare_and_http_and_masks_credentials():
    cfg1 = warehouse_proxy.parse_proxy_url('alice:s3cr3t_pass@proxy.example.com:1111')
    assert cfg1 is not None
    assert cfg1.scheme == 'http'
    assert cfg1.host == 'proxy.example.com'
    assert cfg1.port == 1111
    assert cfg1.username == 'alice'
    assert cfg1.password == 's3cr3t_pass'
    assert cfg1.masked_display() == 'http://***@proxy.example.com:1111'
    assert 'alice' not in cfg1.masked_display()
    assert 's3cr3t_pass' not in cfg1.masked_display()

    expected_token = base64.b64encode(b'alice:s3cr3t_pass').decode('ascii')
    assert cfg1.auth_header_value() == f'Basic {expected_token}'

    cfg2 = warehouse_proxy.parse_proxy_url('http://proxy.example.com:8080')
    assert cfg2 is not None
    assert cfg2.auth_header_value() is None
    assert cfg2.masked_display() == 'http://proxy.example.com:8080'

    assert warehouse_proxy.parse_proxy_url('') is None
    with pytest.raises(ValueError):
        warehouse_proxy.parse_proxy_url('socks5://proxy.example.com:1080')


def test_build_chrome_launch_cmd_injects_loopback_proxy_without_credentials(tmp_path):
    cmd = alibaba_agent._build_chrome_launch_cmd(
        'chrome.exe',
        tmp_path / 'prof',
        9225,
        'https://i.alibaba.com/',
        proxy_bridge_url='http://127.0.0.1:9226',
    )
    assert '--proxy-server=http://127.0.0.1:9226' in cmd
    assert '--proxy-bypass-list=127.0.0.1;localhost;<-loopback>' in cmd
    assert cmd[-1] == 'https://i.alibaba.com/'

    cmd_direct = alibaba_agent._build_chrome_launch_cmd(
        'chrome.exe',
        tmp_path / 'prof',
        9225,
        'https://i.alibaba.com/',
        proxy_bridge_url=None,
    )
    assert not any(arg.startswith('--proxy-server=') for arg in cmd_direct)


def test_local_bridge_forwards_connect_and_http_with_basic_auth():
    captured_requests: list[bytes] = []

    async def _run():
        async def mock_upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
            try:
                head = await reader.readuntil(b'\r\n\r\n')
                captured_requests.append(head)
                if head.startswith(b'CONNECT '):
                    writer.write(b'HTTP/1.1 200 Connection Established\r\n\r\n')
                    await writer.drain()
                    payload = await reader.read(64)
                    writer.write(b'ECHO:' + payload)
                    await writer.drain()
                else:
                    writer.write(b'HTTP/1.1 200 OK\r\nContent-Length: 4\r\nConnection: close\r\n\r\nPONG')
                    await writer.drain()
            finally:
                writer.close()

        upstream_srv = await asyncio.start_server(mock_upstream, host='127.0.0.1', port=0)
        up_port = upstream_srv.sockets[0].getsockname()[1]

        cfg = warehouse_proxy.ProxyConfig(
            scheme='http',
            host='127.0.0.1',
            port=up_port,
            username='user1',
            password='pw1',
        )
        bridge_srv = await warehouse_proxy.start_bridge_server(cfg, host='127.0.0.1', port=0)
        br_port = bridge_srv.sockets[0].getsockname()[1]

        try:
            # 1) HTTPS CONNECT tunnel test
            r, w = await asyncio.open_connection('127.0.0.1', br_port)
            w.write(b'CONNECT www.alibaba.com:443 HTTP/1.1\r\nHost: www.alibaba.com:443\r\n\r\n')
            await w.drain()
            resp_head = await r.readuntil(b'\r\n\r\n')
            assert b'200 Connection Established' in resp_head
            w.write(b'HELLO_TLS')
            await w.drain()
            echoed = await r.read(64)
            assert echoed == b'ECHO:HELLO_TLS'
            w.close()

            # 2) Plain HTTP proxy request test
            r2, w2 = await asyncio.open_connection('127.0.0.1', br_port)
            w2.write(b'GET http://example.com/test HTTP/1.1\r\nHost: example.com\r\n\r\n')
            await w2.drain()
            resp2 = await r2.read(4096)
            assert resp2.endswith(b'PONG')
            w2.close()
        finally:
            bridge_srv.close()
            upstream_srv.close()
            await bridge_srv.wait_closed()
            await upstream_srv.wait_closed()

    asyncio.run(_run())
    expected_auth = f'Proxy-Authorization: {warehouse_proxy.ProxyConfig("http", "x", 1, "user1", "pw1").auth_header_value()}'.encode('ascii')
    assert len(captured_requests) == 2
    assert expected_auth in captured_requests[0]
    assert expected_auth in captured_requests[1]
