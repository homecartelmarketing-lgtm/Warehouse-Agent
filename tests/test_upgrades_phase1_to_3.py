import base64
import datetime
import io
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import openpyxl
import pytest

import alibaba_agent
import warehouse_jobs
import warehouse_quotes
import warehouse_safety
import warehouse_specs
import warehouse_state
import warehouse_telegram
import warehouse_ui


def test_geo_stopwords_fix_false_duplicate_skips_and_preserve_real_dupes():
    # Previously falsely skipped because of "Shandong" / "Qingdao"
    assert not warehouse_safety.is_duplicate_company(
        'Shandong Jigu Steel Structure Co., Ltd.',
        'SKST(Shandong) Steel Structure Co., Ltd.',
    )
    assert not warehouse_safety.is_duplicate_company(
        'Shandong Mingde Steel Structure Co., Ltd.',
        'SKST(Shandong) Steel Structure Co., Ltd.',
    )
    assert not warehouse_safety.is_duplicate_company(
        'Qingdao Steel Building Co., Ltd.',
        'Qingdao Senwang Steel Structure Building Stock Co. Ltd.',
    )
    # True duplicate under different Alibaba subdomain MUST still be caught
    assert warehouse_safety.is_duplicate_company(
        'Qingdao Senwang Steel Structure Building Stock Co. Ltd.',
        'Qingdao Senwang Steel Structure Stock Co., Ltd.',
    )


def test_trading_company_rejected_and_factory_scoring_promotes_tier1():
    ok, why = warehouse_safety.heuristic_screen_supplier(
        {'Company_Name': 'Shanxi Hongbo Trading Co., Ltd.', 'Verified_Audit': 'Verified Manufacturer', 'Factory_Area_m2': '10000'},
        ['steel structure warehouse'],
    )
    assert ok is False
    assert 'trading' in why.lower()

    strong_score, strong_tier = warehouse_safety.score_factory({
        'Verified_Audit': 'TUV Rheinland',
        'Factory_Area_m2': '66981',
        'RD_Engineers': '40',
        'Alibaba_Years': '8',
        'Response_Time': '<=1h',
        'Nearest_FOB_Port': 'Dalian',
    })
    assert strong_score >= 90
    assert strong_tier == 'Tier 1'

    small_score, small_tier = warehouse_safety.score_factory({
        'Verified_Audit': 'Verified Manufacturer',
        'Factory_Area_m2': '4000',
        'RD_Engineers': '1',
        'Alibaba_Years': '1',
        'Response_Time': '<=12h',
        'Nearest_FOB_Port': '',
    })
    assert small_score < 40
    assert small_tier == 'Tier 2'


def test_followup_candidates_only_includes_silent_sent_ge_3_days():
    rows = [
        {'Rank': '1', 'Tier': 'Tier 1', 'Company_Name': 'Old Silent Factory', 'Outreach_Status': 'Sent', 'Date_Sent': '2026-12-10'},
        {'Rank': '2', 'Tier': 'Tier 2', 'Company_Name': 'Recent Sent Factory', 'Outreach_Status': 'Sent', 'Date_Sent': '2026-12-15'},
        {'Rank': '3', 'Tier': 'Tier 1', 'Company_Name': 'Already Followed Up', 'Outreach_Status': 'Sent', 'Date_Sent': '2026-12-09'},
        {'Rank': '4', 'Tier': 'Tier 1', 'Company_Name': 'Already Quoted', 'Outreach_Status': 'Quoted', 'Date_Sent': '2026-12-09'},
    ]
    state = {'followup_sent': {'Already Followed Up': '2026-12-13'}}
    cands = warehouse_jobs.find_followup_candidates(rows, state, today=datetime.date(2026, 12, 16), min_days=3)
    assert [c['Company_Name'] for c in cands] == ['Old Silent Factory']


def test_quote_xlsx_parser_red_flags_landed_cost_and_export(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['Item', 'Grade', 'Weight (Tons)', 'Unit Price (USD/Ton)', 'Total (USD)'])
    ws.append(['Main H-Steel Frame', 'Q355B', '38', '$815/ton', '$30,970'])
    ws.append(['Total Base Steel FOB Qingdao', 'Q355B', '38 tons', 'All-in $895/ton', '$34,010'])
    ws.append(['Shipping', '4 x 40HQ containers', 'Lead time: 30 days', '', ''])
    quote_path = tmp_path / 'sample_quote.xlsx'
    wb.save(str(quote_path))

    parsed = warehouse_quotes.parse_quote_file(quote_path, company='Test Steel Co', use_llm=False)
    assert parsed['fields'].get('Containers_40HQ') == '4'
    assert parsed['fields'].get('Lead_Time_Days') == '30'
    # 38 tons < 45 T min expected for 75 m/s typhoon wind -> triggers thin-steel red flag
    assert any('Thin steel' in f for f in parsed['red_flags'])

    # Test scorecard & formatted .xlsx export
    csv_rows = [
        {
            'Rank': '0', 'Tier': 'Benchmark', 'Company_Name': 'Sherry Ref',
            'Outreach_Status': 'Quoted (Ref Only)', 'All_In_USD_per_Ton': '917.22',
            'Base_Steel_FOB_USD': '63820.19', 'Total_Steel_Tons': '69.58', 'Containers_40HQ': '4',
        },
        {
            'Rank': '1', 'Tier': 'Tier 1', 'Company_Name': 'Strong Factory Co',
            'Nearest_FOB_Port': 'Qingdao', 'Verified_Audit': 'SGS Group',
            'Outreach_Status': 'Quoted', 'Q355B_USD_per_Ton': '805', 'Total_Steel_Tons': '64',
            'Base_Steel_FOB_USD': '56320', 'All_In_USD_per_Ton': '880', 'Containers_40HQ': '4',
        },
    ]
    specs = warehouse_specs.load_specs(tmp_path)
    sc = warehouse_quotes.build_scorecard_rows(csv_rows, specs)
    assert len(sc) == 2
    strong = next(x for x in sc if not x['is_benchmark'])
    assert strong['verdict'] == 'Strong'
    assert strong['est_freight_usd'] == 4 * 2200
    assert strong['est_landed_ph_usd'] > strong['base_fob_usd']

    xlsx_bytes = warehouse_quotes.export_comparison_xlsx(csv_rows, specs)
    wb_out = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert 'Quote Scorecard' in wb_out.sheetnames
    assert 'Full Pipeline' in wb_out.sheetnames


def test_specs_save_syncs_template_and_blocks_quotation_drawings(tmp_path):
    updated = warehouse_specs.save_specs({'daily_cap': 20, 'width_m': 22.0, 'length_m': 70.0}, base_dir=tmp_path)
    assert updated['daily_cap'] == 20
    tpl = (tmp_path / 'rfq_template.txt').read_text(encoding='utf-8')
    assert '22m x 70m' in tpl

    ok, err = warehouse_specs.validate_drawing_filename('reference_quotation.pdf')
    assert not ok
    assert 'Blocked' in err

    ok2, _ = warehouse_specs.validate_drawing_filename('new_warehouse_plan.png')
    assert ok2


def test_telegram_commands_pause_resume_status_and_quotes(tmp_path):
    (tmp_path / 'data').mkdir(parents=True)
    alibaba_agent.save_csv(tmp_path / 'suppliers_shortlist.csv', [
        {'Rank': '1', 'Tier': 'Tier 1', 'Company_Name': 'Alpha Steel', 'Outreach_Status': 'Quoted', 'All_In_USD_per_Ton': '885', 'Base_Steel_FOB_USD': '53100', 'Total_Steel_Tons': '60', 'Containers_40HQ': '4'},
    ])
    assert 'PAUSED' in warehouse_telegram.handle_bot_command('/pause', base_dir=tmp_path)
    assert (tmp_path / 'data' / 'PAUSE_AUTOMATION').exists()
    assert 'BLOCKED' in warehouse_telegram.handle_bot_command('/send1', base_dir=tmp_path)
    assert 'RESUMED' in warehouse_telegram.handle_bot_command('/resume', base_dir=tmp_path)
    assert not (tmp_path / 'data' / 'PAUSE_AUTOMATION').exists()

    q_reply = warehouse_telegram.handle_bot_command('/quotes', base_dir=tmp_path)
    assert 'Alpha Steel' in q_reply
    assert '$885/T' in q_reply


def test_ui_new_endpoints_specs_drawing_upload_and_xlsx_export(tmp_path, monkeypatch):
    (tmp_path / 'ui').mkdir(parents=True)
    for name in ('index.html', 'styles.css', 'app.js'):
        (tmp_path / 'ui' / name).write_text((warehouse_ui.UI_DIR / name).read_text(encoding='utf-8'), encoding='utf-8')
    (tmp_path / 'data').mkdir(parents=True)
    alibaba_agent.save_csv(tmp_path / 'suppliers_shortlist.csv', [
        {'Rank': '1', 'Tier': 'Tier 1', 'Company_Name': 'Alpha Steel', 'Outreach_Status': 'Pending'},
    ])
    monkeypatch.setattr(warehouse_ui, '_probe_chrome', lambda _port: {
        'online': False, 'port': 9225, 'browser': '', 'tab_count': 0,
        'tabs': [], 'active_url': '', 'login_required': False, 'restricted': False,
    })

    srv = warehouse_ui.create_server(host='127.0.0.1', port=0, base_dir=tmp_path, hermes_profile_dir=tmp_path / 'none')
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    def _req(path, method='GET', body=None):
        data = json.dumps(body).encode('utf-8') if body is not None else None
        req = urllib.request.Request(f'http://127.0.0.1:{port}{path}', data=data, method=method)
        req.add_header('Content-Type', 'application/json')
        return urllib.request.urlopen(req, timeout=5)

    try:
        # Update daily cap to 20
        with _req('/api/specs', method='POST', body={'daily_cap': 20}) as r:
            assert r.status == 200
            assert json.loads(r.read())['specs']['daily_cap'] == 20

        # Reject Sherry/quotation PDF upload
        with pytest.raises(urllib.error.HTTPError) as exc:
            _req('/api/upload/drawing', method='POST', body={
                'filename': 'reference_quotation.pdf',
                'content_base64': base64.b64encode(b'%PDF-1.4').decode('ascii'),
            })
        assert exc.value.code == 400

        # Accept valid drawing PNG upload
        with _req('/api/upload/drawing', method='POST', body={
            'filename': 'warehouse_v2.png',
            'content_base64': base64.b64encode(b'\x89PNG\r\n\x1a\nfakepng').decode('ascii'),
        }) as r:
            assert r.status == 200
        assert (tmp_path / 'assets' / 'warehouse_v2.png').exists()

        # Export .xlsx works
        with _req('/api/export/quotes.xlsx') as r:
            assert r.status == 200
            blob = r.read()
            assert blob[:2] == b'PK'
    finally:
        srv.shutdown()
        srv.server_close()


def test_clear_needs_human_preserves_attachments():
    import warehouse_state

    st = warehouse_state._default_state()
    warehouse_state.flag_needs_human(st, {'cid': 'c1', 'reason': 'Outbound validator blocked draft: too long'})
    warehouse_state.flag_needs_human(st, {'cid': 'c1', 'reason': 'Supplier sent PDF attachment quote'})
    warehouse_state.flag_needs_human(st, {'cid': 'c2', 'reason': 'Outbound validator blocked draft'})

    removed = warehouse_state.clear_needs_human(st, 'c1')
    assert removed == 1
    assert len(st['needs_human']) == 2
    assert any(it['cid'] == 'c1' and 'PDF' in it['reason'] for it in st['needs_human'])
    assert any(it['cid'] == 'c2' for it in st['needs_human'])


def test_cmd_followup_passes_cid_and_only_marks_sent_on_true(tmp_path, monkeypatch):
    import argparse
    import alibaba_agent
    import warehouse_jobs
    import warehouse_state

    csv_path = tmp_path / 'suppliers_shortlist.csv'
    rows = [
        {
            'Rank': '1', 'Tier': 'Tier 1', 'Company_Name': 'Alpha Steel Co., Ltd.',
            'Outreach_Status': 'Sent', 'Date_Sent': '2026-12-01',
        },
        {
            'Rank': '2', 'Tier': 'Tier 1', 'Company_Name': 'Beta Steel Co., Ltd.',
            'Outreach_Status': 'Sent', 'Date_Sent': '2026-12-01',
        },
    ]
    alibaba_agent.save_csv(csv_path, rows)
    state_path = tmp_path / 'data' / 'warehouse_state.json'
    monkeypatch.setattr(warehouse_jobs, 'BASE_DIR', tmp_path)
    monkeypatch.setattr(warehouse_state, 'load_state', lambda p=state_path: warehouse_state._default_state() if not state_path.exists() else json.loads(state_path.read_text(encoding='utf-8')))
    monkeypatch.setattr(warehouse_state, 'save_state', lambda st, p=state_path: (state_path.parent.mkdir(parents=True, exist_ok=True), state_path.write_text(json.dumps(st), encoding='utf-8')))

    seen_args = []

    async def fake_run_reply(r_args):
        seen_args.append(r_args)
        if r_args.company == 'Alpha Steel Co., Ltd.':
            return {'status': 'not_found'}
        return {'ok': True, 'sent': True}

    monkeypatch.setattr(alibaba_agent, 'run_reply', fake_run_reply)
    args = argparse.Namespace(port=9225, profile_dir='', days=3, limit=2, daily_cap=15, send=True, ignore_pause=True)
    rc = warehouse_jobs.cmd_followup(args)
    assert rc == 0
    assert len(seen_args) == 2
    assert all(hasattr(a, 'cid') and a.cid == '' for a in seen_args)
    st = warehouse_state.load_state(state_path)
    assert 'Alpha Steel Co., Ltd.' not in st['followup_sent']
    assert 'Beta Steel Co., Ltd.' in st['followup_sent']
