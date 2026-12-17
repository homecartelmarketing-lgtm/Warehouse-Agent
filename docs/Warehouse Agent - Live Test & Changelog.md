---
title: Warehouse Agent - Live Test & Changelog
tags:
  - warehouse-agent
  - changelog
  - live-test
  - diagnostics
updated: 2026-12-16
status: verified
---

# Warehouse Agent — Live Test Log & Changelog

Back to runbook: [[Warehouse Agent - How It Works]] · Live pipeline: [[nauhang_suppliers]] · Prompt rules: [[learned_playbook]]

---

## 2026-12-17 — `WarehouseAgent.exe` Live Diagnostic & 6 Fixes

> [!success] Rebuilt `WarehouseAgent.exe` + `WarehouseAgent-Portable.zip` (64/64 Pytest Passing)
> Diagnosed why the portable `.exe` looked stalled or failed when launched directly, fixed 6 root-cause bugs, added 3 regression tests, and verified end-to-end.

### Bugs Caught & Fixed
1. **False-Positive `check-login` on Restricted Accounts (`alibaba_agent.py`):**
   - `run_check_login` previously only checked `i.alibaba.com` (which still loads on restricted accounts), returning `[OK]` before `inbox`/`rfq` hit `disable_account_appeal.htm` and triggered a 24h lock. Now ALWAYS verifies BOTH `i.alibaba.com` AND `https://message.alibaba.com/message/messenger.htm#/`.
2. **Empty `.env` Values Shadowed Fallback Qwen Key (`warehouse_llm.py`):**
   - Blank `ALIBABA_TOKEN_PLAN_API_KEY=` in portable `.env` shadowed non-empty keys in fallback `.env` files (`file_vals.setdefault(k, v)`). Now ignores blank values during fallback resolution.
3. **Stray `dist\WarehouseAgent.exe` Outside Portable Folder (`build_exe.py`):**
   - Removed the stray top-level `dist\WarehouseAgent.exe` after copying into `dist\WarehouseAgent-Portable\WarehouseAgent.exe` so users can never accidentally launch the `.exe` without `suppliers_shortlist.csv`, `assets/warehouse_drawing.png`, and `.env`.
4. **Built-In Scheduler Startup Silence & Windows `PermissionError` (`warehouse_scheduler.py`):**
   - Added immediate startup `watchdog` pass (so `last_run_at`, `watchdog_status.json`, and live logs populate within 2 seconds), a 30s background heartbeat thread (prevents the `Built-in` pill flipping to `Stale` during 3-minute Autopilot runs), and thread-safe retry locking on `os.replace()` for Windows.
5. **Self-Contained Frozen Scheduler & Preflight Banner (`warehouse_launcher.py`):**
   - Frozen `WarehouseAgent.exe` now always starts its own `BuiltInScheduler` for its portable folder (instead of deferring to a Hermes profile in a different directory) and prints a clear startup preflight summary (CSV rows, daily cap, Qwen key status, Chrome profile path).
6. **Updated Portable Pipeline Snapshot (`build_exe.py`):**
   - Repacked `WarehouseAgent-Portable.zip` with the latest `51 rows` (`18 Sent, 4 Pending`) and updated `README_PORTABLE.txt` (`15/day, batch 3, 30s delay`).

---

## 2026-12-16 (12:21 PM) — Live Unpaused Production Run (`c752d68`)

> [!success] Unpaused Production Cycle: 3/3 Live Qwen RFQs Sent · Trading Guard Fired Live · Zero Errors
> Removed `data/PAUSE_AUTOMATION` and ran the exact production schedule commands (`watch --send` + `drive --send` using `project_specs.json` defaults: `15/day`, `batch=3`, `30s` delay).

- **Live Inbox Check (`12:21:03`):** `Scanned=2, QuotesUpdated=0, RepliesSent=0, status=ok` (all active threads already answered).
- **Trading-Company Send-Time Guard Verified Live:** Auto-skipped legacy row `#33 Shanxi Hongbo Trading Co., Ltd.` (`Skipped (Unqualified)` — factory-direct only).
- **3/3 Live Personalized Qwen RFQs Sent (`12:21:23` → `12:23:28`, 0 fallbacks):**
  1. `#24 Shandong Jigu Steel Structure Co., Ltd.` (`1,395 chars, qwen-personalized`, `warehouse_drawing.png` DOM-verified → **Sent**)
  2. `#45 Hebei Zhaopeng Steel Structure Co., Ltd.` (`1,496 chars, qwen-personalized`, `warehouse_drawing.png` DOM-verified → **Sent**)
  3. `#26 Shandong Mingde Steel Structure Co., Ltd.` (`1,527 chars, qwen-personalized`, `warehouse_drawing.png` DOM-verified → **Sent**)
- **Post-Cycle State (`watchdog_status.json`):** `cdp_online=True`, `paused=False`, `Sent today = 5/15`, `Total Sent = 18`, `Pending = 4` (auto-harvest will trigger automatically at the `13:00` Hermes cron), `needs_human = 0`.
- **Active Background Schedule (Hermes Ticker Alive):**
  - `12:30` Health Watchdog · `12:40` Inbox Auto-Reply · `13:00` Autopilot (auto-harvest + next 3 RFQs) · `18:30` Harness² Optimizer · `19:00` Daily Learning Digest.

---

## 2026-12-16 — Full Continuous Live Verification Run (Pre-EXE Rebuild)

> [!success] End-to-End Live Test Result: ALL 3 LOOPS VERIFIED LIVE
> Tested **Auto-Harvest → Live Drawing RFQs → Live Alibaba Message Center Auto-Reply → 72h Follow-Up Dry-Run → Dashboard API + Excel Export → 61/61 Pytest Suite**.

### 1. Live Continuous Drive Cycle (`warehouse_jobs.py drive --send --min-pending 8 --batch 2 --daily-cap 15 --delay 25`)
- **Auto-Harvest Triggered:** Started with `Pending = 7` (`< 8` target). Searched `'metal warehouse building'` (`verifiedManufactory=true`), discovered **7 new verified factories**, scraped **6 profiles** in 36s, bringing `suppliers_shortlist.csv` to **51 rows** (`Pending` topped up to `8` after sends).
- **Auto Tier-1 Promotion Worked Live:** Newly discovered `#48 Liaoning Lonte Buillding Material Technology Co., Ltd.` (`71,607 m²` factory, `[Fit 78/100]`) was auto-promoted to **`Tier 1`** and prioritized first.
- **Live RFQ #1 Sent:** `#48 Liaoning Lonte Buillding Material Technology Co., Ltd.` → Recipient `Ryan Chen` → `warehouse_drawing.png` DOM-verified → **Sent** (`feedbackInquirySucess.htm`).
- **Pacing Verified:** Waited `25.0s` cleanly between inquiries.
- **Live RFQ #2 Sent:** `#18 Qingdao Jinggang Building Co., Ltd.` → Recipient `Johnny Xing` → `1,468 chars` **`qwen-personalized`** → `warehouse_drawing.png` DOM-verified → **Sent** (`feedbackInquirySucess.htm`).

### 2. Live Inbox Auto-Reply (`warehouse_jobs.py watch --send`)
- **Pass 1 (Pre-drive):** Replied live to **2/2** waiting suppliers:
  - `Henan Gangfulai Steel Structure Engineering Co., Ltd.` (`Leo Xing`) → `sent: True`
  - `Luoyang Huicheng Steel Structure Co., Ltd.` (`Zhao Sita`) → `sent: True`
- **Pass 2 (Post-drive real-time reply):** `Leo Xing` (`Henan Gangfulai`) replied live at `12:11` (*"Okay, Julie, I will first provide you with the FOB price for the steel structure portion only for your reference."*). Within 19 seconds, `watch --send` caught the reply and sent a clean, spec-accurate technical confirmation (`RepliesSent=1`, `status: ok`).

### 3. Live 72h Follow-Up Dry-Run & Dashboard / Export Verification
- `warehouse_jobs.py followup --limit 2`: Cleanly checked Alibaba Message Center with zero errors, skipped threads belonging to the old account (`not_found`), and did **not** falsely mark them as sent.
- `warehouse_ui.collect_dashboard_state()` + `warehouse_quotes.export_comparison_xlsx()`: Verified live (`13,739 bytes` valid `.xlsx` workbook, `chrome_online=True`, `sent_today=2/15`, `needs_human=0`).

### 4. Bugs Caught & Fixed During Live Audit (Before Rebuilding `.exe`)
1. **`cmd_followup` Crash + False-Positive Fix (`warehouse_jobs.py`, `alibaba_agent.py`):**
   - Added missing `cid=""` and `ignore_pause` args when invoking `run_reply`, checked `res.get("sent") is True` (instead of truthy dict), and expanded `run_reply` matching to include `company_line` and `cid_to_company`.
2. **Legacy Trading Company Send-Time Guard (`warehouse_safety.py`, `alibaba_agent.py`):**
   - Added `is_trading_company_name()` guard inside `run_rfq` so any older `Pending` trading/middleman rows (e.g., `Trading Co., Ltd.`) are auto-marked `Skipped (Unqualified)` instead of receiving RFQs.
3. **Auto-Clear Stale `needs_human` Alerts (`warehouse_state.py`, `alibaba_agent.py`):**
   - Added `clear_needs_human(state, cid)` when a live inbox reply succeeds (removing old validator/draft errors while preserving supplier PDF/attachment review flags).
4. **Fresh Harvest Report Ordering (`warehouse_jobs.py`):**
   - Wrote `data/drive_status.json` *before* running `tools/build_harvest_report.py` so `[[nauhang_suppliers]]` always shows the current cycle's `sent_now` and `pending_after`.
5. **Dashboard Label Cleanup (`warehouse_ui.py`):**
   - Updated `JOB_META['warehouse-autopilot']` description from hardcoded `5/day cap` to `configurable daily cap`.

---

## Earlier Milestones (2026-12-14 → 2026-12-16)
- **`7f7cea4`:** Replaced narrow 5-word Alibaba queries with 8 high-yield 2–3 word steel warehouse queries.
- **`c9c8796`:** Updated `setup_warehouse_crons.ps1` + Hermes cron shim to honor dynamic `project_specs.json` quota (`15/day`, `batch=3`, `delay=30s`).
- **`14b75ed`:** Fixed 4 Alibaba 2026 Messenger DOM issues (AI sidebar `<header>`, `column-reverse` message bubble order, salesperson vs company matching via `company_line`, raised `MAX_REPLY_CHARS` to `1500`).
- **`298ca2f`:** Added `enable_thinking: False` to `warehouse_llm.py` (cut Qwen personalized RFQ latency from `62s` timeout down to `4–5s`), fixed `supplier_area` shadowing, allowed dry-runs while paused.
- **`e850e48`:** Added `warehouse_specs.py`, `warehouse_quotes.py` (PDF/Excel quote parser + PH landed cost + `.xlsx` export), `warehouse_telegram.py` (free PC-hosted Telegram bot), 1-click `Switch Account (Fresh)`, Fit Score `0–100` + Auto Tier-1 promotion, and 72h follow-ups.
- **`752ee7b`:** Added standalone portable `WarehouseAgent.exe` (`warehouse_launcher.py`, `warehouse_scheduler.py`, `warehouse_paths.py`, `build_exe.py`).
- **`96757d6`:** Built zero-dependency Local Operations Dashboard (`warehouse_ui.py` + `ui/`) and initial Obsidian runbook.
- **`0cd7aee` / `3b6c768`:** Built optional loopback proxy bridge (`warehouse_proxy.py`); confirmed direct PH ISP + real Google account has far higher Alibaba trust than shared residential proxies.
