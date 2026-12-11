import json
import warehouse_jobs as wj


def test_keyword_rotation_cycles_cleanly():
    st = {}
    seen = [wj.next_keyword(st) for _ in range(len(wj.SEARCH_KEYWORDS) + 1)]
    assert seen[0] == seen[-1]
    assert len(set(seen[:-1])) == len(wj.SEARCH_KEYWORDS)


def test_watchdog_writes_health_snapshot_and_detects_pause(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "PAUSE_AUTOMATION").write_text("paused", encoding="utf-8")
    (tmp_path / "suppliers_shortlist.csv").write_text(
        "Rank,Tier,Company_Name,Outreach_Status\n"
        "0,Benchmark,Sherry Ref,Quoted (Ref Only)\n"
        "1,Tier 1,Senwang,Pending\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(wj, "_probe_cdp", lambda port: (False, "offline"))
    monkeypatch.setattr(wj.warehouse_llm, "load_qwen_credentials", lambda: ("sk-ok", "https://dashscope"))
    snap = wj.run_watchdog(tmp_path, port=9225)
    assert snap["cdp_online"] is False
    assert snap["paused"] is True
    assert snap["qwen_configured"] is True
    assert snap["csv_counts"]["Pending"] == 1
    out = tmp_path / "data" / "watchdog_status.json"
    assert json.loads(out.read_text(encoding="utf-8"))["paused"] is True
