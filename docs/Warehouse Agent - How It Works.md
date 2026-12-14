---
title: Warehouse Agent - How It Works
tags:
  - warehouse-agent
  - alibaba
  - automation
  - hermes
  - harness2
  - runbook
updated: 2026-12-14
status: active
repo: https://github.com/homecartelmarketing-lgtm/Warehouse-Agent
---

# Warehouse Agent — How It Works

> [!summary] What It Does (Simple Version)
> Think of the agent as a robot assistant with **3 parts**:
> 1. **Google Chrome (`:9225`)** = its hands and eyes (clicks and types inside Alibaba).
> 2. **Qwen AI (`qwen3.8-flash`)** = its brain (writes custom RFQs and answers supplier questions).
> 3. **Hermes** = its alarm clock & manager (wakes it up on schedule automatically, even when you're not touching the PC).
>
> **Set-and-forget:** Keep dedicated Chrome (`:9225`) open & logged in, keep the PC awake, and open **`open_dashboard.bat`** (`http://127.0.0.1:8787`) anytime to watch live countdowns, logs, and quotes.

---

## 1. System Architecture

```mermaid
flowchart TD
    Cron["Hermes Background Crons<br/>(profile: warehouse-agent)"] --> Jobs["warehouse_jobs.py<br/>(drive / watch / watchdog / harness-opt)"]
    User["Operator<br/>(run_automation.bat)"] --> Jobs
    Jobs --> Lock["warehouse_lock.py<br/>(CDP Mutex)"]
    Jobs --> LLM["warehouse_llm.py<br/>(Qwen 3.8 Flash)"]
    Jobs --> Safety["warehouse_safety.py<br/>(Sherry/Off-Platform/Restriction Guards)"]
    Jobs --> Agent["alibaba_agent.py<br/>(CDP Controller)"]
    Agent --> Proxy["warehouse_proxy.py<br/>(Optional Loopback :9226)"]
    Agent --> Chrome["Dedicated Chrome :9225<br/>(Isolated Alibaba Profile)"]
    Proxy -.-> Chrome
    Chrome --> Alibaba["Alibaba.com & Message Center"]
    Agent --> CSV["suppliers_shortlist.csv<br/>& [[nauhang_suppliers]]"]
    Agent --> State["data/warehouse_state.json"]
    Jobs --> Harness["warehouse_harness2.py<br/>(WSL Harness2 + Antigravity Coach)"]
    Harness --> Playbook["[[learned_playbook]]"]
    Playbook --> LLM
```

---

## 2. End-to-End Pipeline Flow

1. **Discover Verified Manufacturers (`search` / `drive` harvest):**
   - Rotates through 7 steel-structure search keywords in `RUNBOOK.md` when `Pending < 8`.
   - Filters Alibaba strictly for `Verified Manufacturers`, scrapes `company_profile.html` (audit agency, factory area, R&D engineers, port), screens out poultry/container/trading companies, deduplicates by URL & fabricator name, and appends `Pending` rows to `suppliers_shortlist.csv`.
2. **Send Personalized Drawing RFQs (`rfq` / `drive --send`):**
   - Drafts a supplier-specific RFQ via **Qwen (`qwen3.8-flash`)** referencing the factory's name & export port (with safe rotating template fallback).
   - Validates outbound text through `warehouse_safety.py` (blocks off-platform links/contacts and internal benchmark leaks).
   - Opens the supplier's official Alibaba `msgsend/contact.htm`, unchecks 24h broadcast, uploads **`assets/warehouse_drawing.png`**, verifies it in DOM, clicks Send, and immediately updates `suppliers_shortlist.csv` (`Sent` + `Date_Sent`).
3. **Watch & Reply in Alibaba Message Center (`inbox` / `watch`):**
   - Scans unread supplier threads in `https://message.alibaba.com/message/messenger.htm#/`.
   - Extracts numeric `USD/ton` quotes into `suppliers_shortlist.csv` (strictly ignores RMB/CNY and hallucinated quotes).
   - Drafts technical clarifications (18.5m × 64.0m = 1,184 m², 10m clear base / 12m delta, 75 m/s typhoon wind, Q355B main frame, separate Option A/B mezzanines, Alibaba-only quotes) using approved rules from `[[learned_playbook]]`.
   - Deduplicates replies via message hash in `data/warehouse_state.json` and caps replies per thread.
4. **Daily Learning & Optimization (`harness-opt` + Daily Learning Cron):**
   - **18:30** — Runs offline **Harness²** (`WSL Ubuntu` + Qwen prober + Antigravity coach) against fixtures + anonymized live replays, staging winning prompt improvements into `[[learned_playbook]]` under `### Pending Human Review` (never auto-promotes unapproved rules).
   - **19:00** — Hermes writes a daily sourcing digest into `data/daily_digests/`.

---

## 3. Active Cron Schedule (Warm-Up Pacing)

Managed by `setup_warehouse_crons.ps1` under Hermes profile `warehouse-agent`:

| Job Name | Schedule | Mode | What It Does |
|---|---|---|---|
| `warehouse-autopilot` | `0 9-19 * * *` (hourly, 9 AM–7 PM) | `no-agent` script | Discovery top-up + max **2 RFQs/batch**, **5/day cap**, **45s delay** |
| `warehouse-inbox-watch` | `*/20 9-20 * * *` (every 20 min) | `no-agent` script | Scans Alibaba Message Center, extracts quotes, sends validated Q&A replies |
| `warehouse-health-watchdog` | `*/15 * * * *` (every 15 min) | `no-agent` script | Writes `data/watchdog_status.json` (CDP `:9225`, pause/cooldown, CSV counts) |
| `warehouse-harness2-optimize` | `30 18 * * *` (6:30 PM) | `no-agent` script | Offline Harness² Propose → Probe → Compose run (stages to `[[learned_playbook]]`) |
| `warehouse-daily-learning` | `0 19 * * *` (7:00 PM) | Hermes agent | Summarizes day's sourcing results & quote benchmarks into `data/daily_digests/` |

---

## 4. Non-Negotiable Safety Guardrails

> [!danger] Hard-Coded Protections (Never Disable)
> 1. **Alibaba-Only Channel Lock:** Strictly `https://*.alibaba.com`. Blocks WhatsApp, WeChat, email, SMS, phone numbers, and external links.
> 2. **Drawing-Only Attachment:** ONLY `assets/warehouse_drawing.png` may be uploaded. `assets/reference_quotation.pdf` (internal Sherry/Lanying/Tianying/`$840`/`$917.22` benchmark) is hard-blocked in both file and text validators.
> 3. **Account Restriction Lock (24h):** If Alibaba redirects to `disable_account_appeal.htm` or restriction pages, automation locks for **24 hours** (`alibaba_account_restricted`). Normal resume/clear will NOT wipe it — requires explicit `run_automation.bat clear-cooldown --force` after resolving or switching accounts.
> 4. **Login / CAPTCHA Stop Gate:** Never bypasses login walls or sliders; sets a 60-minute cooldown and waits for manual sign-in in Chrome `:9225`.
> 5. **Kill Switch:** Creating `data/PAUSE_AUTOMATION` (or choosing `[7]` in `run_automation.bat`) immediately blocks all live outbound sends.
> 6. **Browser & Workspace Fence:** Operates strictly inside this folder and Chrome CDP port `:9225` (never touches main Chrome or Freight `:9223`).

---

## 5. Local Operations Dashboard (`open_dashboard.bat`) & Controls

Double-click **`open_dashboard.bat`** (or choose **`[D]`** in `run_automation.bat`) to open **`http://127.0.0.1:8787`** in your normal browser (zero extra installs; loopback-only).

### 4 Signs the Automation Is Actively Running
1. **Top Health Bar (Green):** `Chrome :9225 = Online`, `Hermes = Active`, `Today = X / 5` climbing as hourly RFQs send.
2. **Dispatch Schedule Panel:** Live 1-second countdowns (`Autopilot`, `Inbox Auto-Reply`, `Watchdog`, `Harness²`, `Daily Digest`) + **09:00–20:00 Manila timeline** + `Last run Just now · ok`.
3. **Live Automation Log:** New timestamped `[WATCHDOG]`, `[WATCH]`, and `[DRIVE]` lines appear automatically every 15–20 minutes.
4. **Supplier Pipeline & Buyer Review Queue:** Factories move from `Pending` → `Sent` (with today's date), and supplier PDF quotes or staged Harness² rules surface in **Buyer Review Queue**.

### Interactive CLI Control Panel (`run_automation.bat`)

| Option | Action |
|---|---|
| `[1]` | Launch dedicated Chrome `:9225` & verify Alibaba login + status |
| `[2]` | Run Autopilot **LIVE** now (up to 2 RFQs, 5/day cap, 45s delay) |
| `[3]` | Run Autopilot **DRY-RUN** (fills 1 RFQ + drawing, does NOT click Send) |
| `[4]` | Check & reply to Alibaba Inbox **LIVE** |
| `[5]` | Check Alibaba Inbox **Dry-Run** (read-only) |
| `[6]` | Tail live background log (`data/warehouse_live.log`) |
| `[7]` | Pause / Resume live sends (`data/PAUSE_AUTOMATION`) |
| `[8]` | Clear login/CAPTCHA cooldown (protected against wiping 24h restriction lock) |
| `[9]` | Open interactive Hermes session (`hermes -p warehouse-agent`) |
| `[D]` | Open Local Operations Dashboard (`http://127.0.0.1:8787`) |

CLI shortcuts:
```powershell
.\run_automation.bat start
.\run_automation.bat dry
.\run_automation.bat drive
.\run_automation.bat pause
.\run_automation.bat resume
.\run_automation.bat clear-cooldown --force
```

---

## 6. Key Project Files

| File | Purpose |
|---|---|
| `open_dashboard.bat` | One-click launcher for the local Operations Dashboard (`http://127.0.0.1:8787`) |
| `warehouse_ui.py` | Loopback-only (`127.0.0.1:8787`) stdlib dashboard API + static server (`ui/`) |
| `run_automation.bat` | Main interactive Windows control panel & CLI launcher |
| `alibaba_agent.py` | Chrome CDP `:9225` automation (`launch`, `check-login`, `status`, `search`, `rfq`, `inbox`, `reply`) |
| `warehouse_jobs.py` | Cron orchestrator (`drive`, `watch`, `watchdog`, `harness-opt`) |
| `warehouse_llm.py` | Qwen `qwen3.8-flash` client (personalized RFQ drafting, reply drafting, quote extraction) + Antigravity coach |
| `warehouse_safety.py` | Outbound text validator, benchmark blocker, duplicate-company guard, restriction URL detector |
| `warehouse_state.py` | Persistent state (`data/warehouse_state.json`), deduped message hashes, safe cooldown lock |
| `warehouse_proxy.py` | Optional loopback HTTP/HTTPS `CONNECT` proxy bridge (`127.0.0.1:9226`) for Chrome `:9225` |
| `suppliers_shortlist.csv` | Master supplier pipeline & apples-to-apples quote tracker (Row 0 = internal benchmark) |
| `.env` | Local-only config (gitignored): API keys, `ALIBABA_CHROME_PROFILE`, optional `ALIBABA_PROXY_URL` |

---

## 7. Running on Another PC (Handoff Checklist)

> [!warning] Never Run Two PCs on the Same Alibaba Account Simultaneously
> Always pause the old PC first (`.\run_automation.bat pause`) so two machines don't double-message suppliers or trigger an IP-jump restriction.

1. **On the old PC:**
   ```powershell
   .\run_automation.bat pause
   ```
   *(Optional)* Copy `suppliers_shortlist.csv` to the new PC so already-`Sent` factories aren't messaged twice.
2. **On the new PC:**
   ```powershell
   git pull origin main
   # First time on a fresh PC: run setup_new_pc.bat
   powershell -ExecutionPolicy Bypass -File .\setup_warehouse_crons.ps1 -ForceUpdate
   ```
3. **Configure local `.env`** (copy from `.env.example`):
   - Set `ALIBABA_TOKEN_PLAN_API_KEY` (or configure in `%LOCALAPPDATA%\hermes\.env`).
   - Optionally set a clean `ALIBABA_CHROME_PROFILE` folder.
   - **Connection recommendation:** Use your **direct PH ISP** for clean Alibaba account trust. Shared residential proxies (e.g. ProxyOn) can trigger Alibaba GeoIP mismatches and instant `Account restricted` locks; only enable `ALIBABA_PROXY_URL` if using a clean dedicated static PH proxy.
4. **Sign in & verify:**
   - Double-click `run_automation.bat` → `[1]` to open Chrome `:9225` and sign in manually to Alibaba (verify `https://message.alibaba.com/` opens cleanly).
   - Keep that Chrome `:9225` window open so background crons run uninterrupted.
   - Run `[3]` (**Dry-Run**) once to visually verify the message + `warehouse_drawing.png`, then let the hourly cron run or press `[2]`.

---

## Related Notes
- [[learned_playbook]] — Approved Qwen prompt rules & staged Harness² improvements
- [[nauhang_suppliers]] — Auto-generated supplier outreach summary
