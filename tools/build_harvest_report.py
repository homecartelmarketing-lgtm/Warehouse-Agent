"""Build docs/nauhang_suppliers.md — readable report of harvested Alibaba warehouse suppliers."""
import csv
import datetime
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CSV = BASE / "suppliers_shortlist.csv"
SNAP = BASE / "data" / "drive_status.json"
LOG = BASE / "data" / "warehouse_live.log"
OUT = BASE / "docs" / "nauhang_suppliers.md"


def latest_harvest_info(rows):
    """Latest harvest stats from data/warehouse_live.log -> (ranks added, query, stop_reason)."""
    info = {"added": 0, "query": "", "stop": "", "line": ""}
    if not LOG.exists():
        return {**info, "ranks": set()}
    for line in LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        if "added=" not in line or ("[HARVEST]" not in line and "Harvest" not in line):
            continue
        info["line"] = line
        try:
            info["added"] = int(line.split("added=")[1].split()[0])
        except (IndexError, ValueError):
            info["added"] = 0
        if "query=" in line:
            info["query"] = line.split("query=")[1].split(" added=")[0].strip("'\"")
        if "stop_reason=" in line:
            info["stop"] = line.split("stop_reason=")[1].split()[0]
    ranks = {str(r.get("Rank")) for r in rows[-info["added"]:]} if info["added"] > 0 else set()
    return {**info, "ranks": ranks}


def cell(value, dash="-"):
    v = str(value or "").strip()
    return v or dash


def table(rows, new_ranks: "set[str] | frozenset[str]" = frozenset()):
    lines = [
        "| Rank | Bago | Tier | Kompanya | Lokasyon | FOB Port | Audit | Factory m2 | RD eng | Alibaba yrs | Status | Date_Sent |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            "| {rk} | {nf} | {t} | {c} | {l} | {p} | {a} | {fa} | {rd} | {y} | {st} | {ds} |".format(
                rk=cell(r.get("Rank")),
                nf="BAGO" if str(r.get("Rank")) in new_ranks else "",
                t=cell(r.get("Tier")),
                c=cell(r.get("Company_Name")),
                l=cell(r.get("Location")),
                p=cell(r.get("Nearest_FOB_Port")),
                a=cell(r.get("Verified_Audit")),
                fa=cell(r.get("Factory_Area_m2")),
                rd=cell(r.get("RD_Engineers")),
                y=cell(r.get("Alibaba_Years")),
                st=cell(r.get("Outreach_Status")),
                ds=cell(r.get("Date_Sent")),
            )
        )
    return "\n".join(lines)


def main():
    rows = list(csv.DictReader(CSV.open(encoding="utf-8-sig")))
    harvest = latest_harvest_info(rows)
    new_ranks = harvest["ranks"]
    counts = {}
    for r in rows:
        st = cell(r.get("Outreach_Status"), "Unknown")
        counts[st] = counts.get(st, 0) + 1

    snap = {}
    if SNAP.exists():
        try:
            snap = json.loads(SNAP.read_text(encoding="utf-8"))
        except Exception:
            snap = {}

    md = [
        "# Mga Nakuhang Suppliers — Warehouse Agent (Alibaba)",
        "",
        "Na-generate: " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "",
        "Source of truth: `suppliers_shortlist.csv` (%d rows). Cycle log: `data/warehouse_live.log`. Last cycle: `data/drive_status.json`." % len(rows),
        "",
        "## Buod",
        "",
    ]
    for k, v in sorted(counts.items()):
        md.append("- %s: %d" % (k, v))
    snap_note = ""
    if snap and not snap.get("skipped"):
        snap_note = " · last cycle: sent_now=%s, pending_after=%s%s" % (
            snap.get("sent_now", 0),
            snap.get("pending_after", "?"),
            (", STOP " + str(snap.get("stop"))) if snap.get("stop") else "",
        )
    md.append(
        "- Pinakabagong harvest: +%d bagong verified factory (query `%s`, stop `%s`) — naka-mark na **BAGO** sa table%s"
        % (harvest["added"], harvest["query"] or "-", harvest["stop"] or "ok", snap_note)
    )
    md += [
        "",
        "## Lahat ng nasa listahan",
        "",
        table(rows, new_ranks),
        "",
        "## Mga BAGONG nahuli (%d factory mula sa pinakabagong harvest)" % len(new_ranks),
        "",
        table([r for r in rows if str(r.get("Rank")) in new_ranks], new_ranks),
        "",
        "## Profile links (i-click sa Chrome :9225)",
        "",
    ]
    for r in rows:
        if str(r.get("Rank")) in new_ranks:
            md.append("- %s — %s" % (cell(r.get("Company_Name")), cell(r.get("Profile_URL"))))
    md += [
        "",
        "## Saan titingin",
        "",
        "1. `suppliers_shortlist.csv` — master tracker (quote columns: Q355B_USD_per_Ton, All_In_USD_per_Ton, Notes)",
        "2. `docs/nauhang_suppliers.md` — report na ito (`rebuild: python tools/build_harvest_report.py`)",
        "3. `data/warehouse_live.log` — [HARVEST] / [DRIVE] / [WATCH] lines kada cycle",
        "4. `data/drive_status.json` — last autopilot cycle (sent_now, harvested, pending_after, stop)",
        "5. Alibaba Message Center sa Chrome :9225 — `https://message.alibaba.com/message/messenger.htm` (mga thread at sagot)",
        "",
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(md), encoding="utf-8")
    print("WROTE", OUT, "rows=", len(rows), "counts=", counts)


if __name__ == "__main__":
    main()
