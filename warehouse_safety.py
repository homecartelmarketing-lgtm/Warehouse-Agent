"""Safety guardrails, detectors, supplier screening, and playbook I/O for Warehouse Agent."""
from __future__ import annotations

import re
import urllib.parse
from pathlib import Path
from typing import Any

import warehouse_paths
from warehouse_state import is_cooldown_active

BASE_DIR = warehouse_paths.get_app_dir()
DEFAULT_PLAYBOOK = BASE_DIR / "docs" / "learned_playbook.md"
MAX_REPLY_CHARS = 1500
MAX_INITIAL_RFQ_CHARS = 3500

_INITIAL_RFQ_BLOCKED_WORDS_RE = re.compile(
    r"\b(?:whatsapp|wechat|viber|telegram|skype|external\s+email)\b",
    re.I,
)

_BENCHMARK_COMPANY_TOKENS = (
    "sherry",
    "lanying",
    "tianying",
    "lanyingsteelstructure",
)

_BENCHMARK_LEAK_PATTERNS = (
    re.compile(r"\b(?:sherry|lanying|tianying)\b", re.I),
    re.compile(r"reference_quotation", re.I),
    re.compile(r"\b(?:internal\s+benchmark|our\s+benchmark\s+quote)\b", re.I),
    re.compile(r"(?:\$|usd\s*\$?)\s*840(?:\.00)?\b|\b840(?:\.00)?\s*(?:/\s*(?:t|ton|mt)|per\s*ton)\b", re.I),
    re.compile(r"(?:\$|usd\s*)?917\.22\b", re.I),
    re.compile(r"(?:\$|usd\s*)?63,?820(?:\.19)?\b", re.I),
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(
    r"(?:\+\d{1,3}[\s\-]?)?\(?\d{2,4}\)?[\s\-]\d{3,4}[\s\-]\d{3,5}"
    r"|\+\d{9,15}"
    r"|(?:whatsapp|wechat|phone|mobile|tel|call|viber|telegram)\b[^\n]{0,20}\b\d{9,15}\b",
    re.I,
)
_EXTERNAL_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_OFFPLATFORM_AGREE_RE = re.compile(
    r"\b(?:add\s+me\s+on|contact\s+me\s+on|reach\s+me\s+on|message\s+me\s+on|send\s+(?:it\s+)?to\s+my|"
    r"my\s+whatsapp|my\s+wechat|my\s+viber|my\s+telegram|wa\.me|t\.me|"
    r"whatsapp\s+me\s+at|wechat\s*(?:id|account|number)?\s*[:：]\s*[a-z0-9_\-]{3,})\b",
    re.I,
)

_AI_BOT_CUES = (
    "smart assistant",
    "ai assistant",
    "auto-reply",
    "automatic reply",
    "please leave your message and we will get back",
    "i noticed the product card is for",
    "our sales representative will contact you shortly",
)

_ACK_ONLY_RE = re.compile(
    r"^(?:ok(?:ay)?|noted|got\s+it|thanks|thank\s+you|received|checking|sure|will\s+(?:check|quote|send|reply|get\s+back)|one\s+moment|please\s+wait|engineer\s+is\s+calculating)[\s.,!:\w]{0,60}$",
    re.I,
)

_PRICE_SIGNAL_RE = re.compile(
    r"(?:usd|us\$|\$|rmb|cny|¥)\s*\d|\d+\s*(?:/\s*(?:ton|t|mt|m2|sqm)|per\s*(?:ton|mt|m2|sqm))",
    re.I,
)

_COLLEAGUE_HANDOFF_RE = re.compile(
    r"\b(?:my\s+colleague|our\s+colleague|another\s+colleague|"
    r"has\s+arranged\s+for\s+.{2,40}\s+to\s+assist\s+you|"
    r"transfer(?:ring|red)?\s+you\s+to|hand(?:ing|ed)?\s+you\s+over\s+to|"
    r"[a-z]{2,20}\s+will\s+(?:reply|assist|contact|help|quote|follow\s+up)\s+you)\b",
    re.I,
)

_QUOTE_ATTACHMENT_EXTS = (".pdf", ".xlsx", ".xls", ".csv", ".doc", ".docx", ".dwg", ".dxf", ".png", ".jpg", ".jpeg", ".webp")
_ATTACHMENT_TEXT_CUE_RE = re.compile(
    r"\b(?:attached|attachment|see\s+(?:the\s+)?(?:pdf|excel|file|quotation|quote|boq)|check\s+(?:the\s+)?(?:attached|pdf|excel|file|quotation|boq)|sent\s+(?:you\s+)?(?:the\s+)?(?:pdf|excel|quotation|boq)\s+file)\b",
    re.I,
)

_REJECT_PRODUCT_CUES = (
    "poultry",
    "chicken house",
    "broiler",
    "pig farm",
    "livestock",
    "container house",
    "expandable container",
    "capsule house",
    "apple cabin",
    "folding container",
    "tent",
    "canopy",
    "gazebo",
    "greenhouse",
)

_INDUSTRIAL_STEEL_CUES = (
    "steel structure warehouse",
    "heavy steel",
    "h-beam",
    "h-steel",
    "portal frame",
    "q355",
    "steel workshop",
    "steel structure building",
    "steel fabrication",
    "mezzanine",
)


def _company_tokens(name: str) -> list[str]:
    raw = re.sub(r"[^0-9a-z ]", " ", (name or "").lower())
    return [t for t in raw.split() if len(t) > 1]


_COMPANY_STOPWORDS = {
    "co", "ltd", "limited", "inc", "llc", "corp", "corporation", "company",
    "stock", "group", "the", "and", "of", "gmbh", "srl", "ltda", "jpeg",
}
_COMPANY_TYPE_WORDS = {
    "steel", "steels", "structure", "structures", "structural", "construction",
    "engineering", "engineerings", "building", "buildings", "build", "prefab",
    "prefabricated", "equipment", "technology", "technologies", "trading",
    "trade", "manufacturing", "import", "export", "industry", "industrial",
    "materials", "material", "house", "houses", "workshop", "fabrication",
}


_COMPANY_GEO_WORDS = {
    "china", "shandong", "qingdao", "hebei", "henan", "liaoning", "tianjin",
    "shenyang", "jiangsu", "anhui", "guangdong", "foshan", "shanxi", "luoyang",
    "shanghai", "zhejiang", "wuhan", "beijing", "dalian", "suzhou", "hangzhou",
    "zhengzhou", "guangzhou", "shijiazhuang", "rizhao", "ningbo", "shenzhen",
    "zhucheng", "hubei", "sichuan", "fujian", "xiamen", "province", "city",
}


def brand_tokens(name: str) -> set[str]:
    """Distinctive (non-generic, non-geographic) tokens of a supplier name, used for duplicate detection."""
    toks = set(_company_tokens(name)) - _COMPANY_STOPWORDS
    distinctive = toks - _COMPANY_TYPE_WORDS - _COMPANY_GEO_WORDS
    return distinctive or toks


def is_duplicate_company(a: str, b: str) -> bool:
    """True when two shortlist rows are clearly the same fabricator under different subdomains."""
    na, nb = (a or "").strip(), (b or "").strip()
    if not na or not nb:
        return False
    if na.lower() == nb.lower():
        return True
    toks_a = set(_company_tokens(na)) - _COMPANY_STOPWORDS
    toks_b = set(_company_tokens(nb)) - _COMPANY_STOPWORDS
    ba = toks_a - _COMPANY_TYPE_WORDS - _COMPANY_GEO_WORDS
    bb = toks_b - _COMPANY_TYPE_WORDS - _COMPANY_GEO_WORDS
    # If either name has NO distinctive brand token (e.g. "Qingdao Steel Building"),
    # only consider duplicate when full normalized token sets are near-identical.
    if not ba or not bb:
        union = toks_a | toks_b
        return bool(union) and (len(toks_a & toks_b) / len(union)) >= 0.85
    if not (ba & bb):
        return False
    union = toks_a | toks_b
    if not union:
        return False
    jaccard = len(toks_a & toks_b) / len(union)
    return jaccard >= 0.6 or ba == bb


def first_duplicate_company(name: str, others: list[str]) -> str:
    for other in others or []:
        if other and is_duplicate_company(name, other):
            return other
    return ""


def is_automation_paused(base_dir: Path = BASE_DIR, state: dict[str, Any] | None = None) -> tuple[bool, str]:
    pause_file = Path(base_dir) / "data" / "PAUSE_AUTOMATION"
    if pause_file.exists():
        return True, f"PAUSE_AUTOMATION file present ({pause_file})"
    if state:
        cd_active, cd_reason = is_cooldown_active(state)
        if cd_active:
            return True, f"cooldown active: {cd_reason}"
    return False, ""


def is_benchmark_company(name: str, url: str = "") -> bool:
    blob = f"{name or ''} {url or ''}".lower()
    return any(tok in blob for tok in _BENCHMARK_COMPANY_TOKENS)


_TRADING_NAME_RE = re.compile(
    r"\b(?:trading|trade|import\s*(?:&|and)\s*export|imp\.?\s*(?:&|and)\s*exp\.?|commerce|supply\s+chain)\b",
    re.I,
)
_FACTORY_NAME_RE = re.compile(
    r"\b(?:steel\s+structure|heavy\s+industr|construction|engineering|manufactur|building|metal\s+structure)\b",
    re.I,
)


def is_trading_company_name(name: str) -> bool:
    """True if a supplier name clearly signals a trading/import-export middleman rather than a steel factory."""
    txt = (name or "").strip()
    if not txt:
        return False
    if _TRADING_NAME_RE.search(txt) and not _FACTORY_NAME_RE.search(txt):
        return True
    # Even if 'building' is absent, explicit 'Trading Co.' with no 'Steel Structure' / 'Heavy Industry' is middleman
    if re.search(r"\btrading\s+co\b", txt, re.I) and not re.search(r"\b(?:steel\s+structure|heavy\s+industr)\b", txt, re.I):
        return True
    return False


def is_ai_bot_message(text: str) -> bool:
    low = (text or "").lower()
    return any(cue in low for cue in _AI_BOT_CUES)


def is_ack_only(text: str) -> bool:
    txt = (text or "").strip()
    if not txt or len(txt) > 120:
        return False
    if _PRICE_SIGNAL_RE.search(txt) or "?" in txt:
        return False
    return bool(_ACK_ONLY_RE.match(txt))


def is_colleague_handoff(text: str) -> bool:
    txt = (text or "").strip()
    if not txt:
        return False
    if _PRICE_SIGNAL_RE.search(txt):
        return False
    return bool(_COLLEAGUE_HANDOFF_RE.search(txt))


def has_quote_attachment(attachments: list[dict[str, Any]] | None, text: str = "") -> bool:
    for item in attachments or []:
        name = str(item.get("name") or item.get("url") or "").lower()
        typ = str(item.get("type") or "").lower()
        if typ in ("file", "pdf", "excel", "document", "image"):
            return True
        if any(ext in name for ext in _QUOTE_ATTACHMENT_EXTS):
            return True
    if text and _ATTACHMENT_TEXT_CUE_RE.search(text):
        return True
    return False


def is_account_restricted_url(url: str) -> bool:
    """True when Alibaba redirects to an account appeal / restriction page."""
    u = (url or "").lower()
    return "disable_account" in u or "account_appeal" in u or "punish" in u


def validate_outbound_reply(text: str, *, max_chars: int = MAX_REPLY_CHARS) -> tuple[bool, str]:
    txt = (text or "").strip()
    if not txt:
        return False, "empty reply"
    if len(txt) > max_chars:
        return False, f"reply exceeds max length ({len(txt)} > {max_chars})"
    if "```" in txt or "<tool_call>" in txt.lower():
        return False, "malformed markdown/tool artifact in reply"

    for pat in _BENCHMARK_LEAK_PATTERNS:
        if pat.search(txt):
            return False, f"blocked internal benchmark leak ({pat.pattern})"

    if _EMAIL_RE.search(txt):
        return False, "blocked off-platform email address"
    if _PHONE_RE.search(txt):
        return False, "blocked off-platform phone/WhatsApp number"
    if _OFFPLATFORM_AGREE_RE.search(txt):
        return False, "blocked off-platform contact agreement"

    for match in _EXTERNAL_URL_RE.finditer(txt):
        raw_url = match.group(0).rstrip(".,);")
        host = (urllib.parse.urlparse(raw_url).hostname or "").lower()
        if not host or not (host == "alibaba.com" or host.endswith(".alibaba.com")):
            return False, f"blocked off-platform external URL ({host or raw_url})"

    return True, ""


def validate_initial_rfq(text: str, *, require_core_specs: bool = True) -> tuple[bool, str]:
    """Validate an initial cold RFQ inquiry (blocks benchmark leaks, contacts, and messaging-app keywords)."""
    ok, err = validate_outbound_reply(text, max_chars=MAX_INITIAL_RFQ_CHARS)
    if not ok:
        return False, err

    txt = (text or "").strip()
    if _INITIAL_RFQ_BLOCKED_WORDS_RE.search(txt):
        return False, "blocked messaging-app/off-platform keyword in initial RFQ"

    if require_core_specs:
        import warehouse_specs

        sp = warehouse_specs.load_specs(BASE_DIR)
        low = txt.lower()
        w_tok = f"{sp['width_m']:g}".lower()
        l_tok = f"{sp['length_m']:g}".lower()
        area_int = str(int(round(warehouse_specs.footprint_m2(sp))))
        area_comma = f"{int(round(warehouse_specs.footprint_m2(sp))):,}"
        wind_tok = str(sp['wind_speed_ms']).lower()
        steel_tok = str(sp['main_steel_grade']).split()[0].lower()
        has_size = (w_tok in low and l_tok in low) or area_comma in low or area_int in low
        has_wind = wind_tok in low
        has_steel = steel_tok in low
        has_platform = "alibaba" in low
        if not (has_size and has_wind and has_steel and has_platform):
            return False, "initial RFQ missing required warehouse specs or Alibaba-only note"

    return True, ""


def heuristic_screen_supplier(row: dict[str, Any], profile_lines: list[str]) -> tuple[bool | None, str]:
    """Quick deterministic supplier pre-screen before LLM qualification.

    Returns:
      (False, reason) -> clear reject (poultry shed / container house / tiny trader)
      (True, reason)  -> strong verified industrial steel fabricator
      (None, reason)  -> ambiguous; send to LLM qualifier
    """
    name = str(row.get("Company_Name") or "")
    if is_benchmark_company(name, str(row.get("Profile_URL") or "")):
        return False, "benchmark company excluded"

    blob = (name + "\n" + "\n".join(profile_lines or [])).lower()
    area_raw = re.sub(r"[^0-9]", "", str(row.get("Factory_Area_m2") or ""))
    area_m2 = int(area_raw) if area_raw.isdigit() else 0

    has_industrial = any(c in blob for c in _INDUSTRIAL_STEEL_CUES)
    reject_hits = [c for c in _REJECT_PRODUCT_CUES if c in blob]
    if reject_hits and not has_industrial:
        return False, f"non-industrial focus ({', '.join(reject_hits[:2])})"

    if "trading company" in blob and "manufacturer" not in blob and area_m2 < 5000:
        return False, "trading company without industrial factory"

    name_low = name.lower()
    audit_low = str(row.get("Verified_Audit") or "").lower()
    has_top_audit = any(a in audit_low for a in ("intertek", "sgs", "tuv", "tüv", "bv", "bureau veritas"))
    if ("trading co" in name_low or "international trade" in name_low) and not (has_top_audit and area_m2 >= 20000):
        return False, "trading-company name without top third-party factory audit (>=20k m2)"

    if area_m2 >= 20000 and has_industrial and not reject_hits:
        return True, f"large industrial steel factory ({area_m2} m2)"

    return None, "requires LLM relevance check"


def _parse_area_m2(raw: Any) -> int:
    text = str(raw or "").strip()
    if not text:
        return 0
    low = text.lower()
    if "below" in low:
        return 500
    nums = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", text)]
    if not nums:
        return 0
    return max(nums) if len(nums) == 1 else int(sum(nums[:2]) / 2)


def _parse_int_first(raw: Any) -> int:
    m = re.search(r"\d+", str(raw or ""))
    return int(m.group(0)) if m else 0


def score_factory(row: dict[str, Any]) -> tuple[int, str]:
    """Deterministic 0-100 Factory Fit Score and recommended Tier (`Tier 1` if >=70 else `Tier 2`)."""
    score = 0
    audit = str(row.get("Verified_Audit") or "").lower()
    if any(k in audit for k in ("tuv", "tüv", "sgs", "intertek", "bv", "bureau veritas", "ce", "en1090")):
        score += 25
    elif "verified" in audit:
        score += 10

    area = _parse_area_m2(row.get("Factory_Area_m2"))
    if area >= 25000:
        score += 25
    elif area >= 10000:
        score += 15
    elif area >= 5000:
        score += 8

    rd = _parse_int_first(row.get("RD_Engineers"))
    if rd >= 8:
        score += 15
    elif rd >= 3:
        score += 8

    yrs = _parse_int_first(row.get("Alibaba_Years"))
    if yrs >= 5:
        score += 15
    elif yrs >= 2:
        score += 8

    resp = str(row.get("Response_Time") or "").lower()
    m_h = re.search(r"(\d+)\s*h", resp)
    if m_h and int(m_h.group(1)) <= 2:
        score += 10
    elif m_h and int(m_h.group(1)) <= 4:
        score += 5

    port = str(row.get("Nearest_FOB_Port") or "").lower()
    if any(p in port for p in ("qingdao", "tianjin", "dalian", "shanghai", "rizhao")):
        score += 10

    score = min(100, score)
    return score, ("Tier 1" if score >= 70 else "Tier 2")


def load_approved_rules(playbook_path: Path = DEFAULT_PLAYBOOK) -> list[str]:
    pb = Path(playbook_path)
    if not pb.exists():
        return []
    lines = pb.read_text(encoding="utf-8").splitlines()
    in_approved = False
    rules: list[str] = []
    for raw in lines:
        s = raw.strip()
        if s.startswith("### "):
            heading = s[4:].strip().lower()
            in_approved = heading == "approved rules"
            continue
        if in_approved and s.startswith("- "):
            rule = s[2:].strip()
            if rule:
                rules.append(rule)
    return rules


def append_pending_proposal(
    title: str,
    rules: list[str],
    evidence: str,
    playbook_path: Path = DEFAULT_PLAYBOOK,
) -> None:
    pb = Path(playbook_path)
    pb.parent.mkdir(parents=True, exist_ok=True)
    if not pb.exists():
        pb.write_text("# Warehouse Agent Learned Playbook\n\n### Approved Rules\n\n### Pending Human Review\n", encoding="utf-8")
    existing = pb.read_text(encoding="utf-8")
    if "### Pending Human Review" not in existing:
        existing = existing.rstrip() + "\n\n### Pending Human Review\n"

    bullet_block = "\n".join(f"- {r.strip()}" for r in rules if r.strip())
    entry = f"\n#### {title}\n{bullet_block}\n- _Evidence:_ {evidence.strip()}\n"
    pb.write_text(existing.rstrip() + "\n" + entry, encoding="utf-8")
