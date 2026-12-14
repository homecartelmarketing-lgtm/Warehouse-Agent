import json
import os
import time

import warehouse_lock as wl
import warehouse_state as ws


def test_cdp_lock_mutual_exclusion_and_release(tmp_path):
    lf = tmp_path / "alibaba_9225.lock"
    with wl.cdp_lock("rfq", wait_seconds=0, lock_file=lf) as got1:
        assert got1 is True
        owner = wl.current_lock_owner(lf)
        assert owner is not None
        assert owner["job"] == "rfq"
        assert owner["pid"] == os.getpid()
        with wl.cdp_lock("watch", wait_seconds=0, lock_file=lf) as got2:
            assert got2 is False
    assert not lf.exists()


def test_cdp_lock_reclaims_corrupt_and_dead_pid_lock(tmp_path):
    lf = tmp_path / "alibaba_9225.lock"
    lf.write_text("{corrupt json", encoding="utf-8")
    with wl.cdp_lock("watch", lock_file=lf) as got:
        assert got is True
    assert not lf.exists()

    lf.write_text(
        json.dumps({"job": "old", "pid": 9999999, "started_at": time.time()}),
        encoding="utf-8",
    )
    with wl.cdp_lock("watch", lock_file=lf) as got:
        assert got is True
    assert not lf.exists()


def test_cdp_lock_reclaims_stale_lock(tmp_path):
    lf = tmp_path / "alibaba_9225.lock"
    lf.write_text(
        json.dumps({"job": "stuck", "pid": os.getpid(), "started_at": time.time() - 5000}),
        encoding="utf-8",
    )
    with wl.cdp_lock("watch", lock_file=lf, stale_seconds=60) as got:
        assert got is True


def test_state_corrupt_recovery_cooldown_and_reply_counts(tmp_path):
    sf = tmp_path / "state.json"
    sf.write_text("{truncated", encoding="utf-8")
    st = ws.load_state(sf)
    assert isinstance(st["last_hash"], dict)
    assert (tmp_path / "state.json.corrupt").exists()

    ws.set_cooldown(st, minutes=60, reason="captcha")
    active, reason = ws.is_cooldown_active(st)
    assert active is True
    assert "captcha" in reason

    assert ws.record_reply_sent(st, "cid-1", "2026-12-11") == 1
    assert ws.record_reply_sent(st, "cid-1", "2026-12-11") == 2
    assert ws.daily_reply_count(st, "cid-1", "2026-12-11") == 2

    ws.append_transcript(st, {"id": "t1", "inbound": "Hello"}, max_items=2)
    ws.append_transcript(st, {"id": "t2", "inbound": "Quote"}, max_items=2)
    ws.append_transcript(st, {"id": "t3", "inbound": "Followup"}, max_items=2)
    assert [t["id"] for t in st["transcripts"]] == ["t2", "t3"]

    ws.save_state(st, sf)
    st2 = ws.load_state(sf)
    assert st2["reply_counts_by_day"]["2026-12-11"]["cid-1"] == 2
    assert len(st2["transcripts"]) == 2


def test_clear_cooldown_safe_protects_account_restriction():
    st_restricted = {"pause_until": 9999999999.0, "pause_reason": "alibaba_account_restricted"}
    cleared, msg = ws.clear_cooldown_safe(st_restricted, force=False)
    assert cleared is False
    assert "restricted" in msg.lower()
    assert st_restricted["pause_reason"] == "alibaba_account_restricted"

    cleared_force, _ = ws.clear_cooldown_safe(st_restricted, force=True)
    assert cleared_force is True
    assert st_restricted["pause_until"] == 0.0
    assert st_restricted["pause_reason"] == ""

    st_login = {"pause_until": 9999999999.0, "pause_reason": "alibaba_login_required"}
    cleared_login, _ = ws.clear_cooldown_safe(st_login, force=False)
    assert cleared_login is True
    assert st_login["pause_until"] == 0.0
