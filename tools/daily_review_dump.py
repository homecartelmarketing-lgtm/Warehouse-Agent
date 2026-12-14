"""Read-only dump helper for the daily learning/memory review cron.

Prints a compact view of suppliers_shortlist.csv (status, dates, which quote
columns are populated) so the digest can be derived from artifacts instead of
memory. Never writes anything.
"""
import csv
import sys
from collections import Counter

QUOTE_COLS = (
    "Q355B_USD_per_Ton", "Total_Steel_Tons", "Base_Steel_FOB_USD",
    "Mezzanine_OptA_USD", "Mezzanine_OptB_USD", "All_In_USD_per_Ton",
    "Base_USD_per_m2", "Containers_40HQ", "Lead_Time_Days",
)

def main(path="suppliers_shortlist.csv"):
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    print("total rows:", len(rows))
    print("status:", dict(Counter((r.get("Outreach_Status") or "").strip() for r in rows)))
    print("sent dates:", dict(Counter((r.get("Date_Sent") or "").strip()[:10] for r in rows if (r.get("Date_Sent") or "").strip())))
    print()
    for r in rows:
        filled = [k for k in QUOTE_COLS if (r.get(k) or "").strip()]
        note = (r.get("Notes") or "").strip().replace("\n", " ")
        print("%3s | %-7s | %-52s | %-18s | %-12s | %-24s | sent=%-10s | quotes=%s | note=%s" % (
            r.get("Rank", ""), (r.get("Tier") or "").strip(),
            (r.get("Company_Name") or "")[:52],
            (r.get("Location") or "")[:18],
            (r.get("Nearest_FOB_Port") or "")[:12],
            (r.get("Outreach_Status") or "").strip(),
            (r.get("Date_Sent") or "-")[:10],
            ",".join(filled) or "-",
            note[:110],
        ))

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "suppliers_shortlist.csv")
