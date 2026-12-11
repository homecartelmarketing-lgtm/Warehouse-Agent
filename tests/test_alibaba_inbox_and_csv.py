import alibaba_agent as aa

SAMPLE_ROWS = [
    {
        "Rank": "0",
        "Tier": "Benchmark",
        "Company_Name": "Shenyang Lanying Colored Steel / Liaoning Tianying (Sherry PDF)",
        "Profile_URL": "https://www.lanyingsteelstructure.com",
        "Outreach_Status": "Quoted (Ref Only)",
        "Notes": "",
    },
    {
        "Rank": "1",
        "Tier": "Tier 1",
        "Company_Name": "Qingdao Senwang Steel Structure Building Stock Co. Ltd.",
        "Profile_URL": "https://qdsenwangsteel.en.alibaba.com/company_profile.html",
        "Outreach_Status": "Sent",
        "Notes": "",
    },
]


def test_match_thread_allowlist_and_benchmark_block():
    idx, row, why = aa.match_thread_to_row(
        {"cid": "c0", "company": "Liaoning Tianying (Sherry)", "sender": "Sherry"},
        SAMPLE_ROWS,
        {},
    )
    assert idx is None
    assert "benchmark" in why.lower()

    idx, row, why = aa.match_thread_to_row(
        {"cid": "c9", "company": "Random Unrelated Trading Co.", "sender": "Bob"},
        SAMPLE_ROWS,
        {},
    )
    assert idx is None
    assert "unmatched" in why.lower()

    idx, row, why = aa.match_thread_to_row(
        {"cid": "c1", "company": "Qingdao Senwang Steel Structure Building", "sender": "Amy"},
        SAMPLE_ROWS,
        {},
    )
    assert idx == 1
    assert row is not None and row["Rank"] == "1"

    # Synthetic positional dom-* CID must NEVER override unmatched company via cid_to_company
    poisoned_state = {"cid_to_company": {"dom-0": SAMPLE_ROWS[1]["Company_Name"]}}
    idx, row, why = aa.match_thread_to_row(
        {"cid": "dom-0", "company": "Unrelated Curtain Factory", "sender": "Lee"},
        SAMPLE_ROWS,
        poisoned_state,
    )
    assert idx is None
    assert "unmatched" in why.lower()


def test_decide_thread_action_skips_when_last_message_is_manual_buyer_reply():
    row = dict(SAMPLE_ROWS[1])
    state = {"last_hash": {}, "reply_counts_by_day": {}, "breakdown_followup_sent": {}, "needs_human": []}
    act = aa.decide_thread_action(
        row,
        {
            "cid": "c1",
            "inbound_text": "Could you confirm clear height?",
            "last_sender_is_buyer": True,
            "messages": [
                {"role": "supplier", "text": "Could you confirm clear height?"},
                {"role": "buyer", "text": "Yes, 10m clear height base."},
            ],
            "attachments": [],
        },
        state,
        today="2026-12-11",
        approved_rules=[],
        use_llm=False,
    )
    assert act["action"] == "skip"
    assert "already replied" in act["reason"].lower()


def test_should_commit_hash_requires_live_send_and_success():
    assert aa._should_commit_thread_hash("reply", live_send=False, send_ok=True) is False
    assert aa._should_commit_thread_hash("reply", live_send=True, send_ok=False) is False
    assert aa._should_commit_thread_hash("reply", live_send=True, send_ok=True) is True
    assert aa._should_commit_thread_hash("skip", live_send=False, send_ok=False) is False
    assert aa._should_commit_thread_hash("needs_human", live_send=True, send_ok=False) is True


def test_merge_quote_updates_csv_fields_non_destructively():
    row = dict(SAMPLE_ROWS[1])
    updated, changed = aa.merge_quote_into_row(
        row,
        {
            "Q355B_USD_per_Ton": "810.00",
            "Total_Steel_Tons": "65.00",
            "Base_Steel_FOB_USD": "52650.00",
            "is_complete_itemized": True,
        },
    )
    assert changed is True
    assert updated["Q355B_USD_per_Ton"] == "810.00"
    assert updated["Total_Steel_Tons"] == "65.00"
    assert updated["Outreach_Status"] == "Quoted"


def test_decide_thread_action_attachment_lumpsum_and_daily_cap(monkeypatch):
    row = dict(SAMPLE_ROWS[1])
    state = {
        "last_hash": {},
        "reply_counts_by_day": {},
        "breakdown_followup_sent": {},
        "needs_human": [],
    }

    # Attachment -> needs_human, NO auto-reply
    act = aa.decide_thread_action(
        row,
        {"cid": "c1", "inbound_text": "See attached BOQ", "attachments": [{"name": "quote.pdf", "type": "file"}]},
        state,
        today="2026-12-11",
        approved_rules=[],
        use_llm=False,
    )
    assert act["action"] == "needs_human"
    assert act["reply_text"] == ""

    # Incomplete lump-sum quote -> 1 follow-up, second time -> needs_human
    monkeypatch.setattr(aa.warehouse_llm, "call_llm_json", lambda *a, **kw: {})
    monkeypatch.setattr(
        aa.warehouse_llm,
        "draft_supplier_reply",
        lambda *a, **kw: {
            "should_reply": True,
            "reply_text": "Could you please provide itemized Q355B USD/ton and total tonnage on Alibaba?",
            "needs_human": False,
            "reason": "followup",
        },
    )
    act1 = aa.decide_thread_action(
        row,
        {"cid": "c1", "inbound_text": "Roughly USD 35/m2 total", "attachments": []},
        state,
        today="2026-12-11",
        approved_rules=[],
        use_llm=True,
    )
    assert act1["action"] == "reply"
    assert act1["mode"] == "breakdown_followup"

    state["breakdown_followup_sent"]["c1"] = True
    act2 = aa.decide_thread_action(
        row,
        {"cid": "c1", "inbound_text": "Still around $36/m2", "attachments": []},
        state,
        today="2026-12-11",
        approved_rules=[],
        use_llm=True,
    )
    assert act2["action"] == "needs_human"

    # Daily cap (>= 3 replies/day) -> needs_human
    state["reply_counts_by_day"] = {"2026-12-11": {"c1": 3}}
    act3 = aa.decide_thread_action(
        row,
        {"cid": "c1", "inbound_text": "What is the wind speed again?", "attachments": []},
        state,
        today="2026-12-11",
        approved_rules=[],
        use_llm=True,
    )
    assert act3["action"] == "needs_human"
    assert "daily cap" in act3["reason"].lower()
