"""Dual-backend LLM client for Warehouse Agent: Qwen 3.8 Flash (primary live) + Antigravity agy.EXE (coach/fallback)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import warehouse_paths
import warehouse_specs
from warehouse_safety import validate_initial_rfq, validate_outbound_reply

DEFAULT_QWEN_MODEL = os.environ.get("WAREHOUSE_QWEN_MODEL", "qwen3.8-flash")
DEFAULT_QWEN_BASE_URL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
DEFAULT_AGY_MODEL = os.environ.get("WAREHOUSE_AGY_MODEL", "gemini-4-hydrogen-high")

FIXED_BUYER_FACTS = """\
PROJECT SPECIFICATIONS (FIXED BUYER FACTS):
- Footprint: 18.5m (W) x 64.0m (L) = 1,184 m2 ground footprint.
  * Drawing discrepancy #1: If drawing label says 1,270 sqm, confirm 18.5m x 64.0m = 1,184 m2.
  * Drawing discrepancy #2: If printed grid sums to 52,000 mm, confirm 64.0m total length (factory may propose optimal bay spacing).
- Clear Height: 10m clear eave height as base quote; indicate delta for 12m clear height if applicable.
- Location / Wind / Snow: Philippines typhoon zone — 75 m/s design wind speed, 0 kN/m2 snow load.
- Steel & Surface: Q355B welded H-steel main frame (columns/beams), Q235B secondary/bracing, galvanized Z/C purlins & girts (state zinc g/m2), Sa 2.5 shot blasting + >=60 um anti-rust primer.
- Optional Mezzanines (quote separately): Option A = 1 steel mezzanine floor (300-500 m2); Option B = 2 steel mezzanine floors (600-1,000 m2 total).
- Cladding, Crane & Doors: Quote roof/wall cladding in a SEPARATE optional section (keep Steel Structure Only subtotal separate). No overhead crane; doors excluded unless quoted as a separate optional line item.
- Commercial Terms: FOB China Port (Qingdao / Tianjin / Dalian / Shanghai), state 40'HQ container count, optional lightweight steel skids, production lead time, and factory certifications.
- Communication Policy: Strictly Alibaba Message Center ONLY — never move to WhatsApp, WeChat, email, or phone.
- Confidentiality: NEVER mention Sherry, Lanying, Tianying, reference_quotation.pdf, or any internal benchmark prices.
"""


def discover_wsl_user_paths(users_root: Path, rel_path: str) -> list[Path]:
    """Find matching Windows-profile paths under /mnt/c/Users/* without hardcoding a username."""
    found: list[Path] = []
    if not users_root.exists():
        return found
    preferred_user = (os.environ.get("WSL_WIN_USER") or "").strip()
    if preferred_user:
        cand = users_root / preferred_user / rel_path
        if cand.exists():
            found.append(cand)
    try:
        for entry in sorted(users_root.iterdir()):
            if not entry.is_dir() or entry.name.lower() in ("public", "default", "default user", "all users"):
                continue
            cand = entry / rel_path
            if cand.exists() and cand not in found:
                found.append(cand)
    except OSError:
        pass
    return found


def _default_hermes_env_candidates() -> list[Path]:
    candidates: list[Path] = [warehouse_paths.get_app_dir() / ".env"]
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            candidates.append(Path(local_app) / "hermes" / "profiles" / "warehouse-agent" / ".env")
            candidates.append(Path(local_app) / "hermes" / ".env")
    else:
        users_root = Path("/mnt/c/Users")
        candidates.extend(discover_wsl_user_paths(users_root, "AppData/Local/hermes/profiles/warehouse-agent/.env"))
        candidates.extend(discover_wsl_user_paths(users_root, "AppData/Local/hermes/.env"))
    return candidates


def _parse_dotenv(path: Path) -> dict[str, str]:
    vals: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return vals
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        if k:
            vals[k] = v
    return vals


def load_qwen_credentials(env_path: Path | None = None) -> tuple[str, str]:
    """Load (api_key, base_url) from process env or Hermes warehouse-agent .env."""
    file_vals: dict[str, str] = {}
    paths = [Path(env_path)] if env_path else _default_hermes_env_candidates()
    for p in paths:
        if p.exists():
            parsed = _parse_dotenv(p)
            for k, v in parsed.items():
                if v and not file_vals.get(k):
                    file_vals[k] = v

    api_key = (
        os.environ.get("ALIBABA_TOKEN_PLAN_API_KEY")
        or os.environ.get("DASHSCOPE_API_KEY")
        or file_vals.get("ALIBABA_TOKEN_PLAN_API_KEY")
        or file_vals.get("DASHSCOPE_API_KEY")
        or ""
    ).strip()

    base_url = (
        os.environ.get("ALIBABA_TOKEN_PLAN_BASE_URL")
        or os.environ.get("DASHSCOPE_BASE_URL")
        or file_vals.get("ALIBABA_TOKEN_PLAN_BASE_URL")
        or file_vals.get("DASHSCOPE_BASE_URL")
        or DEFAULT_QWEN_BASE_URL
    ).strip().rstrip("/")

    return api_key, base_url


def resolve_agy_exe() -> str:
    override = os.environ.get("AGY_EXE") or os.environ.get("ANTIGRAVITY_COMMAND")
    if override and Path(override).exists():
        return override
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        win_cand = Path(local_app) / "agy" / "bin" / "agy.EXE" if local_app else None
        if win_cand and win_cand.exists():
            return str(win_cand)
    else:
        wsl_cands = discover_wsl_user_paths(Path("/mnt/c/Users"), "AppData/Local/agy/bin/agy.EXE")
        if wsl_cands:
            return str(wsl_cands[0])
    found = shutil.which("agy") or shutil.which("agy.EXE")
    return found or "agy"


def call_qwen_text(
    prompt: str,
    *,
    system: str = "",
    model: str | None = None,
    timeout: int = 90,
    env_path: Path | None = None,
) -> str:
    api_key, base_url = load_qwen_credentials(env_path)
    if not api_key:
        raise RuntimeError("Missing Qwen API key (ALIBABA_TOKEN_PLAN_API_KEY / DASHSCOPE_API_KEY).")
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    body = json.dumps(
        {
            "model": model or DEFAULT_QWEN_MODEL,
            "messages": messages,
            "temperature": 0.2,
            "enable_thinking": False,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"Qwen HTTP {exc.code}: {err_body}") from exc

    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError(f"Qwen returned no choices: {payload}")
    content = choices[0].get("message", {}).get("content", "")
    return str(content or "").strip()


def call_agy_text(
    prompt: str,
    *,
    model: str | None = None,
    timeout: int = 120,
) -> str:
    exe = resolve_agy_exe()
    cmd = [
        exe,
        "-p",
        prompt,
        "--disable-slash-commands",
        "--model",
        model or DEFAULT_AGY_MODEL,
        "--output-format",
        "json",
    ]
    with tempfile.TemporaryDirectory(prefix="wh_agy_") as tmpdir:
        proc = subprocess.run(
            cmd,
            cwd=tmpdir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    if proc.returncode != 0:
        raise RuntimeError(f"agy failed (exit {proc.returncode}): {(proc.stderr or proc.stdout)[:400]}")
    raw = (proc.stdout or "").strip()
    if not raw:
        return ""
    try:
        envelope = json.loads(raw)
        if isinstance(envelope, dict):
            for key in ("result", "response", "text", "content", "output"):
                if key in envelope and isinstance(envelope[key], str):
                    return envelope[key].strip()
    except json.JSONDecodeError:
        pass
    return raw


def _extract_json_object(text: str) -> dict[str, Any]:
    s = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.S | re.I)
    if fenced:
        s = fenced.group(1)
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    first = s.find("{")
    last = s.rfind("}")
    if first != -1 and last > first:
        try:
            obj = json.loads(s[first : last + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    raise ValueError(f"Could not parse JSON object from LLM output: {text[:240]!r}")


def call_llm_json(
    prompt: str,
    *,
    backend: str = "qwen",
    system: str = "",
    model: str | None = None,
    timeout: int = 120,
) -> dict[str, Any]:
    if backend == "agy":
        full_prompt = f"{system}\n\n{prompt}" if system else prompt
        raw = call_agy_text(full_prompt, model=model, timeout=timeout)
    elif backend == "qwen":
        raw = call_qwen_text(prompt, system=system, model=model, timeout=timeout)
    else:
        raise ValueError(f"Unknown backend: {backend}")
    return _extract_json_object(raw)


def _fmt_num(raw: str) -> str:
    cleaned = raw.replace(",", "").strip()
    val = float(cleaned)
    return f"{val:.2f}"


def parse_quote_regex(text: str) -> dict[str, Any]:
    """Deterministic USD quote extractor; explicitly ignores RMB/CNY figures."""
    txt = text or ""
    out: dict[str, Any] = {
        "Q355B_USD_per_Ton": "",
        "Total_Steel_Tons": "",
        "Base_Steel_FOB_USD": "",
        "Mezzanine_OptA_USD": "",
        "Mezzanine_OptB_USD": "",
        "All_In_USD_per_Ton": "",
        "Base_USD_per_m2": "",
        "Containers_40HQ": "",
        "Lead_Time_Days": "",
        "is_complete_itemized": False,
        "low_ball_flag": False,
    }

    # USD / ton (excludes RMB / CNY / ¥)
    m_ton = re.search(
        r"(?:US\$|USD\s*\$?|\$)\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:/|\s*per\s*)\s*(?:MT|metric\s*tons?|tons?|t)\b",
        txt,
        re.I,
    )
    if m_ton:
        out["Q355B_USD_per_Ton"] = _fmt_num(m_ton.group(1))

    # Total steel weight in tons / MT
    m_wt = re.search(
        r"(?:total\s+(?:steel\s+)?(?:weight|tonnage|mass)|estimated\s+weight|weight)[^0-9]{0,20}([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:metric\s*tons?|tons?|MT|T)\b",
        txt,
        re.I,
    )
    if not m_wt:
        m_wt = re.search(r"\b([0-9]{2,3}(?:\.[0-9]+)?)\s*(?:metric\s*tons?|tons?|MT)\b", txt, re.I)
    if m_wt:
        out["Total_Steel_Tons"] = _fmt_num(m_wt.group(1))

    # Base steel FOB USD total
    m_fob = re.search(
        r"(?:FOB[^0-9$\n]{0,25}|base\s+steel[^0-9$\n]{0,25}|subtotal[^0-9$\n]{0,20})(?:US\$|USD\s*\$?|\$)\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
        txt,
        re.I,
    )
    if m_fob:
        val = float(m_fob.group(1).replace(",", ""))
        if val >= 5000:
            out["Base_Steel_FOB_USD"] = f"{val:.2f}"

    # USD / m2
    m_m2 = re.search(
        r"(?:US\$|USD\s*\$?|\$)\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:/|\s*per\s*)\s*(?:m2|m²|sqm|sq\.?\s*m)\b",
        txt,
        re.I,
    )
    if m_m2:
        out["Base_USD_per_m2"] = _fmt_num(m_m2.group(1))

    # 40HQ containers
    m_cnt = re.search(r"\b([1-9][0-9]?)\s*(?:x|\*|×|\s)?\s*40'?HQ\b", txt, re.I)
    if m_cnt:
        out["Containers_40HQ"] = m_cnt.group(1)

    # Lead time days
    m_lt = re.search(r"(?:lead\s*time|production\s*time|delivery)[^0-9]{0,20}(\d{1,3})\s*(?:working\s*)?days?\b", txt, re.I)
    if m_lt:
        out["Lead_Time_Days"] = m_lt.group(1)

    # Completeness & low-ball detection
    has_ton_rate = bool(out["Q355B_USD_per_Ton"])
    has_tons = bool(out["Total_Steel_Tons"])
    out["is_complete_itemized"] = has_ton_rate and has_tons
    if out["Base_USD_per_m2"] and not has_ton_rate:
        if float(out["Base_USD_per_m2"]) < 45.0:
            out["low_ball_flag"] = True

    return out


def extract_quote_from_text(text: str, *, use_llm: bool = True, backend: str = "qwen") -> dict[str, Any]:
    parsed = parse_quote_regex(text)
    if not use_llm:
        return parsed
    has_signal = bool(re.search(r"(?:\$|usd|ton|mt|m2|sqm|fob|mezzanine|40hq|lead\s*time)", text or "", re.I))
    if not has_signal:
        return parsed

    prompt = (
        "Extract ONLY USD steel warehouse quotation figures from this Alibaba supplier message into JSON. "
        "Do NOT convert RMB/CNY to USD (leave blank if only RMB is stated). "
        "Return strict JSON with keys: Q355B_USD_per_Ton, Total_Steel_Tons, Base_Steel_FOB_USD, "
        "Mezzanine_OptA_USD, Mezzanine_OptB_USD, All_In_USD_per_Ton, Base_USD_per_m2, "
        "Containers_40HQ, Lead_Time_Days, is_complete_itemized (bool), low_ball_flag (bool).\n\n"
        f"SUPPLIER MESSAGE:\n{text}"
    )
    try:
        llm_data = call_llm_json(prompt, backend=backend)
    except Exception:
        return parsed

    merged = dict(parsed)
    has_usd_text = bool(re.search(r"(?:us\$|usd|\$)", text or "", re.I))
    int_keys = {"Containers_40HQ", "Lead_Time_Days"}
    usd_keys = {
        "Q355B_USD_per_Ton",
        "Base_Steel_FOB_USD",
        "Mezzanine_OptA_USD",
        "Mezzanine_OptB_USD",
        "All_In_USD_per_Ton",
        "Base_USD_per_m2",
    }
    for k in (
        "Q355B_USD_per_Ton",
        "Total_Steel_Tons",
        "Base_Steel_FOB_USD",
        "Mezzanine_OptA_USD",
        "Mezzanine_OptB_USD",
        "All_In_USD_per_Ton",
        "Base_USD_per_m2",
        "Containers_40HQ",
        "Lead_Time_Days",
    ):
        v = llm_data.get(k)
        if v in (None, "", "N/A", "null") or merged.get(k):
            continue
        raw_s = str(v).strip()
        if re.search(r"(?:rmb|cny|¥|yuan)", raw_s, re.I):
            continue
        if k in usd_keys and not has_usd_text:
            continue
        cleaned = raw_s.replace("$", "").replace(",", "").strip()
        try:
            num = float(cleaned)
        except ValueError:
            continue
        if num <= 0:
            continue
        merged[k] = str(int(round(num))) if k in int_keys else f"{num:.2f}"

    # Complete itemized quote strictly requires both positive USD/ton and positive total tonnage
    merged["is_complete_itemized"] = bool(merged["Q355B_USD_per_Ton"] and merged["Total_Steel_Tons"])
    if isinstance(llm_data.get("low_ball_flag"), bool) and has_usd_text:
        merged["low_ball_flag"] = merged["low_ball_flag"] or llm_data["low_ball_flag"]
    return merged


def qualify_supplier_llm(
    row: dict[str, Any],
    profile_lines: list[str],
    *,
    backend: str = "qwen",
) -> tuple[bool, str]:
    snippet = "\n".join((profile_lines or [])[:50])[:2500]
    prompt = (
        "Decide if this Alibaba company is a legitimate industrial heavy steel structure warehouse manufacturer "
        "(capable of Q355B welded H-steel 18.5m x 64m 10-12m clear height 75 m/s typhoon-zone warehouse). "
        "Reject poultry-shed-only, container-house-only, tent/canopy, or pure small trading companies.\n"
        'Return strict JSON: {"qualify": true/false, "reason": "short reason"}\n\n'
        f"Company: {row.get('Company_Name')}\n"
        f"Factory Area m2: {row.get('Factory_Area_m2')}\n"
        f"Staff: {row.get('Staff')}\n"
        f"Profile excerpt:\n{snippet}"
    )
    try:
        res = call_llm_json(prompt, backend=backend)
        return bool(res.get("qualify")), str(res.get("reason") or "LLM screened")
    except Exception as exc:
        return False, f"LLM qualification error (staged Needs Review): {exc}"


def draft_supplier_reply(
    company: str,
    messages: list[dict[str, Any]],
    approved_rules: list[str],
    *,
    mode: str = "qa",
    backend: str = "qwen",
) -> dict[str, Any]:
    rules_block = "\n".join(f"- {r}" for r in approved_rules) if approved_rules else "- Keep replies concise and on-Alibaba only."
    convo = "\n".join(
        f"[{m.get('role', 'supplier').upper()}]: {m.get('text', '').strip()}"
        for m in (messages or [])[-8:]
        if str(m.get("text", "")).strip()
    )
    mode_hint = (
        "The supplier sent an incomplete/lump-sum quote (missing Q355B USD/ton and/or total tonnage). "
        "Write ONE concise polite follow-up requesting the itemized FOB China Port breakdown: "
        "Q355B USD/ton, total steel tonnage, separate mezzanine Option A/B pricing, 40'HQ container count, and lead time."
        if mode == "breakdown_followup"
        else "Answer the supplier's clarification question directly using ONLY the Fixed Buyer Facts and Approved Rules. "
        "If the message requires custom structural engineering approval, final price negotiation, or payment/deposit commitment, "
        "set should_reply=false and needs_human=true."
    )
    prompt = (
        f"{warehouse_specs.render_buyer_facts()}\n"
        f"APPROVED PLAYBOOK RULES:\n{rules_block}\n\n"
        f"TASK MODE: {mode_hint}\n"
        "Return strict JSON: "
        '{"should_reply": true/false, "reply_text": "plain text <= 700 chars", "needs_human": true/false, "reason": "short reason"}\n\n'
        f"SUPPLIER: {company}\nCONVERSATION:\n{convo}"
    )
    try:
        res = call_llm_json(prompt, backend=backend)
    except Exception as exc:
        return {"should_reply": False, "reply_text": "", "needs_human": True, "reason": f"LLM draft error: {exc}"}

    should_reply = bool(res.get("should_reply"))
    reply_text = str(res.get("reply_text") or "").strip()
    needs_human = bool(res.get("needs_human"))
    reason = str(res.get("reason") or "")

    if should_reply:
        ok, err = validate_outbound_reply(reply_text)
        if not ok:
            return {
                "should_reply": False,
                "reply_text": "",
                "needs_human": True,
                "reason": f"Outbound validator blocked draft: {err}",
            }
    return {
        "should_reply": should_reply,
        "reply_text": reply_text if should_reply else "",
        "needs_human": needs_human,
        "reason": reason,
    }


_RFQ_STYLE_GUIDES = (
    "Style 1 (Concise Engineering): Start with a brief greeting mentioning their factory and nearest FOB port, then list bulleted project criteria and required FOB breakdown.",
    "Style 2 (Conversational Procurement): Write 2-3 short, natural paragraphs asking for an itemized FOB quotation, keeping steel structure separate from optional mezzanines and cladding.",
    "Style 3 (Direct Spec Sheet): Open directly with a short 1-line intro for their engineering/sales team, followed by numbered requirements 1-4.",
)


def _format_rfq_context(row: dict[str, Any]) -> tuple[str, str, str]:
    company = str(row.get("Company_Name") or "Supplier").strip()
    port = str(row.get("Nearest_FOB_Port") or "").strip() or "China Port"
    audit = str(row.get("Verified_Audit") or "").strip()
    if audit.lower() in ("", "verified manufacturer"):
        audit_note = "verified manufacturing profile"
    else:
        audit_note = f"{audit}-audited profile"
    return company, port, audit_note


def render_personalized_rfq_fallback(row: dict[str, Any], *, style_index: int = 0) -> str:
    """Deterministic, rotated, supplier-specific RFQ without off-platform keyword triggers."""
    company, port, audit_note = _format_rfq_context(row)
    sp = warehouse_specs.load_specs()
    w, l = sp["width_m"], sp["length_m"]
    area = warehouse_specs.footprint_m2(sp)
    h1, h2 = sp["clear_height_base_m"], sp["clear_height_alt_m"]
    wind, snow = sp["wind_speed_ms"], sp["snow_load_knm2"]
    dest = sp["destination_country"]
    steel_main = sp["main_steel_grade"]
    steel_sec = sp["secondary_steel_grade"]
    surf = sp["surface_spec"]
    opt_a, opt_b = sp["mezzanine_opt_a"], sp["mezzanine_opt_b"]
    variant = int(style_index) % 3
    if variant == 1:
        return (
            f"Hi {company} Sales & Engineering Team,\n\n"
            f"We saw your {audit_note} and export capability via {port} Port. "
            f"We are shortlisting steel fabricators for an industrial warehouse in the {dest} "
            "and attached our concept drawing for your review.\n\n"
            "Please send an itemized FOB quotation keeping Steel Structure Only "
            f"({w:g}m x {l:g}m = {area:,.0f} m2; {h1:g}m clear eave height base + {h2:g}m delta; {wind} m/s typhoon wind; "
            f"{snow} snow; {steel_main} main frame; {steel_sec}; {surf}) "
            f"separate from Option A ({opt_a}), Option B ({opt_b}), and optional cladding.\n\n"
            "Kindly include estimated steel tonnage, USD/ton per category, 40'HQ containers (plus skids), "
            "and lead time here in Alibaba Message Center."
        )
    if variant == 2:
        return (
            f"Hello {company},\n\n"
            f"We are requesting an FOB {port} quotation for a {area:,.0f} m2 ({w:g}m x {l:g}m) steel structure warehouse "
            f"in the {dest} (see attached concept layout):\n"
            f"1. Main frame: {steel_main}, {h1:g}m clear height base (with {h2:g}m delta), {wind} m/s wind speed, {snow} snow, {surf}.\n"
            f"2. Secondary & purlins: {steel_sec} (state zinc g/m2).\n"
            f"3. Separate optional items: Option A ({opt_a}), Option B ({opt_b}), and roof/wall cladding.\n"
            "4. Commercial: Itemized USD/ton + total tons, 40'HQ container count + optional lightweight skids, and production lead time.\n\n"
            "Please send your itemized PDF/Excel breakdown directly here in Alibaba Message Center."
        )
    return (
        f"Hello {company} Team,\n\n"
        f"We noticed your {audit_note} and export operations through {port}. "
        f"We are sourcing a prefabricated steel structure warehouse for a {dest} project "
        "and would appreciate an itemized FOB China Port quotation based on the attached drawing:\n"
        f"- Dimensions: {w:g}m (W) x {l:g}m (L) = {area:,.0f} m2; {h1:g}m clear height base (indicate {h2:g}m delta)\n"
        f"- Design Load & Coating: {wind} m/s typhoon wind, {snow} snow; {steel_main} main frame, {steel_sec}, {surf}\n"
        f"- Separate Optional Scope: Option A ({opt_a}), Option B ({opt_b}), and cladding\n"
        "- Breakdown Needed: Q355B USD/ton, total steel tons, fasteners/bolts, FOB port charges, 40'HQ containers + skids, and lead time\n\n"
        "Please reply with your itemized quotation here in Alibaba Message Center. Thank you!"
    )


def draft_personalized_rfq(
    row: dict[str, Any],
    *,
    style_index: int = 0,
    use_llm: bool = True,
    backend: str = "qwen",
) -> tuple[str, str]:
    """Generate a unique, spec-complete initial RFQ per supplier; falls back cleanly to rotated templates."""
    if not use_llm:
        return render_personalized_rfq_fallback(row, style_index=style_index), "template-rotated"

    company, port, audit_note = _format_rfq_context(row)
    location = str(row.get("Location") or "China").strip()
    supplier_area = str(row.get("Factory_Area_m2") or "").strip() or "N/A"
    style_guide = _RFQ_STYLE_GUIDES[int(style_index) % len(_RFQ_STYLE_GUIDES)]

    sp = warehouse_specs.load_specs()
    w, l = sp["width_m"], sp["length_m"]
    footprint = warehouse_specs.footprint_m2(sp)
    prompt = (
        f"{warehouse_specs.render_buyer_facts(sp)}\n"
        "TASK: Write ONE unique, natural, polite initial RFQ inquiry tailored to this supplier so consecutive inquiries do not look copy-pasted.\n"
        f"{style_guide}\n"
        "STRICT RULES:\n"
        "- Reference the supplier's name and FOB port naturally.\n"
        f"- Include ALL core specs: {w:g}m x {l:g}m ({footprint:,.0f} m2), {sp['clear_height_base_m']:g}m clear height base (+ {sp['clear_height_alt_m']:g}m delta), {sp['wind_speed_ms']} m/s wind, {sp['snow_load_knm2']} snow, {sp['main_steel_grade']} main frame, {sp['secondary_steel_grade']}, {sp['surface_spec']}, separate optional Option A ({sp['mezzanine_opt_a']}) & Option B ({sp['mezzanine_opt_b']}) mezzanines and cladding, itemized USD/ton + total tons + 40'HQ containers + lead time.\n"
        "- Ask them to reply directly in Alibaba Message Center. NEVER mention WhatsApp, WeChat, Viber, Telegram, or external email words at all.\n"
        "- NEVER mention Sherry, Lanying, Tianying, or any benchmark dollar figures.\n"
        "- Keep length between 650 and 1,600 characters.\n"
        'Return strict JSON: {"rfq_text": "..."}\n\n'
        f"TARGET SUPPLIER:\n- Company: {company}\n- Location: {location}\n- Nearest FOB Port: {port}\n- Audit: {audit_note}\n- Factory Area m2: {supplier_area}"
    )
    try:
        res = call_llm_json(prompt, backend=backend, timeout=60)
        candidate = str(res.get("rfq_text") or "").strip()
    except Exception:
        return render_personalized_rfq_fallback(row, style_index=style_index), "template-fallback"

    ok, _ = validate_initial_rfq(candidate, require_core_specs=True)
    if not ok:
        return render_personalized_rfq_fallback(row, style_index=style_index), "template-fallback"
    return candidate, f"{backend}-personalized"
