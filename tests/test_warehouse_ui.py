import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import alibaba_agent
import warehouse_state
import warehouse_ui


def _seed_workspace(tmp_path: Path):
    (tmp_path / 'ui').mkdir(parents=True)
    for name in ('index.html', 'styles.css', 'app.js'):
        (tmp_path / 'ui' / name).write_text((warehouse_ui.UI_DIR / name).read_text(encoding='utf-8'), encoding='utf-8')

    (tmp_path / 'data').mkdir(parents=True)
    (tmp_path / 'docs').mkdir(parents=True)
    (tmp_path / 'docs' / 'learned_playbook.md').write_text(
        '### Approved Rules\n- Keep all messages inside Alibaba.\n- Confirm 75 m/s wind.\n\n'
        '### Pending Human Review\n- Ask for Sa 2.5 shot-blasting certificate.\n',
        encoding='utf-8',
    )
    (tmp_path / 'data' / 'warehouse_live.log').write_text(
        '[2026-12-14 15:00:00] [DRIVE] Cycle start\n[2026-12-14 15:01:00] [WATCH] Finished\n',
        encoding='utf-8',
    )
    (tmp_path / '.env').write_text(
        'ALIBABA_PROXY_URL=http://secretuser:topsecretpw@resi.example.com:1111\n',
        encoding='utf-8',
    )

    rows = [
        {
            'Rank': '0', 'Tier': 'Benchmark', 'Company_Name': 'Shenyang Lanying (Sherry PDF)',
            'Outreach_Status': 'Quoted (Ref Only)', 'All_In_USD_per_Ton': '917.22',
        },
        {
            'Rank': '1', 'Tier': 'Tier 1', 'Company_Name': 'Qingdao Senwang Steel Structure Co., Ltd.',
            'Nearest_FOB_Port': 'Qingdao', 'Outreach_Status': 'Quoted', 'Date_Sent': '2026-12-14',
            'Q355B_USD_per_Ton': '810', 'Total_Steel_Tons': '68', 'Base_Steel_FOB_USD': '59840',
            'All_In_USD_per_Ton': '880',
        },
        {
            'Rank': '2', 'Tier': 'Tier 2', 'Company_Name': 'Luoyang Huicheng Steel Structure Co., Ltd.',
            'Nearest_FOB_Port': 'Qingdao', 'Outreach_Status': 'Pending',
        },
    ]
    alibaba_agent.save_csv(tmp_path / 'suppliers_shortlist.csv', rows)

    hermes_profile = tmp_path / 'hermes_profile'
    cron_dir = hermes_profile / 'cron'
    cron_dir.mkdir(parents=True)
    (cron_dir / 'ticker_heartbeat').write_text('2026-12-14T15:25:00+08:00', encoding='utf-8')
    (cron_dir / 'jobs.json').write_text(json.dumps({
        'jobs': [
            {
                'id': 'j1', 'name': 'warehouse-autopilot', 'enabled': True, 'state': 'active',
                'schedule_display': '0 9-19 * * *', 'next_run_at': '2026-12-14T16:00:00+08:00',
                'last_run_at': '2026-12-14T15:00:00+08:00', 'last_status': 'ok', 'no_agent': True,
            },
            {
                'id': 'j2', 'name': 'warehouse-harvest', 'enabled': False, 'state': 'paused',
                'schedule_display': '15 9,14 * * *', 'next_run_at': '2026-12-11T14:15:00+08:00',
            },
        ]
    }), encoding='utf-8')
    return hermes_profile


def test_collect_dashboard_state_aggregates_and_masks_proxy_credentials(tmp_path, monkeypatch):
    hermes_profile = _seed_workspace(tmp_path)
    monkeypatch.delenv('ALIBABA_PROXY_URL', raising=False)
    monkeypatch.setattr(warehouse_ui, '_probe_chrome', lambda _port: {
        'online': True, 'port': 9225, 'browser': 'Chrome/159', 'tab_count': 1,
        'tabs': [{'title': 'Alibaba', 'url': 'https://i.alibaba.com/buyer/home'}],
        'active_url': 'https://i.alibaba.com/buyer/home', 'login_required': False, 'restricted': False,
    })

    state = warehouse_ui.collect_dashboard_state(
        base_dir=tmp_path, hermes_profile_dir=hermes_profile, cdp_port=9225,
    )
    serialized = json.dumps(state)
    assert 'secretuser' not in serialized
    assert 'topsecretpw' not in serialized
    assert state['proxy']['mode'] == 'proxy'
    assert state['proxy']['upstream_masked'] == 'http://***@resi.example.com:1111'

    assert state['schedule']['ticker_alive'] is True
    assert state['schedule']['jobs'][0]['name'] == 'warehouse-autopilot'
    assert state['pipeline']['counts']['total'] == 3
    assert state['pipeline']['counts']['quoted'] == 1
    assert state['pipeline']['counts']['pending'] == 1
    assert state['pipeline']['next_pending']['company'] == 'Luoyang Huicheng Steel Structure Co., Ltd.'
    assert state['pipeline']['rows'][1]['grade'] == 'green'
    assert state['attention']['playbook_approved_count'] == 2
    assert len(state['attention']['playbook_pending_rules']) == 1
    assert len(state['logs']) == 2


def test_dashboard_http_endpoints_and_security_guards(tmp_path, monkeypatch):
    hermes_profile = _seed_workspace(tmp_path)
    monkeypatch.delenv('ALIBABA_PROXY_URL', raising=False)
    monkeypatch.setattr(warehouse_ui, '_probe_chrome', lambda _port: {
        'online': False, 'port': 9225, 'browser': '', 'tab_count': 0,
        'tabs': [], 'active_url': '', 'login_required': False, 'restricted': False,
    })

    with pytest.raises(ValueError):
        warehouse_ui.create_server(host='0.0.0.0', port=0, base_dir=tmp_path)

    srv = warehouse_ui.create_server(
        host='127.0.0.1', port=0, base_dir=tmp_path, hermes_profile_dir=hermes_profile,
    )
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    def _req(path, method='GET', body=None, headers=None):
        data = json.dumps(body).encode('utf-8') if body is not None else None
        req = urllib.request.Request(f'http://127.0.0.1:{port}{path}', data=data, method=method)
        req.add_header('Content-Type', 'application/json')
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        return urllib.request.urlopen(req, timeout=5)

    try:
        # Static UI & JSON state
        with _req('/') as r:
            assert r.status == 200
            assert b'Warehouse Agent' in r.read()
        with _req('/api/state') as r:
            assert r.status == 200
            st = json.loads(r.read().decode('utf-8'))
            assert st['pipeline']['counts']['total'] == 3

        # Cross-origin POST blocked with 403
        with pytest.raises(urllib.error.HTTPError) as exc:
            _req('/api/action/pause', method='POST', body={}, headers={'Origin': 'https://evil.example'})
        assert exc.value.code == 403

        # Pause creates PAUSE_AUTOMATION and blocks drive-live-1
        with _req('/api/action/pause', method='POST', body={}) as r:
            assert r.status == 200
        assert (tmp_path / 'data' / 'PAUSE_AUTOMATION').exists()

        with pytest.raises(urllib.error.HTTPError) as exc:
            _req('/api/action/run', method='POST', body={'action': 'drive-live-1'})
        assert exc.value.code == 409

        # Resume removes PAUSE_AUTOMATION
        with _req('/api/action/resume', method='POST', body={}) as r:
            assert r.status == 200
        assert not (tmp_path / 'data' / 'PAUSE_AUTOMATION').exists()

        # Unknown action rejected with 400
        with pytest.raises(urllib.error.HTTPError) as exc:
            _req('/api/action/run', method='POST', body={'action': 'rm -rf'})
        assert exc.value.code == 400

        # Account restriction cooldown cannot be cleared without force=True
        ws_path = tmp_path / 'data' / 'warehouse_state.json'
        s = warehouse_state.load_state(ws_path)
        warehouse_state.set_cooldown(s, minutes=1440, reason='alibaba_account_restricted')
        warehouse_state.save_state(s, ws_path)

        with pytest.raises(urllib.error.HTTPError) as exc:
            _req('/api/action/clear-cooldown', method='POST', body={'force': False})
        assert exc.value.code == 409

        with _req('/api/action/clear-cooldown', method='POST', body={'force': True}) as r:
            assert r.status == 200
        assert not warehouse_state.is_cooldown_active(warehouse_state.load_state(ws_path))[0]
    finally:
        srv.shutdown()
        srv.server_close()
