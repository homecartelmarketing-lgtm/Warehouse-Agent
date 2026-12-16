"""Editable project specifications & dispatch settings (project_specs.json).

Single source of truth shared by:
- Dashboard UI (editable specs, daily cap, and drawing upload)
- warehouse_jobs.py / warehouse_scheduler.py (daily_cap, batch_size, delay_seconds)
- warehouse_llm.py (dynamic buyer facts for RFQ drafting & inbox Q&A)
- rfq_template.txt (regenerated when specs are updated via Dashboard)
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import warehouse_paths

DEFAULT_SPECS: dict[str, Any] = {
    'project_name': 'Philippines Steel Structure Warehouse',
    'width_m': 18.5,
    'length_m': 64.0,
    'clear_height_base_m': 10.0,
    'clear_height_alt_m': 12.0,
    'wind_speed_ms': 75,
    'snow_load_knm2': 0,
    'destination_country': 'Philippines',
    'main_steel_grade': 'Q355B welded H-steel',
    'secondary_steel_grade': 'Q235B bracing + galvanized Z/C purlins & girts',
    'surface_spec': 'Shot blasting Sa 2.5 + anti-rust primer >=60 um',
    'mezzanine_opt_a': '1 steel mezzanine floor (300-500 m2)',
    'mezzanine_opt_b': '2 steel mezzanine floors (600-1,000 m2 total)',
    'preferred_ports': 'Qingdao / Tianjin / Dalian / Shanghai',
    'drawing_file': 'assets/warehouse_drawing.png',
    # Dispatch cadence defaults (real Google account: 15/day default, editable 5-25)
    'daily_cap': 15,
    'batch_size': 3,
    'delay_seconds': 30,
    'followup_after_days': 3,
    # Philippines landed-cost estimation defaults (local scorecard only)
    'est_ocean_freight_per_40hq_usd': 2200,
    'est_ph_clearance_pct': 12.0,
    'min_expected_steel_tons': 45.0,
}

BLOCKED_DRAWING_TOKENS = ('quotation', 'quote', 'reference', 'sherry', 'benchmark', 'price', 'pricing')
ALLOWED_DRAWING_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.dwg', '.dxf'}


def specs_path(base_dir: Path | None = None) -> Path:
    root = Path(base_dir) if base_dir else warehouse_paths.get_app_dir()
    return root / 'project_specs.json'


def load_specs(base_dir: Path | None = None) -> dict[str, Any]:
    path = specs_path(base_dir)
    merged = dict(DEFAULT_SPECS)
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k in merged and v is not None:
                        merged[k] = v
        except Exception:
            pass
    # Clamp numeric dispatch knobs safely
    merged['daily_cap'] = max(1, min(50, int(merged.get('daily_cap') or 15)))
    merged['batch_size'] = max(1, min(5, int(merged.get('batch_size') or 3)))
    merged['delay_seconds'] = max(8, min(180, int(merged.get('delay_seconds') or 30)))
    merged['followup_after_days'] = max(2, min(14, int(merged.get('followup_after_days') or 3)))
    return merged


def validate_drawing_filename(filename: str) -> tuple[bool, str]:
    name = Path(filename or '').name
    low = name.lower()
    ext = Path(name).suffix.lower()
    if not name:
        return False, 'Missing drawing filename'
    if any(tok in low for tok in BLOCKED_DRAWING_TOKENS):
        return False, f'Blocked filename "{name}" (quotation/benchmark files may never be uploaded)'
    if ext not in ALLOWED_DRAWING_EXTS:
        return False, f'Unsupported drawing type "{ext}". Allowed: {sorted(ALLOWED_DRAWING_EXTS)}'
    return True, ''


def save_specs(updates: dict[str, Any], base_dir: Path | None = None, *, sync_template: bool = True) -> dict[str, Any]:
    root = Path(base_dir) if base_dir else warehouse_paths.get_app_dir()
    current = load_specs(root)
    for k, v in (updates or {}).items():
        if k not in DEFAULT_SPECS:
            continue
        if k == 'drawing_file':
            ok, err = validate_drawing_filename(str(v))
            if not ok:
                raise ValueError(err)
            current[k] = str(v)
        elif isinstance(DEFAULT_SPECS[k], float):
            current[k] = float(v)
        elif isinstance(DEFAULT_SPECS[k], int):
            current[k] = int(float(v))
        else:
            current[k] = str(v).strip()

    current['daily_cap'] = max(1, min(50, int(current['daily_cap'])))
    current['batch_size'] = max(1, min(5, int(current['batch_size'])))
    current['delay_seconds'] = max(8, min(180, int(current['delay_seconds'])))
    current['followup_after_days'] = max(2, min(14, int(current['followup_after_days'])))

    p = specs_path(root)
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(current, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    os.replace(tmp, p)

    if sync_template:
        tpl_path = root / 'rfq_template.txt'
        tpl_path.write_text(render_rfq_template(current), encoding='utf-8')

    return current


def footprint_m2(specs: dict[str, Any]) -> float:
    return round(float(specs.get('width_m', 18.5)) * float(specs.get('length_m', 64.0)), 1)


def render_rfq_template(specs: dict[str, Any]) -> str:
    w = specs['width_m']
    l = specs['length_m']
    area = footprint_m2(specs)
    h1 = specs['clear_height_base_m']
    h2 = specs['clear_height_alt_m']
    wind = specs['wind_speed_ms']
    snow = specs['snow_load_knm2']
    dest = specs['destination_country']
    return (
        f"Subject: RFQ - {w:g}m x {l:g}m Steel Structure Warehouse ({h1:g}-{h2:g}m Clear Height, {wind} m/s Wind, FOB China)\n\n"
        "Hello Sales & Engineering Team,\n\n"
        f"We are sourcing a prefabricated steel structure warehouse for a project in the {dest} and would like to request an itemized FOB China Port quotation based on the attached concept drawing and design criteria below.\n\n"
        "1. PROJECT SPECIFICATIONS\n"
        f"- Building Dimensions: {w:g}m (W) x {l:g}m (L) = {area:,.0f} m2 ground footprint\n"
        f"- Clear Height: {h1:g}m - {h2:g}m (please quote {h1:g}m clear height as base, and indicate delta for {h2:g}m if applicable)\n"
        f"- Design Wind Speed: {wind} m/s (typhoon zone - critical requirement)\n"
        f"- Snow Load: {snow} kN/m2\n"
        f"- Steel Grade: Main frame (columns/beams) {specs['main_steel_grade']}; secondary members/bracing {specs['secondary_steel_grade']} (please state zinc coating g/m2)\n"
        f"- Surface Protection: {specs['surface_spec']} (please also note optional hot-dip galvanizing or coastal epoxy coating if available)\n"
        "- Optional Mezzanines (QUOTE SEPARATELY):\n"
        f"  * Option A: {specs['mezzanine_opt_a']}\n"
        f"  * Option B: {specs['mezzanine_opt_b']}\n\n"
        "2. REQUIRED QUOTATION BREAKDOWN (FOB CHINA PORT)\n"
        "To compare quotes accurately, please provide an itemized Excel/PDF breakdown showing:\n"
        "A. Main Steel Frame (Q355B) - Estimated Weight (Tons) + Unit Price (USD/Ton) + Subtotal\n"
        "B. Secondary Steel / Bracing / Sag Rods (Q235B) - Weight (Tons) + Unit Price (USD/Ton) + Subtotal\n"
        "C. Roof Purlins & Wall Girts (Galvanized) - Weight (Tons) + Unit Price (USD/Ton) + Subtotal\n"
        "D. Fasteners & Accessories (Anchor bolts, high-strength bolts 10.9S, standard bolts/nuts)\n"
        "E. Optional Mezzanine Structure - Separate weight (Tons) & price for Option A and Option B (steel frame + steel decking)\n"
        "F. Optional Roof & Wall Cladding (SEPARATE section - please keep Steel Structure Only subtotal clearly separated)\n"
        "G. Container Loading, Inland Haulage, Customs & Port Charges - Estimated number of 40'HQ containers + optional lightweight steel skids for container unloading\n\n"
        "3. COMMERCIAL DETAILS\n"
        f"- Delivery Term: FOB China Port (please state exact port: {specs['preferred_ports']})\n"
        "- Production Lead Time (days after deposit & drawing approval)\n"
        "- Payment Terms & Quote Validity\n"
        "- Factory Certifications (ISO 9001, CE EN1090, AWS, etc.)\n"
        "- Communication Policy: Please reply and send your itemized PDF/Excel quotation strictly here in Alibaba Message Center.\n\n"
        "Please let us know if you need any clarification on the attached drawing. We are shortlisting verified manufacturers this week and will move quickly with suppliers who provide clear, itemized tonnage and unit pricing.\n\n"
        "Best regards,\n"
        "Warehouse Procurement Team\n"
    )


def render_buyer_facts(specs: dict[str, Any] | None = None, base_dir: Path | None = None) -> str:
    s = specs if specs is not None else load_specs(base_dir)
    w, l = s['width_m'], s['length_m']
    area = footprint_m2(s)
    return (
        "PROJECT SPECIFICATIONS (FIXED BUYER FACTS):\n"
        f"- Footprint: {w:g}m (W) x {l:g}m (L) = {area:,.0f} m2 ground footprint.\n"
        "  * Drawing discrepancy #1: If drawing label says 1,270 sqm, confirm exact footprint above.\n"
        f"  * Drawing discrepancy #2: If printed grid sums to 52,000 mm, confirm {l:g}m total length (factory may propose optimal bay spacing).\n"
        f"- Clear Height: {s['clear_height_base_m']:g}m clear eave height as base quote; indicate delta for {s['clear_height_alt_m']:g}m clear height if applicable.\n"
        f"- Location / Wind / Snow: {s['destination_country']} typhoon zone — {s['wind_speed_ms']} m/s design wind speed, {s['snow_load_knm2']} kN/m2 snow load.\n"
        f"- Steel & Surface: {s['main_steel_grade']}, {s['secondary_steel_grade']}, {s['surface_spec']}.\n"
        f"- Optional Mezzanines (quote separately): Option A = {s['mezzanine_opt_a']}; Option B = {s['mezzanine_opt_b']}.\n"
        "- Cladding, Crane & Doors: Quote roof/wall cladding in a SEPARATE optional section (keep Steel Structure Only subtotal separate). No overhead crane; doors excluded unless quoted as a separate optional line item.\n"
        f"- Commercial Terms: FOB China Port ({s['preferred_ports']}), state 40'HQ container count, optional lightweight steel skids, production lead time, and factory certifications.\n"
        "- Communication Policy: Strictly Alibaba Message Center ONLY — never move to WhatsApp, WeChat, email, or phone.\n"
        "- Confidentiality: NEVER mention Sherry, Lanying, Tianying, reference_quotation.pdf, or any internal benchmark prices.\n"
    )
