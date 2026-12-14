# Warehouse Agent — End-to-End Sourcing & Alibaba Drawing RFQ Guide

**Project Folder:** `C:\Users\Enduser\Desktop\Warehouse Agent\Warehouse Agent`  
**Last Verified Run:** 2026-12-11 (Chrome CDP port `9225`, dry-run verified on Supplier #1 with `warehouse_drawing.png` attached on Alibaba Contact Supplier form)

---

## 1. What This Agent Does

The Warehouse Agent (`alibaba_agent.py`) automates **finding verified steel-structure warehouse manufacturers on Alibaba** and **sending standardized RFQ inquiries with `assets/warehouse_drawing.png` attached** directly through Alibaba's official on-platform messaging form.

It drives a **dedicated, isolated Google Chrome profile** over Chrome DevTools Protocol (CDP, port `9225`) so:
- Your main Chrome browser and personal profiles stay untouched.
- You log in once to your Alibaba buyer account in that dedicated window (no passwords stored in code).
- Every search, profile scrape, message fill, drawing upload, and submission runs visibly in Chrome so you can audit every step.

---

## 2. End-to-End Workflow Overview

```text
[1. Launch Dedicated Chrome (Port 9225)]
        |
        v
[2. Search Verified Factories on Alibaba (`search`)]
    - Filters: IndexArea=company_en, verifiedManufactory=true
    - Scrapes company_profile.html (audit, area, staff, R&D, port, rating)
    - Deduplicates & appends new factories to suppliers_shortlist.csv (Pending)
        |
        v
[3. Review Shortlist & Edit Specs]
    - Check Tier 1 / Tier 2 ranking in suppliers_shortlist.csv
    - Confirm project specs in rfq_template.txt
    - Confirm drawing file in assets/warehouse_drawing.png
        |
        v
[4. Dry-Run RFQ (`rfq` without --send)]
    - Opens supplier's official Alibaba profile -> msgsend/contact.htm
    - Fills rfq_template.txt into inquiry box
    - Unchecks Alibaba 24h auto-broadcast to other suppliers
    - Uploads assets/warehouse_drawing.png via CDP file injection
    - STOPS before clicking Send -> human inspects Chrome window
        |
        v
[5. Controlled Live Send (`rfq --send`)]
    - Requires explicit `SEND` confirmation
    - Clicks "Send inquiry now" & verifies confirmation message
    - Updates suppliers_shortlist.csv (Outreach_Status = Sent, Date_Sent)
    - Waits 8s delay between suppliers (throttling / anti-spam)
        |
        v
[6. Collect Quotes in Alibaba Message Center & Benchmark]
    - Suppliers reply on Alibaba only (no WhatsApp/WeChat/off-platform)
    - Log incoming $/ton, total tons, options, and FOB totals in CSV
    - Compare apples-to-apples against Row 0 (Sherry benchmark PDF)
```

---

## 3. Workspace Files & Roles

| File | Role | Sent to Suppliers? |
|---|---|---|
| `alibaba_agent.py` | Main Python CLI automation (`launch`, `status`, `search`, `rfq`) | No |
| `run_agent.bat` | Windows launcher that runs `alibaba_agent.py` using the local Python venv (`websockets`) | No |
| `rfq_template.txt` | Editable RFQ text message sent to every supplier (specs + required itemized breakdown) | **Yes (message body)** |
| `assets/warehouse_drawing.png` | Concept architectural drawing (1.1 MB PNG) attached to each Alibaba inquiry | **Yes (ONLY allowed attachment)** |
| `assets/reference_quotation.pdf` | Internal Sherry benchmark quotation (Oct 2026) for cost comparison | **NEVER — hard-blocked in code** |
| `suppliers_shortlist.csv` | Master supplier database + outreach status + quote comparison tracker | No |
| `alibaba_sourcing_package.md` | Full benchmark analysis vs. Sherry's PDF, Tier 1 & Tier 2 profiles, pricing rules | No |
| `README.md` | Quick-start command reference | No |
| `HOW_THE_AGENT_WORKS.md` | This end-to-end operational guide | No |

**Dedicated Chrome Profile Path:**  
`C:\Users\Enduser\AppData\Local\hermes\cache\chrome-alibaba-profile` (CDP debugging port `9225`)

---

## 4. Phase-by-Phase Mechanics

### Phase A — Session Setup (`launch` & `status`)
1. `run_agent.bat launch` checks if Chrome CDP is already listening on `127.0.0.1:9225`.
2. If offline, it starts Chrome with `--user-data-dir=<chrome-alibaba-profile>` and `--remote-debugging-port=9225` pointing to `https://login.alibaba.com/`.
3. Because the profile directory persists on disk, your Alibaba login cookies stay saved across runs until Alibaba expires the session.
4. `run_agent.bat status` checks whether CDP is `ONLINE` or `OFFLINE`, prints open tabs, and summarizes `suppliers_shortlist.csv` counts by `Outreach_Status`.

### Phase B — Finding Warehouse Suppliers (`search`)
When finding new manufacturers for a warehouse project:
1. Queries Alibaba's **Verified Manufacturers** directory directly (skipping generic product/trading listings):
   ```text
   https://www.alibaba.com/trade/search?fsb=y&IndexArea=company_en&SearchText=steel+structure+warehouse&verifiedManufactory=true&page=1
   ```
2. Extracts company cards from each search page (`--pages N`) and keeps only strict `https://*.alibaba.com` URLs.
3. Deduplicates against all `Profile_URL` values already present in `suppliers_shortlist.csv`.
4. Visits up to `--max-profiles` new suppliers' `company_profile.html` pages and parses:
   - Third-party audit agency (`Intertek`, `SGS Group`, `TUV Rheinland`, or `Verified Manufacturer`)
   - Province/Location and auto-mapped `Nearest_FOB_Port` (e.g., Shandong -> Qingdao, Hebei/Beijing -> Tianjin, Liaoning -> Dalian, Jiangsu/Anhui -> Shanghai)
   - `Factory_Area_m2`, `Staff`, `RD_Engineers`, `Alibaba_Years`, `Rating_Reviews`, `Response_Time`
5. Assigns sequential `Rank`, sets `Tier` (default `Tier 2`, editable in CSV), sets `Outreach_Status = Pending`, and saves immediately to `suppliers_shortlist.csv`.
6. **CAPTCHA safety:** If Alibaba displays a slider/verification check on search or mid-scrape, the agent stops immediately, saves all progress collected so far, and asks you to solve the slider manually in Chrome before re-running.

### Phase C — Sending the Warehouse Drawing via Alibaba RFQ (`rfq`)
This is the exact sequence the agent executes for each targeted supplier:

1. **Load & Validate Inputs**
   - Reads `rfq_template.txt` as UTF-8 text.
   - Validates attachments against the hard-coded allowlist `ALLOWED_ATTACHMENT_NAMES = {'warehouse_drawing.png'}`.
   - If any unauthorized filename (such as `reference_quotation.pdf`) is passed, or if `assets/warehouse_drawing.png` is missing, the script **aborts before opening any supplier page**.
2. **Filter Target Suppliers**
   - Selects rows from `suppliers_shortlist.csv` where `Outreach_Status == Pending` (skips `Sent`, `Sent (Verify)`, and `Quoted (Ref Only)` to prevent duplicates).
   - Applies optional filters: `--tier "Tier 1"`, `--company "Senwang"`, and `--limit N` (default `5`).
   - Verifies every `Profile_URL` passes `is_allowed_alibaba_url()`.
3. **Navigate to Official Alibaba Contact Form**
   - Opens the supplier's `company_profile.html` in the logged-in Chrome tab.
   - Locates the supplier's on-platform `msgsend/contact.htm` link and enforces `is_allowed_alibaba_url(contact_url, require_contact_form=True)`.
   - If no official Alibaba Contact Supplier link is found, skips that supplier (never falls back to external links, email, WhatsApp, or WeChat).
4. **Fill RFQ Message & Disable Auto-Broadcast**
   - Opens `msgsend/contact.htm` and populates `textarea#inquiry-content` using the native `HTMLTextAreaElement.prototype.value` setter plus `input`, `change`, and `blur` events so Alibaba's frontend state registers the full message.
   - Checks `#respond-in-oneday` (Alibaba's checkbox that broadcasts your inquiry + drawing to random suppliers if no reply in 24h) and **unchecks it by default** so your drawing only goes to your shortlisted factories. (Pass `--also-broadcast-rfq` only if you intentionally want Alibaba to broadcast it.)
5. **Attach `warehouse_drawing.png`**
   - Queries `input[type="file"]` in the active DOM via CDP (`DOM.getDocument` -> `DOM.querySelector`) and calls `DOM.setFileInputFiles` with the absolute path to `assets/warehouse_drawing.png`.
   - Waits 3 seconds for Alibaba's uploader to finish uploading and display `warehouse_drawing.png` in the attachment list.
6. **Dry-Run Stop vs. Live Submission**
   - **Dry-Run (default, no `--send`):** Stops here. The form stays open in Chrome with the filled RFQ text and uploaded `warehouse_drawing.png` so you can visually verify everything.
   - **Live Send (`--send`):**
     - Prompts you to type `SEND` before processing (unless `--yes` is passed).
     - Clicks `Send inquiry now` (`input[type=submit].ui2-button-primary`).
     - Waits 4 seconds and checks the result page for confirmation (`inquiry has been sent` / `sent successfully`) or a post-submit CAPTCHA.
     - Writes `Outreach_Status = Sent` (or `Sent (Verify)` if confirmation wording differs) and `Date_Sent = YYYY-MM-DD` directly to `suppliers_shortlist.csv` after **each** supplier so partial runs never lose tracking state.
     - Sleeps `--delay` seconds (default `8.0s`) before moving to the next factory.

---

## 5. What Is Sent in the Drawing (`assets/warehouse_drawing.png`)

The attached 1.1 MB sheet is titled **"One Warehouse Unit – Floor Plans"** and includes:
- **3 Floor Plans (1:200):** Ground Floor Bare Shell (`18.5 m W x 64.0 m L`, 2 loading docks), Optional Mezzanine Level 1 (`~300-500 sqm`), Optional Mezzanine Level 2 (`~300-500 sqm`, open to below)
- **3 Elevations:** Front Elevation (2 roll-up doors with dock levelers + 2 personnel doors), Rear Elevation (louvers + 1 door), Side Elevation (bay frames + louvers, scale 1:400)
- **1 Longitudinal Section (1:200):** Shows 2-floor mezzanine framing, stairs, and dock clearance
- **Unit Dimensions Table & Notes 1–5:** Bare shell only, indicative/customizable mezzanines, structural members subject to structural engineer, dimensions in mm, doors/dock levelers/stairs for reference only.

### Drawing Details Suppliers Will Likely Clarify
Expect factory structural engineers to ask about these minor inconsistencies printed on the concept sheet (good to keep your standard answers ready in Alibaba Message Center):
1. **Ground Area Label:** Drawing text says `1,270 sqm`, while `18.5 m x 64.0 m = 1,184 sqm`. (`rfq_template.txt` specifies `18.5m x 64.0m = 1,184 m2`.)
2. **Length Grid Sum:** Printed bay grid segments (`6,000 + 4x10,000 + 6,000`) sum to `52,000 mm`, whereas the overall building length is `64,000 mm`. Confirm whether total length is `64 m` (e.g., 8 bays x 8 m or 6 bays x ~10.67 m).
3. **Clear Height vs. Ridge Height:** Clear height is noted as `10,000–12,000 mm` while ridge height is `11,000–12,000 mm` (and the 3 section floor levels sum to `10,000–11,500 mm`). Confirm base quote at **10 m clear eave height** (plus delta for 12 m), as requested in `rfq_template.txt`.
4. **Scale Note:** Side elevation is `1:400` while all other views are `1:200`.

---

## 6. Built-In Safety Guardrails

| Guardrail | How It Works |
|---|---|
| **Strict Attachment Allowlist** | Only `warehouse_drawing.png` is allowed (`ALLOWED_ATTACHMENT_NAMES`). `reference_quotation.pdf` and any other file are hard-blocked at runtime so competitor pricing is never leaked. |
| **Alibaba-Only Channel Lock** | `is_allowed_alibaba_url()` blocks non-HTTPS, non-`alibaba.com`, WhatsApp, WeChat, email, and external URLs. `rfq_template.txt` also instructs factories to keep all replies and quotes in Alibaba Message Center. |
| **Dry-Run by Default** | `rfq` never clicks Submit unless `--send` is explicitly supplied. |
| **Interactive `SEND` Confirmation** | Live sends require typing `SEND` before any inquiry is dispatched. |
| **Duplicate-Send Prevention** | Automatically skips any supplier whose `Outreach_Status` is not `Pending`, and saves CSV immediately after every individual send. |
| **Private Drawing Control** | Alibaba's 24h broadcast checkbox (`#respond-in-oneday`) is unchecked by default so your drawing is not sprayed to unvetted brokers. |
| **CAPTCHA & Login Safety** | Never stores credentials or bypasses CAPTCHAs; pauses cleanly for manual human resolution in Chrome. |

---

## 7. Command Cheat Sheet

Run these from `C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent` (use `bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh"` in Hermes/git-bash, or `.\run_agent.bat` in PowerShell/CMD):

```bash
# 1. Check Chrome CDP connection (:9225) + shortlist status
bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" status

# 2. Open dedicated Alibaba Chrome window (port 9225)
bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" launch

# 3. ONE-STEP (Utos -> Hanap + Bigay Local Drawing): search verified factories + fill RFQ + attach local drawing
# Dry-run default; add --send --yes --delay 8 to send live (add --no-llm to skip Qwen screening)
bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" auto --query "steel structure warehouse" --max-profiles 5 --limit 5 --drawing "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/assets/warehouse_drawing.png"

# 4. Search & scrape additional verified warehouse factories into CSV only
bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" search --query "steel structure warehouse" --pages 1 --max-profiles 6

# 5. Dry-run RFQ on 1 Tier 1 supplier (fills text + attaches local drawing, NO send)
bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" rfq --tier "Tier 1" --limit 1 --drawing "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/assets/warehouse_drawing.png"

# 6. Live send RFQ + local drawing to Tier 1 suppliers (max 5/batch)
bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" rfq --tier "Tier 1" --limit 5 --delay 8 --send --yes

# 7. Talk to suppliers / check Alibaba Message Center (extract text quotes + draft/send validated Q&A replies)
bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" inbox --limit 15

# 8. Send a specific follow-up message (and optional local drawing) to one supplier in Alibaba Messenger (add --send for live)
bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" reply --company "Senwang" --message "Confirmed: 18.5m x 64.0m (1,184 m2), 10m clear base, 75 m/s wind. Please send itemized FOB USD/ton breakdown here on Alibaba."
```

---

## 8. Current Shortlist State & Post-RFQ Benchmarking

- **Shortlist CSV (`suppliers_shortlist.csv`):** 11 total rows
  - **Row 0 (Benchmark Reference Only):** Shenyang Lanying / Liaoning Tianying (Sherry PDF) — `Quoted (Ref Only)`, never messaged by the agent
  - **Tier 1 (Ranks #1–#5):** 5 verified factories (`Pending`) — Qingdao Senwang, Beijing Duowei, Lanjing Steel Structure, Shenyang Zhongwei, Hebei Hongji Shunda
  - **Tier 2 (Ranks #6–#10):** 5 backup verified factories (`Pending`) — Jiangsu Bafang, Shijiazhuang Sanhe, Anhui Sengang, Shandong Sealand, Qingdao Lingshan
- **When Replies Arrive in Alibaba Message Center:**
  1. Keep all quote files and technical Q&A inside Alibaba Message Center.
  2. Fill the blank pricing columns in `suppliers_shortlist.csv` (`Q355B_USD_per_Ton`, `Total_Steel_Tons`, `Base_Steel_FOB_USD`, `Mezzanine_OptA_USD`, `Mezzanine_OptB_USD`, `All_In_USD_per_Ton`, `Base_USD_per_m2`, `Containers_40HQ`, `Lead_Time_Days`).
  3. Score quotes **by `$/ton` first** against Sherry's benchmark (`Q355B` target `$760–$840/T`, galvanized Z-purlins `$620–$680/T`, all-in FOB China `$850–$930/T`), keeping Steel Structure Only separated from optional Mezzanines and Roof/Wall Cladding.

---

## 9. Reusing the Agent for Future Warehouse Projects

To reuse this workflow for another warehouse size or drawing:
1. Replace `assets/warehouse_drawing.png` with the new concept drawing (keep the exact filename `warehouse_drawing.png`, or add the new filename to `ALLOWED_ATTACHMENT_NAMES` in `alibaba_agent.py`).
2. Update dimensions, wind speed, steel grades, and scope in `rfq_template.txt`.
3. Run `run_agent.bat search --query "<new keywords>"` if you need fresh suppliers, then run a dry-run (`run_agent.bat rfq --limit 1`) before any `--send` batch.

---

## 10. Fresh-Session Hermes + Qwen Setup (`.md` Context Stack)

So that any **fresh new Hermes session** (including the Qwen-powered `warehouse-agent` profile) immediately knows the workflow without prior chat history, the instructions are layered across these `.md` files:

| Layer | File | Purpose |
|---|---|---|
| **Profile Identity** | `%LOCALAPPDATA%/hermes/profiles/warehouse-agent/SOUL.md` | Always loaded by `hermes -p warehouse-agent` regardless of cwd; enforces Alibaba-only, drawing-only, workspace fence, and points to project docs. |
| **Profile Memory** | `%LOCALAPPDATA%/hermes/profiles/warehouse-agent/memories/MEMORY.md` & `USER.md` | Compact persistent environment facts (paths, Chrome `:9225`, bash-safe command syntax) and user Taglish reporting preferences. |
| **Project Context** | `C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/AGENTS.md` | Auto-injected when Hermes runs inside `Warehouse Agent`; concise operating guide + continuous-run rules. |
| **Reusable Skill** | `warehouse-sourcing/SKILL.md` | On-demand skill loaded in both `warehouse-agent` and `default` profiles with bash-safe commands, drawing Q&A, and guardrails. |
| **Operational SOP** | `C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/RUNBOOK.md` | Continuous-run state machine, anti-repeat Alibaba keyword queue, CAPTCHA/login recovery, Alibaba Q&A templates, quote logging, and ready-to-use Qwen CLI/cron templates (offline until activated). |

> **Windows git-bash note:** Inside Hermes `terminal`, invoke `bash "C:/Users/Enduser/Desktop/Warehouse Agent/Warehouse Agent/run_agent.sh" <cmd>` (avoid `run_agent.bat` from git-bash when arguments have spaces like `"Tier 1"` because `cmd.exe /c` strips outer quotes, and never prefix with PowerShell's `&`).
