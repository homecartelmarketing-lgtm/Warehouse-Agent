import warehouse_safety as safe


def test_validate_outbound_blocks_sherry_and_offplatform():
    ok, reason = safe.validate_outbound_reply("Please match Sherry's $840/ton benchmark.")
    assert not ok
    assert "benchmark" in reason.lower()

    ok, reason = safe.validate_outbound_reply("Our target is $917.22/ton all-in from Tianying.")
    assert not ok
    assert "benchmark" in reason.lower()

    ok, reason = safe.validate_outbound_reply("Sure, add me on WhatsApp +63 917 123 4567")
    assert not ok
    assert "off-platform" in reason.lower()

    ok, reason = safe.validate_outbound_reply("Send quote to buyer@company.com")
    assert not ok
    assert "off-platform" in reason.lower()

    ok, reason = safe.validate_outbound_reply("Visit https://wa.me/639171234567 for specs.")
    assert not ok
    assert "off-platform" in reason.lower()

    # URL query-string bypass attempt must be blocked
    ok, reason = safe.validate_outbound_reply("Check specs at https://evil.com?.alibaba.com")
    assert not ok
    assert "off-platform" in reason.lower()

    # Unformatted WhatsApp/WeChat handle & digits must be blocked
    ok, reason = safe.validate_outbound_reply("WhatsApp me at 13800138000 for drawings.")
    assert not ok
    assert "off-platform" in reason.lower()

    ok, reason = safe.validate_outbound_reply("Add WeChat ID: steel88factory")
    assert not ok
    assert "off-platform" in reason.lower()

    # Legitimate dimension containing 840 (e.g. 8400 mm) must NOT be falsely blocked
    ok, reason = safe.validate_outbound_reply("Bay spacing can be 8400 mm for the 64.0m warehouse here on Alibaba.")
    assert ok and reason == ""

    # Polite on-platform refusal mentioning WhatsApp/WeChat WITHOUT handles must be allowed
    ok, reason = safe.validate_outbound_reply(
        "Thank you. Please keep all communication and quotes strictly here on Alibaba Message Center — we do not move to WhatsApp, WeChat, or external email."
    )
    assert ok and reason == ""

    ok, reason = safe.validate_outbound_reply(
        "Please confirm 18.5m x 64.0m (1,184 m2), 10m clear height, 75 m/s wind, itemized FOB Q355B USD/ton here on Alibaba."
    )
    assert ok and reason == ""


def test_benchmark_company_variants_hard_blocked():
    assert safe.is_benchmark_company("Sherry - Liaoning Tianying Steel")
    assert safe.is_benchmark_company("Shenyang Lanying Colored Steel Co.")
    assert safe.is_benchmark_company("Anything", "https://www.lanyingsteelstructure.com")
    assert not safe.is_benchmark_company("Qingdao Senwang Steel Structure Building Stock Co. Ltd.")


def test_bot_ack_handoff_attachment_and_pause_detectors(tmp_path):
    assert safe.is_ai_bot_message("Alibaba Smart Assistant automatic reply: leave your message")
    assert not safe.is_ai_bot_message("Could you confirm the clear height and wind load?")

    assert safe.is_ack_only("Ok noted, checking with engineer now.")
    assert not safe.is_ack_only("Q355B is USD 820/ton, total 68 tons.")

    assert safe.is_colleague_handoff("My colleague Lisa will assist you with this inquiry.")
    assert not safe.is_colleague_handoff("My colleague checked and our price is USD 810/ton.")

    assert safe.has_quote_attachment([{"name": "BOQ_Quote.xlsx", "type": "file"}], "")
    assert safe.has_quote_attachment([], "Please check the attached PDF quotation.")
    assert not safe.has_quote_attachment([], "Could you confirm the clear height?")

    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "PAUSE_AUTOMATION").write_text("stop", encoding="utf-8")
    paused, why = safe.is_automation_paused(tmp_path, {})
    assert paused and "PAUSE_AUTOMATION" in why


def test_heuristic_screen_supplier_rejects_poultry_and_container_only():
    decision, reason = safe.heuristic_screen_supplier(
        {"Company_Name": "Qingdao Poultry Shed Farm House Co.", "Factory_Area_m2": "3000"},
        ["Main Products: Chicken House, Poultry Farm Shed, Broiler Cage"],
    )
    assert decision is False
    assert reason

    decision2, _ = safe.heuristic_screen_supplier(
        {"Company_Name": "Shandong Heavy Steel Structure Engineering Co.", "Factory_Area_m2": "45000"},
        ["Main Products: Prefabricated Steel Structure Warehouse, Heavy H-Beam Steel Factory"],
    )
    assert decision2 is not False


def test_duplicate_company_guard_blocks_double_messaging():
    sent = "Qingdao Senwang Steel Structure Building Stock Co. Ltd."
    scraped_again = "Qingdao Senwang Steel Structure Stock Co., Ltd."
    assert safe.is_duplicate_company(sent, scraped_again)
    assert safe.first_duplicate_company(scraped_again, [sent]) == sent

    distinct = [
        "Lanjing Steel Structure Co. Ltd.",
        "Liaoning Zhongshengda Steel Structure Co., Ltd.",
        "Shandong Sealand Equipment Group Rizhao Co. Ltd.",
        "SKST(Shandong) Steel Structure Co., Ltd.",
        "Zhilian Steel Structure (zhucheng) Co., Ltd.",
        "Qingdao Lingshan Steel Construction Co. Ltd.",
        "Anhui Sengang Construction Engineering Co. Ltd.",
    ]
    for i, a in enumerate(distinct):
        for b in distinct[i + 1:]:
            assert not safe.is_duplicate_company(a, b), f"false duplicate: {a} vs {b}"

    assert safe.is_duplicate_company("Senwang Steel Co. Ltd.", "Senwang Steel Co. Ltd.")
    assert not safe.is_duplicate_company("", "Senwang Steel Co. Ltd.")


def test_playbook_approved_load_and_pending_append(tmp_path):
    pb = tmp_path / "learned_playbook.md"
    pb.write_text(
        "# Playbook\n\n### Approved Rules\n- Keep replies under 6 sentences.\n\n### Pending Human Review\n",
        encoding="utf-8",
    )
    assert safe.load_approved_rules(pb) == ["Keep replies under 6 sentences."]
    safe.append_pending_proposal("Run 2026-12-11", ["Ask explicitly for zinc g/m2."], "Score +4.5", pb)
    assert safe.load_approved_rules(pb) == ["Keep replies under 6 sentences."]
    content = pb.read_text(encoding="utf-8")
    assert "Run 2026-12-11" in content
    assert "Ask explicitly for zinc g/m2." in content


def test_validate_initial_rfq_and_restriction_url_detector():
    good = (
        "Hello Qingdao Jinggang Team, please send an itemized FOB Qingdao quote on Alibaba Message Center "
        "for 18.5m x 64.0m (1,184 m2), 10m clear height, 75 m/s wind, Q355B H-steel main frame."
    )
    ok, err = safe.validate_initial_rfq(good)
    assert ok and err == ""

    # Messaging-app words must be blocked in cold initial RFQs even without phone digits
    ok, err = safe.validate_initial_rfq(good + " We do not move to WhatsApp or WeChat.")
    assert not ok
    assert "keyword" in err.lower()

    # Missing core warehouse specs must fail when require_core_specs=True
    ok, err = safe.validate_initial_rfq("Hello, please quote a warehouse on Alibaba.")
    assert not ok
    assert "specs" in err.lower()

    assert safe.is_account_restricted_url("https://login.alibaba.com/ac/disable_account_appeal.htm") is True
    assert safe.is_account_restricted_url("https://login.alibaba.com/") is False
    assert safe.is_account_restricted_url("https://i.alibaba.com/") is False
