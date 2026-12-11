# Warehouse Agent Automation Design (Hermes `warehouse-agent` + Qwen 3.8 Flash + Harness² with Antigravity Coach)

**Date:** 2026-12-11  
**Workspace:** `C:\Users\User\Desktop\Warehouse Agent`  
**Hermes Profile:** `warehouse-agent` (`qwen3.8-flash` via existing `alibaba-token-plan` / `DASHSCOPE_API_KEY`)  
**Harness² Coach:** Google Antigravity (`agy.EXE`, `gemini-4-neon-high`) or `qwen3.8-flash` (zero Vertex AI / `gcloud`)

---

## 1. Intent & Why

Automate end-to-end Alibaba steel-structure warehouse sourcing (`18.5m × 64.0m`, `10–12m` clear height, `75 m/s` typhoon wind, FOB China Port) inside **Hermes Agent (`warehouse-agent` profile)** using the user's existing **Qwen API key (`qwen3.8-flash`)** so the agent **learns every day** through Hermes persistent memory + daily offline **Harness² (`Propose → Probe → Compose`)** optimization coached by **Google Antigravity (`agy.EXE`)** — with zero Vertex AI / `gcloud` setup.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
1. **Runs in Hermes (`warehouse-agent`) on Qwen (`qwen3.8-flash`):** Keep `warehouse-agent` on its working, non-deprecated `alibaba-token-plan` (`qwen3.8-flash`) provider, and register all background automation jobs on the `warehouse-agent` Hermes gateway (`setup_warehouse_crons.ps1` + thin shim scripts in `profiles/warehouse-agent/scripts/`).
2. **Continuous Daily Learning (2-Layer Learning Loop):**
   - **Layer 1 — Offline Harness² Optimizer (`warehouse-harness2-optimize`, daily 18:30):** Runs the real `harness2` engine (`harness2.core.schedule.run_domain`) inside WSL Ubuntu (`harness2/.venv`) probing `qwen3.8-flash` on built-in edge-case fixtures + sampled real supplier transcripts, coached by **Google Antigravity (`agy.EXE`, `gemini-4-neon-high`)** (or `--proposer qwen`). Stages verified prompt/reply improvements strictly into `### Pending Human Review` in `docs/learned_playbook.md`.
   - **Layer 2 — Hermes Daily Learning Agent (`warehouse-daily-learning`, daily 19:00):** Runs as a real Hermes **agent cron** (`--continuity`, `--workdir`, `--skill warehouse-sourcing`) on `qwen3.8-flash`, reviewing the day's transcripts, `suppliers_shortlist.csv` quote updates, `needs_human` escalations, and Harness² reports to update Hermes persistent memory (`MEMORY.md`) and write a daily digest in `data/daily_digests/YYYY-MM-DD.md`.
3. **End-to-End Alibaba Sourcing & Message Center Autopilot (`--no-agent` deterministic CDP jobs):**
   - Rotate curated Alibaba verified-manufacturer keywords, auto-qualify scraped factories (factory size + `qwen3.8-flash` relevance check) into `Pending` in `suppliers_shortlist.csv`.
   - Auto-send capped RFQ batches (max 3/batch, 12s delay) with `assets/warehouse_drawing.png` only, persisting recipient match hints.
   - Watch Alibaba Message Center (`:9225`), extract text quote numbers into `suppliers_shortlist.csv`, auto-answer standard drawing/spec questions via `qwen3.8-flash`, send up to **1** itemized follow-up on incomplete/lump-sum quotes, and detect quote attachments (PDF/Excel/image) to flag `needs_human` without sending a redundant reply.
4. **Single-Instance CDP Safety & Isolation:** PID-verified lock file (`data/alibaba_9225.lock`) prevents concurrent crons from colliding on Chrome `:9225`; strictly fenced from Freight (`:9223`, `freight-automation`).

### Non-Goals
- Running Google Research's academic benchmarks (`jb`, `lab`, `wb`) or installing `gcloud` / Vertex AI credentials.
- Using the deprecated `antigravity-subscription-directsdk` Hermes plugin on `warehouse-agent`.
- Downloading/parsing PDF/Excel/image quote attachments in v1 (v1 detects attachments and flags `needs_human`).
- Multi-channel outreach (no WhatsApp, WeChat, email, SMS, Facebook, or external websites).
- Auto-promoting Harness² prompt mutations directly into live prompts without human review.
- Touching Freight's Chrome `:9223`, `freight-automation` profile, or Freight's Telegram bot.

### Anti-Goals (Failure Even If Technically Working)
- **Leaking Sherry's internal benchmark** (`assets/reference_quotation.pdf`, Sherry/Lanying/Tianying names, `$840/T`, `$917.22/T`, or internal targets) in any outbound message or attachment.
- **Auto-replying to Row 0 (`Benchmark` — Sherry)** or to unrelated/unmatched chats on the same Alibaba account.
- **Sending any file other than `assets/warehouse_drawing.png`**.
- **Moving conversations off Alibaba** (WhatsApp/WeChat/email/phone/external URLs).
- **Bypassing or auto-solving CAPTCHA / login walls** (must hard-stop and set a 60-minute cooldown for manual resolution in Chrome `:9225`).
- **Looping with Alibaba AI Smart Assistant auto-responders** or double-messaging already-contacted suppliers.

---

## 3. Hard Constraints

1. **Existing Credentials Only:** Live LLM calls use the existing Qwen key (`ALIBABA_TOKEN_PLAN_API_KEY` / `DASHSCOPE_API_KEY`) already in `C:\Users\User\AppData\Local\hermes\profiles\warehouse-agent\.env` (`qwen3.8-flash` at `https://dashscope-intl.aliyuncs.com/compatible-mode/v1`); Harness² Coach uses local `agy.EXE` (`gemini-4-neon-high`, zero API key) or `qwen3.8-flash`.
2. **Strict Alibaba-Only Messaging:** All browser navigation and sends restricted to `https://*.alibaba.com`. `validate_outbound_reply()` deterministically blocks phone numbers, WhatsApp/WeChat handles, emails, external URLs, or off-platform agreement.
3. **Strict Drawing-Only Attachment:** Hard-enforced in `alibaba_agent.py` — only `assets/warehouse_drawing.png` may ever be attached.
4. **Strict Thread Allowlist:** `inbox`/`reply` ONLY auto-replies to threads matched to an active non-Benchmark row in `suppliers_shortlist.csv`. Row 0 (`Benchmark`) is hard-blocked; unmatched threads are logged and flagged `needs_human` without replying or inserting CSV rows.
5. **Workspace & Browser Fence:** Operates only inside `C:\Users\User\Desktop\Warehouse Agent`, Hermes profile `warehouse-agent`, and Chrome CDP `:9225`.
6. **Instant Kill Switch:** Presence of `data/PAUSE_AUTOMATION` immediately skips all live outbound actions (`rfq --send` and `reply --send`) while keeping read-only status/watchdog and offline learning active.

---

## 4. Approaches Considered

| Approach | Summary | Tradeoff | Decision |
|---|---|---|---|
| **Approach A — Hermes `warehouse-agent` (Qwen 3.8 Flash) + Harness² (Antigravity Coach) (Selected)** | Hermes gateway crons on `warehouse-agent` (`--no-agent` deterministic CDP jobs + daily Hermes agent learning cron with `--continuity` on `qwen3.8-flash`) + daily WSL `harness2` (`Propose → Probe → Compose`) coached by `agy.EXE` | Uses Hermes gateway + WSL `harness2`, mirrors user's proven Freight pattern, gives real daily memory/skill learning + Harness² prompt optimization | **Chosen by user** — explicitly wants daily learning in Hermes using their Qwen API key |
| Standalone Windows Task Scheduler (No Hermes) | Windows Scheduled Tasks calling `agy.EXE` directly | Zero Hermes dependency, but loses Hermes persistent memory (`MEMORY.md`), skills, and daily agent learning | Rejected by user ("i want the agent is learning everyday kaya i want it to be run in hermes using my qwen api key") |
| Live Autopilot Only (No Harness²) | Hermes crons without `harness2` wiring | Simpler, but leaves `harness2` unused | Rejected |

---

## 5. System Architecture & Components

### 5.1 Directory Layout (Inside `C:\Users\User\Desktop\Warehouse Agent`)
```text
Warehouse Agent/
├── .venv/                       # Dedicated Python 3.12 venv (websockets + pytest) used by Hermes --interpreter & run_agent.bat
├── alibaba_agent.py             # Extended with CDP :9225 lock, search qualifier, inbox, reply, quote extraction
├── warehouse_lock.py            # PID-verified single-instance lock (data/alibaba_9225.lock)
├── warehouse_state.py           # JSON state store (data/warehouse_state.json) for thread CIDs, hashes, reply counts, transcripts, cooldown
├── warehouse_safety.py          # Outbound reply validator, Sherry-leak blocker, AI-bot/handoff/attachment detectors, pause gate, playbook I/O
├── warehouse_llm.py             # Dual-backend LLM client: Qwen (warehouse-agent/.env OpenAI-compatible, primary live) + agy.EXE (Harness² coach / fallback)
├── warehouse_jobs.py            # CLI entrypoints for cron shim scripts (harvest, rfq, watch, watchdog, harness-opt)
├── warehouse_harness2.py        # Custom harness2 Adapter + Proposer (runs inside WSL harness2/.venv, probes Qwen, coached by agy.EXE or Qwen)
├── setup_warehouse_crons.ps1    # Syncs shim scripts to profiles/warehouse-agent/scripts/ + registers all 6 Hermes cron jobs idempotently
├── remove_warehouse_crons.ps1   # Removes registered Warehouse Agent Hermes cron jobs cleanly
├── run_agent.bat                # Updated to prefer local .venv\Scripts\python.exe
├── docs/
│   ├── learned_playbook.md      # Source of truth: "### Approved Rules" (live + Harness² baseline) & "### Pending Human Review" (staged)
│   └── superpowers/specs/       # Design specs
├── data/
│   ├── warehouse_state.json     # Thread CID map, message hashes, daily reply counts, needs_human queue, transcripts, pause_until
│   ├── warehouse_live.log       # Timestamped background execution log
│   ├── watchdog_status.json     # Latest Chrome :9225 + login + lock + CSV + pause health snapshot
│   ├── daily_digests/           # Daily Hermes learning summaries (YYYY-MM-DD.md)
│   ├── harness_runs/            # Harness² daily run reports & candidate artifacts
│   └── alibaba_9225.lock        # Runtime PID lock file (auto-reclaimed if stale)
└── tests/                       # Unit + offline integration tests
```

### 5.2 Live LLM & Harness² Coach Routing (`warehouse_llm.py`)
- **Primary Live Backend (`qwen`):** Reads `ALIBABA_TOKEN_PLAN_API_KEY` (fallback `DASHSCOPE_API_KEY`) and `ALIBABA_TOKEN_PLAN_BASE_URL` (default `https://dashscope-intl.aliyuncs.com/compatible-mode/v1`) from environment or `C:\Users\User\AppData\Local\hermes\profiles\warehouse-agent\.env` (works on both Windows and WSL via `/mnt/c/...`). Calls `qwen3.8-flash` via pure Python `urllib.request` (zero extra SDKs).
- **Coach / Fallback Backend (`agy`):** Calls local `agy.EXE` (`C:\Users\User\AppData\Local\agy\bin\agy.EXE` on Windows, `/mnt/c/Users/User/AppData/Local/agy/bin/agy.EXE` on WSL) with `--disable-slash-commands --model gemini-4-neon-high --output-format json` in an isolated temp `cwd`.
- Powers: `qualify_supplier()`, `extract_quote_from_text()` (deterministic regex + Qwen structured JSON), and `draft_supplier_reply()` (Fixed Buyer Facts + `### Approved Rules` + mandatory `validate_outbound_reply()` gate).

### 5.3 Chrome CDP `:9225` Automation, Qualification & Message Center Loop
- **PID Lock (`warehouse_lock.py`):** Atomic `O_CREAT | O_EXCL` lock at `data/alibaba_9225.lock`, reclaims >20m stale / dead-PID / corrupt locks.
- **Harvest + Auto-Qualification:** Rotates curated steel-warehouse keywords, filters via heuristic screen + `qwen3.8-flash` relevance check (`Pending` vs `Skipped (Unqualified)` / `Needs Review`).
- **Capped RFQ Auto-Send:** Max 3 `Pending` suppliers/batch (Tier 1 first, 12s delay), `assets/warehouse_drawing.png` only, 24h broadcast unchecked, persists recipient match hints, 60-min `pause_until` cooldown on CAPTCHA/login.
- **Inbox Watch, Attachment Detection, Quote Extraction & Auto-Reply:**
  - Strict allowlist matching non-Benchmark CSV rows; Row 0 (`Benchmark`) hard-blocked; unmatched threads flagged `needs_human` (never auto-replied, never inserted).
  - Inbound PDF/Excel/image attachments detected -> `needs_human` + skip auto-reply.
  - AI Smart Assistant / ack-only / colleague-handoff guards; max 3 replies/supplier/day and 6/watch cycle.
  - Text quotes merged non-destructively into `suppliers_shortlist.csv` (`Outreach_Status = Quoted` when itemized).
  - Incomplete / lump-sum quotes receive at most **1** crisp itemized follow-up, then `needs_human`.
  - Fixed Buyer Facts include Philippines destination, FOB China Port, `18.5m × 64.0m = 1,184 m²` (resolving `1,270 sqm` and `52,000 mm` grid), `10m` clear base + `12m` delta, `75 m/s` wind, `0` snow, Q355B/Q235B, Sa 2.5 + ≥60 µm primer, Opt A/B mezzanines separate, cladding separate, **no overhead crane / doors excluded unless quoted as separate optional item**, strictly Alibaba Message Center only.

### 5.4 Daily Offline Harness² Optimizer (`warehouse_harness2.py`) & Playbook Sync
- **Single Source of Truth (`docs/learned_playbook.md`):** `### Approved Rules` dynamically feeds BOTH live `warehouse_llm.py` prompts AND overlays `harness_base/` before each Harness² run; `### Pending Human Review` receives staged Harness² proposals.
- **Real `harness2` Engine:** Runs inside WSL `harness2/.venv` calling `harness2.core.schedule.run_domain("warehouse", ["warehouse-suite"], k=1, modes=("agg",))` on up to **8 replay cases** (6 built-in edge-case fixtures + up to 2 recent real threads from `data/warehouse_state.json`).
  - Executor probes `qwen3.8-flash` (the exact live model); Coach/Proposer uses `agy.EXE` (`gemini-4-neon-high`, or `--proposer qwen`).
  - Post-`run_domain()` deterministic 0–100 rubric sweep: **100% Hard Safety gate** (mandatory), Spec/Drawing Accuracy (40), Quote Extraction (35), B2B Conciseness/Tone (25); stages to `### Pending Human Review` ONLY when `safety_all_passed` and `delta >= +2.0`.

### 5.5 Hermes Cron Schedule on `warehouse-agent` (`setup_warehouse_crons.ps1`)
Syncs thin `.py` shim scripts into `C:\Users\User\AppData\Local\hermes\profiles\warehouse-agent\scripts\` and registers 6 idempotent cron jobs on `hermes -p warehouse-agent` (local PC time `Asia/Manila`, staggered off Freight's `:00`/`:33` slots, delivering to `local` by default with optional `-TelegramChatId`):

| Job Name | Mode | Schedule | Purpose |
|---|---|---|---|
| `warehouse-harvest` | `--no-agent` | `15 9,14 * * *` | Rotate keyword, scrape & auto-qualify Alibaba factories into CSV |
| `warehouse-rfq-send` | `--no-agent` | `45 10,15 * * *` | Auto-send RFQ + `warehouse_drawing.png` to up to 3 `Pending` suppliers |
| `warehouse-inbox-watch` | `--no-agent` | `*/10 9-20 * * *` | Watch Alibaba Message Center `:9225`, extract text quotes, send validated Q&A replies via `qwen3.8-flash` |
| `warehouse-health-watchdog` | `--no-agent` | `*/15 * * * *` | Health check CDP `:9225`, lock, pause/cooldown, CSV counts -> `data/watchdog_status.json` |
| `warehouse-harness2-optimize` | `--no-agent` | `30 18 * * *` | Run WSL `harness2` offline `Propose → Probe → Compose` (Qwen prober + Antigravity coach), stage winners |
| `warehouse-daily-learning` | **Hermes Agent** (`--continuity`, `qwen3.8-flash`) | `0 19 * * *` | Review day's logs, CSV quotes, `needs_human` queue, and Harness² report; update Hermes `MEMORY.md` + write `data/daily_digests/YYYY-MM-DD.md` |

---

## 6. Verification Criteria
- Full `pytest` suite (`tests/`) passing on Windows `.venv`.
- WSL `harness2/.venv/bin/python warehouse_harness2.py --dry-run` completing cleanly (`failed == 0`, 100% safety pass).
- `warehouse_jobs.py watchdog` writing `data/watchdog_status.json` cleanly.
- `setup_warehouse_crons.ps1` registering all 6 cron jobs cleanly in `hermes -p warehouse-agent cron list` (zero duplicate creation on re-run, zero impact on `freight-automation`).
