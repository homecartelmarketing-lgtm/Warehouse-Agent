import datetime
import json

import pytest

import warehouse_jobs as wj


@pytest.fixture()
def drive_env(tmp_path, monkeypatch):
    """Isolated project dir + stubbed browser layer so cmd_drive never touches Chrome :9225."""
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(wj, "BASE_DIR", tmp_path)
    monkeypatch.setattr(wj, "_probe_cdp", lambda port: (True, "fake-chrome"))
    monkeypatch.setattr(wj.warehouse_llm, "load_qwen_credentials", lambda: ("sk-test", "https://dashscope"))
    monkeypatch.setattr(wj.warehouse_llm, "resolve_agy_exe", lambda: "")
    monkeypatch.setattr(wj.warehouse_state, "load_state", lambda *a, **k: dict(wj.warehouse_state._default_state()))
    monkeypatch.setattr(wj.warehouse_state, "save_state", lambda *a, **k: None)
    monkeypatch.setattr(wj.warehouse_safety, "is_automation_paused", lambda *a, **k: (False, ""))
    calls = {"search": [], "rfq": []}
    return tmp_path, calls


def _rows(monkeypatch, drive_env, statuses, day=None):
    _, calls = drive_env
    day = day or datetime.date.today().isoformat()
    rows = []
    for i, (tier, status) in enumerate(statuses, start=1):
        rows.append(
            {
                "Rank": str(i),
                "Tier": tier,
                "Company_Name": f"Factory {i}",
                "Outreach_Status": status,
                "Date_Sent": day if status.lower().startswith("sent") else "",
                "Profile_URL": f"https://f{i}.en.alibaba.com/company_profile.html",
            }
        )
    monkeypatch.setattr(wj.alibaba_agent, "load_csv", lambda path: list(rows))
    return rows


def test_keyword_rotation_uses_full_runbook_queue():
    assert len(wj.SEARCH_KEYWORDS) == 8
    st = {}
    seen = [wj.next_keyword(st) for _ in range(len(wj.SEARCH_KEYWORDS))]
    assert len(set(seen)) == len(wj.SEARCH_KEYWORDS)


def test_count_sent_on_day_counts_sent_and_verify_rows():
    rows = [
        {"Outreach_Status": "Sent", "Date_Sent": "2026-12-11"},
        {"Outreach_Status": "Sent (Verify)", "Date_Sent": "2026-12-11"},
        {"Outreach_Status": "Sent", "Date_Sent": "2026-12-10"},
        {"Outreach_Status": "Pending", "Date_Sent": ""},
        {"Outreach_Status": "Quoted", "Date_Sent": "2026-12-11"},
    ]
    assert wj.count_sent_on_day(rows, "2026-12-11") == 2


def test_plan_send_limit_math():
    assert wj.plan_send_limit(5, 0, 12, 3, dry_run=True) == 1
    assert wj.plan_send_limit(5, 0, 12, 3) == 3
    assert wj.plan_send_limit(2, 0, 12, 3) == 2
    assert wj.plan_send_limit(9, 10, 12, 3) == 2
    assert wj.plan_send_limit(9, 12, 12, 3) == 0
    assert wj.plan_send_limit(0, 0, 12, 3) == 0


def test_drive_skips_everything_when_paused(drive_env, monkeypatch):
    tmp_path, calls = drive_env
    monkeypatch.setattr(wj.warehouse_safety, "is_automation_paused", lambda *a, **k: (True, "PAUSE_AUTOMATION file present"))

    async def no_search(args):  # pragma: no cover - must not run
        calls["search"].append(args)
        return [], ""

    async def no_rfq(args):  # pragma: no cover - must not run
        calls["rfq"].append(args)

    monkeypatch.setattr(wj.alibaba_agent, "run_search", no_search)
    monkeypatch.setattr(wj.alibaba_agent, "run_rfq", no_rfq)

    args = _drive_args(tmp_path, send=True)
    assert wj.cmd_drive(args) == 0
    assert calls["search"] == [] and calls["rfq"] == []
    snap = json.loads((tmp_path / "data" / "drive_status.json").read_text(encoding="utf-8"))
    assert snap["skipped"] is True and "PAUSE_AUTOMATION" in snap["stop"]
    log_text = (tmp_path / "data" / "warehouse_live.log").read_text(encoding="utf-8")
    assert "Skipped cycle (paused" in log_text


def test_drive_tops_up_search_then_dry_run_single_fill(drive_env, monkeypatch):
    env = drive_env
    _rows(monkeypatch, env, [("Tier 2", "Pending"), ("Tier 2", "Pending"), ("Tier 1", "Sent")])
    tmp_path, calls = env

    async def fake_search(args):
        calls["search"].append(args)
        return [{"Company_Name": "New Factory"}], ""

    async def fake_rfq(args):
        calls["rfq"].append(args)

    monkeypatch.setattr(wj.alibaba_agent, "run_search", fake_search)
    monkeypatch.setattr(wj.alibaba_agent, "run_rfq", fake_rfq)

    wj.cmd_drive(_drive_args(tmp_path, send=False, min_pending=8, batch=3, daily_cap=12))

    assert len(calls["search"]) == 1
    assert calls["search"][0].verified_only is True
    assert calls["search"][0].query in wj.SEARCH_KEYWORDS
    assert len(calls["rfq"]) == 1
    assert calls["rfq"][0].send is False
    assert calls["rfq"][0].limit == 1
    assert calls["rfq"][0].include_non_pending is False


def test_drive_live_send_respects_batch_and_daily_cap(drive_env, monkeypatch):
    day = datetime.date.today().isoformat()
    statuses = [("Tier 2", "Pending")] * 10 + [("Tier 1", "Sent")] * 10
    _rows(monkeypatch, drive_env, statuses, day=day)
    tmp_path, calls = drive_env

    async def fake_search(args):
        calls["search"].append(args)
        return [], ""

    async def fake_rfq(args):
        calls["rfq"].append(args)

    monkeypatch.setattr(wj.alibaba_agent, "run_search", fake_search)
    monkeypatch.setattr(wj.alibaba_agent, "run_rfq", fake_rfq)

    # 10 already sent today, cap 12 -> only 2 more allowed even though batch=3
    wj.cmd_drive(_drive_args(tmp_path, send=True, min_pending=8, batch=3, daily_cap=12))
    assert calls["search"] == []  # queue already healthy at 10 Pending
    assert len(calls["rfq"]) == 1
    assert calls["rfq"][0].send is True
    assert calls["rfq"][0].limit == 2
    assert calls["rfq"][0].delay >= 8.0
    assert calls["rfq"][0].drawing == [] and calls["rfq"][0].no_attachments is False


def test_drive_holds_sends_when_daily_cap_exhausted(drive_env, monkeypatch):
    day = datetime.date.today().isoformat()
    _rows(monkeypatch, drive_env, [("Tier 2", "Pending")] * 4 + [("Tier 1", "Sent")] * 12, day=day)
    tmp_path, calls = drive_env

    async def fake_search(args):
        calls["search"].append(args)
        return [], ""

    async def fake_rfq(args):
        calls["rfq"].append(args)

    monkeypatch.setattr(wj.alibaba_agent, "run_search", fake_search)
    monkeypatch.setattr(wj.alibaba_agent, "run_rfq", fake_rfq)

    wj.cmd_drive(_drive_args(tmp_path, send=True, min_pending=8, batch=3, daily_cap=12))
    assert len(calls["search"]) == 1  # queue is low, so discovery still tops up
    assert calls["rfq"] == []  # but the daily send cap blocks any live send
    snap = json.loads((tmp_path / "data" / "drive_status.json").read_text(encoding="utf-8"))
    assert snap["sent_now"] == 0


def test_maybe_recover_login_cooldown_guards(tmp_path, monkeypatch):
    import time

    (tmp_path / "data").mkdir()
    future = time.time() + 1800
    captcha_state = {"pause_until": future, "pause_reason": "alibaba_captcha"}
    assert wj.maybe_recover_login_cooldown(captcha_state, tmp_path, 9225) is captcha_state

    login_state = {"pause_until": future, "pause_reason": "alibaba_login_messenger"}
    monkeypatch.setattr(wj, "_probe_cdp", lambda port: (True, "Chrome"))
    called = []

    async def fake_check_ok(args):
        called.append(args.port)
        return 0

    monkeypatch.setattr(wj.alibaba_agent, "run_check_login", fake_check_ok)
    monkeypatch.setattr(wj.warehouse_state, "load_state", lambda *a, **k: {"pause_until": 0.0, "pause_reason": ""})
    recovered = wj.maybe_recover_login_cooldown(login_state, tmp_path, 9225)
    assert called == [9225]
    assert recovered["pause_until"] == 0.0

    # Never recover when PAUSE_AUTOMATION kill switch exists
    (tmp_path / "data" / "PAUSE_AUTOMATION").write_text("stop", encoding="utf-8")
    called.clear()
    wj.maybe_recover_login_cooldown(login_state, tmp_path, 9225)
    assert called == []

    # Never recover when account restriction appeal cooldown is active
    (tmp_path / "data" / "PAUSE_AUTOMATION").unlink()
    restricted_state = {"pause_until": future, "pause_reason": "alibaba_account_restricted"}
    assert wj.maybe_recover_login_cooldown(restricted_state, tmp_path, 9225) is restricted_state
    assert called == []

    # Must forward explicit profile_dir to run_check_login
    seen_profiles = []

    async def fake_check_profile(args):
        seen_profiles.append(getattr(args, "profile_dir", None))
        return 0

    monkeypatch.setattr(wj.alibaba_agent, "run_check_login", fake_check_profile)
    wj.maybe_recover_login_cooldown(login_state, tmp_path, 9225, profile_dir="C:/clean-acct")
    assert seen_profiles == ["C:/clean-acct"]


def test_drive_defaults_use_warmup_pacing_and_personalization(drive_env, monkeypatch):
    args = wj.build_parser().parse_args(["drive"])
    assert args.batch == 3
    assert args.daily_cap == 15
    assert args.delay == 30.0
    assert args.no_personalize is False

    day = datetime.date.today().isoformat()
    _rows(monkeypatch, drive_env, [("Tier 2", "Pending")] * 9, day=day)
    tmp_path, calls = drive_env

    async def fake_rfq(r_args):
        calls["rfq"].append(r_args)

    monkeypatch.setattr(wj.alibaba_agent, "run_rfq", fake_rfq)
    wj.cmd_drive(_drive_args(tmp_path, send=True, min_pending=8, batch=2, daily_cap=5))
    assert len(calls["rfq"]) == 1
    assert calls["rfq"][0].personalize is True
    assert calls["rfq"][0].backend == "qwen"


def _drive_args(base_dir, send, min_pending=8, batch=3, daily_cap=12):
    import argparse

    return argparse.Namespace(
        port=9225,
        tier="",
        min_pending=min_pending,
        batch=batch,
        daily_cap=daily_cap,
        delay=12.0,
        harvest_pages=1,
        harvest_profiles=6,
        backend="qwen",
        no_llm=False,
        no_harvest=False,
        send=send,
        ignore_pause=False,
    )
