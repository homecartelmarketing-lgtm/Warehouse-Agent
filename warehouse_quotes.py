"""Supplier quotation PDF/Excel parser, red-flag detector, PH landed-cost estimator & XLSX exporter."""
from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

import warehouse_llm
import warehouse_safety
import warehouse_specs


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    s = re.sub(r'[^0-9.\-]', '', str(val).strip())
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def extract_text_from_quote_file(file_path: Path) -> str:
    """Extract readable text/tables from a supplier quotation PDF, XLSX, CSV, or TXT file."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f'Quote file not found: {path}')
    ext = path.suffix.lower()
    if ext == '.pdf':
        import pdfplumber

        chunks: list[str] = []
        with pdfplumber.open(str(path)) as pdf:
            for idx, page in enumerate(pdf.pages[:15], start=1):
                txt = (page.extract_text() or '').strip()
                if txt:
                    chunks.append(f'--- Page {idx} ---\n{txt}')
                for tbl in (page.extract_tables() or []):
                    for row in tbl:
                        cells = [str(c or '').replace('\n', ' ').strip() for c in row]
                        if any(cells):
                            chunks.append(' | '.join(cells))
        return '\n'.join(chunks)

    if ext in ('.xlsx', '.xlsm'):
        import openpyxl

        wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
        chunks = []
        try:
            for sheet_name in wb.sheetnames[:8]:
                ws = wb[sheet_name]
                chunks.append(f'=== Sheet: {sheet_name} ===')
                for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if r_idx > 250:
                        break
                    cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
                    if cells:
                        chunks.append(' | '.join(cells))
        finally:
            wb.close()
        return '\n'.join(chunks)

    return path.read_text(encoding='utf-8', errors='replace')


def evaluate_quote_red_flags(
    quote: dict[str, Any],
    raw_text: str = '',
    specs: dict[str, Any] | None = None,
) -> list[str]:
    """Detect engineering and commercial red flags in a supplier quotation."""
    s = specs or warehouse_specs.load_specs()
    min_tons = float(s.get('min_expected_steel_tons') or 45.0)
    flags: list[str] = []

    tons = _to_float(quote.get('Total_Steel_Tons'))
    all_in = _to_float(quote.get('All_In_USD_per_Ton'))
    q355b = _to_float(quote.get('Q355B_USD_per_Ton'))
    containers = _to_float(quote.get('Containers_40HQ'))

    if tons is not None and tons < min_tons:
        flags.append(f'Thin steel weight ({tons:g} T < {min_tons:g} T minimum for {s["wind_speed_ms"]} m/s typhoon wind)')
    if all_in is not None and all_in > 950.0:
        flags.append(f'High all-in FOB (${all_in:,.2f}/T > $950/T target)')
    if q355b is not None and q355b > 860.0:
        flags.append(f'High Q355B rate (${q355b:,.2f}/T > $860/T ceiling)')
    if (tons is not None or all_in is not None) and containers is None:
        flags.append("Missing 40'HQ container count")

    low = (raw_text or '').lower()
    if low:
        if 'q235' in low and 'q355' not in low:
            flags.append('Possible Q235B main-frame substitution (Q355B not mentioned)')
        if re.search(r'(?:rmb|cny|¥)\s*[0-9]', low) and 'usd' not in low and '$' not in low:
            flags.append('Quote appears to be in RMB/CNY rather than USD')

    return flags


def parse_quote_file(
    file_path: Path,
    *,
    company: str = '',
    specs: dict[str, Any] | None = None,
    backend: str = 'qwen',
    use_llm: bool = True,
) -> dict[str, Any]:
    """Extract structured USD/ton pricing and red flags from a supplier PDF/Excel quotation."""
    raw_text = extract_text_from_quote_file(file_path)
    extracted = warehouse_llm.extract_quote_from_text(
        raw_text[:8000],
        backend=backend,
        use_llm=use_llm,
    )

    # Supplement container count & lead time via deterministic regex if missing
    if not extracted.get('Containers_40HQ'):
        m_c = re.search(r'\b(\d{1,2})\s*(?:x|\*|units?)?\s*40\s*[\'’]?\s*(?:hq|hc|ot)\b', raw_text, re.I)
        if m_c:
            extracted['Containers_40HQ'] = m_c.group(1)
    if not extracted.get('Lead_Time_Days'):
        m_lt = re.search(r'(?:lead\s*time|delivery\s*time|production\s*time)[^\n]{0,25}?(\d{1,3})\s*(?:working\s*)?days?', raw_text, re.I)
        if m_lt:
            extracted['Lead_Time_Days'] = m_lt.group(1)

    # Back-calculate All_In_USD_per_Ton when Base FOB + Total Tons are present
    fob = _to_float(extracted.get('Base_Steel_FOB_USD'))
    tons = _to_float(extracted.get('Total_Steel_Tons'))
    if fob and tons and tons > 0 and not extracted.get('All_In_USD_per_Ton'):
        extracted['All_In_USD_per_Ton'] = f'{fob / tons:.2f}'

    flags = evaluate_quote_red_flags(extracted, raw_text=raw_text, specs=specs)
    return {
        'file': str(file_path),
        'company': company,
        'fields': extracted,
        'red_flags': flags,
        'text_chars': len(raw_text),
    }


def compute_landed_cost(row: dict[str, Any], specs: dict[str, Any] | None = None) -> dict[str, Any]:
    """Estimate Philippines landed cost (FOB + ocean freight + clearance/duty) for local comparison."""
    s = specs or warehouse_specs.load_specs()
    freight_per_40hq = float(s.get('est_ocean_freight_per_40hq_usd') or 2200.0)
    clearance_pct = float(s.get('est_ph_clearance_pct') or 12.0)

    fob = _to_float(row.get('Base_Steel_FOB_USD') or row.get('base_fob_usd'))
    tons = _to_float(row.get('Total_Steel_Tons') or row.get('total_tons'))
    containers = _to_float(row.get('Containers_40HQ') or row.get('containers_40hq'))
    all_in = _to_float(row.get('All_In_USD_per_Ton') or row.get('all_in_usd_t'))
    if all_in is None and fob and tons and tons > 0:
        all_in = round(fob / tons, 2)

    est_freight = round(containers * freight_per_40hq, 2) if containers else None
    est_clearance = round(fob * (clearance_pct / 100.0), 2) if fob else None
    est_landed = None
    est_landed_per_ton = None
    if fob is not None:
        est_landed = round(fob + (est_freight or 0.0) + (est_clearance or 0.0), 2)
        if tons and tons > 0:
            est_landed_per_ton = round(est_landed / tons, 2)

    benchmark_all_in = 917.22
    delta_vs_bench = round(all_in - benchmark_all_in, 2) if all_in is not None else None
    return {
        'base_fob_usd': fob,
        'total_tons': tons,
        'containers_40hq': int(containers) if containers else None,
        'all_in_usd_t': all_in,
        'est_freight_usd': est_freight,
        'est_clearance_usd': est_clearance,
        'est_landed_ph_usd': est_landed,
        'est_landed_per_ton': est_landed_per_ton,
        'delta_vs_benchmark_t': delta_vs_bench,
    }


def build_scorecard_rows(csv_rows: list[dict[str, Any]], specs: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Build local quote comparison scorecard rows (benchmark + quoted/replied factories)."""
    s = specs or warehouse_specs.load_specs()
    out: list[dict[str, Any]] = []
    for r in csv_rows:
        st = (r.get('Outreach_Status') or '').strip()
        rank = str(r.get('Rank') or '').strip()
        has_price = any(_to_float(r.get(k)) is not None for k in ('Q355B_USD_per_Ton', 'Base_Steel_FOB_USD', 'All_In_USD_per_Ton'))
        is_bench = st == 'Quoted (Ref Only)' or rank == '0'
        if not (is_bench or has_price or st.startswith(('Quoted', 'Replied'))):
            continue
        fit_score, _ = warehouse_safety.score_factory(r)
        landed = compute_landed_cost(r, s)
        flags = [] if is_bench else evaluate_quote_red_flags(r, raw_text=str(r.get('Notes') or ''), specs=s)
        all_in = landed['all_in_usd_t']
        if is_bench:
            verdict = 'Benchmark'
        elif flags:
            verdict = 'Red Flag'
        elif all_in is not None and all_in <= 900:
            verdict = 'Strong'
        elif all_in is not None and all_in <= 950:
            verdict = 'Negotiate'
        elif all_in is not None:
            verdict = 'Over Target'
        else:
            verdict = 'Pending Itemization'

        out.append({
            'rank': rank,
            'company': str(r.get('Company_Name') or ''),
            'tier': str(r.get('Tier') or ''),
            'port': str(r.get('Nearest_FOB_Port') or ''),
            'audit': str(r.get('Verified_Audit') or ''),
            'status': st,
            'fit_score': fit_score,
            'q355b_usd_t': _to_float(r.get('Q355B_USD_per_Ton')),
            'total_tons': landed['total_tons'],
            'base_fob_usd': landed['base_fob_usd'],
            'all_in_usd_t': all_in,
            'containers_40hq': landed['containers_40hq'],
            'est_freight_usd': landed['est_freight_usd'],
            'est_landed_ph_usd': landed['est_landed_ph_usd'],
            'est_landed_per_ton': landed['est_landed_per_ton'],
            'delta_vs_benchmark_t': landed['delta_vs_benchmark_t'],
            'lead_days': str(r.get('Lead_Time_Days') or ''),
            'red_flags': flags,
            'verdict': verdict,
            'is_benchmark': is_bench,
            'notes': str(r.get('Notes') or ''),
        })

    out.sort(key=lambda item: (0 if item['is_benchmark'] else 1, item['all_in_usd_t'] if item['all_in_usd_t'] is not None else 999999.0))
    return out


def export_comparison_xlsx(
    csv_rows: list[dict[str, Any]],
    specs: dict[str, Any] | None = None,
    out_path: Path | None = None,
) -> bytes:
    """Create a formatted multi-sheet Excel comparison workbook for management review."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    s = specs or warehouse_specs.load_specs()
    wb = openpyxl.Workbook()

    header_fill = PatternFill(start_color='145DA0', end_color='145DA0', fill_type='solid')
    header_font = Font(color='FFFFFF', bold=True)
    green_fill = PatternFill(start_color='E6F4EC', end_color='E6F4EC', fill_type='solid')
    yellow_fill = PatternFill(start_color='FDF3E2', end_color='FDF3E2', fill_type='solid')
    red_fill = PatternFill(start_color='FCEAEA', end_color='FCEAEA', fill_type='solid')
    bench_fill = PatternFill(start_color='EEF1F4', end_color='EEF1F4', fill_type='solid')

    # Sheet 1: Quote Scorecard + PH Landed Cost
    ws1 = wb.active
    ws1.title = 'Quote Scorecard'
    headers1 = [
        'Rank', 'Supplier', 'Verdict', 'Fit Score', 'FOB Port', 'Audit',
        'Q355B ($/T)', 'Steel Tons', 'Base FOB ($)', 'All-In FOB ($/T)',
        "40'HQ", 'Est. Ocean Freight ($)', 'Est. Landed PH ($)', 'Est. Landed ($/T)',
        'vs Benchmark ($/T)', 'Lead Days', 'Red Flags / Notes',
    ]
    ws1.append(headers1)
    for col_idx in range(1, len(headers1) + 1):
        cell = ws1.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center')

    scorecard = build_scorecard_rows(csv_rows, s)
    for item in scorecard:
        flags_txt = '; '.join(item['red_flags']) if item['red_flags'] else item['notes']
        ws1.append([
            item['rank'], item['company'], item['verdict'], item['fit_score'],
            item['port'], item['audit'], item['q355b_usd_t'], item['total_tons'],
            item['base_fob_usd'], item['all_in_usd_t'], item['containers_40hq'],
            item['est_freight_usd'], item['est_landed_ph_usd'], item['est_landed_per_ton'],
            item['delta_vs_benchmark_t'], item['lead_days'], flags_txt,
        ])
        r_num = ws1.max_row
        fill = None
        if item['is_benchmark']:
            fill = bench_fill
        elif item['verdict'] == 'Strong':
            fill = green_fill
        elif item['verdict'] == 'Negotiate':
            fill = yellow_fill
        elif item['verdict'] in ('Red Flag', 'Over Target'):
            fill = red_fill
        if fill:
            for c in range(1, len(headers1) + 1):
                ws1.cell(row=r_num, column=c).fill = fill
        for c_idx in (7, 9, 10, 12, 13, 14, 15):
            cell = ws1.cell(row=r_num, column=c_idx)
            if isinstance(cell.value, (int, float)):
                cell.number_format = '$#,##0.00'

    # Sheet 2: Full Supplier Pipeline
    ws2 = wb.create_sheet(title='Full Pipeline')
    headers2 = [
        'Rank', 'Tier', 'Fit Score', 'Company', 'Location', 'FOB Port', 'Audit',
        'Area (m2)', 'R&D', 'Years', 'Response', 'Status', 'Date Sent', 'Profile URL', 'Notes',
    ]
    ws2.append(headers2)
    for col_idx in range(1, len(headers2) + 1):
        cell = ws2.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font

    for r in csv_rows:
        f_score, _ = warehouse_safety.score_factory(r)
        ws2.append([
            r.get('Rank', ''), r.get('Tier', ''), f_score, r.get('Company_Name', ''),
            r.get('Location', ''), r.get('Nearest_FOB_Port', ''), r.get('Verified_Audit', ''),
            r.get('Factory_Area_m2', ''), r.get('RD_Engineers', ''), r.get('Alibaba_Years', ''),
            r.get('Response_Time', ''), r.get('Outreach_Status', ''), r.get('Date_Sent', ''),
            r.get('Profile_URL', ''), r.get('Notes', ''),
        ])

    for ws in (ws1, ws2):
        ws.freeze_panes = 'A2'
        for col in ws.columns:
            max_len = max(len(str(cell.value or '')) for cell in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 3, 10), 42)

    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(data)
    return data
