---
title: Warehouse Agent - How It Works
tags:
  - warehouse-agent
  - alibaba
  - automation
  - hermes
  - harness2
  - runbook
updated: 2026-12-17
status: active
repo: https://github.com/homecartelmarketing-lgtm/Warehouse-Agent
---

# Warehouse Agent — How It Works

> [!summary] What It Does (Simple Version)
> Think of the agent as a robot sourcing assistant with **3 parts**:
> 1. **Google Chrome (`:9225`)** = its hands and eyes (searches verified steel factories, fills Alibaba Contact Supplier forms, uploads `warehouse_drawing.png`, and replies in Alibaba Message Center).
> 2. **Qwen AI (`qwen3.8-flash`, `enable_thinking=False`)** = its fast brain (~4–5s per personalized RFQ or technical Q&A reply).
> 3. **Scheduler (Hermes Crons OR Built-In `.exe` Scheduler)** = its alarm clock (runs hourly factory discovery + RFQs, checks inbox every 20 min, and updates health snapshots every 15 min — even on PCs without Hermes when running `WarehouseAgent.exe`).
>
> **Set-and-forget:** Keep dedicated Chrome (`:9225`) open & logged in, keep the PC awake, and open **`open_dashboard.bat`** (or **`WarehouseAgent.exe`**) at **`http://127.0.0.1:8787`** anytime to monitor live countdowns, fit scores, quotes, and logs.

---

## 1. System Architecture

```mermaid
flowchart TD
    Sched["Hermes Crons / Built-In EXE Scheduler<br/>(warehouse_scheduler.py)"] --> Jobs["warehouse_jobs.py<br/>(drive / watch / followup / watchdog / harness-opt)"]
    UI["Local Operations Dashboard<br/>(warehouse_ui.py :8787)"] --> Jobs
    TG["PC-Hosted Telegram Bot<br/>(warehouse_telegram.py)"] --> UI
    Jobs --> Lock["warehouse_lock.py<br/>(CDP Mutex)"]
    Jobs --> Specs["warehouse_specs.py<br/>(project_specs.json)"]
    Jobs --> LLM["warehouse_llm.py<br/>(Qwen 3.8 Flash Fast Mode)"]
    Jobs --> Safety["warehouse_safety.py<br/>(Fit Score / Trading Guard / Benchmark Block)"]
    Jobs --> Agent["alibaba_agent.py<br/>(CDP Controller)"]
    Agent --> Chrome["Dedicated Chrome :9225<br/>(Direct PH ISP Profile)"]
    Chrome --> Alibaba["Alibaba.com & Message Center"]
    Agent --> CSV["suppliers_shortlist.csv<br/>& [[nauhang_suppliers]]"]
    Agent --> State["data/warehouse_state.json"]
    UI --> Quotes["warehouse_quotes.py<br/>(PDF/Excel Parser + PH Landed Cost + .xlsx Export)"]
    Jobs --> Harness["warehouse_harness2.py<br/>(WSL Harness2 + Antigravity Coach)"]
    Harness --> Playbook["[[learned_playbook]]"]
    Playbook --> LLM
```

---

## 2. End-to-End Continuous Pipeline

1. **Discover & Score Verified Factories (`search` / `drive` auto-harvest):**
   - Automatically triggers whenever `Pending < 8`, rotating across 8 high-yield 2–3 word steel warehouse queries (`steel structure warehouse`, `metal warehouse building`, `prefab steel warehouse`, `steel building factory`, `industrial steel structure`, `portal frame warehouse`, `prefabricated steel building`, `steel workshop building`).
   - Strictly filters `Verified Manufacturers`, scrapes `company_profile.html` (audit agency, factory area, R&D engineers, Alibaba years, response time, FOB port).
   - Scores every factory **`0–100`** (`score_factory()`), auto-promotes **`>=70`** to **`Tier 1`**, filters out poultry/container/trading companies (both at search time and send time), and deduplicates fabricators without false-blocking generic Shandong/Qingdao geo names.
2. **Send Personalized Drawing RFQs (`rfq` / `drive --send`):**
   - Reads editable project specs & quota from **`project_specs.json`** (default: **`15/day`**, **`batch=3`**, **`30s delay`**).
   - Drafts supplier-specific RFQs via **Qwen (`qwen3.8-flash`, non-thinking mode ~4–5s)** referencing the factory's audit, area, and port (with rotating fallback).
   - Opens official Alibaba `msgsend/contact.htm`, unchecks 24h broadcast, uploads **`assets/warehouse_drawing.png`**, verifies it in DOM, clicks Send, and updates `suppliers_shortlist.csv` (`Sent` + `Date_Sent`) + `[[nauhang_suppliers]]`.
3. **Watch & Auto-Reply in Alibaba Message Center (`inbox` / `watch`):**
   - Scans active threads in `https://message.alibaba.com/message/messenger.htm#/` using Alibaba 2026 DOM selectors (`.content-header .contact-name-with-time`, top→bottom visual bubble sort for `column-reverse` containers, and `company_line` / `cid_to_company` matching even when a different salesperson replies).
   - Extracts numeric `USD/ton` quotes into `suppliers_shortlist.csv` (ignores RMB/CNY).
   - Drafts validated technical replies (up to `1500` chars) using `project_specs.json` + approved rules from `[[learned_playbook]]`, deduplicates via message hash, caps replies per thread/day, and auto-clears resolved non-attachment `needs_human` alerts after a live reply succeeds.
4. **72-Hour Silent Follow-Up (`followup`):**
   - Identifies `Sent` factories with no reply after `>=3` days and sends at most 1 polite follow-up nudge in Alibaba Message Center (strictly verifying `sent=True` before marking `followup_sent`).
5. **Quote Scorecard & Landed Cost (`warehouse_quotes.py`):**
   - Upload supplier PDF/Excel/CSV quotes in Dashboard Tab 2 to auto-extract USD/ton, tonnage, containers, lead time, detect engineering red flags (e.g., Q235B main frame, low wind speed, missing Sa 2.5, missing galvanizing), estimate PH landed cost, and export a formatted 2-sheet **`.xlsx`** comparison workbook.
6. **Daily Learning & Optimization (`harness-opt` + Daily Digest):**
   - **18:30** — Offline **Harness²** (`WSL Ubuntu` + Qwen prober + Antigravity coach) stages candidate prompt improvements to `[[learned_playbook]]` under `### Pending Human Review`.
   - **19:00** — Hermes writes a daily sourcing digest into `data/daily_digests/`.

---

## 3. Active Automation Schedule (Manila Time)

Runs via **Hermes Crons** (`setup_warehouse_crons.ps1`, profile `warehouse-agent`) OR automatically via the **Built-In Scheduler** inside `WarehouseAgent.exe`:

| Job Name | Schedule | Engine | What It Does |
|---|---|---|---|
| `warehouse-autopilot` | `0 9-19 * * *` (hourly, 9 AM–7 PM) | `no-agent` / Built-in | Auto-harvest when `Pending < 8` + live RFQs using `project_specs.json` (**15/day, batch 3, 30s delay**) |
| `warehouse-inbox-watch` | `*/20 9-20 * * *` (every 20 min) | `no-agent` / Built-in | Scans Alibaba Message Center, extracts quotes, sends live Qwen Q&A replies |
| `warehouse-health-watchdog` | `*/15 * * * *` (every 15 min) | `no-agent` / Built-in | Updates `data/watchdog_status.json` (Chrome `:9225`, pause/cooldown, CSV totals) |
| `warehouse-harness2-optimize` | `30 18 * * *` (6:30 PM) | Hermes (`no-agent`) | Offline Harness² Propose → Probe → Compose run |
| `warehouse-daily-learning` | `0 19 * * *` (7:00 PM) | Hermes agent | Summarizes daily sourcing results into `data/daily_digests/` |

---

## 4. Non-Negotiable Safety Guardrails

> [!danger] Hard-Coded Protections (Never Disable)
> 1. **Alibaba-Only Channel Lock:** Strictly `https://*.alibaba.com`. Blocks WhatsApp, WeChat, email, SMS, phone numbers, and external links.
> 2. **Drawing-Only Attachment:** ONLY warehouse drawing files (`assets/warehouse_drawing.png` or user-uploaded image/CAD) may be sent. `assets/reference_quotation.pdf` (internal Sherry/Lanying/Tianying/`$840`/`$917.22` benchmark) is hard-blocked in file, upload, and text validators.
> 3. **Account Restriction Lock (24h):** If Alibaba redirects to `disable_account_appeal.htm` or restriction pages, automation locks for **24 hours** (`alibaba_account_restricted`). Requires explicit clear (`clear-cooldown --force`) or 1-click **Switch Account (Fresh)** in the Dashboard.
> 4. **Login / CAPTCHA Stop Gate:** Never bypasses login walls or sliders; pauses 60 minutes and waits for manual sign-in in Chrome `:9225`.
> 5. **Kill Switch:** `data/PAUSE_AUTOMATION` immediately blocks all live outbound sends (while still allowing safe dry-runs & read-only checks).
> 6. **Browser & Workspace Fence:** Operates strictly inside this folder and Chrome CDP port `:9225` (never touches main Chrome or Freight `:9223`).

---

## 5. Local Operations Dashboard (`http://127.0.0.1:8787`)

Open via **`WarehouseAgent.exe`** (portable) or **`open_dashboard.bat`** (repo). Includes **3 Workspace Tabs**:
1. **Dispatch & Pipeline:** Live 1-second countdowns, 09:00–20:00 Manila timeline, manual buttons (`Dry Run`, `Send 1 Live RFQ`, `Reply Inbox Now`, `72h Follow-Up`, `Pause/Resume`), 1-click **`Switch Account (Fresh)`** + **`Verify & Activate Account`**, Fit Score (`0–100`) column, and live logs.
2. **Quote Scorecard:** Drag-and-drop supplier PDF/Excel quote parser, red-flag audit badges, PH Landed Cost calculator, and 1-click **Export `.xlsx`**.
3. **Specs, Quota & Accounts:** Edit dimensions/wind/steel specs, switch daily cap (`5 / 10 / 15 / 20 / 25`), upload active drawing, and test the free PC-hosted Telegram bot (`/status`, `/quotes`, `/pause`, `/resume`, `/check`, `/send1`).

---

## 6. Key Project Files

| File | Purpose |
|---|---|
| `WarehouseAgent.exe` | Standalone portable Windows executable (Dashboard + Built-In Scheduler + Telegram Bot) |
| `open_dashboard.bat` | One-click launcher for repo installs (`http://127.0.0.1:8787`) |
| `warehouse_ui.py` + `ui/` | Loopback-only (`127.0.0.1:8787`) Operations Dashboard API & frontend |
| `warehouse_scheduler.py` | Built-in background cron daemon for PCs without Hermes |
| `warehouse_jobs.py` | Orchestrator (`drive`, `watch`, `followup`, `watchdog`, `harness-opt`) |
| `alibaba_agent.py` | Chrome CDP `:9225` controller (`launch`, `check-login`, `status`, `search`, `rfq`, `inbox`, `reply`) |
| `warehouse_llm.py` | Fast Qwen `qwen3.8-flash` client (`enable_thinking=False`) + Antigravity coach |
| `warehouse_specs.py` | Editable `project_specs.json` loader/saver + `rfq_template.txt` sync |
| `warehouse_quotes.py` | PDF/Excel quote parser, engineering red flags, PH landed cost, `.xlsx` exporter |
| `warehouse_safety.py` | Outbound validator, benchmark blocker, trading-company filter, Fit Score `0–100`, dedup guard |
| `warehouse_state.py` | Persistent state (`data/warehouse_state.json`), dedup hashes, `clear_needs_human`, cooldown locks |
| `warehouse_telegram.py` | Free PC-hosted Telegram alerts & phone remote commands |
| `build_exe.py` | PyInstaller `--onefile` builder (`dist/WarehouseAgent-Portable.zip`, strictly excluding `.env` & Sherry PDF) |
| `suppliers_shortlist.csv` | Master supplier pipeline & quote tracker (Row 0 = internal benchmark) |

---

## 7. Running on Another PC (Handoff Checklist)

> [!warning] Never Run Two PCs on the Same Alibaba Account Simultaneously
> Always pause the old PC first (`.\run_automation.bat pause` or **Pause Sends** in the Dashboard) so two machines don't double-message suppliers or trigger an IP-jump restriction.

### Option A — Portable EXE (No Python / No Hermes Needed)
1. Copy **`dist/WarehouseAgent-Portable.zip`** to the other PC and unzip.
2. Put your Qwen API key (`ALIBABA_TOKEN_PLAN_API_KEY`) in `.env` beside `WarehouseAgent.exe`.
3. Double-click **`WarehouseAgent.exe`** from **inside** the unzipped `WarehouseAgent-Portable` folder → console prints preflight status (`Pipeline CSV`, `Daily Cap`, `Qwen AI Key`, `Chrome Profile`), runs an immediate health watchdog pass, starts the built-in scheduler, and opens `http://127.0.0.1:8787`.
4. Click **Launch Chrome :9225** → sign in to your Google/Alibaba account using **direct PH ISP** (avoid shared residential proxies that trigger GeoIP restrictions).
5. Ensure **Pause Sends** is OFF and keep Chrome `:9225` + `WarehouseAgent.exe` open.

### Option B — Full Git + Hermes PC
```powershell
git pull origin main
powershell -ExecutionPolicy Bypass -File .\setup_warehouse_crons.ps1 -ForceUpdate
```

---

## Related Notes
- [[Warehouse Agent - Live Test & Changelog]] — Live continuous test runs, verified bug fixes, and build history
- [[learned_playbook]] — Approved Qwen prompt rules & staged Harness² improvements
- [[nauhang_suppliers]] — Auto-generated supplier outreach summary
