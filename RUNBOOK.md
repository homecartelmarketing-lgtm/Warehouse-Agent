# Warehouse Agent — Operational Runbook & Continuous-Run SOP

Detailed operational reference for `C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent`. Load this whenever running continuous sourcing/RFQ batches, handling Alibaba errors/CAPTCHAs, replying to supplier technical questions in Alibaba Message Center, or logging returned quotes.

---

## 1. Continuous-Run State Machine (`tuloy-tuloy na run`)

### Quick Command-Driven Mode (Utos -> Hanap -> Bigay Local Drawing -> Kausapin)
When the user gives a direct natural-language order (e.g. *"maghanap ka ng 5 warehouse sa Alibaba, ibigay mo yung local drawing ko, tapos kausapin mo sila"*):
1. **Find + Send Local Drawing in 1 Step (`auto`):**
   ```bash
   # Dry-run first (searches verified Alibaba factories + fills Contact Supplier + attaches local drawing; add --send --yes to send live)
   bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" auto --query "steel structure warehouse" --pages 1 --max-profiles 5 --limit 5 --drawing "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/assets/warehouse_drawing.png"
   ```
   - Supports any user-provided local drawing image/CAD file (`.png`, `.jpg`, `.jpeg`, `.webp`, `.dwg`, `.dxf`) via `--drawing`. Quotation/benchmark PDFs (e.g. Sherry's `reference_quotation.pdf`) are hard-blocked.
   - Add `--no-llm` when running deterministic screening without calling Qwen API.
2. **Converse / Follow Up in Alibaba Message Center (`inbox` + `reply`):**
   ```bash
   # Scan Alibaba Message Center, extract text USD/ton quotes into CSV, and draft Q&A replies (add --send to reply live; --no-llm for read-only)
   bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" inbox --limit 15

   # Direct reply to a specific supplier thread (with optional local drawing re-attachment; add --send to click Send)
   bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" reply --company "Senwang" --message "Confirmed: 18.5m x 64.0m (1,184 m2), 10m clear base, 75 m/s wind. Please send itemized FOB USD/ton breakdown here on Alibaba."
   ```

### Autopilot Mode (fully automatic: maghanap -> i-message ang drawing -> reply)

One self-driving cycle (`search top-up` + `capped live RFQ batch` in a single command):

```bash
# Dry-run: tops up discovery if Pending < 8, then fills ONE Contact Supplier form and does NOT click Send
"./.venv/Scripts/python.exe" warehouse_jobs.py drive

# Live (this is exactly what the cron fires): up to 2 Qwen-personalized sends, 45s apart, max 5/day, ONLY warehouse_drawing.png attached
"./.venv/Scripts/python.exe" warehouse_jobs.py drive --send

# Tuning knobs
"./.venv/Scripts/python.exe" warehouse_jobs.py drive --send --min-pending 10 --batch 5 --daily-cap 20 --tier "Tier 2"
"./.venv/Scripts/python.exe" warehouse_jobs.py drive --send --no-harvest   # message existing queue only, no new search
```

Phases: (1) harvest the next rotating keyword from Section 2 when `Pending < --min-pending` (adds `Tier 2` rows, deduped by `Profile_URL`), (2) live RFQ batch on `Pending` rows in CSV order (Tier 1 first) capped by `--batch` and `--daily-cap`, (3) watchdog snapshot + `data/drive_status.json`.

Built-in guardrails (do not remove):
- **Daily send cap:** `--daily-cap` counts rows whose `Date_Sent` is today, so manual `rfq --send` batches also consume the cap. Batches stay `--limit <= 5` and `--delay >= 8s` (hard-enforced in `warehouse_jobs.py main`).
- **Same-company duplicate guard:** `warehouse_safety.is_duplicate_company()` blocks re-messaging a fabricator already `Sent` under a different Alibaba subdomain (e.g. Senwang appeared twice as `qdsenwangsteel` + `senwangsteelstructure`). Skips are printed as `! Skipping "..." — same fabricator already in pipeline`.
- **CAPTCHA / login stop gate:** `alibaba_agent.py` writes a 60-minute cooldown into `data/warehouse_state.json`; the next `drive` cycle skips live sends and records `stop` in `data/drive_status.json`.
- **Kill switch:** create `data/PAUSE_AUTOMATION` (any content) -> every `drive` / `watch` / `rfq` cycle skips live sends. Delete it to resume.
- **Browser lock:** `cdp_lock('search'|'rfq'|'inbox', wait_seconds=30)` serializes cycles on Chrome `:9225` so cron jobs never fight over the same tab.

Active schedule (Hermes cron, script-only `no_agent`): `warehouse-autopilot` (`*/30 8-20 * * *`, `scripts/warehouse_drive_job.py`) does discovery + messaging; `warehouse-inbox-watch` (every 10 min, 09:00-20:00) auto-answers supplier questions on Alibaba Message Center; `warehouse-health-watchdog` (every 15 min) snapshots `:9225` + CSV counts; `warehouse-harness2-optimize` 18:30; `warehouse-daily-learning` 19:00. `warehouse-harvest` and `warehouse-rfq-send` are PAUSED because `drive` supersedes them (they had no daily cap and no duplicate guard).

### Step-by-Step State Machine

Follow this deterministic decision table on every run so a fresh Hermes/Qwen session never loops or guesses:

| Step | Check / Condition | Action | Next State |
|---|---|---|---|
| **1. Preflight** | Run `bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" status` | Check Chrome CDP `:9225` + `suppliers_shortlist.csv` | If `ONLINE` -> Step 2; if `OFFLINE` -> run `launch` and **STOP** (wait for Alibaba login) |
| **2. Login Check** | Tab URL is `login.alibaba.com` or prompts Sign In | Do NOT bypass login | **STOP** and ask user to sign in inside Chrome `:9225` |
| **3. Asset Check** | Verify `assets/warehouse_drawing.png` + `rfq_template.txt` exist | Abort if missing | If present -> Step 4; if missing -> **STOP** and notify user |
| **4. Pipeline Check** | Count `Pending` rows in target Tier (`Tier 1` first, then `Tier 2`) | If `Pending >= target` -> Step 5; if `Pending < target` and search is authorized -> run `search` (Step 4b) | Proceed or top up |
| **4b. Search Top-Up** | Need more verified manufacturers | Run `bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" search --query "<next query>" --pages 2 --max-profiles 10 --tier "Tier 2"` | Deduplicated rows appended to CSV -> Step 5 (or **STOP** if CAPTCHA) |
| **5. Dry-Run Gate** | First run after editing `rfq_template.txt` or replacing `warehouse_drawing.png`, OR live send not yet approved | Run `bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" rfq --tier "Tier 1" --limit 1` | Inspect output (`Attached file: warehouse_drawing.png`). If live send NOT approved -> **STOP** for user check |
| **6. Live Send Batch** | User explicitly approved live send / continuous run | Run `bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" rfq --tier "<Tier>" --limit 5 --send --yes --delay 8` | Sends up to 5 per batch, writes `Sent` + `Date_Sent` to CSV after each supplier |
| **7. Post-Batch Audit** | Run `bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" status` | Confirm `Sent`, `Sent (Verify)`, `Pending` counts | Report summary in Taglish; stop if batch complete or CAPTCHA hit |

### Batching & Anti-Spam Cadence
- **Max per CLI invocation:** `--limit 5` (never fire 20+ inquiries in one unmonitored burst).
- **Delay between sends:** `--delay 8` (minimum `8.0` seconds; raise to `12.0` if Alibaba loads slowly).
- **Outreach Order:**
  1. **Wave 1:** Tier 1 Ranks `#1–#5` (5 verified factories — highest engineering & audit fit).
  2. **Wave 2:** Tier 2 Ranks `#6–#10` (5 backup verified factories to reach 8–10 total quotes).
  3. **Wave 3 (Expansion):** Only if fewer than 5 solid itemized quotes arrive from Waves 1–2; run `search` with next query below, review factory area (`>=20,000 m2`) & third-party audit (`Intertek` / `SGS` / `TUV`), then send next batch of 5.

---

## 2. Anti-Repeat Alibaba Search Keyword Queue

Use these queries sequentially when running `run_agent.bat search` so continuous discovery yields fresh verified steel-structure factories instead of duplicates (the script always deduplicates by `Profile_URL`):

| Order | Query (`--query`) | Target Focus |
|---|---|---|
| 1 | `steel structure warehouse` | Core prefabricated industrial steel warehouses (baseline) |
| 2 | `prefab steel structure warehouse Q355B` | Heavy H-beam main-frame exporters |
| 3 | `heavy steel structure warehouse mezzanine` | Factories experienced with multi-floor steel mezzanines |
| 4 | `typhoon resistant steel structure building` | High wind-load structural engineering factories |
| 5 | `CE EN1090 steel structure warehouse` | Export-certified structural steel fabricators |
| 6 | `portal frame steel warehouse factory` | Clear-span 18–25m portal frame manufacturers |
| 7 | `prefabricated industrial steel building FOB` | Export-ready FOB Qingdao/Tianjin/Dalian/Shanghai factories |

**Shortlist Qualification Bar (when promoting newly scraped factories from `Tier 2` to `Tier 1`):**
- Verified Manufacturer with third-party audit (`Intertek`, `SGS Group`, `TUV Rheinland`, `BV`)
- Factory area `>= 25,000 m2` and visible R&D/structural engineers (`>= 3`)
- Industrial/heavy steel focus (demote or skip pure poultry-shed / light-gauge prefab cabin sellers)
- Nearest port is a major steel export hub (`Qingdao`, `Tianjin`, `Dalian`, `Shanghai`)

---

## 3. Error, Login & CAPTCHA Recovery Playbook

| Symptom | Root Cause | Exact Recovery Action |
|---|---|---|
| `Chrome CDP: OFFLINE on port 9225` | Dedicated Chrome window is closed | Run `bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" launch`, wait 5s, check `status`. Ask user to sign in if redirected to `login.alibaba.com`. |
| Redirected to `login.alibaba.com` | Alibaba buyer session expired | **STOP.** Ask user to sign in manually in the Chrome `:9225` window. Never enter passwords via script. |
| `CAPTCHA detected` / `drag the slider` | Alibaba anti-bot rate check | **STOP immediately.** All prior rows are already saved to `suppliers_shortlist.csv`. Ask user to solve the slider in Chrome `:9225`, wait 2–3 minutes, then resume (already-`Sent` rows are skipped automatically). |
| `Outreach_Status = Sent (Verify)` | Click succeeded but confirmation banner text differed | Open Alibaba Message Center (`https://message.alibaba.com/message/default.htm`) in Chrome `:9225` and confirm if the message appeared in Sent/Conversations before retrying. Never blindly pass `--include-non-pending`. |
| `File input not found on page` | Alibaba changed Contact Supplier DOM or page didn't finish loading | Re-run a `--limit 1` dry-run and inspect `input[type=file]` in Chrome `:9225`; do NOT send without `warehouse_drawing.png` confirmed in DOM (`span.ui2-file-name`). |
| `ERROR: Attachment blocked by safety policy` | Non-allowlisted file passed to `--attachment` | Only `assets/warehouse_drawing.png` is allowed. Never pass `reference_quotation.pdf`. |
| `'C:\Users\User\Desktop\Warehouse' is not recognized` or `syntax error near unexpected token '&'` | Calling `run_agent.bat` from git-bash with quoted spaced args (`cmd.exe /c` strips quotes) or using PowerShell `&` | Always invoke `bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" <subcommand>` inside Hermes git-bash `terminal`. |

---

## 4. Alibaba Message Center Supplier Q&A Templates

Keep ALL replies strictly inside **Alibaba Message Center** (`https://message.alibaba.com/...`). Never share WhatsApp, WeChat, email, or Sherry's reference PDF.

### Template A — Clarifying `warehouse_drawing.png` Concept-Sheet Dimensions
Use when a factory engineer spots the printed concept-drawing discrepancies:
```text
Thank you for reviewing the drawing carefully. Please use these confirmed project specifications for your quotation:
1. Footprint: 18.5m (W) x 64.0m (L) = 1,184 m2 ground area (please disregard the 1,270 sqm concept label).
2. Total Length & Bay Spacing: Confirmed 64.0m total length. Please propose your optimal structural bay spacing (e.g., 8 bays x 8.0m or your recommended spacing for 75 m/s wind).
3. Clear Height: Please quote 10.0m clear eave height as the base price, and show the price/weight delta for 12.0m clear height separately.
4. Wind & Snow: 75 m/s typhoon wind speed (Philippines), 0 snow load.
5. Scope: Please keep Steel Structure Only (Q355B main frame + Q235B bracing + galvanized Z/C purlins/girts + fasteners + FOB port/skids) separated from Optional Mezzanine A (1 floor, 300-500 m2), Optional Mezzanine B (2 floors, 600-1,000 m2), and Optional Cladding.
Please send your itemized PDF/Excel quotation here in Alibaba Message Center.
```

### Template B — Declining Off-Platform Requests (WhatsApp / WeChat / Email)
```text
Thank you for your reply. Per our company procurement policy, all technical Q&A, drawings, and formal quotations must remain strictly inside Alibaba Message Center so our procurement team can audit and compare quotes on-platform. Please upload your itemized PDF/Excel quotation directly in this Alibaba chat.
```

### Template C — Pushing Back on Lump-Sum `$/m2` Quotes (Forcing Apples-to-Apples `$/ton`)
```text
Thank you for the initial estimate. To move forward to our technical shortlist, please break down your FOB China Port quote into:
- Main H-steel frame (Q355B): Total Tons + USD/Ton + Subtotal
- Secondary steel / bracing (Q235B): Total Tons + USD/Ton + Subtotal
- Galvanized Z/C purlins & girts (state g/m2 zinc): Total Tons + USD/Ton + Subtotal
- Anchor bolts & high-strength 10.9S bolts: Lot price
- FOB port loading, inland haulage, customs & number of 40'HQ containers (+ lightweight steel skids)
- Separate pricing for Optional Mezzanine A (1 floor), Option B (2 floors), and Optional Roof/Wall Cladding
Please also confirm your design wind speed (75 m/s) and paint/shot-blast spec (Sa 2.5 + >=60 um primer).
```

---

## 5. Quote Logging & Apples-to-Apples Benchmarking SOP

When a supplier sends a quote in Alibaba Message Center:
1. Extract and fill these exact columns in `C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/suppliers_shortlist.csv`:
   - `Outreach_Status`: change from `Sent` -> `Quoted` (or `Replied - Clarifying` if waiting for itemized tonnage)
   - `Q355B_USD_per_Ton`: Ex-Works welded H-steel Q355B rate (`$/T`)
   - `Total_Steel_Tons`: Base warehouse steel frame tonnage (excluding optional mezzanines & cladding)
   - `Base_Steel_FOB_USD`: Total FOB China Port price for Steel Structure Only (steel + bolts + port/loading + skids)
   - `Mezzanine_OptA_USD`: Optional 1-floor mezzanine (`300–500 m2`)
   - `Mezzanine_OptB_USD`: Optional 2-floor mezzanine (`600–1,000 m2`)
   - `All_In_USD_per_Ton`: `Base_Steel_FOB_USD / Total_Steel_Tons`
   - `Base_USD_per_m2`: `Base_Steel_FOB_USD / 1184`
   - `Containers_40HQ`: Estimated 40'HQ container count
   - `Lead_Time_Days`: Production days after deposit & drawing approval
   - `Notes`: Wind spec confirmed (`75 m/s`?), paint/zinc spec, exclusions, red flags
2. **Benchmark Scoring vs. Internal Reference (Row 0 — Sherry PDF, NEVER share with suppliers):**
   - **Green (Strong):** `Q355B <= $820/T`, `All-in FOB <= $900/T`, base steel weight `55–78 T` (`45–65 kg/m2`), `75 m/s` confirmed, third-party audit verified.
   - **Yellow (Negotiate):** `Q355B $821–$860/T` or `All-in FOB $901–$950/T`, or missing skids/port breakdown.
   - **Red (Reject / Clarify):** `All-in FOB > $950/T`, suspiciously thin weight (`< 45 T` for 1,184 m2 @ 10–12m height & 75 m/s wind), Q235B substituted for main columns/beams, or lumped `$25–$40/m2` light-duty shed quote.

---

## 6. Future Hermes + Qwen Activation Reference (OFFLINE UNTIL USER APPROVES)

> **Status:** MD files and profile instructions are ready. **Do NOT execute Qwen API commands or enable cron jobs until the user explicitly tells you to activate Qwen API.**

When the user IS ready to run fresh sessions via Qwen (`warehouse-agent` profile, `qwen3.8-flash` on `alibaba-token-plan`):

### A. Interactive Fresh Session (Manual)
```bash
# Launch interactive Qwen session (auto-loads SOUL.md, MEMORY.md, USER.md, AGENTS.md, warehouse-sourcing skill)
warehouse-agent
# Or explicitly:
hermes -p warehouse-agent
```

### B. One-Shot Fresh Session Examples
```bash
# Status check only (no sends)
hermes -p warehouse-agent --oneshot "Run preflight status on Warehouse Agent and summarize Chrome :9225 + Pending counts in short Taglish."

# Search top-up only
hermes -p warehouse-agent --oneshot "Run one verified manufacturer search batch using the next unused query in RUNBOOK.md, append new factories to suppliers_shortlist.csv, and report results in Taglish."

# Approved live RFQ batch (Tier 1, 5 suppliers, drawing attached)
hermes -p warehouse-agent --oneshot "Approved for live send: run preflight, then send RFQ with warehouse_drawing.png to up to 5 Pending Tier 1 suppliers (--send --yes --delay 8). Stop immediately on CAPTCHA or login wall and report in Taglish."
```

### C. Optional Scheduled Continuous Cron Template (Create ONLY when user approves)
```bash
# Example: check status & top up verified suppliers once daily (safe discovery-only cron; keep live --send user-gated unless explicitly authorized)
hermes -p warehouse-agent cron create "0 10 * * *" \
  --name "warehouse-sourcing-daily-check" \
  --skill warehouse-sourcing \
  --workdir "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent" \
  "Follow AGENTS.md and RUNBOOK.md: run preflight status on Chrome :9225; if online and Pending verified factories < 10, run 1 search batch (1 page, max 5 profiles) using the next unused keyword in RUNBOOK.md. Do NOT click live Send unless explicitly authorized. Report status in short Taglish."
```
