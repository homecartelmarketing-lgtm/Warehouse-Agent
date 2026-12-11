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

from warehouse_safety import validate_outbound_reply

DEFAULT_QWEN_MODEL = os.environ.get("WAREHOUSE_QWEN_MODEL", "qwen3.8-flash")
DEFAULT_QWEN_BASE_URL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
DEFAULT_AGY_MODEL = os.environ.get("WAREHOUSE_AGY_MODEL", "gemini-4-neon-high")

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
    candidates: list[Path] = [Path(__file__).resolve().parent / ".env"]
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
                file_vals.setdefault(k, v)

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
        f"{FIXED_BUYER_FACTS}\n"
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
