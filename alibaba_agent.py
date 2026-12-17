#!/usr/bin/env python3
"""
Alibaba Steel Warehouse Sourcing, RFQ & Messenger Automation Agent
Drives a dedicated logged-in Chrome instance via Chrome DevTools Protocol (CDP).

Commands:
  launch  - Open dedicated Chrome profile on port 9225 for Alibaba login
  status  - Check CDP connection and summarize suppliers_shortlist.csv
  search  - Search Alibaba verified manufacturers, scrape profiles, merge into CSV
  rfq     - Pre-fill (default dry-run) or send (--send) RFQ inquiries to Pending suppliers
  auto    - One-step: search Alibaba verified factories + send RFQ with local drawing
  inbox   - Read Alibaba Message Center conversations (and open a supplier thread)
  reply   - Draft (default dry-run) or send (--send) a follow-up reply in Alibaba Messenger
"""

import argparse
import asyncio
import csv
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import warehouse_llm
import warehouse_lock
import warehouse_paths
import warehouse_proxy
import warehouse_safety
import warehouse_specs
import warehouse_state

try:
    import websockets
except ImportError:
    print('ERROR: Missing `websockets` package. Run via run_agent.bat or `pip install websockets`.', file=sys.stderr)
    sys.exit(1)

BASE_DIR = warehouse_paths.get_app_dir()
DEFAULT_CSV = BASE_DIR / 'suppliers_shortlist.csv'
DEFAULT_TEMPLATE = BASE_DIR / 'rfq_template.txt'
DEFAULT_ATTACHMENTS = [
    BASE_DIR / 'assets' / 'warehouse_drawing.png',
]
ALLOWED_ATTACHMENT_NAMES = {'warehouse_drawing.png'}
ALLOWED_DRAWING_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.dwg', '.dxf'}
BLOCKED_ATTACHMENT_TOKENS = ('quotation', 'quote', 'reference', 'sherry', 'benchmark', 'price', 'pricing')
DEFAULT_PROFILE_DIR = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'hermes' / 'cache' / 'chrome-alibaba-profile'
DEFAULT_PORT = 9225
MESSENGER_URL = 'https://message.alibaba.com/message/messenger.htm#/'


def resolve_profile_dir(explicit: str | Path | None = None) -> Path:
    """Resolve dedicated Chrome profile path from --profile-dir, ALIBABA_CHROME_PROFILE env/.env, or default."""
    raw = str(explicit or '').strip()
    if raw:
        return Path(raw).expanduser()
    env_dir = (os.environ.get('ALIBABA_CHROME_PROFILE') or '').strip()
    if not env_dir:
        env_file = BASE_DIR / '.env'
        if env_file.exists():
            env_dir = (warehouse_llm._parse_dotenv(env_file).get('ALIBABA_CHROME_PROFILE') or '').strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return DEFAULT_PROFILE_DIR


def is_login_url(url: str) -> bool:
    u = (url or '').lower()
    return 'login.alibaba.com' in u or 'passport.alibaba.com' in u


def _handle_url_gate(state: dict, url: str, *, login_reason: str, context: str) -> str:
    """Check if `url` is a restriction appeal or login page; persist cooldown and return gate name."""
    if warehouse_safety.is_account_restricted_url(url):
        warehouse_state.set_cooldown(state, minutes=1440, reason='alibaba_account_restricted')
        warehouse_state.save_state(state)
        print(f'  ! STOP: Alibaba account restriction/appeal page detected on {context} ({url}).')
        print('    Paused automation for 24h. Resolve appeal manually in browser before resuming.')
        return 'restricted'
    if is_login_url(url):
        warehouse_state.set_cooldown(state, minutes=60, reason=login_reason)
        warehouse_state.save_state(state)
        print(f'  ! STOP: Alibaba login required on {context}. Sign in on Chrome :9225 and re-run.')
        return 'login_required'
    return ''


def resolve_drawing_attachments(raw_atts: list[str], no_attachments: bool = False) -> list[Path]:
    """Strictly allow ONLY local warehouse drawing files; hard-block Sherry PDF / quotation / price files."""
    if no_attachments:
        return []
    if raw_atts:
        items = raw_atts
    else:
        spec_draw = str(warehouse_specs.load_specs(BASE_DIR).get('drawing_file') or '').strip()
        if spec_draw:
            dp = Path(spec_draw)
            if not dp.is_absolute():
                dp = BASE_DIR / dp
            items = [str(dp)]
        else:
            items = [str(p) for p in DEFAULT_ATTACHMENTS]
    attachments: list[Path] = []
    for raw_a in items:
        p = Path(raw_a).expanduser()
        name_low = p.name.lower()
        ext_low = p.suffix.lower()
        if any(tok in name_low for tok in BLOCKED_ATTACHMENT_TOKENS):
            print(f'BLOCKED: Attachment "{p.name}" is forbidden (internal quotation/benchmark files may NEVER be sent).', file=sys.stderr)
            sys.exit(1)
        if name_low not in ALLOWED_ATTACHMENT_NAMES and ext_low not in ALLOWED_DRAWING_EXTS:
            print(f'BLOCKED: Attachment "{p.name}" is not an allowed drawing image/CAD file ({sorted(ALLOWED_DRAWING_EXTS)}).', file=sys.stderr)
            sys.exit(1)
        if not p.exists():
            print(f'ERROR: Required drawing attachment not found ({p}). Aborting.', file=sys.stderr)
            sys.exit(1)
        attachments.append(p)
    return attachments


def _spawn_detached_chrome(cmd: list[str]) -> None:
    """Launch Chrome detached from the caller console/process group on Windows."""
    kwargs: dict = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}
    if sys.platform == 'win32':
        kwargs['creationflags'] = (
            getattr(subprocess, 'DETACHED_PROCESS', 0)
            | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
        )
        kwargs['close_fds'] = True
    subprocess.Popen(cmd, **kwargs)


def _build_chrome_launch_cmd(
    chrome: str,
    profile_dir: Path,
    port: int,
    start_url: str,
    proxy_bridge_url: str | None = None,
) -> list[str]:
    cmd = [
        chrome,
        f'--user-data-dir={profile_dir}',
        f'--remote-debugging-port={port}',
        '--no-first-run',
        '--no-default-browser-check',
    ]
    cmd.extend(warehouse_proxy.build_chrome_proxy_flags(proxy_bridge_url))
    cmd.append(start_url)
    return cmd


def ensure_chrome_online(port: int, profile_dir: Path | None = None, wait_s: float = 6.0) -> dict:
    """Return an active Chrome tab on `port`, auto-launching dedicated Chrome if offline."""
    bridge_url, masked_upstream = warehouse_proxy.ensure_proxy_bridge_running(base_dir=BASE_DIR)
    try:
        return get_active_tab(port)
    except Exception:
        pass
    pdir = Path(profile_dir) if profile_dir else resolve_profile_dir()
    pdir.mkdir(parents=True, exist_ok=True)
    chrome = find_chrome_exe()
    cmd = _build_chrome_launch_cmd(chrome, pdir, port, 'https://www.alibaba.com/', proxy_bridge_url=bridge_url)
    _spawn_detached_chrome(cmd)
    if bridge_url:
        print(f'[Auto-Launch] Proxy bridge active: {bridge_url} -> {masked_upstream}')
    print(f'[Auto-Launch] Chrome was offline; launched dedicated Alibaba Chrome on port {port}...')
    import time
    deadline = time.time() + wait_s
    while time.time() < deadline:
        try:
            return get_active_tab(port)
        except Exception:
            time.sleep(0.5)
    raise RuntimeError(f'Chrome CDP still offline on port {port} after auto-launch.')


def is_allowed_alibaba_url(url: str, require_contact_form: bool = False) -> bool:
    """Strictly enforce on-platform Alibaba.com URLs only (blocks WhatsApp, WeChat, email, external sites)."""
    if not url or not isinstance(url, str):
        return False
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme.lower() != 'https':
        return False
    host = (parsed.hostname or '').lower()
    if not (host == 'alibaba.com' or host.endswith('.alibaba.com')):
        return False
    if require_contact_form and 'msgsend/contact.htm' not in (parsed.path or '').lower():
        return False
    return True

CSV_FIELDS = [
    'Rank', 'Tier', 'Company_Name', 'Location', 'Nearest_FOB_Port',
    'Verified_Audit', 'Factory_Area_m2', 'Staff', 'RD_Engineers',
    'Alibaba_Years', 'Rating_Reviews', 'Response_Time', 'Profile_URL',
    'Outreach_Status', 'Date_Sent', 'Q355B_USD_per_Ton', 'Total_Steel_Tons',
    'Base_Steel_FOB_USD', 'Mezzanine_OptA_USD', 'Mezzanine_OptB_USD',
    'All_In_USD_per_Ton', 'Base_USD_per_m2', 'Containers_40HQ',
    'Lead_Time_Days', 'Notes',
]


def find_chrome_exe() -> str:
    candidates = [
        r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
        os.path.join(os.environ.get('LOCALAPPDATA', ''), r'Google\Chrome\Application\chrome.exe'),
    ]
    for p in candidates:
        if p and os.path.exists(p):
            return p
    return 'chrome'


def cdp_get_json(port: int, path: str, timeout: float = 3.0):
    url = f'http://127.0.0.1:{port}{path}'
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def get_active_tab(port: int) -> dict:
    tabs = cdp_get_json(port, '/json/list')
    pages = [t for t in tabs if t.get('type') == 'page' and t.get('webSocketDebuggerUrl')]
    if not pages:
        raise RuntimeError(f'No Chrome page tab found on port {port}. Run `launch` first.')
    for t in pages:
        if 'alibaba.com' in (t.get('url') or ''):
            return t
    return pages[0]


class CDPSession:
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.ws = None
        self._mid = 0

    async def __aenter__(self):
        self.ws = await websockets.connect(self.ws_url, max_size=50 * 1024 * 1024)
        await self.send('Page.enable')
        await self.send('DOM.enable')
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self.ws:
            await self.ws.close()

    async def send(self, method: str, params: dict | None = None) -> dict:
        assert self.ws is not None, 'CDPSession not connected'
        self._mid += 1
        cid = self._mid
        await self.ws.send(json.dumps({'id': cid, 'method': method, 'params': params or {}}))
        while True:
            raw = await asyncio.wait_for(self.ws.recv(), timeout=30.0)
            data = json.loads(raw)
            if data.get('id') == cid:
                if 'error' in data:
                    raise RuntimeError(f'CDP {method} error: {data["error"]}')
                return data.get('result', {})

    async def goto(self, url: str, wait_s: float = 4.0):
        await self.send('Page.navigate', {'url': url})
        await asyncio.sleep(wait_s)

    async def eval_js(self, expr: str):
        res = await self.send('Runtime.evaluate', {
            'expression': expr,
            'returnByValue': True,
            'awaitPromise': True,
        })
        if 'exceptionDetails' in res:
            raise RuntimeError(f'JS exception: {res["exceptionDetails"]}')
        return res.get('result', {}).get('value')

    async def upload_file(self, css_selector: str, file_path: Path) -> bool:
        doc = await self.send('DOM.getDocument', {'depth': -1, 'pierce': True})
        root_id = doc['root']['nodeId']
        node = await self.send('DOM.querySelector', {'nodeId': root_id, 'selector': css_selector})
        node_id = node.get('nodeId', 0)
        if not node_id:
            return False
        await self.send('DOM.setFileInputFiles', {
            'nodeId': node_id,
            'files': [str(file_path.resolve())],
        })
        return True


def load_csv(csv_path: Path) -> list[dict]:
    if not csv_path.exists():
        return []
    with csv_path.open('r', encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def save_csv(csv_path: Path, rows: list[dict]):
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = csv_path.with_suffix(csv_path.suffix + '.tmp')
    with tmp_path.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction='ignore')
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, '') for k in CSV_FIELDS})
    os.replace(tmp_path, csv_path)


def cmd_launch(args):
    bridge_url, masked_upstream = warehouse_proxy.ensure_proxy_bridge_running(base_dir=BASE_DIR)
    try:
        ver = cdp_get_json(args.port, '/json/version', timeout=1.5)
        print(f'Chrome CDP is already running on port {args.port}: {ver.get("Browser")}')
        if bridge_url:
            print(f'Proxy bridge: ONLINE ({bridge_url} -> {masked_upstream})')
        return
    except Exception:
        pass

    chrome = find_chrome_exe()
    profile_dir = resolve_profile_dir(getattr(args, 'profile_dir', None))
    profile_dir.mkdir(parents=True, exist_ok=True)
    cmd = _build_chrome_launch_cmd(chrome, profile_dir, args.port, 'https://i.alibaba.com/', proxy_bridge_url=bridge_url)
    _spawn_detached_chrome(cmd)
    print(f'Launched Chrome on port {args.port} with profile: {profile_dir}')
    if bridge_url:
        print(f'Proxy bridge: ONLINE ({bridge_url} -> {masked_upstream})')
    print('Log in to your Alibaba account in that window, then run `status`, `search`, or `rfq`.')


async def run_check_login(args) -> int:
    """Verify Chrome :9225 is signed into Alibaba (including Messenger when needed); clear stale login cooldown."""
    with warehouse_lock.cdp_lock('check_login', wait_seconds=10) as acquired:
        if not acquired:
            print('[Check] Chrome CDP :9225 busy; try again in a few seconds.')
            return 1
        state = warehouse_state.load_state()
        reason = str(state.get('pause_reason') or '')
        tab = ensure_chrome_online(args.port, profile_dir=resolve_profile_dir(getattr(args, 'profile_dir', None)))
        async with CDPSession(tab['webSocketDebuggerUrl']) as cdp:
            await cdp.goto('https://i.alibaba.com/', wait_s=4.5)
            cur_url = str(await cdp.eval_js('location.href') or '')
            if warehouse_safety.is_account_restricted_url(cur_url):
                _handle_url_gate(state, cur_url, login_reason='alibaba_login_required', context='check-login')
                return 3
            if is_login_url(cur_url):
                print('[LOGIN REQUIRED] Dedicated Chrome :9225 is NOT signed in to Alibaba yet.')
                print('Sign in inside the Chrome :9225 window that opened (NOT your regular Chrome), then retry.')
                return 2
            # Always verify Message Center too — restricted Alibaba accounts still load i.alibaba.com
            # but redirect message.alibaba.com to disable_account_appeal.htm.
            await cdp.goto(MESSENGER_URL, wait_s=4.5)
            msg_url = str(await cdp.eval_js('location.href') or '')
            if warehouse_safety.is_account_restricted_url(msg_url):
                _handle_url_gate(state, msg_url, login_reason='alibaba_login_messenger', context='Message Center')
                return 3
            if is_login_url(msg_url):
                print('[LOGIN REQUIRED] Alibaba Message Center still requires login in Chrome :9225.')
                return 2
        if reason.startswith('alibaba_login'):
            state['pause_until'] = 0.0
            state['pause_reason'] = ''
            warehouse_state.save_state(state)
            print(f'[OK] Alibaba dashboard + Message Center verified on Chrome :9225 (cleared stale cooldown: {reason}).')
        else:
            print('[OK] Alibaba dashboard + Message Center verified on Chrome :9225.')
        return 0


def cmd_status(args):
    try:
        ver = cdp_get_json(args.port, '/json/version', timeout=2.0)
        tabs = cdp_get_json(args.port, '/json/list', timeout=2.0)
        pages = [t for t in tabs if t.get('type') == 'page']
        print(f'Chrome CDP: ONLINE (port {args.port}, {ver.get("Browser")}, {len(pages)} tab(s))')
        for t in pages[:5]:
            print(f'  - {t.get("title", "")[:60]} | {t.get("url", "")}')
        if any(is_login_url(t.get('url', '')) for t in pages):
            print('[ACTION NEEDED] Chrome is on Alibaba login — sign in inside that window before live sends.')
    except Exception as e:
        print(f'Chrome CDP: OFFLINE on port {args.port} ({e})')

    raw_proxy = warehouse_proxy.resolve_proxy_url(base_dir=BASE_DIR)
    if raw_proxy:
        try:
            pcfg = warehouse_proxy.parse_proxy_url(raw_proxy)
            bport = warehouse_proxy.resolve_bridge_port(base_dir=BASE_DIR)
            up = warehouse_proxy.is_bridge_listening(bport)
            print(f'Proxy Bridge: {"ONLINE" if up else "OFFLINE"} (http://127.0.0.1:{bport} -> {pcfg.masked_display()})')
        except Exception as exc:
            print(f'Proxy Bridge: CONFIG ERROR ({exc})')

    csv_path = Path(args.csv)
    rows = load_csv(csv_path)
    print(f'\nShortlist CSV: {csv_path} ({len(rows)} row(s))')
    if not rows:
        return
    by_status: dict[str, int] = {}
    for r in rows:
        st = (r.get('Outreach_Status') or 'Unknown').strip()
        by_status[st] = by_status.get(st, 0) + 1
    for st, cnt in sorted(by_status.items()):
        print(f'  {st}: {cnt}')
    print('\nSuppliers:')
    for r in rows:
        print(f'  [{r.get("Rank")}] ({r.get("Tier")}) {r.get("Company_Name")} -> {r.get("Outreach_Status")}')


JS_SEARCH_EXTRACT = r'''(() => {
  const cards = [];
  const seen = new Set();
  const allLinks = Array.from(document.querySelectorAll('a'));
  for (const a of allLinks) {
    const href = a.href || '';
    if (!href.includes('company_profile') && !href.includes('.en.alibaba.com')) continue;
    let el = a;
    for (let i = 0; i < 8 && el && el.parentElement; i++) {
      const t = (el.innerText || '');
      if (t.includes('Contact supplier') || t.includes('Contact Supplier') || t.includes('View profile')) break;
      el = el.parentElement;
    }
    if (!el) continue;
    const cardText = (el.innerText || '').trim();
    if (cardText.length < 40 || cardText.length > 5000) continue;
    const linksInCard = Array.from(el.querySelectorAll('a')).map(x => ({text: (x.innerText||'').trim(), href: x.href || ''}));
    const compLink = linksInCard.find(x => (x.href.includes('company_profile') || x.href.includes('.en.alibaba.com')) && x.text.length > 6 && !/view profile|contact|chat/i.test(x.text));
    const profileLink = linksInCard.find(x => x.href.includes('company_profile'));
    const url = profileLink ? profileLink.href : (compLink ? compLink.href : href);
    const name = compLink ? compLink.text : '';
    const key = url.split('?')[0].toLowerCase();
    if (seen.has(key) || !name) continue;
    seen.add(key);
    cards.push({name, url: url.split('?')[0], snippet: cardText.slice(0, 600)});
  }
  const captcha = /drag the slider|captcha|verify/i.test((document.body ? document.body.innerText : '').slice(0, 500));
  return {captcha, cards};
})()'''

JS_PROFILE_EXTRACT = r'''(() => {
  const raw = document.body ? document.body.innerText : '';
  const lines = raw.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  const captcha = /drag the slider|captcha/i.test(raw.slice(0, 500));
  return {url: location.href, captcha, lines: lines.slice(0, 150)};
})()'''


def parse_profile_lines(name: str, url: str, lines: list[str]) -> dict:
    joined = ' | '.join(lines)
    def find_after(label: str) -> str:
        for idx, ln in enumerate(lines[:-1]):
            if ln.lower() == label.lower():
                return lines[idx + 1]
        return ''

    audit = 'Verified Manufacturer'
    for ln in lines[:25]:
        if ln.lower().startswith('by ') and len(ln) < 35:
            audit = ln[3:].strip()
            break

    loc = ''
    for ln in lines[:35]:
        if ', China' in ln and len(ln) < 40:
            loc = ln
            break

    yrs = ''
    m_yrs = re.search(r'(\d+)\s*yrs?\b', joined, re.I)
    if m_yrs:
        yrs = m_yrs.group(1)

    area = find_after('Floor space(㎡)') or find_after('Factory Size')
    if not area:
        m_area = re.search(r'([0-9,]+)\s*㎡', joined)
        if m_area:
            area = m_area.group(1).replace(',', '')

    staff = find_after('Total employees') or find_after('Total staff')
    rd = find_after('R&D engineers')
    resp = ''
    m_resp = re.search(r'(≤\d+h|<\d+h)', joined)
    if m_resp:
        resp = m_resp.group(1).replace('≤', '<=')

    rating = ''
    m_rat = re.search(r'(\d\.\d)\s*\|\s*(\d+\s*reviews?)', joined, re.I)
    if m_rat:
        rating = f'{m_rat.group(1)} ({m_rat.group(2)})'

    port_map = {
        'Shandong': 'Qingdao',
        'Liaoning': 'Dalian',
        'Hebei': 'Tianjin',
        'Beijing': 'Tianjin',
        'Tianjin': 'Tianjin',
        'Jiangsu': 'Shanghai',
        'Zhejiang': 'Ningbo/Shanghai',
        'Anhui': 'Shanghai',
        'Guangdong': 'Shenzhen/Guangzhou',
        'Henan': 'Qingdao/Tianjin',
    }
    port = ''
    for prov, p_name in port_map.items():
        if prov.lower() in loc.lower() or prov.lower() in name.lower():
            port = p_name
            break

    return {
        'Company_Name': name,
        'Location': loc or 'China',
        'Nearest_FOB_Port': port,
        'Verified_Audit': audit,
        'Factory_Area_m2': area,
        'Staff': staff,
        'RD_Engineers': rd,
        'Alibaba_Years': yrs,
        'Rating_Reviews': rating,
        'Response_Time': resp,
        'Profile_URL': url,
        'Outreach_Status': 'Pending',
        'Notes': 'Auto-scraped via alibaba_agent.py',
    }


async def run_search(args) -> tuple[list[dict], str]:
    csv_path = Path(args.csv)
    state = warehouse_state.load_state()
    paused, pause_why = warehouse_safety.is_automation_paused(BASE_DIR, state)
    if paused and not getattr(args, 'ignore_pause', False):
        print(f'[Search] Skipped — automation paused ({pause_why}).')
        return [], 'paused'

    with warehouse_lock.cdp_lock('search', wait_seconds=30) as acquired:
        if not acquired:
            owner = warehouse_lock.current_lock_owner()
            print(f'[Search] Chrome CDP :9225 busy ({owner}); skipping.')
            return [], 'locked'

        state = warehouse_state.load_state()
        tab = ensure_chrome_online(args.port, profile_dir=resolve_profile_dir(getattr(args, 'profile_dir', None)))
        existing = load_csv(csv_path)
        existing_urls = {(r.get('Profile_URL') or '').split('?')[0].lower() for r in existing}
        max_rank = max([int(r['Rank']) for r in existing if str(r.get('Rank', '')).isdigit()] + [0])

        found = []
        seen_urls = set()
        added_rows: list[dict] = []
        stop_reason = ''
        do_qualify = getattr(args, 'qualify', True)
        backend = getattr(args, 'backend', 'qwen')
        async with CDPSession(tab['webSocketDebuggerUrl']) as cdp:
            for page_num in range(1, args.pages + 1):
                params = {
                    'fsb': 'y',
                    'IndexArea': 'company_en',
                    'SearchText': args.query,
                    'page': str(page_num),
                }
                if args.verified_only:
                    params['verifiedManufactory'] = 'true'
                search_url = 'https://www.alibaba.com/trade/search?' + urllib.parse.urlencode(params)
                print(f'[Search] Page {page_num}: {search_url}')
                await cdp.goto(search_url, wait_s=5.0)
                cur_url = await cdp.eval_js('location.href')
                gate = _handle_url_gate(state, str(cur_url or ''), login_reason='alibaba_login_required', context='search page')
                if gate:
                    return added_rows, gate
                res = await cdp.eval_js(JS_SEARCH_EXTRACT)
                if res.get('captcha'):
                    warehouse_state.set_cooldown(state, minutes=60, reason='alibaba_captcha')
                    warehouse_state.save_state(state)
                    print('CAPTCHA detected! Solve it in the Chrome window and re-run.')
                    return added_rows, 'captcha'
                for c in res.get('cards', []):
                    if not is_allowed_alibaba_url(c.get('url', '')):
                        continue
                    if warehouse_safety.is_benchmark_company(c.get('name', ''), c.get('url', '')):
                        continue
                    u = c['url'].lower()
                    if u in seen_urls or u in existing_urls:
                        continue
                    seen_urls.add(u)
                    found.append(c)
            print(f'[Search] Found {len(found)} new supplier(s). Scraping up to {args.max_profiles} profile(s)...')

            for c in found[:args.max_profiles]:
                print(f'  -> Scraping: {c["name"]}')
                await cdp.goto(c['url'], wait_s=3.5)
                prof = await cdp.eval_js(JS_PROFILE_EXTRACT)
                prof_url = str(prof.get('url', '') or '')
                gate = _handle_url_gate(state, prof_url, login_reason='alibaba_login_mid_scrape', context='supplier profile')
                if gate:
                    stop_reason = gate
                    break
                if prof.get('captcha'):
                    warehouse_state.set_cooldown(state, minutes=60, reason='alibaba_captcha_mid_scrape')
                    warehouse_state.save_state(state)
                    print('CAPTCHA detected mid-scrape! Saving progress so far.')
                    stop_reason = 'captcha'
                    break
                lines = prof.get('lines') or []
                row = parse_profile_lines(c['name'], c['url'], lines)
                max_rank += 1
                row['Rank'] = str(max_rank)
                row['Tier'] = args.tier
                if do_qualify:
                    heur, h_why = warehouse_safety.heuristic_screen_supplier(row, lines)
                    if heur is False:
                        row['Outreach_Status'] = 'Skipped (Unqualified)'
                        row['Notes'] = f'Auto-rejected: {h_why}'
                    elif heur is True:
                        row['Outreach_Status'] = 'Pending'
                        row['Notes'] = f'Auto-qualified: {h_why}'
                    elif getattr(args, 'no_llm', False):
                        row['Outreach_Status'] = 'Pending'
                        row['Notes'] = 'Auto-scraped (heuristic ok; LLM screen skipped)'
                    else:
                        ok_llm, l_why = warehouse_llm.qualify_supplier_llm(row, lines, backend=backend)
                        if ok_llm:
                            row['Outreach_Status'] = 'Pending'
                            row['Notes'] = f'LLM-qualified: {l_why}'
                        elif 'error' in l_why.lower():
                            row['Outreach_Status'] = 'Needs Review'
                            row['Notes'] = l_why
                        else:
                            row['Outreach_Status'] = 'Skipped (Unqualified)'
                            row['Notes'] = f'LLM-rejected: {l_why}'
                if row.get('Outreach_Status') == 'Pending':
                    fit_score, rec_tier = warehouse_safety.score_factory(row)
                    if rec_tier == 'Tier 1':
                        row['Tier'] = 'Tier 1'
                    row['Notes'] = f'[Fit {fit_score}/100] ' + (row.get('Notes') or '')
                existing.append(row)
                added_rows.append(row)

        save_csv(csv_path, existing)
        print(f'Done. Added {len(added_rows)} new supplier(s) to {csv_path} (total rows: {len(existing)}).')
        return added_rows, stop_reason


async def run_rfq(args, preferred_urls: set[str] | None = None, only_preferred: bool = False):
    csv_path = Path(args.csv)
    rows = load_csv(csv_path)
    if not rows:
        print(f'No rows in {csv_path}.')
        return

    inline_msg = getattr(args, 'message', '') or ''
    msg_file = getattr(args, 'message_file', '') or ''
    has_explicit_message = bool(inline_msg.strip() or msg_file)
    personalize = (not has_explicit_message) and bool(getattr(args, 'personalize', True))
    use_llm = not bool(getattr(args, 'no_llm', False))
    backend = getattr(args, 'backend', 'qwen')
    if inline_msg.strip():
        message_text = inline_msg.strip()
        template_label = 'inline --message'
    elif msg_file:
        mp = Path(msg_file).expanduser()
        if not mp.exists():
            print(f'Message file not found: {mp}', file=sys.stderr)
            sys.exit(1)
        message_text = mp.read_text(encoding='utf-8').strip()
        template_label = str(mp)
    else:
        template_path = Path(args.template)
        if not personalize and not template_path.exists():
            print(f'Template not found: {template_path}', file=sys.stderr)
            sys.exit(1)
        message_text = template_path.read_text(encoding='utf-8').strip() if template_path.exists() else ''
        template_label = (
            f'personalized ({backend if use_llm else "rotated-fallback"})'
            if personalize
            else str(template_path)
        )

    raw_atts = list(getattr(args, 'attachment', None) or []) + list(getattr(args, 'drawing', None) or [])
    attachments = resolve_drawing_attachments(raw_atts, no_attachments=getattr(args, 'no_attachments', False))

    preferred_norm = {u.split('?')[0].lower() for u in (preferred_urls or set())}
    preferred_targets = []
    other_targets = []
    for idx, r in enumerate(rows):
        status = (r.get('Outreach_Status') or '').strip().lower()
        if status != 'pending' and not getattr(args, 'include_non_pending', False):
            continue
        tier_filter = getattr(args, 'tier', '') or ''
        comp_filter = getattr(args, 'company', '') or ''
        if tier_filter and (r.get('Tier') or '').strip().lower() != tier_filter.lower():
            continue
        if comp_filter and comp_filter.lower() not in (r.get('Company_Name') or '').lower():
            continue
        prof = r.get('Profile_URL') or ''
        if not is_allowed_alibaba_url(prof):
            continue
        prof_norm = prof.split('?')[0].lower()
        if preferred_norm and prof_norm in preferred_norm:
            preferred_targets.append((idx, r))
        elif not only_preferred:
            other_targets.append((idx, r))

    other_targets.sort(
        key=lambda item: (
            0 if (item[1].get('Tier') or '').strip().lower() == 'tier 1' else 1,
            -warehouse_safety.score_factory(item[1])[0],
            item[0],
        )
    )

    contacted_names = [
        (r.get('Company_Name') or '').strip()
        for r in rows
        if (r.get('Outreach_Status') or '').strip().lower().startswith(('sent', 'quoted', 'replied'))
        and (r.get('Company_Name') or '').strip()
    ]
    seen_batch: list[str] = []
    targets: list[tuple[int, dict]] = []
    for idx, r in preferred_targets + other_targets:
        name = (r.get('Company_Name') or '').strip()
        if warehouse_safety.is_trading_company_name(name) and not getattr(args, 'include_non_pending', False):
            print(f'  ! Skipping "{name}" — trading company name detected (factory-direct only).')
            rows[idx]['Outreach_Status'] = 'Skipped (Unqualified)'
            prev_notes = (rows[idx].get('Notes') or '').strip()
            if 'Trading company rejected' not in prev_notes:
                rows[idx]['Notes'] = f'Trading company rejected; {prev_notes}' if prev_notes else 'Trading company rejected'
            save_csv(csv_path, rows)
            continue
        dup = warehouse_safety.first_duplicate_company(name, contacted_names + seen_batch)
        if dup:
            print(f'  ! Skipping "{name}" — same fabricator already in pipeline as "{dup}".')
            continue
        seen_batch.append(name)
        targets.append((idx, r))
    if args.limit:
        targets = targets[:args.limit]

    if not targets:
        print('No matching suppliers to process (check --tier / --company / Outreach_Status).')
        return

    mode_label = 'LIVE SEND' if args.send else 'DRY RUN (fill only, will NOT click Send)'
    print(f'=== Alibaba RFQ Mode: {mode_label} ===')
    print(f'Targets ({len(targets)}):')
    for _, r in targets:
        print(f'  - [{r.get("Rank")}] {r.get("Company_Name")} ({r.get("Tier")})')
    print(f'Template: {template_label}' + ('' if personalize else f' ({len(message_text)} chars)'))
    print('Attachments: ' + (', '.join(a.name for a in attachments) if attachments else 'None'))

    state = warehouse_state.load_state()
    if args.send:
        paused, pause_why = warehouse_safety.is_automation_paused(BASE_DIR, state)
        if paused and not getattr(args, 'ignore_pause', False):
            print(f'[RFQ] Skipped live send — automation paused ({pause_why}).')
            return

    if args.send and not args.yes:
        ans = input('Type SEND to confirm sending real Alibaba inquiries to the suppliers above: ').strip()
        if ans != 'SEND':
            print('Aborted.')
            return

    with warehouse_lock.cdp_lock('rfq', wait_seconds=30) as acquired:
        if not acquired:
            owner = warehouse_lock.current_lock_owner()
            print(f'[RFQ] Chrome CDP :9225 busy ({owner}); skipping.')
            return

        state = warehouse_state.load_state()
        tab = ensure_chrome_online(args.port, profile_dir=resolve_profile_dir(getattr(args, 'profile_dir', None)))
        sent_count = 0
        today = datetime.date.today().isoformat()

        async with CDPSession(tab['webSocketDebuggerUrl']) as cdp:
            for i, (row_idx, r) in enumerate(targets, 1):
                comp = r['Company_Name']
                prof_url = r['Profile_URL']
                if warehouse_safety.is_benchmark_company(comp, prof_url):
                    print(f'  ! Blocked benchmark company ({comp}). Skipping.')
                    continue
                print(f'\n[{i}/{len(targets)}] {comp}')
                print(f'  1. Opening profile: {prof_url}')
                await cdp.goto(prof_url, wait_s=4.0)
                cur_url = await cdp.eval_js('location.href')
                if _handle_url_gate(state, str(cur_url or ''), login_reason='alibaba_login_required', context='profile page'):
                    break
                prof_captcha = await cdp.eval_js(r'''/drag the slider|captcha/i.test((document.body ? document.body.innerText : '').slice(0, 600))''')
                if prof_captcha:
                    warehouse_state.set_cooldown(state, minutes=60, reason='alibaba_captcha_on_profile')
                    warehouse_state.save_state(state)
                    print('  ! STOP: CAPTCHA detected on profile page. Solve in Chrome :9225.')
                    break

                contact_url = await cdp.eval_js(r'''(() => {
                  const a = Array.from(document.querySelectorAll('a')).find(x => (x.href || '').includes('msgsend/contact.htm'));
                  return a ? a.href : '';
                })()''')
                if not is_allowed_alibaba_url(contact_url, require_contact_form=True):
                    print(f'  ! Blocked or missing official Alibaba Contact Supplier link ({contact_url or "none"}). Skipping (strict Alibaba-only messaging).')
                    continue

                print('  2. Opening Contact Supplier form...')
                await cdp.goto(contact_url, wait_s=4.5)
                form_url = await cdp.eval_js('location.href')
                if _handle_url_gate(state, str(form_url or ''), login_reason='alibaba_login_on_contact_form', context='Contact Supplier form'):
                    break
                form_captcha = await cdp.eval_js(r'''/drag the slider|captcha/i.test((document.body ? document.body.innerText : '').slice(0, 600))''')
                if form_captcha:
                    warehouse_state.set_cooldown(state, minutes=60, reason='alibaba_captcha_on_contact_form')
                    warehouse_state.save_state(state)
                    print('  ! STOP: CAPTCHA detected on Contact Supplier form. Solve in Chrome :9225.')
                    break

                if personalize:
                    supplier_msg, msg_source = warehouse_llm.draft_personalized_rfq(
                        r,
                        style_index=(row_idx + i - 1),
                        use_llm=use_llm,
                        backend=backend,
                    )
                else:
                    supplier_msg, msg_source = message_text, 'static-template'

                rfq_ok, rfq_err = warehouse_safety.validate_initial_rfq(supplier_msg, require_core_specs=False)
                if not rfq_ok:
                    print(f'  ! Blocked outbound RFQ by safety validator: {rfq_err}')
                    continue

                # Fill message textarea with proper React/DOM events
                fill_js = rf'''(() => {{
                  const ta = document.querySelector('textarea#inquiry-content') || document.querySelector('textarea');
                  if (!ta) return {{ok: false, reason: 'textarea not found', url: location.href}};
                  const msg = {json.dumps(supplier_msg)};
                  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
                  setter.call(ta, msg);
                  ta.dispatchEvent(new Event('input', {{bubbles: true}}));
                  ta.dispatchEvent(new Event('change', {{bubbles: true}}));
                  ta.dispatchEvent(new Event('blur', {{bubbles: true}}));
                  const lines = (document.body.innerText || '').split(/\r?\n/).map(s => s.trim()).filter(Boolean);
                  const toIdx = lines.findIndex(l => l === 'To:');
                  const recipient = toIdx >= 0 && lines[toIdx + 1] ? lines[toIdx + 1] : '';
                  const rfqCb = document.querySelector('#respond-in-oneday');
                  if (rfqCb && rfqCb.checked && {json.dumps(not args.also_broadcast_rfq)}) {{ rfqCb.click(); }}
                  return {{
                    ok: true,
                    filledLen: ta.value.length,
                    recipient,
                    hasSubmit: !!document.querySelector('input[type=submit]'),
                  }};
                }})()'''
                fill_res = await cdp.eval_js(fill_js)
                if not fill_res or not fill_res.get('ok'):
                    print(f'  ! Failed to fill form: {fill_res}')
                    continue
                recip = (fill_res.get('recipient') or '').strip()
                if recip:
                    state.setdefault('rfq_recipient_hints', {})[recip.lower()] = comp
                    warehouse_state.save_state(state)
                print(f'  3. Filled message ({fill_res["filledLen"]} chars, {msg_source}) -> Recipient: {recip or comp}')

                attach_ok = True
                if attachments:
                    for idx_a, att in enumerate(attachments, 1):
                        uploaded = await cdp.upload_file('input[type="file"]', att)
                        if uploaded:
                            print(f'  4.{idx_a}. Attached file: {att.name} (waiting 3.5s for upload...)')
                            await asyncio.sleep(3.5)
                            seen_in_dom = await cdp.eval_js(rf'''(() => {{
                              const txt = (document.body ? document.body.innerText : '').toLowerCase();
                              return txt.includes({json.dumps(att.name.lower())});
                            }})()''')
                            if seen_in_dom:
                                print(f'  4.{idx_a}. Verified in DOM: {att.name}')
                            else:
                                print(f'  4.{idx_a}. WARNING: {att.name} not confirmed in page text yet.')
                                attach_ok = False
                        else:
                            print(f'  4.{idx_a}. File input not found on page; could not attach {att.name}.')
                            attach_ok = False
                            break

                if not args.send:
                    print('  [DRY RUN] Form filled in Chrome. Inspect the browser window; NOT clicking Send.')
                    continue

                if attachments and not attach_ok:
                    print('  ! Skipping Send because required drawing attachment was not confirmed in DOM.')
                    continue

                # Live send
                click_res = await cdp.eval_js(r'''(() => {
                  const btn = document.querySelector('input[type=submit].ui2-button-primary') || document.querySelector('input[type=submit]');
                  if (!btn) return {ok: false, reason: 'submit button not found'};
                  btn.click();
                  return {ok: true, value: btn.value};
                })()''')
                if not click_res or not click_res.get('ok'):
                    print(f'  ! Could not click Send: {click_res}')
                    continue
                print('  5. Clicked Send inquiry now. Waiting 4s to verify...')
                await asyncio.sleep(4.0)
                verify = await cdp.eval_js(r'''(() => {
                  const txt = (document.body ? document.body.innerText : '').slice(0, 1200);
                  const ok = /inquiry has been sent|sent successfully|successfully sent|message has been sent/i.test(txt);
                  const captcha = /drag the slider|captcha|verify/i.test(txt);
                  return {ok, captcha, url: location.href, snippet: txt.slice(0, 220)};
                })()''')
                if _handle_url_gate(state, str(verify.get('url') or ''), login_reason='alibaba_login_after_rfq', context='post-Send page'):
                    break
                if verify.get('captcha'):
                    warehouse_state.set_cooldown(state, minutes=60, reason='alibaba_captcha_after_rfq')
                    warehouse_state.save_state(state)
                    print('  ! CAPTCHA triggered after Send. Solve in Chrome, then check Message Center.')
                    break
                rows[row_idx]['Outreach_Status'] = 'Sent' if verify.get('ok') else 'Sent (Verify)'
                rows[row_idx]['Date_Sent'] = today
                save_csv(csv_path, rows)
                sent_count += 1
                print(f'  6. Result: {rows[row_idx]["Outreach_Status"]} | URL: {verify.get("url")}')

                if i < len(targets):
                    print(f'  Waiting {args.delay}s before next supplier...')
                    await asyncio.sleep(args.delay)

        if args.send:
            print(f'\nFinished. Sent {sent_count}/{len(targets)} inquiries. Updated {csv_path}.')
        else:
            print('\nDry run complete. Re-run with `--send` when ready to actually submit.')


_COMPANY_STOPWORDS = {
    'co', 'ltd', 'limited', 'inc', 'corp', 'group', 'china', 'international',
    'engineering', 'construction', 'technology', 'building', 'stock', 'equipment',
    'steel', 'structure', 'industrial', 'trading', 'company',
}


def _company_tokens(name: str) -> set[str]:
    words = re.findall(r'[a-z0-9]{3,}', (name or '').lower())
    return {w for w in words if w not in _COMPANY_STOPWORDS}


def match_thread_to_row(
    thread: dict,
    rows: list[dict],
    state: dict,
) -> tuple[int | None, dict | None, str]:
    """Strict allowlist matcher mapping an Alibaba Message Center thread to a non-Benchmark CSV row."""
    cid = str(thread.get('cid') or '').strip()
    comp = str(thread.get('company') or '').strip()
    sender = str(thread.get('sender') or '').strip()
    probe = f'{comp} {sender}'.strip()

    if warehouse_safety.is_benchmark_company(probe):
        return None, None, 'Hard-blocked Benchmark company (Row 0 / Sherry)'

    # 1. Exact persisted CID mapping (NEVER trust synthetic positional dom-* IDs)
    cid_map = (state or {}).get('cid_to_company') or {}
    if cid and not cid.startswith('dom-') and cid in cid_map:
        mapped_name = cid_map[cid].lower()
        for idx, r in enumerate(rows):
            if (r.get('Tier') or '').strip().lower() == 'benchmark':
                continue
            if (r.get('Company_Name') or '').strip().lower() == mapped_name:
                return idx, r, 'cid_map'

    # 2. Captured RFQ recipient hint mapping
    hints = (state or {}).get('rfq_recipient_hints') or {}
    for candidate in (sender.lower(), comp.lower()):
        if candidate and candidate in hints:
            target_comp = hints[candidate].lower()
            for idx, r in enumerate(rows):
                if (r.get('Tier') or '').strip().lower() == 'benchmark':
                    continue
                if (r.get('Company_Name') or '').strip().lower() == target_comp:
                    return idx, r, 'rfq_recipient_hint'

    # 3. Company name substring or distinctive-token overlap against non-Benchmark rows
    probe_toks = _company_tokens(probe)
    best_idx = None
    best_row = None
    best_score = 0
    for idx, r in enumerate(rows):
        if (r.get('Tier') or '').strip().lower() == 'benchmark':
            continue
        r_name = (r.get('Company_Name') or '').strip()
        if not r_name or warehouse_safety.is_benchmark_company(r_name, r.get('Profile_URL', '')):
            continue
        r_low = r_name.lower()
        if comp and len(comp) >= 8 and (comp.lower() in r_low or r_low in comp.lower()):
            return idx, r, 'company_substring'
        r_toks = _company_tokens(r_name)
        overlap = len(probe_toks & r_toks)
        if overlap >= 2 or (overlap == 1 and len(r_toks) == 1):
            if overlap > best_score:
                best_score = overlap
                best_idx = idx
                best_row = r
    if best_idx is not None:
        return best_idx, best_row, f'token_overlap({best_score})'
    return None, None, 'Unmatched thread (not in non-Benchmark shortlist)'


def merge_quote_into_row(row: dict, quote: dict) -> tuple[dict, bool]:
    """Non-destructively merge extracted USD quote figures into a shortlist CSV row."""
    updated = dict(row)
    changed = False
    quote_fields = (
        'Q355B_USD_per_Ton',
        'Total_Steel_Tons',
        'Base_Steel_FOB_USD',
        'Mezzanine_OptA_USD',
        'Mezzanine_OptB_USD',
        'All_In_USD_per_Ton',
        'Base_USD_per_m2',
        'Containers_40HQ',
        'Lead_Time_Days',
    )
    for k in quote_fields:
        val = str(quote.get(k) or '').strip()
        if val and not str(updated.get(k) or '').strip():
            updated[k] = val
            changed = True
    if quote.get('is_complete_itemized') and (updated.get('Outreach_Status') or '').strip().lower() != 'quoted':
        updated['Outreach_Status'] = 'Quoted'
        changed = True
    if quote.get('low_ball_flag'):
        note = str(updated.get('Notes') or '')
        if 'low-ball' not in note.lower():
            updated['Notes'] = (note + '; ' if note else '') + 'Flagged low-ball $/m2 quote (needs itemized Q355B breakdown)'
            changed = True
    return updated, changed


def _should_commit_thread_hash(action: str, *, live_send: bool, send_ok: bool) -> bool:
    """Commit last_hash only on live runs where handling actually completed."""
    if not live_send:
        return False
    if action == 'reply':
        return bool(send_ok)
    return True


def decide_thread_action(
    row: dict,
    thread: dict,
    state: dict,
    *,
    today: str,
    approved_rules: list[str],
    use_llm: bool = True,
    backend: str = 'qwen',
    max_replies_per_day: int = 3,
) -> dict:
    """Pure decision engine for a matched Alibaba supplier thread."""
    cid = str(thread.get('cid') or row.get('Company_Name') or 'unknown')
    comp = str(row.get('Company_Name') or thread.get('company') or '')
    inbound = str(thread.get('inbound_text') or '').strip()
    attachments = thread.get('attachments') or []
    convo_messages = thread.get('messages') or [{'role': 'supplier', 'text': inbound}]

    if warehouse_safety.is_benchmark_company(comp, row.get('Profile_URL', '')):
        return {'action': 'skip', 'reply_text': '', 'quote': {}, 'reason': 'Hard-blocked Benchmark row', 'mode': ''}

    if thread.get('last_sender_is_buyer'):
        return {'action': 'skip', 'reply_text': '', 'quote': {}, 'reason': 'Buyer already replied manually', 'mode': ''}

    if warehouse_safety.has_quote_attachment(attachments, inbound):
        return {
            'action': 'needs_human',
            'reply_text': '',
            'quote': {},
            'reason': 'Inbound quote/file attachment detected (v1 flags needs_human, skips auto-reply)',
            'mode': 'attachment',
        }

    if not inbound:
        return {'action': 'skip', 'reply_text': '', 'quote': {}, 'reason': 'No inbound text', 'mode': ''}

    if warehouse_safety.is_ai_bot_message(inbound):
        return {'action': 'skip', 'reply_text': '', 'quote': {}, 'reason': 'Alibaba AI Smart Assistant auto-reply', 'mode': ''}

    if warehouse_safety.is_colleague_handoff(inbound):
        return {'action': 'skip', 'reply_text': '', 'quote': {}, 'reason': 'Colleague handoff notice', 'mode': ''}

    if warehouse_safety.is_ack_only(inbound):
        return {'action': 'skip', 'reply_text': '', 'quote': {}, 'reason': 'Ack-only message (no filler reply)', 'mode': ''}

    quote = warehouse_llm.extract_quote_from_text(inbound, use_llm=use_llm, backend=backend)
    has_any_price = bool(
        quote.get('Q355B_USD_per_Ton')
        or quote.get('Base_Steel_FOB_USD')
        or quote.get('Base_USD_per_m2')
        or quote.get('All_In_USD_per_Ton')
    )

    if warehouse_state.daily_reply_count(state, cid, today) >= max_replies_per_day:
        return {
            'action': 'needs_human',
            'reply_text': '',
            'quote': quote,
            'reason': f'Reached daily cap ({max_replies_per_day} replies/day for {comp})',
            'mode': '',
        }

    if quote.get('is_complete_itemized'):
        return {
            'action': 'needs_human',
            'reply_text': '',
            'quote': quote,
            'reason': 'Complete itemized quote captured into CSV; ready for human review',
            'mode': 'quoted',
        }

    if has_any_price and not quote.get('is_complete_itemized'):
        sent_before = bool((state.get('breakdown_followup_sent') or {}).get(cid))
        if sent_before:
            return {
                'action': 'needs_human',
                'reply_text': '',
                'quote': quote,
                'reason': 'Second incomplete quote after 1-time breakdown follow-up',
                'mode': 'breakdown_followup',
            }
        draft = warehouse_llm.draft_supplier_reply(
            comp,
            convo_messages,
            approved_rules,
            mode='breakdown_followup',
            backend=backend,
        )
        if draft.get('should_reply') and draft.get('reply_text'):
            return {
                'action': 'reply',
                'reply_text': draft['reply_text'],
                'quote': quote,
                'reason': draft.get('reason') or 'Requesting itemized Q355B USD/ton + tonnage breakdown',
                'mode': 'breakdown_followup',
            }
        return {
            'action': 'needs_human',
            'reply_text': '',
            'quote': quote,
            'reason': draft.get('reason') or 'Escalated breakdown follow-up',
            'mode': 'breakdown_followup',
        }

    if not use_llm:
        return {'action': 'needs_human', 'reply_text': '', 'quote': quote, 'reason': 'LLM disabled', 'mode': 'qa'}

    draft = warehouse_llm.draft_supplier_reply(
        comp,
        convo_messages,
        approved_rules,
        mode='qa',
        backend=backend,
    )
    if draft.get('should_reply') and draft.get('reply_text'):
        return {
            'action': 'reply',
            'reply_text': draft['reply_text'],
            'quote': quote,
            'reason': draft.get('reason') or 'Spec/drawing clarification reply',
            'mode': 'qa',
        }
    return {
        'action': 'needs_human',
        'reply_text': '',
        'quote': quote,
        'reason': draft.get('reason') or 'Escalated to human review',
        'mode': 'qa',
    }


JS_INBOX_LIST = r'''(() => {
  const out = [];
  let nodes = Array.from(document.querySelectorAll('.contact-item-container'));
  if (!nodes.length) {
    nodes = Array.from(document.querySelectorAll('[class*="session-item"], [role="listitem"]'));
  }
  for (let i = 0; i < nodes.length && out.length < 30; i++) {
    const n = nodes[i];
    const txt = (n.innerText || '').trim();
    if (!txt || txt.length < 3) continue;
    const lines = txt.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    const nameEl = n.querySelector('.name, [class*="contact-name"]');
    const dataName = (n.getAttribute('data-name') || (nameEl ? nameEl.innerText : '') || lines.find(l => l.length > 1) || '').trim();
    const companyLine = lines.find(l => /\b(co\.?\s*,?\s*ltd|limited|steel|structure|engineering|building|group|technology|industrial)\b/i.test(l) && l !== dataName) || '';
    out.push({
      idx: i,
      cid: n.getAttribute('data-cid') || '',
      unread: parseInt(n.getAttribute('data-unread-count') || '0', 10) || 0,
      data_name: dataName,
      company_line: companyLine,
      lines,
      preview: lines.slice(1).join(' ').slice(0, 300),
    });
  }
  const captcha = /drag the slider|captcha|verify/i.test((document.body ? document.body.innerText : '').slice(0, 600));
  return {captcha, url: location.href, items: out};
})()'''

JS_READ_ACTIVE_THREAD = r'''(() => {
  const headerEl = document.querySelector(
    '.content-header .contact-name-with-time, .content-header, [class*="contact-info-content"], [class*="chat-header"], [class*="session-header"], .im-header'
  );
  const headerText = headerEl ? (headerEl.innerText || '').trim() : '';
  const rawBubbles = Array.from(document.querySelectorAll('.message-item-wrapper, [class*="message-item"], [class*="msg-item"], [class*="chat-item"]'));
  // Keep real left/right chat messages (skip system notice banners) and sort visually top -> bottom
  // because Alibaba Messenger renders message containers in flex column-reverse DOM order.
  const ranked = rawBubbles
    .map(b => {
      const cls = (b.className || '').toString().toLowerCase();
      const isRight = cls.includes('item-right') || cls.includes('self') || cls.includes('mine') || cls.includes('outgoing');
      const isLeft = cls.includes('item-left') || cls.includes('other') || cls.includes('incoming');
      const rect = b.getBoundingClientRect();
      return {el: b, cls, isRight, isLeft, top: rect ? rect.top : 0, height: rect ? rect.height : 0};
    })
    .filter(x => (x.isRight || x.isLeft) && x.height > 0);
  ranked.sort((a, b) => a.top - b.top);

  const recent = [];
  const attachments = [];
  for (const item of ranked.slice(-12)) {
    const b = item.el;
    const isSelf = item.isRight;
    const txt = (b.innerText || '').trim();
    if (!isSelf) {
      for (const a of Array.from(b.querySelectorAll('a[href], [class*="file"], [class*="attach"]'))) {
        const href = a.getAttribute('href') || '';
        const name = (a.innerText || a.getAttribute('title') || href).trim();
        const aCls = (a.className || '').toString().toLowerCase();
        const low = (href + ' ' + name).toLowerCase();
        const isFileCard = aCls.includes('file') || aCls.includes('attach');
        if (/\.(pdf|xlsx?|csv|docx?|dwg|dxf)\b/.test(low) || (isFileCard && name.length >= 3)) {
          attachments.push({name: name.slice(0, 120), url: href.slice(0, 300), type: 'file'});
        }
      }
    }
    if (txt) {
      recent.push({role: isSelf ? 'buyer' : 'supplier', text: txt.slice(0, 1500)});
    }
  }
  const lastMsg = recent.length ? recent[recent.length - 1] : null;
  const lastSupplier = [...recent].reverse().find(m => m.role === 'supplier');
  return {
    header: headerText.slice(0, 300),
    messages: recent,
    last_sender_is_buyer: !!(lastMsg && lastMsg.role === 'buyer'),
    inbound_text: lastSupplier ? lastSupplier.text : '',
    attachments,
  };
})()'''


async def _send_messenger_composer(
    cdp: CDPSession,
    reply_text: str,
    *,
    live_send: bool,
    drawing_paths: list[Path] | None = None,
) -> dict:
    ok, err = warehouse_safety.validate_outbound_reply(reply_text)
    if not ok:
        return {'ok': False, 'reason': f'Blocked by outbound validator: {err}'}
    attached_names: list[str] = []
    for att in drawing_paths or []:
        uploaded = await cdp.upload_file('input[type="file"]', att)
        if not uploaded:
            return {'ok': False, 'reason': f'Messenger file input not found for {att.name}'}
        await asyncio.sleep(2.5)
        attached_names.append(att.name)
    fill_js = rf'''(() => {{
      const el = document.querySelector('textarea.send-textarea')
        || document.querySelector('textarea')
        || document.querySelector('[contenteditable="true"]');
      if (!el) return {{ok: false, reason: 'composer input not found'}};
      const msg = {json.dumps(reply_text)};
      el.focus();
      if (el.tagName === 'TEXTAREA') {{
        const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
        setter.call(el, msg);
        el.dispatchEvent(new Event('input', {{bubbles: true}}));
        el.dispatchEvent(new Event('change', {{bubbles: true}}));
      }} else {{
        el.innerText = msg;
        el.dispatchEvent(new InputEvent('input', {{bubbles: true, data: msg}}));
      }}
      if (!{json.dumps(live_send)}) return {{ok: true, dry_run: true}};
      const btn = document.querySelector('button.send-tool-button')
        || Array.from(document.querySelectorAll('.send-btn-bar button, button, input[type="submit"]')).find(
             b => /^send$/i.test((b.innerText || b.value || '').trim()) && !b.disabled
           );
      if (!btn) return {{ok: false, reason: 'send button not found'}};
      btn.click();
      return {{ok: true, sent: true}};
    }})()'''
    res = await cdp.eval_js(fill_js)
    if isinstance(res, dict) and attached_names:
        res['attached'] = attached_names
    return res


async def run_inbox(args) -> dict:
    csv_path = Path(args.csv)
    rows = load_csv(csv_path)
    state = warehouse_state.load_state()
    today = datetime.date.today().isoformat()
    approved_rules = warehouse_safety.load_approved_rules()
    backend = getattr(args, 'backend', 'qwen')
    live_send = bool(getattr(args, 'send', False))
    max_replies = int(getattr(args, 'max_replies', 6))

    if live_send:
        paused, pause_why = warehouse_safety.is_automation_paused(BASE_DIR, state)
        if paused and not getattr(args, 'ignore_pause', False):
            print(f'[Inbox] Skipped live watch — automation paused ({pause_why}).')
            return {'status': 'paused', 'replies_sent': 0, 'quotes_updated': 0}

    with warehouse_lock.cdp_lock('inbox', wait_seconds=30) as acquired:
        if not acquired:
            owner = warehouse_lock.current_lock_owner()
            print(f'[Inbox] Chrome CDP :9225 busy ({owner}); skipping.')
            return {'status': 'locked', 'replies_sent': 0, 'quotes_updated': 0}

        state = warehouse_state.load_state()
        tab = ensure_chrome_online(args.port, profile_dir=resolve_profile_dir(getattr(args, 'profile_dir', None)))
        replies_sent = 0
        quotes_updated = 0
        scanned = 0

        async with CDPSession(tab['webSocketDebuggerUrl']) as cdp:
            await cdp.goto(MESSENGER_URL, wait_s=5.0)
            cur_url = await cdp.eval_js('location.href')
            gate = _handle_url_gate(state, str(cur_url or ''), login_reason='alibaba_login_messenger', context='Alibaba Message Center')
            if gate:
                return {'status': gate, 'replies_sent': 0, 'quotes_updated': 0}

            listing = await cdp.eval_js(JS_INBOX_LIST)
            if listing.get('captcha'):
                warehouse_state.set_cooldown(state, minutes=60, reason='alibaba_captcha_messenger')
                warehouse_state.save_state(state)
                print('[Inbox] STOP: CAPTCHA detected in Alibaba Message Center.')
                return {'status': 'captcha', 'replies_sent': 0, 'quotes_updated': 0}

            items = listing.get('items') or []
            items.sort(key=lambda it: (0 if int(it.get('unread') or 0) > 0 else 1, it.get('idx', 0)))
            limit = int(getattr(args, 'limit', 15))
            print(f'[Inbox] Found {len(items)} conversation(s); scanning up to {limit} (live_send={live_send})...')

            for item in items[:limit]:
                idx_dom = int(item.get('idx', 0))
                cid = str(item.get('cid') or f'dom-{idx_dom}')
                await cdp.eval_js(
                    f'''(() => {{
                      let nodes = Array.from(document.querySelectorAll('.contact-item-container'));
                      if (!nodes.length) nodes = Array.from(document.querySelectorAll('[class*="session-item"], [role="listitem"]'));
                      if (nodes[{idx_dom}]) nodes[{idx_dom}].click();
                    }})()'''
                )
                await asyncio.sleep(2.0)
                thread_data = await cdp.eval_js(JS_READ_ACTIVE_THREAD)
                scanned += 1
                header = (thread_data.get('header') or '').strip()
                expected_sender = (item.get('data_name') or '').strip()
                if header and expected_sender and len(expected_sender) >= 3:
                    first_tok = expected_sender.split()[0].lower()
                    if first_tok not in header.lower():
                        await asyncio.sleep(1.5)
                        thread_data = await cdp.eval_js(JS_READ_ACTIVE_THREAD)
                        header = (thread_data.get('header') or '').strip()
                        if header and first_tok not in header.lower():
                            print(f'  [SKIP] Thread pane did not switch to {expected_sender!r} (header={header[:40]!r}).')
                            continue
                inbound = (thread_data.get('inbound_text') or '').strip()
                company_hint = (item.get('company_line') or '').strip()
                thread_obj = {
                    'cid': cid,
                    'company': company_hint or header or expected_sender,
                    'sender': expected_sender,
                    'inbound_text': inbound,
                    'messages': thread_data.get('messages') or [],
                    'last_sender_is_buyer': bool(thread_data.get('last_sender_is_buyer')),
                    'attachments': thread_data.get('attachments') or [],
                }

                row_idx, row, match_why = match_thread_to_row(thread_obj, rows, state)
                if row_idx is None or row is None:
                    print(f'  [SKIP] {thread_obj["sender"][:40]} -> {match_why}')
                    if 'unmatched' in match_why.lower() and int(item.get('unread') or 0) > 0:
                        warehouse_state.flag_needs_human(
                            state,
                            {'date': today, 'cid': cid, 'sender': thread_obj['sender'], 'reason': match_why},
                        )
                    continue

                if cid and not cid.startswith('dom-'):
                    state.setdefault('cid_to_company', {})[cid] = row['Company_Name']
                hash_key = cid if (cid and not cid.startswith('dom-')) else f'name:{row["Company_Name"].lower()}'
                h = hashlib.sha256(f'{inbound}|{len(thread_obj["attachments"])}'.encode('utf-8')).hexdigest()[:16]
                if state.get('last_hash', {}).get(hash_key) == h:
                    continue

                decision = decide_thread_action(
                    row,
                    thread_obj,
                    state,
                    today=today,
                    approved_rules=approved_rules,
                    use_llm=not getattr(args, 'no_llm', False),
                    backend=backend,
                )

                if decision.get('quote'):
                    updated_row, changed = merge_quote_into_row(row, decision['quote'])
                    if changed:
                        rows[row_idx] = updated_row
                        save_csv(csv_path, rows)
                        quotes_updated += 1
                        print(f'  [QUOTE] Updated CSV for {row["Company_Name"]}: {decision["quote"]}')

                if inbound:
                    warehouse_state.append_transcript(
                        state,
                        {
                            'id': f'{today}-{hash_key[:12]}-{h[:6]}',
                            'date': today,
                            'company': row['Company_Name'],
                            'inbound': inbound[:1200],
                            'action': decision['action'],
                            'reply_text': decision.get('reply_text', ''),
                        },
                    )

                send_ok = False
                if decision['action'] == 'needs_human':
                    if decision.get('mode') == 'attachment':
                        note = str(rows[row_idx].get('Notes') or '')
                        if 'Attachment Received (Review)' not in note:
                            rows[row_idx]['Notes'] = (note + '; ' if note else '') + 'Attachment Received (Review)'
                            save_csv(csv_path, rows)
                    warehouse_state.flag_needs_human(
                        state,
                        {
                            'date': today,
                            'cid': cid,
                            'company': row['Company_Name'],
                            'reason': decision['reason'],
                            'snippet': inbound[:240],
                        },
                    )
                    print(f'  [NEEDS_HUMAN] {row["Company_Name"]}: {decision["reason"]}')
                elif decision['action'] == 'reply':
                    if replies_sent >= max_replies:
                        print(f'  [CAP] Reached max replies per cycle ({max_replies}); deferring {row["Company_Name"]}.')
                        continue
                    res = await _send_messenger_composer(cdp, decision['reply_text'], live_send=live_send)
                    print(f'  [REPLY live={live_send}] {row["Company_Name"]}: {res}')
                    send_ok = bool(res.get('ok'))
                    if live_send and send_ok:
                        replies_sent += 1
                        warehouse_state.record_reply_sent(state, cid, today)
                        warehouse_state.clear_needs_human(state, cid)
                        if decision.get('mode') == 'breakdown_followup':
                            state.setdefault('breakdown_followup_sent', {})[cid] = True
                        await asyncio.sleep(4.0)

                if _should_commit_thread_hash(decision['action'], live_send=live_send, send_ok=send_ok):
                    state.setdefault('last_hash', {})[hash_key] = h
                warehouse_state.save_state(state)

        warehouse_state.save_state(state)
        print(f'[Inbox] Done. Scanned={scanned}, QuotesUpdated={quotes_updated}, RepliesSent={replies_sent}.')
        return {'status': 'ok', 'scanned': scanned, 'quotes_updated': quotes_updated, 'replies_sent': replies_sent}


async def run_reply(args) -> dict:
    msg = (args.message or '').strip()
    ok, err = warehouse_safety.validate_outbound_reply(msg)
    if not ok:
        print(f'[Reply] BLOCKED by outbound validator: {err}', file=sys.stderr)
        sys.exit(1)

    state = warehouse_state.load_state()
    if args.send:
        paused, pause_why = warehouse_safety.is_automation_paused(BASE_DIR, state)
        if paused and not getattr(args, 'ignore_pause', False):
            print(f'[Reply] Skipped live send — automation paused ({pause_why}).')
            return {'status': 'paused'}

    if warehouse_safety.is_benchmark_company(args.company or ''):
        print('[Reply] BLOCKED: Benchmark company (Sherry/Lanying/Tianying) may never be auto-replied.', file=sys.stderr)
        sys.exit(1)

    with warehouse_lock.cdp_lock('reply', wait_seconds=30) as acquired:
        if not acquired:
            print('[Reply] Chrome CDP :9225 busy; skipping.')
            return {'status': 'locked'}
        state = warehouse_state.load_state()
        tab = ensure_chrome_online(args.port, profile_dir=resolve_profile_dir(getattr(args, 'profile_dir', None)))
        async with CDPSession(tab['webSocketDebuggerUrl']) as cdp:
            await cdp.goto(MESSENGER_URL, wait_s=5.0)
            cur_url = await cdp.eval_js('location.href')
            gate = _handle_url_gate(state, str(cur_url or ''), login_reason='alibaba_login_reply', context='Alibaba Message Center')
            if gate:
                return {'status': gate}
            listing = await cdp.eval_js(JS_INBOX_LIST)
            if listing.get('captcha'):
                warehouse_state.set_cooldown(state, minutes=60, reason='alibaba_captcha_reply')
                warehouse_state.save_state(state)
                print('[Reply] STOP: CAPTCHA detected in Alibaba Message Center.')
                return {'status': 'captcha'}
            target_idx = None
            matched_blob = ''
            cid_arg = str(getattr(args, 'cid', '') or '').strip()
            cid_map = state.get('cid_to_company') or {}
            for it in listing.get('items') or []:
                it_cid = str(it.get('cid') or '')
                mapped_co = str(cid_map.get(it_cid) or '')
                blob = f'{it_cid} {it.get("data_name", "")} {it.get("company_line", "")} {mapped_co} {" ".join(it.get("lines") or [])}'
                if cid_arg and it_cid == cid_arg:
                    target_idx = int(it['idx'])
                    matched_blob = blob
                    break
                if args.company and args.company.lower() in blob.lower():
                    target_idx = int(it['idx'])
                    matched_blob = blob
                    break
            if target_idx is None:
                print(f'[Reply] Conversation not found for company={args.company!r} cid={cid_arg!r}.')
                return {'status': 'not_found'}
            if warehouse_safety.is_benchmark_company(matched_blob):
                print('[Reply] BLOCKED: Matched conversation is Benchmark company (Sherry/Lanying/Tianying).', file=sys.stderr)
                sys.exit(1)
            await cdp.eval_js(
                f'''(() => {{
                  let nodes = Array.from(document.querySelectorAll('.contact-item-container'));
                  if (!nodes.length) nodes = Array.from(document.querySelectorAll('[class*="session-item"], [role="listitem"]'));
                  if (nodes[{target_idx}]) nodes[{target_idx}].click();
                }})()'''
            )
            await asyncio.sleep(2.0)
            raw_drawings = list(getattr(args, 'drawing', None) or [])
            drawing_paths = resolve_drawing_attachments(raw_drawings) if raw_drawings else []
            res = await _send_messenger_composer(cdp, msg, live_send=bool(args.send), drawing_paths=drawing_paths)
            print(f'[Reply live={bool(args.send)}] Result: {res}')
            return res


async def run_auto(args) -> dict:
    """One-step workflow: search Alibaba verified warehouse suppliers -> message them with local drawing."""
    print(f'=== Auto Sourcing + Drawing RFQ: query={args.query!r} ===')
    added_rows, stop_reason = await run_search(args)
    if stop_reason in ('login_required', 'captcha', 'paused', 'locked'):
        print(f'[Auto] Stopped during search ({stop_reason}); skipping RFQ step.')
        return {'status': stop_reason, 'added': len(added_rows)}

    new_urls = {r['Profile_URL'] for r in added_rows if r.get('Profile_URL') and (r.get('Outreach_Status') or '').lower() == 'pending'}
    if not new_urls and not getattr(args, 'fallback_existing', False):
        print('[Auto] No newly added Pending suppliers to message. Pass --fallback-existing to message existing Pending rows instead.')
        return {'status': 'no_new_suppliers', 'added': len(added_rows)}

    await run_rfq(
        args,
        preferred_urls=new_urls if new_urls else None,
        only_preferred=bool(new_urls) and not getattr(args, 'fallback_existing', False),
    )
    return {'status': 'ok', 'added': len(added_rows), 'targeted_new': len(new_urls)}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description='Alibaba Steel Warehouse Sourcing & RFQ Automation Agent')
    p.add_argument('--port', type=int, default=DEFAULT_PORT, help=f'Chrome CDP port (default: {DEFAULT_PORT})')
    p.add_argument('--csv', default=str(DEFAULT_CSV), help='Path to suppliers_shortlist.csv')
    p.add_argument('--profile-dir', default='', help='Override Chrome profile directory (or set ALIBABA_CHROME_PROFILE)')
    sub = p.add_subparsers(dest='command', required=True)

    p_launch = sub.add_parser('launch', help='Launch dedicated Chrome profile for Alibaba login')
    p_launch.add_argument('--profile-dir', default=argparse.SUPPRESS)

    sub.add_parser('status', help='Check Chrome CDP status and shortlist summary')
    sub.add_parser('check-login', help='Verify dedicated Chrome :9225 is logged into Alibaba')

    p_search = sub.add_parser('search', help='Search Alibaba verified suppliers and append to CSV')
    p_search.add_argument('--query', default='steel structure warehouse')
    p_search.add_argument('--pages', type=int, default=1)
    p_search.add_argument('--max-profiles', type=int, default=10)
    p_search.add_argument('--verified-only', action='store_true', default=True)
    p_search.add_argument('--tier', default='Tier 2')
    p_search.add_argument('--no-qualify', dest='qualify', action='store_false', default=True)
    p_search.add_argument('--no-llm', action='store_true', help='Skip LLM qualification (use heuristic screen only)')
    p_search.add_argument('--backend', choices=('qwen', 'agy'), default='qwen')
    p_search.add_argument('--ignore-pause', action='store_true')

    p_rfq = sub.add_parser('rfq', help='Draft or send RFQ messages to Pending suppliers')
    p_rfq.add_argument('--tier', default='', help='Filter by tier, e.g. "Tier 1"')
    p_rfq.add_argument('--company', default='', help='Substring filter on company name')
    p_rfq.add_argument('--limit', type=int, default=5, help='Max suppliers to process (default: 5)')
    p_rfq.add_argument('--template', default=str(DEFAULT_TEMPLATE))
    p_rfq.add_argument('--message', default='', help='Inline RFQ message text (overrides --template)')
    p_rfq.add_argument('--message-file', default='', help='Path to custom RFQ message text file')
    p_rfq.add_argument('--drawing', action='append', default=[], help='Local warehouse drawing image/CAD file(s) to attach (default: assets/warehouse_drawing.png)')
    p_rfq.add_argument('--attachment', action='append', default=[], help='Alias for --drawing (strictly blocks quotation/benchmark files)')
    p_rfq.add_argument('--no-attachments', action='store_true', help='Send RFQ without any file attachments')
    p_rfq.add_argument('--delay', type=float, default=30.0, help='Seconds between sends')
    p_rfq.add_argument('--no-personalize', dest='personalize', action='store_false', default=True, help='Use static rfq_template.txt instead of per-supplier Qwen customization')
    p_rfq.add_argument('--no-llm', action='store_true', help='Use rotated deterministic fallback templates instead of LLM API')
    p_rfq.add_argument('--backend', choices=('qwen', 'agy'), default='qwen')
    p_rfq.add_argument('--also-broadcast-rfq', action='store_true', help='Keep Alibaba 24h auto-RFQ broadcast checkbox checked')
    p_rfq.add_argument('--include-non-pending', action='store_true')
    p_rfq.add_argument('--send', action='store_true', help='Actually click Send inquiry now (default is dry-run)')
    p_rfq.add_argument('--yes', action='store_true', help='Skip interactive SEND confirmation')
    p_rfq.add_argument('--ignore-pause', action='store_true')

    p_auto = sub.add_parser('auto', help='One-step: search Alibaba verified factories + message them with local drawing')
    p_auto.add_argument('--query', default='steel structure warehouse', help='Alibaba search keyword')
    p_auto.add_argument('--pages', type=int, default=1, help='Search result pages to scan')
    p_auto.add_argument('--max-profiles', type=int, default=5, help='Max new supplier profiles to scrape')
    p_auto.add_argument('--verified-only', action='store_true', default=True)
    p_auto.add_argument('--tier', default='Tier 2', help='Tier tag for newly discovered suppliers')
    p_auto.add_argument('--no-qualify', dest='qualify', action='store_false', default=True)
    p_auto.add_argument('--no-llm', action='store_true', help='Skip LLM qualification during search')
    p_auto.add_argument('--backend', choices=('qwen', 'agy'), default='qwen')
    p_auto.add_argument('--limit', type=int, default=5, help='Max suppliers to message (default: 5)')
    p_auto.add_argument('--template', default=str(DEFAULT_TEMPLATE))
    p_auto.add_argument('--message', default='', help='Inline RFQ message text (overrides --template)')
    p_auto.add_argument('--message-file', default='', help='Path to custom RFQ message text file')
    p_auto.add_argument('--drawing', action='append', default=[], help='Local warehouse drawing image/CAD file(s) to attach (default: assets/warehouse_drawing.png)')
    p_auto.add_argument('--attachment', action='append', default=[], help='Alias for --drawing')
    p_auto.add_argument('--no-attachments', action='store_true')
    p_auto.add_argument('--delay', type=float, default=30.0, help='Seconds between sends')
    p_auto.add_argument('--no-personalize', dest='personalize', action='store_false', default=True, help='Use static rfq_template.txt instead of per-supplier Qwen customization')
    p_auto.add_argument('--also-broadcast-rfq', action='store_true')
    p_auto.add_argument('--fallback-existing', action='store_true', help='Also include existing Pending rows if search finds fewer new suppliers')
    p_auto.add_argument('--send', action='store_true', help='Actually click Send inquiry now (default is dry-run)')
    p_auto.add_argument('--yes', action='store_true', help='Skip interactive SEND confirmation')
    p_auto.add_argument('--ignore-pause', action='store_true')

    p_inbox = sub.add_parser('inbox', help='Watch Alibaba Message Center, extract text quotes, and draft/send Q&A replies')
    p_inbox.add_argument('--limit', type=int, default=15, help='Max threads to scan')
    p_inbox.add_argument('--max-replies', type=int, default=6, help='Max auto-replies per cycle')
    p_inbox.add_argument('--backend', choices=('qwen', 'agy'), default='qwen')
    p_inbox.add_argument('--no-llm', action='store_true')
    p_inbox.add_argument('--send', action='store_true', help='Actually send validated replies (default is dry-run)')
    p_inbox.add_argument('--ignore-pause', action='store_true')

    p_reply = sub.add_parser('reply', help='Draft or send a validated follow-up message in Alibaba Message Center')
    p_reply.add_argument('--company', default='', help='Substring match on company/contact name')
    p_reply.add_argument('--cid', default='', help='Exact Alibaba data-cid')
    p_reply.add_argument('--message', required=True, help='Message text to send')
    p_reply.add_argument('--drawing', action='append', default=[], help='Optional local warehouse drawing file to attach in chat')
    p_reply.add_argument('--send', action='store_true', help='Actually click Send (default is dry-run)')
    p_reply.add_argument('--ignore-pause', action='store_true')
    return p


def main():
    args = build_parser().parse_args()
    if args.command == 'launch':
        cmd_launch(args)
    elif args.command == 'status':
        cmd_status(args)
    elif args.command == 'check-login':
        raise SystemExit(asyncio.run(run_check_login(args)))
    elif args.command == 'search':
        asyncio.run(run_search(args))
    elif args.command == 'rfq':
        asyncio.run(run_rfq(args))
    elif args.command == 'auto':
        asyncio.run(run_auto(args))
    elif args.command == 'inbox':
        asyncio.run(run_inbox(args))
    elif args.command == 'reply':
        asyncio.run(run_reply(args))


if __name__ == '__main__':
    main()
