import json
import warehouse_llm as llm


def test_parse_quote_regex_handles_usd_mt_and_ignores_rmb():
    q = llm.parse_quote_regex(
        "Q355B H-steel is US$820/MT, total weight 68.5 metric tons, "
        "base steel FOB Qingdao $56,170, 4x40HQ, lead time 35 days."
    )
    assert q["Q355B_USD_per_Ton"] == "820.00"
    assert q["Total_Steel_Tons"] == "68.50"
    assert q["Base_Steel_FOB_USD"] == "56170.00"
    assert q["Containers_40HQ"] == "4"
    assert q["Lead_Time_Days"] == "35"
    assert q["is_complete_itemized"] is True

    rmb_only = llm.parse_quote_regex("Our factory price is RMB 5800/ton ex-works.")
    assert rmb_only["Q355B_USD_per_Ton"] == ""
    assert rmb_only["is_complete_itemized"] is False

    lump = llm.parse_quote_regex("Roughly USD 32/m2 for the whole warehouse.")
    assert lump["Base_USD_per_m2"] == "32.00"
    assert lump["is_complete_itemized"] is False
    assert lump["low_ball_flag"] is True

    per_ton = llm.parse_quote_regex("USD 815 per ton, total 66 tons.")
    assert per_ton["Q355B_USD_per_Ton"] == "815.00"
    assert per_ton["Total_Steel_Tons"] == "66.00"


def test_extract_quote_from_text_blocks_llm_hallucinated_complete_and_rmb(monkeypatch):
    monkeypatch.setattr(
        llm,
        "call_llm_json",
        lambda *a, **kw: {
            "Q355B_USD_per_Ton": "RMB 5800",
            "Total_Steel_Tons": "approx sixty",
            "is_complete_itemized": True,
        },
    )
    q = llm.extract_quote_from_text("Our price is RMB 5800 per ton for 65 tons.", use_llm=True)
    assert q["Q355B_USD_per_Ton"] == ""
    assert q["is_complete_itemized"] is False


def test_wsl_path_discovery_works_for_any_windows_username(tmp_path):
    fake_users = tmp_path / "Users"
    alt_env = fake_users / "OfficePC" / "AppData" / "Local" / "hermes" / "profiles" / "warehouse-agent" / ".env"
    alt_env.parent.mkdir(parents=True)
    alt_env.write_text("DASHSCOPE_API_KEY=sk-other-pc\n", encoding="utf-8")

    alt_agy = fake_users / "OfficePC" / "AppData" / "Local" / "agy" / "bin" / "agy.EXE"
    alt_agy.parent.mkdir(parents=True)
    alt_agy.write_text("stub", encoding="utf-8")

    envs = llm.discover_wsl_user_paths(fake_users, "AppData/Local/hermes/profiles/warehouse-agent/.env")
    agys = llm.discover_wsl_user_paths(fake_users, "AppData/Local/agy/bin/agy.EXE")
    assert alt_env in envs
    assert alt_agy in agys


def test_load_qwen_credentials_from_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("ALIBABA_TOKEN_PLAN_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.delenv("ALIBABA_TOKEN_PLAN_BASE_URL", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "ALIBABA_TOKEN_PLAN_API_KEY=sk-test-token\n"
        "ALIBABA_TOKEN_PLAN_BASE_URL=https://dashscope-intl.aliyuncs.com/compatible-mode/v1\n",
        encoding="utf-8",
    )
    key, base = llm.load_qwen_credentials(env_file)
    assert key == "sk-test-token"
    assert base == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"


def test_call_llm_json_parses_agy_envelope(monkeypatch):
    class FakeProc:
        returncode = 0
        stdout = json.dumps(
            {"result": '```json\n{"qualify": true, "reason": "Large Q355B factory"}\n```'}
        )
        stderr = ""

    monkeypatch.setattr("subprocess.run", lambda *a, **kw: FakeProc())
    out = llm.call_llm_json("test prompt", backend="agy")
    assert out == {"qualify": True, "reason": "Large Q355B factory"}


def test_draft_supplier_reply_enforces_outbound_validator(monkeypatch):
    monkeypatch.setattr(
        llm,
        "call_llm_json",
        lambda *a, **kw: {
            "should_reply": True,
            "reply_text": "Contact me on WhatsApp +639171234567",
            "needs_human": False,
            "reason": "test",
        },
    )
    res = llm.draft_supplier_reply(
        "Senwang",
        [{"role": "supplier", "text": "Can we talk on WhatsApp?"}],
        [],
        backend="qwen",
    )
    assert res["should_reply"] is False
    assert res["needs_human"] is True
    assert "blocked" in res["reason"].lower()


def test_draft_personalized_rfq_rotates_and_falls_back_safely(monkeypatch):
    row1 = {
        "Company_Name": "Qingdao Jinggang Building Co., Ltd.",
        "Location": "Shandong, China",
        "Nearest_FOB_Port": "Qingdao",
        "Verified_Audit": "TUV Rheinland",
        "Factory_Area_m2": "5000",
    }
    row2 = {
        "Company_Name": "Hebei Zhaopeng Steel Structure Co., Ltd.",
        "Location": "Hebei, China",
        "Nearest_FOB_Port": "Tianjin",
        "Verified_Audit": "Verified Manufacturer",
        "Factory_Area_m2": "43399",
    }

    # Valid LLM JSON passes validation and includes supplier details
    monkeypatch.setattr(
        llm,
        "call_llm_json",
        lambda *a, **kw: {
            "rfq_text": (
                "Hello Qingdao Jinggang Building Co., Ltd. Team, we noted your TUV Rheinland audit and Qingdao export port. "
                "Please quote FOB Qingdao for an 18.5m x 64.0m (1,184 m2) warehouse, 10m base + 12m delta, 75 m/s wind, "
                "Q355B main frame, separate optional mezzanines, via Alibaba Message Center."
            )
        },
    )
    msg_llm, src_llm = llm.draft_personalized_rfq(row1, style_index=0, use_llm=True, backend="qwen")
    assert src_llm == "qwen-personalized"
    assert "Qingdao Jinggang" in msg_llm

    # Blocked keyword from LLM triggers clean fallback without WhatsApp/WeChat
    monkeypatch.setattr(
        llm,
        "call_llm_json",
        lambda *a, **kw: {
            "rfq_text": "Hi, quote 18.5m x 64m 75 m/s Q355B on Alibaba, not WhatsApp."
        },
    )
    msg_fb, src_fb = llm.draft_personalized_rfq(row1, style_index=1, use_llm=True, backend="qwen")
    assert src_fb == "template-fallback"
    assert "whatsapp" not in msg_fb.lower()
    assert "Qingdao Jinggang" in msg_fb

    # Deterministic rotation produces distinct formats per style_index
    d0, _ = llm.draft_personalized_rfq(row1, style_index=0, use_llm=False)
    d1, _ = llm.draft_personalized_rfq(row2, style_index=1, use_llm=False)
    d2, _ = llm.draft_personalized_rfq(row2, style_index=2, use_llm=False)
    assert d0 != d1 and d1 != d2
    assert "Tianjin" in d1 and "Hebei Zhaopeng" in d1
