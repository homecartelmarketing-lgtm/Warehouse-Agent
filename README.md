# Warehouse Agent — Alibaba Sourcing, RFQ, Message Center & Daily Learning Automation

Background Alibaba steel-structure warehouse sourcing & learning automation running on your **Hermes `warehouse-agent` profile (`qwen3.8-flash`)** + **Google Research `harness2` (WSL Ubuntu, coached by Google Antigravity `agy.EXE`)**, connected to your dedicated logged-in Chrome (`port 9225`, completely isolated from main Chrome and Freight `:9223`).

## Key Files
- `AGENTS.md` — Auto-loaded by Hermes (`hermes -p warehouse-agent`) so it immediately knows every command and safety lock when you ask it to scrape, send RFQs, check inbox, or run Harness².
- `alibaba_agent.py` — Main Chrome CDP `:9225` automation (`launch`, `status`, `search`, `rfq`, `auto` one-step search + local drawing RFQ, `inbox`, `reply`).
- `run_agent.sh` / `run_agent.bat` — Launchers for Hermes git-bash (`run_agent.sh`) and Windows PowerShell/CMD (`run_agent.bat`), auto-selecting local `.venv/Scripts/python.exe`.
- `warehouse_lock.py` / `warehouse_state.py` / `warehouse_safety.py` / `warehouse_llm.py` — PID lock, persistent JSON state, strict safety validators, and dual-backend LLM client (`qwen3.8-flash` primary live + `agy.EXE` Harness² coach).
- `warehouse_jobs.py` — Scheduled job runner (`harvest`, `rfq`, `watch`, `watchdog`, `harness-opt`).
- `warehouse_harness2.py` — Offline `harness2` (`Propose → Probe → Compose`) optimizer running inside WSL `harness2/.venv`.
- `setup_warehouse_crons.ps1` / `remove_warehouse_crons.ps1` — Registers/removes all 6 Hermes cron jobs on `warehouse-agent`.
- `docs/learned_playbook.md` — Live `### Approved Rules` + Harness² `### Pending Human Review` staging area.
- `suppliers_shortlist.csv` — Live supplier pipeline & quote tracker (Row 0 = internal Sherry benchmark, hard-blocked from outreach).
- `rfq_template.txt` — Editable RFQ template.
- `assets/warehouse_drawing.png` — ONLY file ever attached to Alibaba RFQs.
- `assets/reference_quotation.pdf` — INTERNAL benchmark only (hard-blocked in code from being sent or mentioned).

## Quick Commands (PowerShell in this folder)

- **Easiest way:** Double-click `run_automation.bat` (interactive menu) or `start_warehouse_agent.bat` (startup check). CLI shortcuts also work: `.\run_automation.bat start`, `drive`, `dry`, `inbox`, `status`, `logs`, `pause`, `resume`.

```powershell
# 1. Check Chrome CDP (:9225) + CSV summary
.\run_agent.bat status

# 2. Launch dedicated Alibaba Chrome (:9225) if offline
.\run_agent.bat launch

# 3. Scrape & auto-qualify verified manufacturers
.\run_agent.bat search --query "steel structure warehouse" --pages 1 --max-profiles 6

# 4. Dry-run RFQ (fills form + drawing, does NOT click Send)
.\run_agent.bat rfq --tier "Tier 1" --limit 1

# 5. Watch Alibaba Message Center (dry-run; add --send for live validated replies)
.\run_agent.bat inbox --limit 15

# 6. Run health watchdog -> data/watchdog_status.json
.\.venv\Scripts\python.exe warehouse_jobs.py watchdog

# 7. Run offline Harness2 optimizer (WSL, 0-token --dry-run or live --stage)
.\.venv\Scripts\python.exe warehouse_jobs.py harness-opt --dry-run
.\.venv\Scripts\python.exe warehouse_jobs.py harness-opt --proposer agy --probe-backend qwen --stage

# 8. Register / remove background Hermes crons on profile 'warehouse-agent'
powershell -ExecutionPolicy Bypass -File .\setup_warehouse_crons.ps1
powershell -ExecutionPolicy Bypass -File .\remove_warehouse_crons.ps1
```

## Pause / Resume Kill Switch
- **Pause all live outbound sends immediately:** create `data/PAUSE_AUTOMATION` (`New-Item -ItemType File data\PAUSE_AUTOMATION`).
- **Resume:** delete `data/PAUSE_AUTOMATION`.

## Approving Harness² Rules
1. Check `docs/learned_playbook.md` under `### Pending Human Review` (and daily digests in `data/daily_digests/`).
2. Move any rule bullet you approve into `### Approved Rules` — both live replies and the next day's Harness² baseline automatically pick it up.
