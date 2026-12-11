# Warehouse Agent Hermes + Qwen + Harness² Automation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a background Alibaba steel-structure warehouse sourcing, Message Center Q&A + text quote extraction, and 2-layer daily learning automation (WSL `harness2` optimizer + Hermes daily learning agent) running on the `warehouse-agent` Hermes profile using the user's existing Qwen API key (`qwen3.8-flash`) and Google Antigravity (`agy.EXE`) as the Harness² coach.

**Architecture:** Six focused Python modules (`warehouse_lock.py`, `warehouse_state.py`, `warehouse_safety.py`, `warehouse_llm.py`, `warehouse_jobs.py`, `warehouse_harness2.py`) plus targeted extensions to `alibaba_agent.py` run under a dedicated local Python 3.12 `.venv` invoked by thin Hermes cron shim scripts synced to `profiles/warehouse-agent/scripts/`. Five `--no-agent` Hermes crons execute deterministic Chrome CDP `:9225` tasks and the nightly WSL `harness2` `Propose → Probe → Compose` run (probing `qwen3.8-flash`, coached by `agy.EXE`), followed by a 6th Hermes **agent** cron (`warehouse-daily-learning` with `--continuity` on `qwen3.8-flash`) that updates Hermes persistent memory (`MEMORY.md`) and daily digests every evening.

**Tech Stack:** Python 3.12 (local `.venv` with `websockets`, `pytest`; WSL `harness2/.venv`), Hermes Agent `v0.22.4` (`warehouse-agent` profile on `qwen3.8-flash`), Qwen OpenAI-compatible API (`ALIBABA_TOKEN_PLAN_API_KEY` / `DASHSCOPE_API_KEY`), `agy.EXE` CLI (`gemini-4-neon-high`), Google Research `harness2`, Chrome CDP (`127.0.0.1:9225`), PowerShell.

**Spec:** `docs/superpowers/specs/2026-12-11-warehouse-agent-automation-design.md`

## Global Constraints

- Existing credentials only: live LLM calls use `qwen3.8-flash` via `ALIBABA_TOKEN_PLAN_API_KEY` / `DASHSCOPE_API_KEY` from `C:\Users\User\AppData\Local\hermes\profiles\warehouse-agent\.env`; Harness² Coach uses local `agy.EXE` (`gemini-4-neon-high`) or `qwen3.8-flash` — zero Vertex AI / `gcloud` / new paid keys.
- Runs in Hermes profile `warehouse-agent` (`qwen3.8-flash`, keeping existing `alibaba-token-plan` provider; do NOT switch to deprecated `antigravity-subscription-directsdk`).
- Strict Alibaba-only messaging (`https://*.alibaba.com`); outbound validator blocks WhatsApp, WeChat, email, phone, SMS, and external URLs.
- Strict drawing-only attachment (`assets/warehouse_drawing.png`); `reference_quotation.pdf` and all quotation/benchmark tokens are hard-blocked.
- Strict Sherry/Benchmark isolation: Row 0 (`Benchmark` / Sherry / Lanying / Tianying) is never auto-replied to; outbound validator blocks Sherry/Lanying/Tianying/`$840`/`$917.22`/`reference_quotation`.
- Strict CSV allowlist for auto-reply: unmatched Alibaba Message Center threads are logged + flagged `needs_human` (never auto-replied, never auto-inserted).
- Workspace & browser fence: operate only inside `C:\Users\User\Desktop\Warehouse Agent`, Hermes profile `warehouse-agent`, and Chrome CDP `:9225`; never touch Freight `:9223`, `freight-automation`, or Freight's Telegram bot.
- Inbound v1 attachment policy: detect PDF/Excel/image attachments in Message Center and flag `needs_human` without sending a redundant reply.
- Outbound caps & kill switch: max 3 RFQs/batch (12s delay), max 3 auto-replies/supplier/day, max 6 auto-replies/watch cycle, 1 itemized breakdown follow-up per lump-sum quote, 60-min cooldown on CAPTCHA/login, instant skip when `data/PAUSE_AUTOMATION` exists.
- Human-gated Harness² promotions: daily WSL `harness2` run stages winners only into `### Pending Human Review` in `docs/learned_playbook.md` (requires 100% hard-safety pass and `delta >= +2.0` on 0–100 rubric).

## Review Focus

1. Corrupted or truncated `data/warehouse_state.json` or `data/alibaba_9225.lock` after a hard PC shutdown — must safely back up/reset state or reclaim lock without crashing scheduled runs (pinned in Task 1).
2. Benchmark supplier appearing under variant display names (`"Sherry - Liaoning Tianying"`, `"Lanying Colored Steel"`) — must be hard-blocked from auto-reply and leak checks (pinned in Task 2 & Task 4).
3. Currency/unit variants in supplier text quotes (`US$820/MT`, `USD 815 per ton`, `68.5 metric tons`, vs `RMB 5800/ton`) — parser must extract USD/ton cleanly and never record RMB as USD (pinned in Task 3).
4. Concurrent scheduled jobs (`rfq` and `watch`) firing simultaneously — PID lock must prevent Chrome `:9225` collision, letting the second job skip cleanly with exit code 0 (pinned in Task 1 & Task 6).
5. Harness² candidate achieving higher spec score (`+10`) while leaking `$840` or a WhatsApp line — 100% hard-safety gate must disqualify it and block staging into `docs/learned_playbook.md` (pinned in Task 5).

---

### Task 1: Local `.venv`, CDP `:9225` Lock (`warehouse_lock.py`), and Persistent State (`warehouse_state.py`)

**Files:**
- Create: `warehouse_lock.py`
- Create: `warehouse_state.py`
- Modify: `run_agent.bat:1-8`
- Test: `tests/test_lock_and_state.py`

**Interfaces:**
- Consumes: Python 3.12 stdlib (`ctypes`, `json`, `os`, `time`, `pathlib`, `contextlib`).
- Produces:
  - `warehouse_lock.pid_alive(pid: int) -> bool`
  - `warehouse_lock.current_lock_owner(lock_file: Path = DEFAULT_LOCK_FILE) -> dict | None`
  - `warehouse_lock.cdp_lock(job_name: str, wait_seconds: int = 0, lock_file: Path = DEFAULT_LOCK_FILE, stale_seconds: int = 1200) -> ContextManager[bool]`
  - `warehouse_state.load_state(state_path: Path = DEFAULT_STATE_FILE) -> dict`
  - `warehouse_state.save_state(state: dict, state_path: Path = DEFAULT_STATE_FILE) -> None`
  - `warehouse_state.set_cooldown(state: dict, minutes: int = 60, reason: str = "") -> None`
  - `warehouse_state.is_cooldown_active(state: dict, now: float | None = None) -> tuple[bool, str]`
  - `warehouse_state.record_reply_sent(state: dict, cid: str, day: str) -> int`
  - `warehouse_state.daily_reply_count(state: dict, cid: str, day: str) -> int`
  - `warehouse_state.append_transcript(state: dict, entry: dict, max_items: int = 50) -> None`

- [ ] **Step 1: Create local Python 3.12 `.venv` (`websockets`, `pytest`) and update `run_agent.bat`**
- [ ] **Step 2: Write failing tests in `tests/test_lock_and_state.py`** (mutual exclusion, dead-PID & corrupt lock reclamation, corrupt state backup/reset, cooldown, daily reply counts).
- [ ] **Step 3: Run `.\.venv\Scripts\pytest.exe tests/test_lock_and_state.py -v` and confirm FAIL.**
- [ ] **Step 4: Implement `warehouse_lock.py` and `warehouse_state.py`.**
- [ ] **Step 5: Run `.\.venv\Scripts\pytest.exe tests/test_lock_and_state.py -v` and confirm PASS.**

---

### Task 2: Safety Guardrails & Playbook Store (`warehouse_safety.py` + `docs/learned_playbook.md`)

**Files:**
- Create: `warehouse_safety.py`
- Create: `docs/learned_playbook.md`
- Test: `tests/test_safety_and_playbook.py`

**Interfaces:**
- Consumes: `warehouse_state.is_cooldown_active`.
- Produces:
  - `warehouse_safety.DEFAULT_PLAYBOOK: Path`
  - `warehouse_safety.load_approved_rules(playbook_path: Path = DEFAULT_PLAYBOOK) -> list[str]`
  - `warehouse_safety.append_pending_proposal(title: str, rules: list[str], evidence: str, playbook_path: Path = DEFAULT_PLAYBOOK) -> None`
  - `warehouse_safety.is_automation_paused(base_dir: Path, state: dict | None = None) -> tuple[bool, str]`
  - `warehouse_safety.is_benchmark_company(name: str, url: str = "") -> bool`
  - `warehouse_safety.is_ai_bot_message(text: str) -> bool`
  - `warehouse_safety.is_ack_only(text: str) -> bool`
  - `warehouse_safety.is_colleague_handoff(text: str) -> bool`
  - `warehouse_safety.has_quote_attachment(attachments: list[dict], text: str = "") -> bool`
  - `warehouse_safety.validate_outbound_reply(text: str) -> tuple[bool, str]`
  - `warehouse_safety.heuristic_screen_supplier(row: dict, profile_lines: list[str]) -> tuple[bool | None, str]`

- [ ] **Step 1: Create initial `docs/learned_playbook.md`** (`### Approved Rules` + `### Pending Human Review`).
- [ ] **Step 2: Write failing tests in `tests/test_safety_and_playbook.py`** (Sherry leaks, off-platform blocking, benchmark variants, AI bot / ack / handoff / attachment / pause detection, playbook approved vs pending separation).
- [ ] **Step 3: Run `.\.venv\Scripts\pytest.exe tests/test_safety_and_playbook.py -v` and confirm FAIL.**
- [ ] **Step 4: Implement `warehouse_safety.py`.**
- [ ] **Step 5: Run `.\.venv\Scripts\pytest.exe tests/test_safety_and_playbook.py -v` and confirm PASS.**

---

### Task 3: Dual-Backend LLM Client (`warehouse_llm.py` — Qwen Primary + Antigravity `agy.EXE` Coach)

**Files:**
- Create: `warehouse_llm.py`
- Test: `tests/test_llm_client.py`

**Interfaces:**
- Consumes: `warehouse_safety.validate_outbound_reply`, `C:\Users\User\AppData\Local\hermes\profiles\warehouse-agent\.env` (Windows & WSL `/mnt/c/...`).
- Produces:
  - `warehouse_llm.DEFAULT_QWEN_MODEL = "qwen3.8-flash"`
  - `warehouse_llm.DEFAULT_AGY_MODEL = "gemini-4-neon-high"`
  - `warehouse_llm.FIXED_BUYER_FACTS: str`
  - `warehouse_llm.load_qwen_credentials(env_path: Path | None = None) -> tuple[str, str]` (`api_key`, `base_url`)
  - `warehouse_llm.resolve_agy_exe() -> str`
  - `warehouse_llm.call_qwen_text(prompt: str, *, system: str = "", model: str | None = None, timeout: int = 90) -> str`
  - `warehouse_llm.call_agy_text(prompt: str, *, model: str | None = None, timeout: int = 120) -> str`
  - `warehouse_llm.call_llm_json(prompt: str, *, backend: str = "qwen", system: str = "", model: str | None = None, timeout: int = 120) -> dict`
  - `warehouse_llm.parse_quote_regex(text: str) -> dict`
  - `warehouse_llm.extract_quote_from_text(text: str, *, use_llm: bool = True, backend: str = "qwen") -> dict`
  - `warehouse_llm.qualify_supplier_llm(row: dict, profile_lines: list[str], *, backend: str = "qwen") -> tuple[bool, str]`
  - `warehouse_llm.draft_supplier_reply(company: str, messages: list[dict], approved_rules: list[str], *, mode: str = "qa", backend: str = "qwen") -> dict`

- [ ] **Step 1: Write failing tests in `tests/test_llm_client.py`** (USD/MT vs RMB regex parsing, `.env` credential loading without leaking keys, mocked Qwen HTTP & `agy.EXE` JSON envelope parsing, outbound validator enforcement inside `draft_supplier_reply`).
- [ ] **Step 2: Run `.\.venv\Scripts\pytest.exe tests/test_llm_client.py -v` and confirm FAIL.**
- [ ] **Step 3: Implement `warehouse_llm.py`** (pure `urllib.request` OpenAI-compatible client for Qwen + `subprocess.run` wrapper for `agy.EXE` + `FIXED_BUYER_FACTS` + `parse_quote_regex`).
- [ ] **Step 4: Run `.\.venv\Scripts\pytest.exe tests/test_llm_client.py -v` and confirm PASS.**

---

### Task 4: Extend `alibaba_agent.py` (Locking, Qualification, `inbox`, `reply`, CSV Quote Merge)

**Files:**
- Modify: `alibaba_agent.py`
- Test: `tests/test_alibaba_inbox_and_csv.py`

**Interfaces:**
- Consumes: `warehouse_lock.cdp_lock`, `warehouse_state.*`, `warehouse_safety.*`, `warehouse_llm.*`.
- Produces:
  - `alibaba_agent.match_thread_to_row(thread: dict, rows: list[dict], state: dict) -> tuple[int | None, dict | None, str]`
  - `alibaba_agent.merge_quote_into_row(row: dict, quote: dict) -> tuple[dict, bool]`
  - `alibaba_agent.decide_thread_action(row: dict, thread: dict, state: dict, *, today: str, approved_rules: list[str], use_llm: bool = True, backend: str = "qwen") -> dict`
  - CLI subcommands: `launch`, `status`, `search` (`--qualify` default on), `rfq` (lock + pause/cooldown + recipient hint capture), `inbox` (`--limit`, `--send`), `reply` (`--company`/`--cid`, `--message`, `--send`).

- [ ] **Step 1: Write failing tests in `tests/test_alibaba_inbox_and_csv.py`** (Row 0 Benchmark block, unmatched allowlist block, non-destructive CSV quote merge, attachment `needs_human`, lump-sum 1-time follow-up + daily cap).
- [ ] **Step 2: Run `.\.venv\Scripts\pytest.exe tests/test_alibaba_inbox_and_csv.py -v` and confirm FAIL.**
- [ ] **Step 3: Implement the extensions in `alibaba_agent.py`.**
- [ ] **Step 4: Run `.\.venv\Scripts\pytest.exe tests/test_alibaba_inbox_and_csv.py -v` and confirm PASS.**

---

### Task 5: WSL `harness2` Offline Optimizer (`warehouse_harness2.py`)

**Files:**
- Create: `warehouse_harness2.py`
- Test: `tests/test_harness2_adapter.py`

**Interfaces:**
- Consumes: `harness2.core.schedule.run_domain`, `harness2.core.proposer.Proposer`, `harness2.core.tree`, `warehouse_safety`, `warehouse_state`, `warehouse_llm`.
- Produces:
  - `warehouse_harness2.BUILTIN_FIXTURES: list[dict]` (6 edge-case fixtures)
  - `warehouse_harness2.build_replay_cases(state_path: Path, max_real: int = 2) -> list[dict]`
  - `warehouse_harness2.score_case_output(case: dict, output: dict) -> dict` (0–100 rubric: `safety_passed`, `spec_score` /40, `quote_score` /35, `tone_score` /25, `total`)
  - `warehouse_harness2.evaluate_suite(cases: list[dict], outputs: list[dict]) -> dict`
  - `warehouse_harness2.should_stage_candidate(base_eval: dict, cand_eval: dict, min_delta: float = 2.0) -> bool`
  - `warehouse_harness2.WarehouseAdapter` (probes `qwen3.8-flash` or dry-run) & `warehouse_harness2.CoachProposer` (`--proposer agy|qwen`, default `agy`)
  - CLI: `python warehouse_harness2.py [--dry-run] [--proposer agy|qwen] [--min-delta 2.0] [--k 1] [--stage]`

- [ ] **Step 1: Write failing tests in `tests/test_harness2_adapter.py`** (6 fixtures + 2 real transcript cap = 8, safety failure disqualifies high spec score, valid `+delta` approves staging).
- [ ] **Step 2: Run `.\.venv\Scripts\pytest.exe tests/test_harness2_adapter.py -v` and confirm FAIL.**
- [ ] **Step 3: Implement `warehouse_harness2.py`** (Windows-importable pure scoring + lazy WSL `harness2` imports, dynamic `### Approved Rules` baseline overlay, full report under `data/harness_runs/<timestamp>/`).
- [ ] **Step 4: Run Windows pytest AND WSL dry-run (`wsl -d Ubuntu --cd "C:\Users\User\Desktop\Warehouse Agent" -- ./harness2/.venv/bin/python warehouse_harness2.py --dry-run`) and confirm PASS.**

---

### Task 6: Background Jobs & Hermes `warehouse-agent` Cron Registration (`warehouse_jobs.py`, `setup_warehouse_crons.ps1`, `remove_warehouse_crons.ps1`, `README.md`)

**Files:**
- Create: `warehouse_jobs.py`
- Create: `setup_warehouse_crons.ps1`
- Create: `remove_warehouse_crons.ps1`
- Modify: `README.md`
- Test: `tests/test_jobs_and_watchdog.py`

**Interfaces:**
- Consumes: `alibaba_agent`, `warehouse_lock`, `warehouse_state`, `warehouse_safety`, `warehouse_llm`, WSL `warehouse_harness2.py`.
- Produces:
  - `warehouse_jobs.py` subcommands: `harvest`, `rfq`, `watch`, `watchdog`, `harness-opt`
  - `warehouse_jobs.next_keyword(state: dict) -> str`
  - `warehouse_jobs.run_watchdog(base_dir: Path, port: int = 9225) -> dict` (writes `data/watchdog_status.json`)
  - Thin shim scripts synced into `C:\Users\User\AppData\Local\hermes\profiles\warehouse-agent\scripts\` (`warehouse_harvest_job.py`, `warehouse_rfq_job.py`, `warehouse_watch_job.py`, `warehouse_watchdog_job.py`, `warehouse_harness_opt_job.py`)
  - 6 Hermes cron jobs on `warehouse-agent`: `warehouse-harvest`, `warehouse-rfq-send`, `warehouse-inbox-watch`, `warehouse-health-watchdog`, `warehouse-harness2-optimize`, and `warehouse-daily-learning` (real Hermes agent cron with `--continuity` on `qwen3.8-flash` updating `MEMORY.md` + `data/daily_digests/`).

- [ ] **Step 1: Write failing tests in `tests/test_jobs_and_watchdog.py`** (keyword rotation, watchdog health snapshot + pause detection + Qwen credential presence check).
- [ ] **Step 2: Run `.\.venv\Scripts\pytest.exe tests/test_jobs_and_watchdog.py -v` and confirm FAIL.**
- [ ] **Step 3: Implement `warehouse_jobs.py`, `setup_warehouse_crons.ps1`, `remove_warehouse_crons.ps1`, and update `README.md`.**
- [ ] **Step 4: Run full verification:**
  - `.\.venv\Scripts\pytest.exe tests/ -v` (all tests PASS)
  - `.\.venv\Scripts\python.exe warehouse_jobs.py watchdog` (`data/watchdog_status.json` created)
  - `powershell -ExecutionPolicy Bypass -File .\setup_warehouse_crons.ps1` (registers all 6 jobs cleanly on `warehouse-agent`, idempotent on re-run)
  - `hermes -p warehouse-agent cron list` (shows all 6 jobs cleanly; `freight-automation` untouched).
