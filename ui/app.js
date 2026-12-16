(() => {
  'use strict';

  let latestState = null;
  let activeView = 'dispatch';
  let activeFilter = 'all';
  let activeLogFilter = 'ALL';
  let searchQuery = '';
  let specsHydrated = false;
  let accountSwitchPending = false;

  const $ = (id) => document.getElementById(id);

  function initTheme() {
    const saved = localStorage.getItem('warehouse_ui_theme') || 'light';
    document.documentElement.setAttribute('data-theme', saved);
    $('btn-theme').addEventListener('click', () => {
      const cur = document.documentElement.getAttribute('data-theme') || 'light';
      const next = cur === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      localStorage.setItem('warehouse_ui_theme', next);
    });
  }

  function showToast(message, isError = false) {
    const region = $('toast-region');
    const el = document.createElement('div');
    el.className = 'toast' + (isError ? ' error' : '');
    el.textContent = message;
    region.appendChild(el);
    setTimeout(() => el.remove(), 4500);
  }

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function formatManilaTime(dateObj) {
    return new Intl.DateTimeFormat('en-PH', {
      timeZone: 'Asia/Manila',
      hour: 'numeric',
      minute: '2-digit',
      hour12: true,
    }).format(dateObj);
  }

  function formatManilaClock(dateObj) {
    return new Intl.DateTimeFormat('en-PH', {
      timeZone: 'Asia/Manila',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: true,
    }).format(dateObj);
  }

  function formatCountdown(isoString) {
    if (!isoString) return 'Not scheduled';
    const targetMs = Date.parse(isoString);
    if (Number.isNaN(targetMs)) return '—';
    const diffSec = Math.floor((targetMs - Date.now()) / 1000);
    if (diffSec <= 0) return 'Due now';
    const hrs = Math.floor(diffSec / 3600);
    const mins = Math.floor((diffSec % 3600) / 60);
    const secs = diffSec % 60;
    if (hrs > 0) return `in ${hrs}h ${String(mins).padStart(2, '0')}m`;
    if (mins > 0) return `in ${mins}m ${String(secs).padStart(2, '0')}s`;
    return `in ${secs}s`;
  }

  function formatRelativePast(isoString) {
    if (!isoString) return 'Never ran';
    const ms = Date.parse(isoString);
    if (Number.isNaN(ms)) return isoString;
    const diffMin = Math.floor((Date.now() - ms) / 60000);
    if (diffMin < 1) return 'Just now';
    if (diffMin < 60) return `${diffMin}m ago`;
    const hrs = Math.floor(diffMin / 60);
    if (hrs < 24) return `${hrs}h ${diffMin % 60}m ago`;
    return new Date(ms).toLocaleDateString();
  }

  function formatUsd(val, decimals = 0) {
    if (val === null || val === undefined || val === '') return '—';
    const n = Number(val);
    if (Number.isNaN(n)) return escapeHtml(val);
    return '$' + n.toLocaleString('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  }

  function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const res = String(reader.result || '');
        const comma = res.indexOf(',');
        resolve(comma >= 0 ? res.slice(comma + 1) : res);
      };
      reader.onerror = () => reject(new Error('Failed to read file'));
      reader.readAsDataURL(file);
    });
  }

  function initTimeline() {
    const startH = 9;
    const endH = 20;
    const spanMin = (endH - startH) * 60;
    const pct = (h, m = 0) => (((h - startH) * 60 + m) / spanMin) * 100;

    const ticks = $('timeline-ticks');
    const frag = document.createDocumentFragment();
    for (let h = 9; h <= 19; h++) {
      const el = document.createElement('span');
      el.className = 't-tick autopilot';
      el.style.left = `${pct(h, 0)}%`;
      el.title = `Autopilot Dispatch · ${h}:00`;
      frag.appendChild(el);
    }
    for (let h = 9; h <= 20; h++) {
      for (const m of [0, 20, 40]) {
        if (h === 20 && m > 0) continue;
        const el = document.createElement('span');
        el.className = 't-tick inbox';
        el.style.left = `${pct(h, m)}%`;
        el.title = `Inbox Watch · ${h}:${String(m).padStart(2, '0')}`;
        frag.appendChild(el);
      }
    }
    for (const [h, m, label] of [[18, 30, 'Harness² Optimizer · 18:30'], [19, 0, 'Hermes Daily Digest · 19:00']]) {
      const el = document.createElement('span');
      el.className = 't-tick learn';
      el.style.left = `${pct(h, m)}%`;
      el.title = label;
      frag.appendChild(el);
    }
    ticks.innerHTML = '';
    ticks.appendChild(frag);
    $('timeline-axis').innerHTML = ['09:00', '11:00', '13:00', '15:00', '17:00', '19:00', '20:00']
      .map((t) => `<span>${t}</span>`)
      .join('');
  }

  function updateClockAndNeedle() {
    const now = new Date();
    $('manila-clock').textContent = formatManilaClock(now);

    const parts = new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Asia/Manila',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).formatToParts(now);
    const h = Number(parts.find((p) => p.type === 'hour')?.value || 0);
    const m = Number(parts.find((p) => p.type === 'minute')?.value || 0);
    const totalMin = h * 60 + m;
    const startMin = 9 * 60;
    const endMin = 20 * 60;
    const needle = $('timeline-needle');
    if (totalMin < startMin || totalMin > endMin) {
      needle.style.left = totalMin < startMin ? '0%' : '100%';
      needle.style.opacity = '0.35';
    } else {
      needle.style.left = `${((totalMin - startMin) / (endMin - startMin)) * 100}%`;
      needle.style.opacity = '1';
    }

    document.querySelectorAll('[data-next-iso]').forEach((el) => {
      el.textContent = formatCountdown(el.getAttribute('data-next-iso'));
    });
  }

  function setPill(id, stateClass, text) {
    const el = $(id);
    if (!el) return;
    el.classList.remove('ok', 'warn', 'danger');
    if (stateClass) el.classList.add(stateClass);
    const val = el.querySelector('.pill-value');
    if (val) val.textContent = text;
  }

  function renderHeaderAndAlert(state) {
    const { chrome, schedule, proxy, quota, pause, specs, telegram } = state;

    if (specs) {
      $('brand-scope').textContent = `${specs.width_m}m × ${specs.length_m}m Steel Sourcing · ${specs.destination_country}`;
    }

    if (!chrome.online) setPill('pill-chrome', 'danger', 'Offline');
    else if (chrome.restricted) setPill('pill-chrome', 'danger', 'Restricted');
    else if (chrome.login_required) setPill('pill-chrome', 'warn', 'Login Needed');
    else setPill('pill-chrome', 'ok', 'Online');

    if (schedule.ticker_alive) {
      setPill('pill-hermes', 'ok', schedule.scheduler_kind === 'built-in' ? 'Built-in' : 'Active');
    } else if (schedule.jobs_file_found) {
      setPill('pill-hermes', 'warn', 'Stale');
    } else {
      setPill('pill-hermes', 'danger', 'Not Found');
    }

    if (proxy.mode === 'direct') setPill('pill-network', 'ok', 'Direct PH');
    else if (proxy.mode === 'proxy' && proxy.bridge_online) setPill('pill-network', 'ok', `Proxy :${proxy.bridge_port}`);
    else setPill('pill-network', 'warn', 'Proxy Offline');

    setPill('pill-quota', quota.sent_today >= quota.daily_cap ? 'warn' : 'ok', `${quota.sent_today} / ${quota.daily_cap}`);
    setPill('pill-telegram', telegram?.configured ? 'ok' : '', telegram?.configured ? 'Ready' : 'Off');

    const toggleBtn = $('btn-toggle-pause');
    const toggleLabel = $('label-toggle-pause');
    if (pause.kill_switch) {
      toggleBtn.classList.add('paused');
      toggleLabel.textContent = 'Resume Sends';
    } else {
      toggleBtn.classList.remove('paused');
      toggleLabel.textContent = 'Pause Sends';
    }

    const banner = $('alert-banner');
    const title = $('alert-title');
    const detail = $('alert-detail');
    const actions = $('alert-actions');
    actions.innerHTML = '';
    banner.classList.remove('hidden', 'danger');

    if (pause.is_account_restricted || chrome.restricted) {
      banner.classList.add('danger');
      title.textContent = '24h Account Restriction Lock Active';
      detail.textContent = 'Click Switch Account (Fresh) to log in a clean Google/Alibaba account with zero leftover cookies, or resolve the appeal first.';
      const btnSw = document.createElement('button');
      btnSw.type = 'button';
      btnSw.className = 'btn btn-primary';
      btnSw.textContent = 'Switch Account (Fresh)';
      btnSw.onclick = () => triggerSwitchAccount();
      actions.appendChild(btnSw);

      const btnClr = document.createElement('button');
      btnClr.type = 'button';
      btnClr.className = 'btn btn-danger';
      btnClr.textContent = 'Force Clear Lock…';
      btnClr.onclick = () => confirmAndClearCooldown(true);
      actions.appendChild(btnClr);
    } else if (pause.kill_switch) {
      title.textContent = 'Kill Switch Active (PAUSE_AUTOMATION)';
      detail.textContent = 'All live RFQ sends and auto-replies are paused. Dry-runs and health checks still work.';
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-primary';
      btn.textContent = 'Resume Live Sends';
      btn.onclick = () => postAction('/api/action/resume', {});
      actions.appendChild(btn);
    } else if (chrome.online && chrome.login_required) {
      title.textContent = 'Alibaba Sign-In Required on Chrome :9225';
      detail.textContent = 'Sign in manually inside the dedicated Google Chrome window, then click Verify & Activate or Check Alibaba Login.';
    } else if (pause.cooldown_active) {
      title.textContent = `Cooldown Active — ${pause.cooldown_message}`;
      detail.textContent = 'Waiting for login or CAPTCHA recovery before resuming live sends.';
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-secondary';
      btn.textContent = 'Clear Cooldown';
      btn.onclick = () => postAction('/api/action/clear-cooldown', { force: false });
      actions.appendChild(btn);
    } else {
      banner.classList.add('hidden');
    }

    $('activate-bar').classList.toggle('hidden', !(accountSwitchPending || (chrome.online && chrome.login_required)));
  }

  function renderSchedule(state) {
    const list = $('schedule-list');
    const jobs = state.schedule.jobs || [];
    const activeJobs = jobs.filter((j) => j.enabled);

    if (activeJobs.length > 0) {
      const soonest = activeJobs[0];
      const when = soonest.next_run_at ? formatManilaTime(new Date(soonest.next_run_at)) : '—';
      $('schedule-summary').textContent = `Next move: ${soonest.label} at ${when} (${activeJobs.length} active jobs)`;
    } else {
      $('schedule-summary').textContent = 'No active scheduled jobs found.';
    }

    if (!jobs.length) {
      list.innerHTML = '<div class="empty-state">No scheduled jobs found yet.</div>';
      return;
    }

    list.innerHTML = jobs
      .map((job) => {
        const paused = !job.enabled;
        const nextIso = job.next_run_at || '';
        const nextClock = !paused && nextIso ? formatManilaTime(new Date(nextIso)) : 'Paused';
        const lastInfo = job.last_run_at
          ? `Last run ${formatRelativePast(job.last_run_at)} · ${job.last_status || 'ok'}`
          : 'No run recorded yet';
        const errHtml = job.last_error
          ? ` · <span class="grade-red">${escapeHtml(String(job.last_error).slice(0, 70))}</span>`
          : '';
        return `
          <div class="sched-row ${paused ? 'is-paused' : ''}">
            <div>
              <div class="sched-name-line">
                <span class="sched-title">${escapeHtml(job.label)}</span>
                <code class="sched-cron mono">${escapeHtml(job.schedule || '—')}</code>
              </div>
              <p class="sched-desc">${escapeHtml(job.description)}</p>
              <div class="sched-meta">${escapeHtml(lastInfo)}${errHtml}</div>
            </div>
            <div class="sched-right">
              <div class="countdown mono ${paused ? 'paused' : ''}" ${!paused && nextIso ? `data-next-iso="${escapeHtml(nextIso)}"` : ''}>
                ${paused ? 'Paused' : escapeHtml(formatCountdown(nextIso))}
              </div>
              <span class="next-clock mono">${escapeHtml(nextClock)}</span>
            </div>
          </div>`;
      })
      .join('');
  }

  function renderControlsAndRunner(state) {
    const nextP = state.pipeline.next_pending;
    $('next-target-hint').textContent = nextP
      ? `Next queued factory: #${nextP.rank} ${nextP.company} (Fit ${nextP.fit_score}/100)`
      : 'No non-duplicate Pending factories left (next cycle will harvest)';

    const fuCount = state.followup?.eligible_count ?? 0;
    $('label-followup').textContent = `72h Follow-Up (${fuCount})`;

    const nowLabel = state.server_time ? formatManilaClock(new Date(state.server_time)) : '—';
    $('last-sync').textContent = `Synced ${nowLabel}`;

    const job = state.manual_job || {};
    const busy = Boolean(job.running);
    document.querySelectorAll('[data-action]').forEach((btn) => {
      const action = btn.getAttribute('data-action');
      let disabled = busy;
      if (action === 'drive-live-1' && (state.pause.live_sends_blocked || state.quota.remaining <= 0 || !nextP)) {
        disabled = true;
      }
      if (action === 'followup-live' && (state.pause.live_sends_blocked || state.quota.remaining <= 0 || fuCount <= 0)) {
        disabled = true;
      }
      if (action === 'inbox-live' && state.pause.live_sends_blocked) {
        disabled = true;
      }
      btn.disabled = disabled;
    });

    const runnerBox = $('job-runner');
    if (job.label || (job.output_lines && job.output_lines.length)) {
      runnerBox.classList.remove('hidden');
      $('job-runner-title').textContent = job.running ? `Running: ${job.label}` : `Last action: ${job.label}`;
      $('job-runner-status').textContent = job.running
        ? `Started ${job.started_at}`
        : `Exit ${job.exit_code} · ${job.finished_at}`;
      const out = $('job-runner-output');
      out.textContent = (job.output_lines || []).join('\n');
      out.scrollTop = out.scrollHeight;
    } else {
      runnerBox.classList.add('hidden');
    }
  }

  function renderAttention(state) {
    const nh = state.attention.needs_human || [];
    const rules = state.attention.playbook_pending_rules || [];
    const total = nh.length + rules.length;
    const badge = $('attention-badge');
    badge.textContent = String(total);
    badge.classList.toggle('has-items', total > 0);

    const body = $('attention-body');
    if (total === 0) {
      body.innerHTML = '<div class="empty-state">All clear — no supplier PDF attachments or pending Harness² rules awaiting review.</div>';
      return;
    }
    const items = [];
    for (const item of nh) {
      const text = typeof item === 'string' ? item : `${item.company || 'Supplier'}: ${item.reason || item.summary || JSON.stringify(item)}`;
      items.push(`<div class="attention-item"><span class="attention-tag">Inbox</span>${escapeHtml(text)}</div>`);
    }
    for (const r of rules) {
      items.push(`<div class="attention-item"><span class="attention-tag">Harness²</span>${escapeHtml(r)}</div>`);
    }
    body.innerHTML = items.join('');
  }

  function renderKPIsAndTable(state) {
    const c = state.pipeline.counts;
    $('kpi-total').textContent = String(c.total);
    $('kpi-quoted').textContent = String(c.quoted);
    $('kpi-sent').textContent = String(c.sent);
    $('kpi-pending').textContent = String(c.pending);
    $('kpi-silent').textContent = String(state.followup?.eligible_count ?? 0);
    $('kpi-skipped').textContent = String(c.skipped);
    $('nav-quoted-count').textContent = String(c.quoted);

    const rows = state.pipeline.rows || [];
    const q = searchQuery.trim().toLowerCase();
    const filtered = rows.filter((r) => {
      if (activeFilter !== 'all' && r.bucket !== activeFilter) return false;
      if (!q) return true;
      return `${r.rank} ${r.company} ${r.tier} ${r.port} ${r.audit} ${r.status} ${r.notes}`.toLowerCase().includes(q);
    });

    const tbody = $('supplier-tbody');
    if (!filtered.length) {
      tbody.innerHTML = '<tr><td colspan="11" class="empty-cell">No suppliers match the current filter.</td></tr>';
      return;
    }

    const dash = (v) => (v ? escapeHtml(v) : '<span class="kpi-muted">—</span>');
    tbody.innerHTML = filtered
      .map((r) => {
        const gradeCls = r.grade === 'green' ? 'grade-green' : r.grade === 'yellow' ? 'grade-yellow' : r.grade === 'red' ? 'grade-red' : '';
        const nameHtml = r.profile_url
          ? `<a class="company-link" href="${escapeHtml(r.profile_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(r.company)}</a>`
          : `<span class="company-link">${escapeHtml(r.company)}</span>`;
        const subBits = [r.audit, r.area_m2 ? `${r.area_m2} m²` : ''].filter(Boolean).join(' · ');
        return `
          <tr>
            <td class="num">${escapeHtml(r.rank)}</td>
            <td>${nameHtml}${subBits ? `<span class="company-sub">${escapeHtml(subBits)}</span>` : ''}</td>
            <td class="num">${escapeHtml(r.fit_score ?? 0)}</td>
            <td>${dash(r.tier)}</td>
            <td>${dash(r.port)}</td>
            <td><span class="status-badge ${escapeHtml(r.bucket)}">${escapeHtml(r.status)}</span></td>
            <td class="mono">${dash(r.date_sent)}</td>
            <td class="num">${dash(r.q355b_usd_t)}</td>
            <td class="num">${dash(r.total_tons)}</td>
            <td class="num ${gradeCls}">${dash(r.all_in_usd_t)}</td>
            <td class="notes-cell">${dash(r.notes)}</td>
          </tr>`;
      })
      .join('');
  }

  function renderScorecard(state) {
    const sel = $('quote-company-select');
    const prevVal = sel.value;
    const candidates = (state.pipeline.rows || []).filter((r) => !r.bucket || r.bucket !== 'benchmark');
    sel.innerHTML = '<option value="">Select supplier…</option>' + candidates
      .map((r) => `<option value="${escapeHtml(r.company)}">#${escapeHtml(r.rank)} · ${escapeHtml(r.company)} (${escapeHtml(r.status)})</option>`)
      .join('');
    if (prevVal) sel.value = prevVal;

    const sp = state.specs || {};
    $('landed-assumptions').textContent = `Assumptions: $${sp.est_ocean_freight_per_40hq_usd ?? 2200}/40'HQ ocean freight + ${sp.est_ph_clearance_pct ?? 12}% est. PH clearance/duty. Min steel flag: ${sp.min_expected_steel_tons ?? 45} T.`;

    const items = state.scorecard || [];
    const tbody = $('scorecard-tbody');
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="12" class="empty-cell">No quotes logged yet. Upload a supplier PDF/Excel quote above or wait for inbox extraction.</td></tr>';
      return;
    }

    tbody.innerHTML = items.map((it) => {
      const vLow = (it.verdict || '').toLowerCase();
      const vCls = it.is_benchmark ? 'benchmark' : vLow === 'strong' ? 'strong' : vLow === 'negotiate' ? 'negotiate' : (vLow.includes('red') || vLow.includes('over')) ? 'redflag' : '';
      const deltaTxt = it.delta_vs_benchmark_t === null || it.delta_vs_benchmark_t === undefined
        ? '—'
        : `${it.delta_vs_benchmark_t >= 0 ? '+' : ''}${formatUsd(it.delta_vs_benchmark_t, 0)}`;
      const flagHtml = it.red_flags && it.red_flags.length
        ? `<span class="grade-red">${escapeHtml(it.red_flags.join('; '))}</span>`
        : escapeHtml(it.notes || '—');
      return `
        <tr>
          <td class="num">${escapeHtml(it.rank)}</td>
          <td><strong>${escapeHtml(it.company)}</strong><span class="company-sub">${escapeHtml(it.port || '—')} · ${escapeHtml(it.audit || '—')}</span></td>
          <td><span class="verdict-badge ${vCls}">${escapeHtml(it.verdict)}</span></td>
          <td class="num">${escapeHtml(it.fit_score)}</td>
          <td class="num">${formatUsd(it.q355b_usd_t, 0)}</td>
          <td class="num">${it.total_tons ?? '—'}</td>
          <td class="num">${formatUsd(it.base_fob_usd, 0)}</td>
          <td class="num">${formatUsd(it.all_in_usd_t, 0)}</td>
          <td class="num">${it.containers_40hq ?? '—'}</td>
          <td class="num">${formatUsd(it.est_landed_ph_usd, 0)}</td>
          <td class="num">${deltaTxt}</td>
          <td class="notes-cell">${flagHtml}</td>
        </tr>`;
    }).join('');
  }

  function renderSettings(state) {
    const sp = state.specs || {};
    $('current-drawing-file').textContent = sp.drawing_file || 'assets/warehouse_drawing.png';
    $('current-profile-dir').textContent = state.profile_dir || '—';
    $('telegram-status-text').textContent = state.telegram?.configured
      ? 'Configured & Active (Bot polling /status, /pause, /resume, /send1, /quotes)'
      : 'Not configured (add TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID in .env)';

    if (!specsHydrated) {
      const form = $('form-specs');
      for (const [k, v] of Object.entries(sp)) {
        const input = form.elements.namedItem(k);
        if (input) input.value = String(v);
      }
      specsHydrated = true;
    }
  }

  function renderLogs(state) {
    const lines = state.logs || [];
    const filtered = lines.filter((line) => {
      if (activeLogFilter === 'ALL') return true;
      if (activeLogFilter === 'ALERTS') return /STOP|ERROR|LOCKED|restricted|CAPTCHA|login_required|paused=True/i.test(line);
      return line.includes(`[${activeLogFilter}]`);
    });
    const box = $('log-box');
    if (!filtered.length) {
      box.innerHTML = '<div class="empty-state">No log lines match this filter yet.</div>';
      return;
    }
    box.innerHTML = filtered.slice(-60).map((line) => {
      let cls = '';
      if (/STOP|ERROR|restricted|CAPTCHA|login_required/i.test(line)) cls = 'alert';
      else if (line.includes('[DRIVE]') || line.includes('[FOLLOWUP]')) cls = 'drive';
      else if (line.includes('[WATCH]')) cls = 'watch';
      else if (line.includes('[WATCHDOG]')) cls = 'muted';
      return `<div class="log-line ${cls}">${escapeHtml(line)}</div>`;
    }).join('');
    box.scrollTop = box.scrollHeight;
  }

  function renderAll(state) {
    latestState = state;
    renderHeaderAndAlert(state);
    renderSchedule(state);
    renderControlsAndRunner(state);
    renderAttention(state);
    renderKPIsAndTable(state);
    renderScorecard(state);
    renderSettings(state);
    renderLogs(state);
    updateClockAndNeedle();
  }

  async function fetchState() {
    try {
      const resp = await fetch('/api/state', { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      renderAll(await resp.json());
    } catch {
      setPill('pill-hermes', 'danger', 'Server Offline');
    }
  }

  async function postAction(url, body) {
    try {
      const resp = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body || {}),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        showToast(data.error || data.message || `Action failed (HTTP ${resp.status})`, true);
      } else {
        showToast(data.message || 'Done.');
      }
      await fetchState();
      return { ok: resp.ok, data };
    } catch (err) {
      showToast(`Request failed: ${err.message}`, true);
      return { ok: false, data: {} };
    }
  }

  function openConfirm(title, bodyText, confirmLabel, onConfirm) {
    const dlg = $('confirm-dialog');
    $('modal-title').textContent = title;
    $('modal-body').textContent = bodyText;
    $('modal-confirm-btn').textContent = confirmLabel;
    dlg.onclose = () => {
      if (dlg.returnValue === 'confirm') onConfirm();
    };
    dlg.showModal();
  }

  function confirmAndClearCooldown(force) {
    openConfirm(
      'Force Clear 24h Account Restriction Lock?',
      'Only force-clear this lock AFTER you have resolved the Alibaba appeal or switched to a clean account in Chrome :9225.',
      'Force Clear Lock',
      () => postAction('/api/action/clear-cooldown', { force })
    );
  }

  function triggerSwitchAccount() {
    openConfirm(
      'Switch to a Fresh Alibaba Account?',
      'This will pause live sends, close the old Chrome :9225 window, create a brand-new blank Chrome profile (zero old cookies), and open login.alibaba.com. Sign in there, then click Verify & Activate.',
      'Open Fresh Chrome :9225',
      async () => {
        const res = await postAction('/api/action/switch-account', {});
        if (res.ok) accountSwitchPending = true;
      }
    );
  }

  async function triggerActivateAccount() {
    showToast('Verifying Alibaba dashboard + Message Center…');
    const res = await postAction('/api/action/activate-account', {});
    if (res.ok) accountSwitchPending = false;
  }

  function switchView(viewName) {
    activeView = viewName;
    ['dispatch', 'scorecard', 'settings'].forEach((v) => {
      $(`view-${v}`).classList.toggle('hidden', v !== viewName);
    });
    $('view-nav').querySelectorAll('.view-tab').forEach((btn) => {
      const on = btn.getAttribute('data-view') === viewName;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', String(on));
    });
  }

  function wireEvents() {
    $('view-nav').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-view]');
      if (btn) switchView(btn.getAttribute('data-view'));
    });

    $('btn-toggle-pause').addEventListener('click', () => {
      if (!latestState) return;
      postAction(latestState.pause.kill_switch ? '/api/action/resume' : '/api/action/pause', {});
    });

    $('btn-switch-account').addEventListener('click', triggerSwitchAccount);
    $('btn-switch-account-2').addEventListener('click', triggerSwitchAccount);
    $('btn-activate-account').addEventListener('click', triggerActivateAccount);
    $('btn-activate-account-2').addEventListener('click', triggerActivateAccount);

    $('btn-test-telegram').addEventListener('click', () => postAction('/api/telegram/test', {}));

    document.querySelectorAll('[data-action]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const action = btn.getAttribute('data-action');
        const needsConfirm = btn.getAttribute('data-confirm') === 'true';
        if (!needsConfirm) {
          postAction('/api/action/run', { action });
          return;
        }
        if (action === 'drive-live-1') {
          const nextP = latestState?.pipeline?.next_pending;
          const targetTxt = nextP ? `#${nextP.rank} ${nextP.company}` : 'the next Pending supplier';
          const rem = latestState?.quota?.remaining ?? 0;
          openConfirm(
            'Send 1 Live RFQ on Alibaba?',
            `This will send 1 real RFQ with the active drawing attached to ${targetTxt} via Chrome :9225 (${rem} sends remaining in today's cap).`,
            'Send Live RFQ',
            () => postAction('/api/action/run', { action })
          );
        } else if (action === 'inbox-live') {
          openConfirm(
            'Run Live Inbox Auto-Reply?',
            'This will scan Alibaba Message Center and send validated Qwen replies to unread supplier questions (Alibaba-only, Sherry benchmark blocked).',
            'Run Live Inbox',
            () => postAction('/api/action/run', { action })
          );
        } else if (action === 'followup-live') {
          const cnt = latestState?.followup?.eligible_count ?? 0;
          openConfirm(
            'Send 72h Follow-Up Nudges?',
            `Send a 1-time polite follow-up message in Alibaba Message Center to up to 3 of ${cnt} silent factories (counts toward today's daily cap).`,
            'Send Follow-Ups',
            () => postAction('/api/action/run', { action })
          );
        }
      });
    });

    $('form-specs').addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const payload = {};
      for (const [k, v] of fd.entries()) payload[k] = v;
      specsHydrated = false;
      await postAction('/api/specs', payload);
    });

    $('form-upload-drawing').addEventListener('submit', async (e) => {
      e.preventDefault();
      const file = $('drawing-file-input').files?.[0];
      if (!file) return;
      const b64 = await fileToBase64(file);
      await postAction('/api/upload/drawing', { filename: file.name, content_base64: b64 });
      $('drawing-file-input').value = '';
    });

    $('form-parse-quote').addEventListener('submit', async (e) => {
      e.preventDefault();
      const company = $('quote-company-select').value;
      const file = $('quote-file-input').files?.[0];
      if (!company || !file) return;
      $('btn-parse-quote').disabled = true;
      try {
        const b64 = await fileToBase64(file);
        const res = await postAction('/api/quote/parse', { company, filename: file.name, content_base64: b64 });
        const box = $('quote-parse-result');
        if (res.ok && res.data.parsed) {
          const p = res.data.parsed;
          box.classList.remove('hidden');
          box.innerHTML = `<strong>Parsed ${escapeHtml(file.name)}</strong> for ${escapeHtml(company)}:<br/>` +
            `<code>${escapeHtml(JSON.stringify(p.fields))}</code>` +
            (p.red_flags?.length ? `<br/><span class="grade-red">Red flags: ${escapeHtml(p.red_flags.join('; '))}</span>` : '<br/><span class="grade-green">No engineering red flags detected.</span>');
        }
      } finally {
        $('btn-parse-quote').disabled = false;
        $('quote-file-input').value = '';
      }
    });

    $('filter-tabs').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-filter]');
      if (!btn) return;
      activeFilter = btn.getAttribute('data-filter');
      $('filter-tabs').querySelectorAll('.tab').forEach((t) => {
        const on = t === btn;
        t.classList.toggle('active', on);
        t.setAttribute('aria-selected', String(on));
      });
      if (latestState) renderKPIsAndTable(latestState);
    });

    $('search-supplier').addEventListener('input', (e) => {
      searchQuery = e.target.value || '';
      if (latestState) renderKPIsAndTable(latestState);
    });

    $('log-filters').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-log]');
      if (!btn) return;
      activeLogFilter = btn.getAttribute('data-log');
      $('log-filters').querySelectorAll('.tab').forEach((t) => {
        const on = t === btn;
        t.classList.toggle('active', on);
        t.setAttribute('aria-selected', String(on));
      });
      if (latestState) renderLogs(latestState);
    });
  }

  initTheme();
  initTimeline();
  wireEvents();
  fetchState();
  setInterval(fetchState, 5000);
  setInterval(updateClockAndNeedle, 1000);
})();
