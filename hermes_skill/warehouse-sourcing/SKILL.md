---
name: warehouse-sourcing
description: Use when sourcing steel warehouse suppliers on Alibaba.
version: 1.3.0
platforms: [windows]
metadata:
  hermes:
    tags: [alibaba, warehouse, steel-structure, rfq, sourcing, procurement]
---

# Warehouse Sourcing Skill

Operates the local Alibaba steel structure warehouse sourcing & RFQ automation in the active `Warehouse Agent` workspace via a dedicated Chrome DevTools Protocol (CDP) browser on port `9225`.

## STRICT NON-NEGOTIABLE RULES

1. **Alibaba-Only Messaging (STRICT):** ALL supplier outreach and replies MUST happen strictly inside official `https://*.alibaba.com` pages (Contact Supplier `msgsend/contact.htm` and Alibaba Message Center). **NEVER** message, contact, or move suppliers to WhatsApp, WeChat, email, SMS, phone, Telegram, Facebook, or any external site/app.
2. **Drawing-Only Attachment (STRICT):** **ONLY** `assets/warehouse_drawing.png` may ever be sent/attached to suppliers. Internal benchmark quotations (`assets/reference_quotation.pdf`, Sherry/Lanying/Tianying/`$840`/`$917.22`) MUST NEVER be attached, quoted, or mentioned to any supplier.
3. **Workspace Fence:** Operate ONLY inside this `Warehouse Agent` folder and Chrome CDP `:9225`. Never touch Freight `:9223` or other projects.
4. **CAPTCHA / Login Stop Gate:** Never attempt to bypass Alibaba login walls or slider CAPTCHAs — stop immediately and instruct the user to solve them manually in Chrome `:9225`.
5. **Kill Switch:** If `data/PAUSE_AUTOMATION` exists, never run live `--send` commands unless the user removes the pause file first.

## Quick Reference (Run from workspace root)

```bash
# 1. Check Chrome CDP (:9225) + shortlist CSV summary
bash ./run_agent.sh status

# 2. Launch dedicated Chrome on port 9225 for Alibaba login (if offline)
bash ./run_agent.sh launch

# 3. Search Alibaba verified manufacturers & auto-qualify into suppliers_shortlist.csv
bash ./run_agent.sh search --query "steel structure warehouse" --pages 1 --max-profiles 6

# 4. Dry-run RFQ (fills Contact Supplier form + uploads warehouse_drawing.png, does NOT click Send)
bash ./run_agent.sh rfq --tier "Tier 1" --limit 1

# 5. Live Send RFQ (ONLY after explicit user confirmation; max 3-5 per batch)
bash ./run_agent.sh rfq --tier "Tier 1" --limit 3 --delay 12 --send --yes

# 6. ONE-STEP Autopilot cycle (top-up search if Pending < 8 + capped live RFQ batch)
"./.venv/Scripts/python.exe" warehouse_jobs.py drive --send --min-pending 8 --batch 3 --daily-cap 12 --delay 12

# 7. Watch Alibaba Message Center (dry-run; add --send to reply live)
bash ./run_agent.sh inbox --limit 15

# 8. Send one validated follow-up reply in Alibaba Messenger
bash ./run_agent.sh reply --company "Senwang" --message "..." --send

# 9. Run offline Harness2 Propose -> Probe -> Compose optimizer (WSL + Qwen prober + Antigravity coach)
"./.venv/Scripts/python.exe" warehouse_jobs.py harness-opt --proposer agy --probe-backend qwen --stage
```

## Target Project Specs & Drawing Clarifications
- **Building:** `18.5m (W) x 64.0m (L) = 1,184 m2` ground footprint, `10-12m` clear height (`10m` clear eave base + optional `12m` delta), Philippines typhoon zone (**75 m/s wind**, 0 snow).
- **Known `warehouse_drawing.png` discrepancies:**
  - Concept label `1,270 sqm` -> confirm **`18.5m x 64.0m = 1,184 m2`**.
  - Printed grid sums to `52,000 mm` -> confirm **`64.0m` total length** (factory proposes optimal bay spacing).
- **Materials & Scope:** Q355B welded H-steel main frame, Q235B secondary/bracing, galvanized Z/C purlins/girts, Sa 2.5 + `>=60 um` primer; Option A (1 mezzanine, 300-500 m2) & Option B (2 mezzanines, 600-1,000 m2) quoted separately; cladding quoted separately; no overhead crane or doors unless quoted as a separate optional line item.
- **Delivery:** FOB China Port (Qingdao / Tianjin / Dalian / Shanghai), 40'HQ containers + lightweight steel skids.
