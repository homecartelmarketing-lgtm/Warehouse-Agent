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


def test_resolve_profile_dir_and_restriction_gate(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_profile = tmp_path / "clean-env-profile"
    env_file.write_text(f"ALIBABA_CHROME_PROFILE={env_profile}\n", encoding="utf-8")
    monkeypatch.setattr(aa, "BASE_DIR", tmp_path)
    monkeypatch.delenv("ALIBABA_CHROME_PROFILE", raising=False)

    assert aa.resolve_profile_dir() == env_profile
    explicit = tmp_path / "explicit-profile"
    assert aa.resolve_profile_dir(str(explicit)) == explicit

    saved = []
    monkeypatch.setattr(aa.warehouse_state, "save_state", lambda s: saved.append(dict(s)))
    st = {}
    gate = aa._handle_url_gate(
        st,
        "https://login.alibaba.com/ac/disable_account_appeal.htm",
        login_reason="alibaba_login_on_contact_form",
        context="Contact Supplier form",
    )
    assert gate == "restricted"
    assert st["pause_reason"] == "alibaba_account_restricted"
    assert len(saved) == 1


def test_check_login_verifies_messenger_when_messenger_cooldown_active(monkeypatch):
    import argparse
    import asyncio
    from contextlib import contextmanager

    @contextmanager
    def fake_lock(*a, **kw):
        yield True

    visited = []

    class FakeCDP:
        def __init__(self, ws_url):
            self._cur = ""

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def goto(self, url, wait_s=4.0):
            visited.append(url)
            self._cur = (
                "https://login.alibaba.com/"
                if "messenger.htm" in url
                else "https://i.alibaba.com/"
            )

        async def eval_js(self, expr):
            return self._cur

    st = {"pause_until": 9999999999.0, "pause_reason": "alibaba_login_messenger"}
    saved = []
    monkeypatch.setattr(aa.warehouse_lock, "cdp_lock", fake_lock)
    monkeypatch.setattr(aa, "ensure_chrome_online", lambda *a, **kw: {"webSocketDebuggerUrl": "ws://fake"})
    monkeypatch.setattr(aa, "CDPSession", FakeCDP)
    monkeypatch.setattr(aa.warehouse_state, "load_state", lambda *a, **kw: dict(st))
    monkeypatch.setattr(aa.warehouse_state, "save_state", lambda s: saved.append(dict(s)))

    rc = asyncio.run(aa.run_check_login(argparse.Namespace(port=9225)))
    assert rc == 2
    assert any("i.alibaba.com" in u for u in visited)
    assert any("messenger.htm" in u for u in visited)
    assert saved == []  # Must NOT clear cooldown while Messenger redirects to login!


def test_run_rfq_uses_personalized_qwen_draft_per_supplier_and_valid_template(tmp_path, monkeypatch):
    import argparse
    import asyncio
    from contextlib import contextmanager
    from pathlib import Path

    # Verify default rfq_template.txt passes validate_initial_rfq
    tpl_path = Path(aa.DEFAULT_TEMPLATE)
    ok, err = aa.warehouse_safety.validate_initial_rfq(tpl_path.read_text(encoding="utf-8"))
    assert ok and err == ""

    csv_path = tmp_path / "shortlist.csv"
    aa.save_csv(
        csv_path,
        [
            {
                "Rank": "1",
                "Tier": "Tier 2",
                "Company_Name": "Qingdao Jinggang Building Co., Ltd.",
                "Nearest_FOB_Port": "Qingdao",
                "Verified_Audit": "TUV Rheinland",
                "Profile_URL": "https://jinggangbuilding.en.alibaba.com/company_profile.html",
                "Outreach_Status": "Pending",
            },
            {
                "Rank": "2",
                "Tier": "Tier 2",
                "Company_Name": "Shandong Jigu Steel Structure Co., Ltd.",
                "Nearest_FOB_Port": "Qingdao",
                "Verified_Audit": "SGS Group",
                "Profile_URL": "https://jigusteel.en.alibaba.com/company_profile.html",
                "Outreach_Status": "Pending",
            },
        ],
    )
    drawing = tmp_path / "warehouse_drawing.png"
    drawing.write_bytes(b"png")

    @contextmanager
    def fake_lock(*a, **kw):
        yield True

    filled_scripts = []

    class FakeCDP:
        def __init__(self, ws_url):
            self._url = ""

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def goto(self, url, wait_s=4.0):
            self._url = url

        async def eval_js(self, expr):
            if expr == "location.href":
                return self._url
            if "drag the slider" in expr:
                return False
            if "msgsend/contact.htm" in expr:
                return "https://message.alibaba.com/msgsend/contact.htm?id=1"
            if "HTMLTextAreaElement" in expr:
                filled_scripts.append(expr)
                return {"ok": True, "filledLen": 200, "recipient": "Sales", "hasSubmit": True}
            if "warehouse_drawing.png" in expr:
                return True
            return {}

        async def upload_file(self, sel, path):
            return True

    draft_calls = []

    def fake_draft(row, *, style_index=0, use_llm=True, backend="qwen"):
        draft_calls.append((row["Company_Name"], style_index, use_llm, backend))
        return (
            f"Hello {row['Company_Name']}, quote 18.5m x 64.0m 75 m/s Q355B warehouse on Alibaba Message Center.",
            "qwen-personalized",
        )

    monkeypatch.setattr(aa.warehouse_lock, "cdp_lock", fake_lock)
    monkeypatch.setattr(aa, "ensure_chrome_online", lambda *a, **kw: {"webSocketDebuggerUrl": "ws://fake"})
    monkeypatch.setattr(aa, "CDPSession", FakeCDP)
    monkeypatch.setattr(aa.warehouse_llm, "draft_personalized_rfq", fake_draft)
    monkeypatch.setattr(aa.warehouse_state, "load_state", lambda *a, **kw: dict(aa.warehouse_state._default_state()))
    monkeypatch.setattr(aa.warehouse_state, "save_state", lambda *a, **kw: None)

    args = argparse.Namespace(
        port=9225,
        profile_dir="",
        csv=str(csv_path),
        tier="",
        company="",
        limit=2,
        template=str(tpl_path),
        message="",
        message_file="",
        drawing=[str(drawing)],
        attachment=[],
        no_attachments=False,
        delay=8.0,
        personalize=True,
        no_llm=False,
        backend="qwen",
        also_broadcast_rfq=False,
        include_non_pending=False,
        send=False,
        yes=False,
        ignore_pause=False,
    )
    asyncio.run(aa.run_rfq(args))
    assert len(draft_calls) == 2
    assert draft_calls[0][1] != draft_calls[1][1]  # rotates style_index across suppliers
    assert "Qingdao Jinggang" in filled_scripts[0]
    assert "Shandong Jigu" in filled_scripts[1]


def test_profile_dir_flag_works_before_or_after_launch_subcommand():
    a1 = aa.build_parser().parse_args(["--profile-dir", "C:/clean-profile", "launch"])
    assert a1.profile_dir == "C:/clean-profile"
    a2 = aa.build_parser().parse_args(["launch", "--profile-dir", "C:/clean-profile-2"])
    assert a2.profile_dir == "C:/clean-profile-2"


def test_check_login_also_verifies_messenger_for_reply_cooldown(monkeypatch):
    import argparse
    import asyncio
    from contextlib import contextmanager

    @contextmanager
    def fake_lock(*a, **kw):
        yield True

    visited = []

    class FakeCDP:
        def __init__(self, ws_url):
            self._cur = ""

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def goto(self, url, wait_s=4.0):
            visited.append(url)
            self._cur = "https://login.alibaba.com/" if "messenger.htm" in url else "https://i.alibaba.com/"

        async def eval_js(self, expr):
            return self._cur

    st = {"pause_until": 9999999999.0, "pause_reason": "alibaba_login_reply"}
    saved = []
    monkeypatch.setattr(aa.warehouse_lock, "cdp_lock", fake_lock)
    monkeypatch.setattr(aa, "ensure_chrome_online", lambda *a, **kw: {"webSocketDebuggerUrl": "ws://fake"})
    monkeypatch.setattr(aa, "CDPSession", FakeCDP)
    monkeypatch.setattr(aa.warehouse_state, "load_state", lambda *a, **kw: dict(st))
    monkeypatch.setattr(aa.warehouse_state, "save_state", lambda s: saved.append(dict(s)))

    rc = asyncio.run(aa.run_check_login(argparse.Namespace(port=9225, profile_dir="")))
    assert rc == 2
    assert any("messenger.htm" in u for u in visited)
    assert saved == []
