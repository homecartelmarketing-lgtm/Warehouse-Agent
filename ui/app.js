(() => {
  'use strict';

  let latestState = null;
  let activeFilter = 'all';
  let activeLogFilter = 'ALL';
  let searchQuery = '';

  const $ = (id) => document.getElementById(id);

  // Theme initialization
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
    setTimeout(() => el.remove(), 4200);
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

  // Build static 09:00-20:00 Manila timeline marks once
  function initTimeline() {
    const startH = 9;
    const endH = 20;
    const spanMin = (endH - startH) * 60;
    const pct = (h, m = 0) => (((h - startH) * 60 + m) / spanMin) * 100;

    const ticks = $('timeline-ticks');
    const frag = document.createDocumentFragment();

    // Autopilot: top of every hour 9..19
    for (let h = 9; h <= 19; h++) {
      const el = document.createElement('span');
      el.className = 't-tick autopilot';
      el.style.left = `${pct(h, 0)}%`;
      el.title = `Autopilot Dispatch · ${h}:00`;
      frag.appendChild(el);
    }

    // Inbox Watch: every 20 min 9..20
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

    // Harness2 18:30 & Daily Digest 19:00
    for (const [h, m, label] of [[18, 30, 'Harness² Optimizer · 18:30'], [19, 0, 'Hermes Daily Digest · 19:00']]) {
      const el = document.createElement('span');
      el.className = 't-tick learn';
      el.style.left = `${pct(h, m)}%`;
      el.title = label;
      frag.appendChild(el);
    }

    ticks.innerHTML = '';
    ticks.appendChild(frag);

    const axis = $('timeline-axis');
    axis.innerHTML = ['09:00', '11:00', '13:00', '15:00', '17:00', '19:00', '20:00']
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
      const p = ((totalMin - startMin) / (endMin - startMin)) * 100;
      needle.style.left = `${p}%`;
      needle.style.opacity = '1';
    }

    // Refresh live 1-second countdown labels without re-fetching
    document.querySelectorAll('[data-next-iso]').forEach((el) => {
      el.textContent = formatCountdown(el.getAttribute('data-next-iso'));
    });
  }

  function setPill(id, stateClass, text) {
    const el = $(id);
    el.classList.remove('ok', 'warn', 'danger');
    if (stateClass) el.classList.add(stateClass);
    const val = el.querySelector('.pill-value');
    if (val) val.textContent = text;
  }

  function renderHeaderAndAlert(state) {
    const { chrome, schedule, proxy, quota, pause } = state;

    if (!chrome.online) {
      setPill('pill-chrome', 'danger', 'Offline');
    } else if (chrome.restricted) {
      setPill('pill-chrome', 'danger', 'Restricted');
    } else if (chrome.login_required) {
      setPill('pill-chrome', 'warn', 'Login Needed');
    } else {
      setPill('pill-chrome', 'ok', 'Online');
    }

    if (schedule.ticker_alive) {
      setPill('pill-hermes', 'ok', schedule.scheduler_kind === 'built-in' ? 'Built-in' : 'Active');
    } else if (schedule.jobs_file_found) {
      setPill('pill-hermes', 'warn', 'Stale');
    } else {
      setPill('pill-hermes', 'danger', 'Not Found');
    }

    if (proxy.mode === 'direct') {
      setPill('pill-network', 'ok', 'Direct PH');
    } else if (proxy.mode === 'proxy' && proxy.bridge_online) {
      setPill('pill-network', 'ok', `Proxy :${proxy.bridge_port}`);
    } else {
      setPill('pill-network', 'warn', 'Proxy Offline');
    }

    const qClass = quota.sent_today >= quota.daily_cap ? 'warn' : 'ok';
    setPill('pill-quota', qClass, `${quota.sent_today} / ${quota.daily_cap}`);

    const toggleBtn = $('btn-toggle-pause');
    const toggleLabel = $('label-toggle-pause');
    if (pause.kill_switch) {
      toggleBtn.classList.add('paused');
      toggleLabel.textContent = 'Resume Sends';
    } else {
      toggleBtn.classList.remove('paused');
      toggleLabel.textContent = 'Pause Sends';
    }

    // Alert banner priority: Restriction > Kill Switch > Login > Cooldown
    const banner = $('alert-banner');
    const title = $('alert-title');
    const detail = $('alert-detail');
    const actions = $('alert-actions');
    actions.innerHTML = '';
    banner.classList.remove('hidden', 'danger');

    if (pause.is_account_restricted || chrome.restricted) {
      banner.classList.add('danger');
      title.textContent = '24h Account Restriction Lock Active';
      detail.textContent = 'Alibaba showed an account restriction/appeal screen. Resolve it or switch to a clean account before force-clearing.';
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-danger';
      btn.textContent = 'Force Clear Lock…';
      btn.onclick = () => confirmAndClearCooldown(true);
      actions.appendChild(btn);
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
      detail.textContent = 'Sign in manually inside the dedicated Google Chrome window, then click Check Alibaba Login.';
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
  }

  function renderSchedule(state) {
    const list = $('schedule-list');
    const jobs = state.schedule.jobs || [];
    const activeJobs = jobs.filter((j) => j.enabled);

    if (activeJobs.length > 0) {
      const soonest = activeJobs[0];
      const when = soonest.next_run_at ? formatManilaTime(new Date(soonest.next_run_at)) : '—';
      $('schedule-summary').textContent = `Next move: ${soonest.label} at ${when} (${activeJobs.length} active crons)`;
    } else {
      $('schedule-summary').textContent = 'No active Hermes crons found — run setup_warehouse_crons.ps1.';
    }

    if (!jobs.length) {
      list.innerHTML = '<div class="empty-state">No Hermes jobs found in warehouse-agent profile.</div>';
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
      ? `Next queued factory: #${nextP.rank} ${nextP.company}`
      : 'No non-duplicate Pending factories left (next cycle will harvest)';

    const nowLabel = state.server_time ? formatManilaClock(new Date(state.server_time)) : '—';
    $('last-sync').textContent = `Synced ${nowLabel}`;

    const job = state.manual_job || {};
    const busy = Boolean(job.running);
    document.querySelectorAll('[data-action]').forEach((btn) => {
      const action = btn.getAttribute('data-action');
      let disabled = busy;
      if (action === 'drive-live-1') {
        if (state.pause.live_sends_blocked || state.quota.remaining <= 0 || !nextP) {
          disabled = true;
        }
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
    $('kpi-skipped').textContent = String(c.skipped);
    $('kpi-playbook').textContent = String(state.attention.playbook_approved_count);

    const rows = state.pipeline.rows || [];
    const q = searchQuery.trim().toLowerCase();
    const filtered = rows.filter((r) => {
      if (activeFilter !== 'all' && r.bucket !== activeFilter) return false;
      if (!q) return true;
      const hay = `${r.rank} ${r.company} ${r.tier} ${r.port} ${r.audit} ${r.status} ${r.notes}`.toLowerCase();
      return hay.includes(q);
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
            <td>${dash(r.tier)}</td>
            <td>${dash(r.port)}</td>
            <td><span class="status-badge ${escapeHtml(r.bucket)}">${escapeHtml(r.status)}</span></td>
            <td class="mono">${dash(r.date_sent)}</td>
            <td class="num">${dash(r.q355b_usd_t)}</td>
            <td class="num">${dash(r.total_tons)}</td>
            <td class="num">${dash(r.base_fob_usd)}</td>
            <td class="num ${gradeCls}">${dash(r.all_in_usd_t)}</td>
            <td class="notes-cell">${dash(r.notes)}</td>
          </tr>`;
      })
      .join('');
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

    box.innerHTML = filtered
      .slice(-60)
      .map((line) => {
        let cls = '';
        if (/STOP|ERROR|restricted|CAPTCHA|login_required/i.test(line)) cls = 'alert';
        else if (line.includes('[DRIVE]')) cls = 'drive';
        else if (line.includes('[WATCH]')) cls = 'watch';
        else if (line.includes('[WATCHDOG]')) cls = 'muted';
        return `<div class="log-line ${cls}">${escapeHtml(line)}</div>`;
      })
      .join('');
    box.scrollTop = box.scrollHeight;
  }

  function renderAll(state) {
    latestState = state;
    renderHeaderAndAlert(state);
    renderSchedule(state);
    renderControlsAndRunner(state);
    renderAttention(state);
    renderKPIsAndTable(state);
    renderLogs(state);
    updateClockAndNeedle();
  }

  async function fetchState() {
    try {
      const resp = await fetch('/api/state', { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      renderAll(data);
    } catch (err) {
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
    } catch (err) {
      showToast(`Request failed: ${err.message}`, true);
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

  function wireEvents() {
    $('btn-toggle-pause').addEventListener('click', () => {
      if (!latestState) return;
      const endpoint = latestState.pause.kill_switch ? '/api/action/resume' : '/api/action/pause';
      postAction(endpoint, {});
    });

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
            `This will send 1 real RFQ with warehouse_drawing.png attached to ${targetTxt} via Chrome :9225 (${rem} sends remaining in today's cap).`,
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
        }
      });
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
