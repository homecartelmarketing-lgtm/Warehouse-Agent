#!/usr/bin/env python3
"""Build portable Windows WarehouseAgent.exe + WarehouseAgent-Portable.zip via PyInstaller."""
from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST_DIR = ROOT / 'dist'
PORTABLE_DIR = DIST_DIR / 'WarehouseAgent-Portable'
ZIP_PATH = DIST_DIR / 'WarehouseAgent-Portable.zip'

PORTABLE_README = """\
============================================================
  Warehouse Agent — Portable Windows Edition (No Python/Hermes Needed)
============================================================

QUICK SETUP SA BAGONG PC (3 STEPS LANG):
1. Siguraduhing naka-install ang Google Chrome sa PC.
2. Buksan ang `.env` sa Notepad at ilagay ang Qwen API key mo:
      ALIBABA_TOKEN_PLAN_API_KEY=sk-sp-...
   (Save & close Notepad.)
3. I-double-click ang `WarehouseAgent.exe`!
   - Kung lumabas ang Windows SmartScreen -> click "More info" -> "Run anyway".
   - Automatic bubukas ang Operations Dashboard sa http://127.0.0.1:8787
   - Automatic naka-ON ang Built-in Scheduler (Autopilot 9AM-7PM, Inbox every 20m).

UNANG LOGIN SA ALIBABA:
1. Sa dashboard (http://127.0.0.1:8787), click "Pause Sends" muna.
2. Click "Launch Chrome :9225" -> mag-sign in manually sa Alibaba inside that Chrome window.
3. I-check na pumapasok ang https://message.alibaba.com/ nang walang restriction.
4. Balik sa dashboard -> click "Check Alibaba Login" -> click "Resume Sends".
5. Huwag isara ang Chrome :9225 at ang console window (pwede mong i-minimize pareho).

SAFETY RULES (BUILT INTO CODE):
- Strictly https://*.alibaba.com only (no WhatsApp/WeChat/email).
- ONLY assets/warehouse_drawing.png (or uploaded drawings) may be sent (never reference PDFs).
- Configurable quota in Dashboard Tab 3 (default: 15/day, batch 3, 30s delay) + 24h account restriction lock.
- ALWAYS launch WarehouseAgent.exe from INSIDE the unzipped WarehouseAgent-Portable folder!
"""


def build() -> int:
    py = sys.executable
    cmd = [
        py, '-m', 'PyInstaller',
        '--noconfirm',
        '--clean',
        '--onefile',
        '--name', 'WarehouseAgent',
        '--add-data', f'{ROOT / "ui"};ui',
        '--collect-submodules', 'websockets',
        '--collect-submodules', 'pdfplumber',
        '--collect-submodules', 'openpyxl',
        '--hidden-import', 'alibaba_agent',
        '--hidden-import', 'warehouse_jobs',
        '--hidden-import', 'warehouse_llm',
        '--hidden-import', 'warehouse_lock',
        '--hidden-import', 'warehouse_paths',
        '--hidden-import', 'warehouse_proxy',
        '--hidden-import', 'warehouse_quotes',
        '--hidden-import', 'warehouse_safety',
        '--hidden-import', 'warehouse_scheduler',
        '--hidden-import', 'warehouse_specs',
        '--hidden-import', 'warehouse_state',
        '--hidden-import', 'warehouse_telegram',
        '--hidden-import', 'warehouse_ui',
        str(ROOT / 'warehouse_launcher.py'),
    ]
    print('Running PyInstaller...')
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        return res.returncode

    exe_path = DIST_DIR / 'WarehouseAgent.exe'
    if not exe_path.exists():
        print(f'ERROR: Expected EXE not found: {exe_path}', file=sys.stderr)
        return 1

    if PORTABLE_DIR.exists():
        shutil.rmtree(PORTABLE_DIR)
    PORTABLE_DIR.mkdir(parents=True, exist_ok=True)
    (PORTABLE_DIR / 'assets').mkdir(parents=True, exist_ok=True)
    (PORTABLE_DIR / 'docs').mkdir(parents=True, exist_ok=True)
    (PORTABLE_DIR / 'data').mkdir(parents=True, exist_ok=True)

    shutil.copy2(exe_path, PORTABLE_DIR / 'WarehouseAgent.exe')
    # Remove stray top-level dist/WarehouseAgent.exe so users always launch from WarehouseAgent-Portable/
    try:
        exe_path.unlink()
    except OSError:
        pass
    shutil.copy2(ROOT / '.env.example', PORTABLE_DIR / '.env.example')
    # Create a clean blank .env (NEVER copy local secrets into portable bundle)
    shutil.copy2(ROOT / '.env.example', PORTABLE_DIR / '.env')
    shutil.copy2(ROOT / 'rfq_template.txt', PORTABLE_DIR / 'rfq_template.txt')
    if (ROOT / 'project_specs.json').exists():
        shutil.copy2(ROOT / 'project_specs.json', PORTABLE_DIR / 'project_specs.json')
    shutil.copy2(ROOT / 'suppliers_shortlist.csv', PORTABLE_DIR / 'suppliers_shortlist.csv')
    # Strictly copy ONLY warehouse_drawing.png (NEVER copy reference_quotation.pdf)
    shutil.copy2(ROOT / 'assets' / 'warehouse_drawing.png', PORTABLE_DIR / 'assets' / 'warehouse_drawing.png')
    shutil.copy2(ROOT / 'docs' / 'learned_playbook.md', PORTABLE_DIR / 'docs' / 'learned_playbook.md')
    how_doc = ROOT / 'docs' / 'Warehouse Agent - How It Works.md'
    if how_doc.exists():
        shutil.copy2(how_doc, PORTABLE_DIR / 'docs' / how_doc.name)
    (PORTABLE_DIR / 'README_PORTABLE.txt').write_text(PORTABLE_README, encoding='utf-8')

    # Safety assertion: ensure forbidden benchmark PDF never enters portable folder
    assert not (PORTABLE_DIR / 'assets' / 'reference_quotation.pdf').exists(), 'SAFETY VIOLATION: benchmark PDF in bundle!'

    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    with zipfile.ZipFile(ZIP_PATH, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(PORTABLE_DIR.rglob('*')):
            arcname = Path('WarehouseAgent-Portable') / file_path.relative_to(PORTABLE_DIR)
            if file_path.is_file():
                zf.write(file_path, arcname)

    size_mb = (PORTABLE_DIR / 'WarehouseAgent.exe').stat().st_size / (1024 * 1024)
    zip_mb = ZIP_PATH.stat().st_size / (1024 * 1024)
    print(f'[OK] Built {PORTABLE_DIR / "WarehouseAgent.exe"} ({size_mb:.1f} MB)')
    print(f'[OK] Packaged {ZIP_PATH} ({zip_mb:.1f} MB)')
    return 0


if __name__ == '__main__':
    raise SystemExit(build())
