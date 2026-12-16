#!/usr/bin/env python3
"""Background job entrypoints for Warehouse Agent Hermes crons."""
from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

import alibaba_agent
import warehouse_llm
import warehouse_lock
import warehouse_paths
import warehouse_safety
import warehouse_specs
import warehouse_state
import warehouse_telegram

BASE_DIR = warehouse_paths.get_app_dir()
LIVE_LOG = BASE_DIR / "data" / "warehouse_live.log"

SEARCH_KEYWORDS = [
    "steel structure warehouse",
    "prefabricated steel warehouse",
    "metal warehouse building",
    "steel structure building",
    "heavy steel structure",
    "portal frame steel warehouse",
    "steel warehouse mezzanine",
    "industrial steel building",
]


def log_line(tag: str, msg: str, base_dir: Path | None = None) -> None:
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] [{tag}] {msg}"
    print(line, flush=True)
    log_path = Path(base_dir or BASE_DIR) / "data" / "warehouse_live.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def next_keyword(state: dict[str, Any]) -> str:
    idx = int(state.get("keyword_index") or 0) % len(SEARCH_KEYWORDS)
    kw = SEARCH_KEYWORDS[idx]
    state["keyword_index"] = (idx + 1) % len(SEARCH_KEYWORDS)
    return kw


def _probe_cdp(port: int) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return True, str(data.get("Browser") or "online")
    except Exception as exc:
        return False, str(exc)


def run_watchdog(base_dir: Path = BASE_DIR, port: int = 9225) -> dict[str, Any]:
    base_dir = Path(base_dir)
    state_path = base_dir / "data" / "warehouse_state.json"
    state = warehouse_state.load_state(state_path)
    paused, pause_why = warehouse_safety.is_automation_paused(base_dir, state)
    cdp_ok, cdp_info = _probe_cdp(port)
    lock_owner = warehouse_lock.current_lock_owner(base_dir / "data" / "alibaba_9225.lock")

    csv_path = base_dir / "suppliers_shortlist.csv"
    rows = alibaba_agent.load_csv(csv_path)
    counts: dict[str, int] = {}
    for r in rows:
        st = (r.get("Outreach_Status") or "Unknown").strip()
        counts[st] = counts.get(st, 0) + 1

    qwen_key, qwen_base = warehouse_llm.load_qwen_credentials()
    agy_exe = warehouse_llm.resolve_agy_exe()
    snap = {
        "checked_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "cdp_port": port,
        "cdp_online": cdp_ok,
        "cdp_info": cdp_info,
        "paused": paused,
        "pause_reason": pause_why,
        "lock_owner": lock_owner,
        "qwen_configured": bool(qwen_key),
        "qwen_base_url": qwen_base,
        "agy_exe": agy_exe,
        "csv_total": len(rows),
        "csv_counts": counts,
        "needs_human_count": len(state.get("needs_human") or []),
        "transcripts_count": len(state.get("transcripts") or []),
    }
    out_path = base_dir / "data" / "watchdog_status.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(snap, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    log_line(
        "WATCHDOG",
        f"cdp_online={cdp_ok} paused={paused} pending={counts.get('Pending', 0)} "
        f"sent={counts.get('Sent', 0)} quoted={counts.get('Quoted', 0)} needs_human={snap['needs_human_count']}",
        base_dir=base_dir,
    )
    return snap


def cmd_harvest(args: argparse.Namespace) -> int:
    state = warehouse_state.load_state()
    paused, why = warehouse_safety.is_automation_paused(BASE_DIR, state)
    if paused and not args.ignore_pause:
        log_line("HARVEST", f"Skipped (paused: {why})")
        return 0
    kw = args.query or next_keyword(state)
    warehouse_state.save_state(state)
    log_line("HARVEST", f"Starting Alibaba verified search: query={kw!r} pages={args.pages} max_profiles={args.max_profiles}")
    s_args = argparse.Namespace(
        port=args.port,
        profile_dir=getattr(args, "profile_dir", ""),
        csv=str(BASE_DIR / "suppliers_shortlist.csv"),
        query=kw,
        pages=args.pages,
        max_profiles=args.max_profiles,
        verified_only=True,
        tier="Tier 2",
        qualify=True,
        backend=args.backend,
        ignore_pause=args.ignore_pause,
    )
    added, stop_reason = asyncio.run(alibaba_agent.run_search(s_args))
    log_line("HARVEST", f"Finished: added={len(added)} stop_reason={stop_reason or 'ok'}")
    return 0


def cmd_rfq(args: argparse.Namespace) -> int:
    state = warehouse_state.load_state()
    paused, why = warehouse_safety.is_automation_paused(BASE_DIR, state)
    if paused and args.send and not args.ignore_pause:
        log_line("RFQ", f"Skipped live send (paused: {why})")
        return 0
    log_line("RFQ", f"Running capped RFQ batch: limit={args.limit} delay={args.delay}s send={args.send}")
    r_args = argparse.Namespace(
        port=args.port,
        profile_dir=getattr(args, "profile_dir", ""),
        csv=str(BASE_DIR / "suppliers_shortlist.csv"),
        tier=args.tier,
        company="",
        limit=args.limit,
        template=str(BASE_DIR / "rfq_template.txt"),
        attachment=[],
        drawing=[],
        no_attachments=False,
        delay=args.delay,
        personalize=not getattr(args, "no_personalize", False),
        no_llm=bool(getattr(args, "no_llm", False)),
        backend=getattr(args, "backend", "qwen"),
        also_broadcast_rfq=False,
        include_non_pending=False,
        send=args.send,
        yes=True,
        ignore_pause=args.ignore_pause,
    )
    asyncio.run(alibaba_agent.run_rfq(r_args))
    log_line("RFQ", "Batch completed.")
    return 0


def maybe_recover_login_cooldown(
    state: dict[str, Any],
    base_dir: Path = BASE_DIR,
    port: int = 9225,
    profile_dir: str = "",
) -> dict[str, Any]:
    """Auto-clear a login-only cooldown once Chrome :9225 is online and signed into Alibaba."""
    if (Path(base_dir) / "data" / "PAUSE_AUTOMATION").exists():
        return state
    reason = str(state.get("pause_reason") or "")
    if not reason.startswith("alibaba_login"):
        return state
    cd_active, _ = warehouse_safety.is_cooldown_active(state)
    if not cd_active:
        return state
    cdp_ok, _ = _probe_cdp(port)
    if not cdp_ok:
        return state
    try:
        rc = asyncio.run(alibaba_agent.run_check_login(argparse.Namespace(port=port, profile_dir=profile_dir)))
    except Exception:
        rc = 1
    if rc == 0:
        state = warehouse_state.load_state()
        log_line("AUTH", f"Alibaba login detected in Chrome :{port}; cleared stale cooldown ({reason})", base_dir=base_dir)
    return state


def cmd_watch(args: argparse.Namespace) -> int:
    state = warehouse_state.load_state()
    state = maybe_recover_login_cooldown(state, BASE_DIR, args.port, profile_dir=getattr(args, "profile_dir", ""))
    paused, why = warehouse_safety.is_automation_paused(BASE_DIR, state)
    if paused and args.send and not args.ignore_pause:
        log_line("WATCH", f"Skipped live watch (paused: {why})")
        return 0
    log_line("WATCH", f"Scanning Alibaba Message Center (limit={args.limit}, send={args.send}, backend={args.backend})")
    i_args = argparse.Namespace(
        port=args.port,
        profile_dir=getattr(args, "profile_dir", ""),
        csv=str(BASE_DIR / "suppliers_shortlist.csv"),
        limit=args.limit,
        max_replies=args.max_replies,
        backend=args.backend,
        no_llm=False,
        send=args.send,
        ignore_pause=args.ignore_pause,
    )
    res = asyncio.run(alibaba_agent.run_inbox(i_args))
    log_line("WATCH", f"Finished: {res}")
    st_name = str((res or {}).get("status") or "")
    if st_name == "restricted":
        warehouse_telegram.notify_event("restricted", "Alibaba account restriction detected in Message Center (paused 24h).", base_dir=BASE_DIR)
    elif st_name == "login_required":
        warehouse_telegram.notify_event("login", "Alibaba login required in Chrome :9225 (Message Center).", base_dir=BASE_DIR)
    elif st_name == "captcha":
        warehouse_telegram.notify_event("captcha", "CAPTCHA detected in Alibaba Message Center.", base_dir=BASE_DIR)
    elif int((res or {}).get("quotes_updated") or 0) > 0:
        warehouse_telegram.notify_event("quote", f"{res['quotes_updated']} new supplier quote(s) extracted into suppliers_shortlist.csv!", base_dir=BASE_DIR)
    return 0


def find_followup_candidates(
    rows: list[dict[str, Any]],
    state: dict[str, Any],
    today: datetime.date | None = None,
    min_days: int = 3,
) -> list[dict[str, Any]]:
    """Return silent Sent factories whose Date_Sent is >= min_days old and never followed up."""
    ref_day = today or datetime.date.today()
    already = state.get("followup_sent") if isinstance(state.get("followup_sent"), dict) else {}
    out: list[dict[str, Any]] = []
    for r in rows:
        status = (r.get("Outreach_Status") or "").strip().lower()
        if status not in ("sent", "sent (verify)"):
            continue
        company = (r.get("Company_Name") or "").strip()
        if not company or company.lower() in {k.lower() for k in already}:
            continue
        raw_date = (r.get("Date_Sent") or "").strip()[:10]
        try:
            sent_dt = datetime.date.fromisoformat(raw_date)
        except ValueError:
            continue
        if (ref_day - sent_dt).days >= int(min_days):
            out.append(r)
    out.sort(key=lambda r: (0 if (r.get("Tier") or "").strip().lower() == "tier 1" else 1, -warehouse_safety.score_factory(r)[0]))
    return out


def cmd_followup(args: argparse.Namespace) -> int:
    """Send 1 polite follow-up nudge to silent Sent factories (>=3 days old, max once per factory)."""
    state = warehouse_state.load_state()
    paused, why = warehouse_safety.is_automation_paused(BASE_DIR, state)
    if paused and args.send and not args.ignore_pause:
        log_line("FOLLOWUP", f"Skipped live follow-up (paused: {why})")
        return 0
    specs = warehouse_specs.load_specs(BASE_DIR)
    min_days = int(args.days or specs.get("followup_after_days") or 3)
    csv_path = BASE_DIR / "suppliers_shortlist.csv"
    rows = alibaba_agent.load_csv(csv_path)
    day_str = datetime.date.today().isoformat()
    sent_today = count_sent_on_day(rows, day_str)
    daily_cap = int(args.daily_cap or specs.get("daily_cap") or 15)
    remaining = max(0, daily_cap - sent_today) if args.send else int(args.limit)
    allowed = min(int(args.limit), remaining)
    candidates = find_followup_candidates(rows, state, min_days=min_days)[:allowed]
    log_line("FOLLOWUP", f"Eligible silent suppliers (>={min_days}d): {len(candidates)} (send={args.send}, remaining_cap={remaining})")
    if not candidates:
        return 0
    w, l = specs["width_m"], specs["length_m"]
    msg = (
        f"Hello Team, just following up on our {w:g}m x {l:g}m steel structure warehouse inquiry "
        f"({specs['wind_speed_ms']} m/s wind, {specs['main_steel_grade']}). "
        "Please let us know when we can expect your itemized FOB USD/ton breakdown here in Alibaba Message Center. Thank you!"
    )
    sent_count = 0
    for r in candidates:
        company = (r.get("Company_Name") or "").strip()
        r_args = argparse.Namespace(
            port=args.port,
            profile_dir=getattr(args, "profile_dir", ""),
            csv=str(csv_path),
            cid="",
            company=company,
            message=msg,
            attachment=[],
            drawing=[],
            no_attachments=True,
            send=bool(args.send),
            ignore_pause=bool(getattr(args, "ignore_pause", False)),
        )
        res = asyncio.run(alibaba_agent.run_reply(r_args))
        if isinstance(res, dict) and res.get("sent") is True and args.send:
            state.setdefault("followup_sent", {})[company] = day_str
            warehouse_state.save_state(state)
            sent_count += 1
    log_line("FOLLOWUP", f"Completed follow-up batch: sent={sent_count}/{len(candidates)}")
    return 0


def count_sent_on_day(rows: list[dict[str, Any]], day: str) -> int:
    """Count shortlist rows already messaged on `day` (YYYY-MM-DD in Date_Sent)."""
    n = 0
    for r in rows:
        status = (r.get("Outreach_Status") or "").strip().lower()
        sent = (r.get("Date_Sent") or "").strip()[:10]
        if status.startswith("sent") and sent == day:
            n += 1
    return n


def plan_send_limit(
    pending: int,
    sent_today: int,
    daily_cap: int,
    batch: int,
    dry_run: bool = False,
) -> int:
    """How many Contact Supplier sends this autopilot cycle may fire."""
    if dry_run:
        return 1
    remaining = max(0, int(daily_cap) - int(sent_today))
    return max(0, min(int(batch), remaining, int(pending)))


def cmd_drive(args: argparse.Namespace) -> int:
    """Self-driving cycle: top-up verified supplier search -> capped live RFQ batch with drawing."""
    state = warehouse_state.load_state()
    state = maybe_recover_login_cooldown(state, BASE_DIR, args.port, profile_dir=getattr(args, "profile_dir", ""))
    paused, why = warehouse_safety.is_automation_paused(BASE_DIR, state)
    if paused and args.send and not getattr(args, "ignore_pause", False):
        log_line("DRIVE", f"Skipped cycle (paused: {why})")
        out_path = BASE_DIR / "data" / "drive_status.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(
                {
                    "at": datetime.datetime.now().isoformat(timespec="seconds"),
                    "skipped": True,
                    "stop": f"paused: {why}",
                    "harvested": 0,
                    "sent_now": 0,
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        return 0

    csv_path = BASE_DIR / "suppliers_shortlist.csv"
    day = datetime.date.today().isoformat()
    rows = alibaba_agent.load_csv(csv_path)
    pending = sum(1 for r in rows if (r.get("Outreach_Status") or "").strip().lower() == "pending")
    sent_before = count_sent_on_day(rows, day)
    cdp_ok, cdp_info = _probe_cdp(args.port)

    summary: dict[str, Any] = {
        "at": datetime.datetime.now().isoformat(timespec="seconds"),
        "cdp_online": cdp_ok,
        "cdp_info": cdp_info,
        "dry_run": not args.send,
        "pending_before": pending,
        "sent_today_before": sent_before,
        "daily_cap": args.daily_cap,
        "harvested": 0,
        "harvest_query": "",
        "sent_now": 0,
        "pending_after": pending,
        "stop": "",
    }
    log_line(
        "DRIVE",
        f"Cycle start cdp={cdp_ok} pending={pending} sent_today={sent_before}/{args.daily_cap} live_send={args.send}",
    )

    # 1. Top-up discovery so there is always a queue of fresh verified factories to message.
    if args.no_harvest:
        log_line("DRIVE", "Harvest skipped (--no-harvest)")
    elif pending >= args.min_pending:
        log_line("DRIVE", f"Pipeline healthy: {pending} Pending >= {args.min_pending} target, no search needed")
    else:
        kw = next_keyword(state)
        warehouse_state.save_state(state)
        summary["harvest_query"] = kw
        s_args = argparse.Namespace(
            port=args.port,
            profile_dir=getattr(args, "profile_dir", ""),
            csv=str(csv_path),
            query=kw,
            pages=args.harvest_pages,
            max_profiles=args.harvest_profiles,
            verified_only=True,
            tier="Tier 2",
            qualify=not args.no_llm,
            backend=args.backend,
            ignore_pause=args.ignore_pause,
        )
        added, stop_reason = asyncio.run(alibaba_agent.run_search(s_args))
        summary["harvested"] = len(added or [])
        summary["stop"] = stop_reason or ""
        log_line("DRIVE", f"Harvest query={kw!r} added={len(added or [])} stop_reason={stop_reason or 'ok'}")

    # 2. Honour any CAPTCHA / login cooldown the search just raised.
    state = warehouse_state.load_state()
    paused, why = warehouse_safety.is_automation_paused(BASE_DIR, state)
    if paused and args.send and not getattr(args, "ignore_pause", False):
        summary["stop"] = summary["stop"] or f"cooldown: {why}"
        log_line("DRIVE", f"Halting before send (stop gate: {why})")
    else:
        rows = alibaba_agent.load_csv(csv_path)
        pending = sum(1 for r in rows if (r.get("Outreach_Status") or "").strip().lower() == "pending")
        limit = plan_send_limit(pending, sent_before, args.daily_cap, args.batch, dry_run=not args.send)
        if limit <= 0:
            log_line("DRIVE", f"No send this cycle (pending={pending}, sent_today={sent_before}/{args.daily_cap})")
        else:
            r_args = argparse.Namespace(
                port=args.port,
                profile_dir=getattr(args, "profile_dir", ""),
                csv=str(csv_path),
                tier=args.tier,
                company="",
                limit=limit,
                template=str(BASE_DIR / "rfq_template.txt"),
                attachment=[],
                drawing=[],
                no_attachments=False,
                delay=args.delay,
                personalize=not getattr(args, "no_personalize", False),
                no_llm=bool(getattr(args, "no_llm", False)),
                backend=getattr(args, "backend", "qwen"),
                also_broadcast_rfq=False,
                include_non_pending=False,
                send=bool(args.send),
                yes=True,
                ignore_pause=args.ignore_pause,
            )
            log_line("DRIVE", f"RFQ batch: tier={args.tier or 'any pending'} limit={limit} delay={args.delay}s send={args.send}")
            asyncio.run(alibaba_agent.run_rfq(r_args))

    # 3. Recount and persist cycle status.
    rows = alibaba_agent.load_csv(csv_path)
    summary["pending_after"] = sum(1 for r in rows if (r.get("Outreach_Status") or "").strip().lower() == "pending")
    summary["sent_now"] = max(0, count_sent_on_day(rows, day) - sent_before)
    state = warehouse_state.load_state()
    paused, why = warehouse_safety.is_automation_paused(BASE_DIR, state)
    if paused:
        summary["stop"] = summary["stop"] or f"cooldown: {why}"
    run_watchdog(BASE_DIR, port=args.port)
    out_path = BASE_DIR / "data" / "drive_status.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:  # keep the human-readable harvest report fresh after every cycle (after drive_status.json is updated)
        import importlib.util

        rp = BASE_DIR / "tools" / "build_harvest_report.py"
        if rp.exists():
            spec = importlib.util.spec_from_file_location("build_harvest_report", rp)
            if spec is not None and spec.loader is not None:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                mod.main()
    except Exception as exc:
        log_line("DRIVE", f"Harvest report refresh failed: {exc}")
    log_line("DRIVE", f"Cycle done: {json.dumps(summary, ensure_ascii=False)}")
    return 0


def cmd_harness_opt(args: argparse.Namespace) -> int:
    wsl_cmd = [
        "wsl",
        "-d",
        "Ubuntu",
        "--cd",
        str(BASE_DIR),
        "--",
        "./harness2/.venv/bin/python",
        "warehouse_harness2.py",
        "--proposer",
        args.proposer,
        "--probe-backend",
        args.probe_backend,
        "--min-delta",
        str(args.min_delta),
        "--k",
        str(args.k),
    ]
    if args.dry_run:
        wsl_cmd.append("--dry-run")
    if args.stage:
        wsl_cmd.append("--stage")
    log_line("HARNESS2", f"Launching WSL offline optimizer: {' '.join(wsl_cmd)}")
    proc = subprocess.run(wsl_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if out:
        log_line("HARNESS2", out.splitlines()[-1])
    if proc.returncode != 0:
        log_line("HARNESS2", f"FAILED (exit {proc.returncode}): {err[:400]}")
    return proc.returncode


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Warehouse Agent scheduled job runner")
    p.add_argument("--port", type=int, default=9225)
    p.add_argument("--profile-dir", default="", help="Override Chrome profile directory (or set ALIBABA_CHROME_PROFILE)")
    sub = p.add_subparsers(dest="job", required=True)

    p_harv = sub.add_parser("harvest")
    p_harv.add_argument("--query", default="")
    p_harv.add_argument("--pages", type=int, default=1)
    p_harv.add_argument("--max-profiles", type=int, default=6)
    p_harv.add_argument("--backend", choices=("qwen", "agy"), default="qwen")
    p_harv.add_argument("--ignore-pause", action="store_true")

    p_rfq = sub.add_parser("rfq")
    p_rfq.add_argument("--tier", default="")
    p_rfq.add_argument("--limit", type=int, default=2)
    p_rfq.add_argument("--delay", type=float, default=45.0)
    p_rfq.add_argument("--backend", choices=("qwen", "agy"), default="qwen")
    p_rfq.add_argument("--no-llm", action="store_true")
    p_rfq.add_argument("--no-personalize", action="store_true")
    p_rfq.add_argument("--send", action="store_true")
    p_rfq.add_argument("--ignore-pause", action="store_true")

    p_watch = sub.add_parser("watch")
    p_watch.add_argument("--limit", type=int, default=15)
    p_watch.add_argument("--max-replies", type=int, default=6)
    p_watch.add_argument("--backend", choices=("qwen", "agy"), default="qwen")
    p_watch.add_argument("--send", action="store_true")
    p_watch.add_argument("--ignore-pause", action="store_true")

    sub.add_parser("watchdog")

    specs = warehouse_specs.load_specs(BASE_DIR)
    default_cap = int(specs.get("daily_cap") or 15)
    default_batch = int(specs.get("batch_size") or 3)
    default_delay = float(specs.get("delay_seconds") or 30.0)

    p_drive = sub.add_parser("drive", help="Autopilot cycle: top-up verified supplier search -> capped live RFQ batch with warehouse_drawing.png")
    p_drive.add_argument("--tier", default="", help="Restrict RFQ batch to one tier (default: any Pending row, best fit score first)")
    p_drive.add_argument("--min-pending", type=int, default=8, help="Keep at least this many Pending suppliers; search when below (default 8)")
    p_drive.add_argument("--batch", type=int, default=default_batch, help=f"Max Contact Supplier sends per cycle (default {default_batch})")
    p_drive.add_argument("--daily-cap", type=int, default=default_cap, help=f"Max Contact Supplier sends per calendar day (default {default_cap})")
    p_drive.add_argument("--delay", type=float, default=default_delay, help=f"Seconds between sends (min 8.0 enforced; default {default_delay})")
    p_drive.add_argument("--harvest-pages", type=int, default=1)
    p_drive.add_argument("--harvest-profiles", type=int, default=6)
    p_drive.add_argument("--backend", choices=("qwen", "agy"), default="qwen")
    p_drive.add_argument("--no-llm", action="store_true", help="Deterministic screening and fallback templates only (no Qwen API)")
    p_drive.add_argument("--no-personalize", action="store_true", help="Use static rfq_template.txt instead of per-supplier customization")
    p_drive.add_argument("--no-harvest", action="store_true", help="Skip the search top-up phase")
    p_drive.add_argument("--send", action="store_true", help="Actually click Send inquiry (default is dry-run: 1-form fill, no Send)")
    p_drive.add_argument("--ignore-pause", action="store_true")

    p_fu = sub.add_parser("followup", help="Send 1 polite follow-up nudge to silent Sent factories (>=3 days old)")
    p_fu.add_argument("--days", type=int, default=0)
    p_fu.add_argument("--limit", type=int, default=3)
    p_fu.add_argument("--daily-cap", type=int, default=0)
    p_fu.add_argument("--send", action="store_true")
    p_fu.add_argument("--ignore-pause", action="store_true")

    p_opt = sub.add_parser("harness-opt")
    p_opt.add_argument("--dry-run", action="store_true")
    p_opt.add_argument("--proposer", choices=("agy", "qwen"), default="agy")
    p_opt.add_argument("--probe-backend", choices=("qwen", "agy"), default="qwen")
    p_opt.add_argument("--min-delta", type=float, default=2.0)
    p_opt.add_argument("--k", type=int, default=1)
    p_opt.add_argument("--stage", action="store_true", default=False)
    return p


def main() -> int:
    args = build_parser().parse_args()
    if args.job == "harvest":
        return cmd_harvest(args)
    if args.job == "rfq":
        return cmd_rfq(args)
    if args.job == "watch":
        return cmd_watch(args)
    if args.job == "drive":
        args.delay = max(8.0, float(args.delay))
        args.batch = max(1, min(int(args.batch), 5))
        return cmd_drive(args)
    if args.job == "followup":
        return cmd_followup(args)
    if args.job == "watchdog":
        run_watchdog(BASE_DIR, port=args.port)
        return 0
    if args.job == "harness-opt":
        return cmd_harness_opt(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
