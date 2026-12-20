'use strict';

/* ------------------------------------------------------------------ */
/* Config and state                                                    */
/* ------------------------------------------------------------------ */
const $ = (id) => document.getElementById(id);
const DEFAULT_API = 'http://localhost:8000';
let API = (localStorage.getItem('frs_api') || DEFAULT_API).replace(/\/+$/, '');
let token = localStorage.getItem('frs_token');
let currentQRSession = null;
let qrCountdownTimer = null;
let qrRefreshTimer = null;
let pendingResetId = null;
let activeTab = 'overview';

/* ------------------------------------------------------------------ */
/* Small helpers                                                       */
/* ------------------------------------------------------------------ */
function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

function pad(n) { return String(n).padStart(2, '0'); }

function dateToISO(d) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function daysAgoISO(days) {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return dateToISO(d);
}

function todayISO() { return dateToISO(new Date()); }

function fmtTs(value) {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return esc(value);
  return d.toLocaleString();
}

function setMessage(el, text, kind) {
  if (!el) return;
  el.className = kind || '';
  el.textContent = text || '';
}

function setBusy(button, busy, label) {
  if (!button) return;
  if (busy) {
    button.dataset.label = button.textContent;
    button.textContent = label || 'Working…';
    button.disabled = true;
  } else {
    button.textContent = button.dataset.label || button.textContent;
    button.disabled = false;
  }
}

function authHeaders() {
  const headers = { Authorization: 'Bearer ' + token };
  return headers;
}

/* ------------------------------------------------------------------ */
/* API layer                                                           */
/* ------------------------------------------------------------------ */
async function request(path, opts = {}) {
  let response;
  const headers = { ...authHeaders(), ...(opts.headers || {}) };
  if (opts.body !== undefined && !headers['Content-Type'] && !headers['content-type']) {
    headers['Content-Type'] = 'application/json';
  }
  try {
    response = await fetch(API + path, {
      ...opts,
      headers,
    });
  } catch (err) {
    throw new Error('Cannot reach the API server at ' + API + '. Check the URL and network.');
  }
  if (response.status === 401) {
    logout();
    throw new Error('Session expired. Sign in again.');
  }
  let data = {};
  try { data = await response.json(); } catch (_) { data = {}; }
  if (!response.ok) {
    let detail = data.detail;
    if (Array.isArray(detail)) detail = detail.map((x) => x.msg || JSON.stringify(x)).join('; ');
    if (response.status === 403 && !detail) detail = 'You do not have permission for this action.';
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return data;
}

async function downloadCSV(path, filename) {
  let response;
  try {
    response = await fetch(API + path, { headers: authHeaders() });
  } catch (err) {
    throw new Error('Cannot reach the API server at ' + API + '.');
  }
  if (response.status === 401) { logout(); throw new Error('Session expired. Sign in again.'); }
  if (!response.ok) {
    let detail = 'Export failed';
    try { detail = (await response.json()).detail || detail; } catch (_) {}
    throw new Error(detail);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/* ------------------------------------------------------------------ */
/* Auth and navigation                                                 */
/* ------------------------------------------------------------------ */
$('apiUrl').value = API;

function showLoggedOut() {
  $('login').classList.remove('hidden');
  $('dashboard').classList.add('hidden');
  $('logout').classList.add('hidden');
  const badge = $('serverBadge');
  badge.className = 'badge muted';
  badge.textContent = 'Not connected';
}

function logout() {
  token = null;
  currentQRSession = null;
  pendingResetId = null;
  localStorage.removeItem('frs_token');
  if (qrCountdownTimer) { clearInterval(qrCountdownTimer); qrCountdownTimer = null; }
  if (qrRefreshTimer) { clearInterval(qrRefreshTimer); qrRefreshTimer = null; }
  showLoggedOut();
}

$('loginForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  setMessage($('loginError'), '');
  const button = $('loginButton');
  const typedApi = $('apiUrl').value.trim().replace(/\/+$/, '');
  if (!/^https?:\/\//i.test(typedApi)) {
    setMessage($('loginError'), 'API URL must start with http:// or https://', 'error');
    return;
  }
  API = typedApi;
  localStorage.setItem('frs_api', API);
  setBusy(button, true, 'Signing in…');
  try {
    let response;
    try {
      response = await fetch(API + '/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: $('username').value.trim(), password: $('password').value }),
      });
    } catch (_) {
      throw new Error('Cannot reach the API server at ' + API + '.');
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'Sign-in failed');
    if (data.role !== 'admin') throw new Error('Use an administrator account');
    token = data.access_token;
    localStorage.setItem('frs_token', token);
    $('password').value = '';
    await enterDashboard();
  } catch (err) {
    setMessage($('loginError'), err.message, 'error');
  } finally {
    setBusy(button, false);
  }
});

$('logout').addEventListener('click', logout);

document.querySelectorAll('.tab').forEach((tabButton) => {
  tabButton.addEventListener('click', () => switchTab(tabButton.dataset.tab));
});

function switchTab(name) {
  activeTab = name;
  document.querySelectorAll('.tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === name));
  document.querySelectorAll('.view').forEach((v) => v.classList.add('hidden'));
  $(name).classList.remove('hidden');
  if (name === 'overview') loadDashboard();
  if (name === 'students') loadStudents();
  if (name === 'attendance') { loadStudents().catch(() => {}); loadAttendance(); }
  if (name === 'reports') loadReport();
  if (name === 'qr') loadQRSessions();
}

async function enterDashboard() {
  $('login').classList.add('hidden');
  $('dashboard').classList.remove('hidden');
  $('logout').classList.remove('hidden');
  const badge = $('serverBadge');
  badge.className = 'badge';
  badge.textContent = 'Connected · ' + API;
  switchTab('overview');
}

async function boot() {
  if (!token) { showLoggedOut(); return; }
  try {
    await request('/api/auth/me');
    await enterDashboard();
  } catch (_) {
    showLoggedOut();
  }
}

/* ------------------------------------------------------------------ */
/* Overview                                                            */
/* ------------------------------------------------------------------ */
async function loadDashboard() {
  setMessage($('overviewError'), '');
  try {
    const d = await request('/api/admin/dashboard');
    $('total').textContent = d.total_students;
    $('enrolled').textContent = d.enrolled_students;
    $('present').textContent = d.present_today;
    $('absent').textContent = d.absent_today;
    $('recent').innerHTML = (d.recent || []).map((x) => `<tr>
      <td>${esc(fmtTs(x.created_at))}</td>
      <td>${esc(x.id_number)}</td>
      <td>${esc(x.full_name || '—')}</td>
      <td><span class="badge">${esc(x.result)}</span></td>
      <td>${esc(x.verification_method || 'face')}</td>
      <td>${esc(x.session_label || '—')}</td>
    </tr>`).join('') || '<tr><td colspan="6">No attendance records yet</td></tr>';
  } catch (err) {
    setMessage($('overviewError'), err.message, 'error');
  }
}
$('refreshOverview').addEventListener('click', loadDashboard);

/* ------------------------------------------------------------------ */
/* Students                                                            */
/* ------------------------------------------------------------------ */
async function loadStudents() {
  setMessage($('studentsError'), '');
  try {
    const rows = await request('/api/admin/students');
    $('roster').innerHTML = rows.map((x) => {
      const status = x.active
        ? '<span class="badge">Active</span>'
        : '<span class="badge danger">Inactive</span>';
      const face = x.enrolled ? '<span class="badge">Enrolled</span>' : '<span class="badge warn">Not enrolled</span>';
      const sid = esc(x.student_id);
      return `<tr>
        <td>${sid}</td>
        <td>${esc(x.full_name || '—')}</td>
        <td>${esc(x.username)}</td>
        <td>${face}</td>
        <td>${status}</td>
        <td>${x.last_login_at ? esc(fmtTs(x.last_login_at)) : '—'}</td>
        <td class="actions">
          <button type="button" class="quiet" data-action="enroll" data-id="${sid}">Enroll face</button>
          <button type="button" class="quiet" data-action="${x.active ? 'deactivate' : 'activate'}" data-id="${sid}">${x.active ? 'Deactivate' : 'Activate'}</button>
          <button type="button" class="quiet" data-action="reset" data-id="${sid}">Reset password</button>
          <button type="button" class="danger" data-action="delete" data-id="${sid}">Delete</button>
        </td>
      </tr>`;
    }).join('') || '<tr><td colspan="7">No students yet. Create a student login above.</td></tr>';

    $('studentIdList').innerHTML = rows.map((x) => `<option value="${esc(x.student_id)}">${esc(x.full_name || '')}</option>`).join('');
    const select = $('attStudent');
    const previous = select.value;
    select.innerHTML = '<option value="">All students</option>' + rows.map((x) =>
      `<option value="${esc(x.student_id)}">${esc(x.student_id)} — ${esc(x.full_name || x.username)}</option>`
    ).join('');
    if (previous && rows.some((x) => x.student_id === previous)) select.value = previous;
    return rows;
  } catch (err) {
    setMessage($('studentsError'), err.message, 'error');
    return [];
  }
}

$('roster').addEventListener('click', async (event) => {
  const button = event.target.closest('button[data-action]');
  if (!button) return;
  const { action, id } = button.dataset;
  if (action === 'enroll') {
    const input = document.querySelector('#enrollForm [name="student_id"]');
    input.value = id;
    input.scrollIntoView({ behavior: 'smooth', block: 'center' });
    document.querySelector('#enrollForm [name="card"]').focus();
    return;
  }
  if (action === 'reset') {
    pendingResetId = id;
    $('resetTarget').textContent = 'Student ID: ' + id;
    $('resetForm').reset();
    setMessage($('resetMessage'), '');
    if (typeof $('resetDialog').showModal === 'function') $('resetDialog').showModal();
    else $('resetDialog').setAttribute('open', '');
    return;
  }
  try {
    if (action === 'activate' || action === 'deactivate') {
      setBusy(button, true);
      await request(`/api/admin/students/${encodeURIComponent(id)}/${action}`, { method: 'POST' });
      await loadStudents();
    } else if (action === 'delete') {
      if (!confirm(`Delete student ${id} and their face enrollment? Attendance history stays in reports.`)) return;
      setBusy(button, true);
      await request(`/api/admin/students/${encodeURIComponent(id)}`, { method: 'DELETE' });
      await loadStudents();
    }
  } catch (err) {
    setMessage($('studentsError'), err.message, 'error');
    setBusy(button, false);
  }
});

$('refreshStudents').addEventListener('click', loadStudents);

$('studentForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = event.target.querySelector('button[type="submit"]');
  const msg = $('studentMessage');
  setMessage(msg, 'Creating student…');
  setBusy(button, true);
  try {
    const body = Object.fromEntries(new FormData(event.target));
    const d = await request('/api/admin/students', { method: 'POST', body: JSON.stringify(body) });
    setMessage(msg, `${d.message} Student ID: ${d.student_id}. Next: enroll the face below.`, 'ok');
    event.target.reset();
    await loadStudents();
  } catch (err) {
    setMessage(msg, err.message, 'error');
  } finally {
    setBusy(button, false);
  }
});

$('enrollForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.target;
  const button = form.querySelector('button[type="submit"]');
  const msg = $('enrollMessage');
  const id = String(new FormData(form).get('student_id') || '').trim();
  setMessage(msg, 'Reading card and matching faces…');
  setBusy(button, true, 'Verifying…');
  try {
    const data = new FormData(form);
    const response = await fetch(API + '/api/admin/students/' + encodeURIComponent(id) + '/enroll', {
      method: 'POST',
      headers: authHeaders(),
      body: data,
    });
    const d = await response.json().catch(() => ({}));
    if (response.status === 401) { logout(); throw new Error('Session expired. Sign in again.'); }
    if (!response.ok) throw new Error(d.detail || 'Enrollment failed');
    setMessage(msg, `Enrolled ${d.student_id} — ${d.full_name || 'name not read'} — card/live face match ${Number(d.card_match_score).toFixed(3)}`, 'ok');
    form.reset();
    await loadStudents();
  } catch (err) {
    setMessage(msg, err.message, 'error');
  } finally {
    setBusy(button, false);
  }
});

$('resetCancel').addEventListener('click', () => {
  pendingResetId = null;
  if (typeof $('resetDialog').close === 'function') $('resetDialog').close();
  else $('resetDialog').removeAttribute('open');
});

$('resetForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!pendingResetId) return;
  const msg = $('resetMessage');
  setMessage(msg, '');
  const password = new FormData(event.target).get('password');
  try {
    await request(`/api/admin/students/${encodeURIComponent(pendingResetId)}/reset-password`, {
      method: 'POST',
      body: JSON.stringify({ password }),
    });
    const id = pendingResetId;
    pendingResetId = null;
    if (typeof $('resetDialog').close === 'function') $('resetDialog').close();
    else $('resetDialog').removeAttribute('open');
    setMessage($('studentMessage'), `Password reset for ${id}. Share the new password with the student.`, 'ok');
  } catch (err) {
    setMessage(msg, err.message, 'error');
  }
});

/* ------------------------------------------------------------------ */
/* Attendance records                                                  */
/* ------------------------------------------------------------------ */
function attendanceQuery() {
  const params = new URLSearchParams();
  if ($('attFrom').value) params.set('date_from', $('attFrom').value);
  if ($('attTo').value) params.set('date_to', $('attTo').value);
  if ($('attStudent').value) params.set('student_id', $('attStudent').value);
  if ($('attMethod').value) params.set('method', $('attMethod').value);
  if ($('attResult').value) params.set('result', $('attResult').value);
  return params;
}

async function loadAttendance() {
  const msg = $('attendanceMessage');
  setMessage(msg, 'Loading…');
  try {
    const params = attendanceQuery();
    const rows = await request('/api/admin/attendance?' + params.toString());
    $('attendanceRows').innerHTML = rows.map((x) => `<tr>
      <td>${esc(fmtTs(x.created_at))}</td>
      <td>${esc(x.id_number)}</td>
      <td>${esc(x.full_name || '—')}</td>
      <td><span class="badge">${esc(x.result)}</span></td>
      <td>${x.live_vs_enrolled == null ? '—' : Number(x.live_vs_enrolled).toFixed(3)}</td>
      <td>${esc(x.verification_method || 'face')}</td>
      <td>${x.gps_distance_m == null ? '—' : Number(x.gps_distance_m).toFixed(1) + ' m'}</td>
      <td>${esc(x.session_label || '—')}</td>
    </tr>`).join('') || '<tr><td colspan="8">No attendance records match these filters</td></tr>';
    setMessage(msg, rows.length ? `${rows.length} record(s)` : '');
  } catch (err) {
    setMessage(msg, err.message, 'error');
    $('attendanceRows').innerHTML = '';
  }
}

$('attendanceFilter').addEventListener('submit', (event) => {
  event.preventDefault();
  loadAttendance();
});

$('resetAttendance').addEventListener('click', () => {
  $('attendanceFilter').reset();
  loadAttendance();
});

$('exportAttendance').addEventListener('click', async (event) => {
  const button = event.currentTarget;
  setBusy(button, true, 'Preparing…');
  try {
    const params = attendanceQuery();
    const from = $('attFrom').value || 'all';
    const to = $('attTo').value || 'today';
    await downloadCSV('/api/admin/attendance/export?' + params.toString(), `attendance_${from}_${to}.csv`);
    setMessage($('attendanceMessage'), 'CSV downloaded.', 'ok');
  } catch (err) {
    setMessage($('attendanceMessage'), err.message, 'error');
  } finally {
    setBusy(button, false);
  }
});

/* ------------------------------------------------------------------ */
/* Reports                                                             */
/* ------------------------------------------------------------------ */
function initReportDates() {
  if (!$('repFrom').value) $('repFrom').value = daysAgoISO(29);
  if (!$('repTo').value) $('repTo').value = todayISO();
}

async function loadReport() {
  initReportDates();
  const msg = $('reportMessage');
  setMessage(msg, 'Generating report…');
  try {
    const params = new URLSearchParams();
    params.set('date_from', $('repFrom').value);
    params.set('date_to', $('repTo').value);
    const d = await request('/api/admin/reports/summary?' + params.toString());
    $('repStudents').textContent = d.total_students;
    $('repRecords').textContent = d.total_verified_records;
    $('repDays').textContent = d.class_days ?? (d.daily || []).length;
    $('repPercent').textContent = Number(d.attendance_percent || 0).toFixed(1) + '%';
    $('reportDaily').innerHTML = (d.daily || []).map((row) =>
      `<tr><td>${esc(row.date)}</td><td>${esc(row.present)}</td></tr>`
    ).join('') || '<tr><td colspan="2">No attendance recorded in this range</td></tr>';
    $('reportStudents').innerHTML = (d.students || []).map((row) => `<tr>
      <td>${esc(row.student_id)}</td>
      <td>${esc(row.full_name || '—')}</td>
      <td>${esc(row.present_days)}</td>
      <td>${esc(row.last_present_on || '—')}</td>
    </tr>`).join('') || '<tr><td colspan="4">No active students</td></tr>';
    setMessage(msg, `Report for ${d.date_from} to ${d.date_to}.`, 'ok');
  } catch (err) {
    setMessage(msg, err.message, 'error');
  }
}

$('reportForm').addEventListener('submit', (event) => {
  event.preventDefault();
  loadReport();
});

$('exportReport').addEventListener('click', async (event) => {
  initReportDates();
  const button = event.currentTarget;
  setBusy(button, true, 'Preparing…');
  try {
    const params = new URLSearchParams();
    params.set('date_from', $('repFrom').value);
    params.set('date_to', $('repTo').value);
    await downloadCSV('/api/admin/attendance/export?' + params.toString(),
      `attendance_report_${$('repFrom').value}_${$('repTo').value}.csv`);
    setMessage($('reportMessage'), 'CSV downloaded.', 'ok');
  } catch (err) {
    setMessage($('reportMessage'), err.message, 'error');
  } finally {
    setBusy(button, false);
  }
});

/* ------------------------------------------------------------------ */
/* QR sessions                                                         */
/* ------------------------------------------------------------------ */
$('useVenueLocation').addEventListener('click', () => {
  const msg = $('qrMessage');
  if (!navigator.geolocation) {
    setMessage(msg, 'Geolocation is not available in this browser.', 'error');
    return;
  }
  setMessage(msg, 'Getting venue location…');
  navigator.geolocation.getCurrentPosition((pos) => {
    document.querySelector('#qrForm [name="latitude"]').value = pos.coords.latitude.toFixed(7);
    document.querySelector('#qrForm [name="longitude"]').value = pos.coords.longitude.toFixed(7);
    setMessage(msg, `Venue coordinates filled (accuracy ±${Math.round(pos.coords.accuracy)} m). Confirm before creating the QR.`, 'ok');
  }, (err) => {
    setMessage(msg, 'Could not get location: ' + err.message, 'error');
  }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
});

function stopQRCountdown() {
  if (qrCountdownTimer) { clearInterval(qrCountdownTimer); qrCountdownTimer = null; }
}

function startQRCountdown(expiresAt) {
  stopQRCountdown();
  const target = new Date(expiresAt).getTime();
  const tick = () => {
    const remaining = Math.max(0, Math.floor((target - Date.now()) / 1000));
    const el = $('qrCountdown');
    if (!el) return;
    if (remaining <= 0) {
      el.textContent = 'This QR code has expired. Create a new session.';
      stopQRCountdown();
      return;
    }
    const m = Math.floor(remaining / 60);
    const s = remaining % 60;
    el.textContent = `Valid for ${m}:${pad(s)} more`;
  };
  tick();
  qrCountdownTimer = setInterval(tick, 1000);
}

$('qrForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = event.target.querySelector('button[type="submit"]');
  const msg = $('qrMessage');
  setMessage(msg, 'Generating secure QR…');
  setBusy(button, true, 'Generating…');
  try {
    const form = new FormData(event.target);
    const body = {
      label: form.get('label'),
      duration_minutes: Number(form.get('duration_minutes')),
      latitude: Number(form.get('latitude')),
      longitude: Number(form.get('longitude')),
      radius_m: Number(form.get('radius_m')),
    };
    if (!Number.isFinite(body.latitude) || !Number.isFinite(body.longitude)) {
      throw new Error('Enter valid venue coordinates.');
    }
    const d = await request('/api/admin/qr-sessions', { method: 'POST', body: JSON.stringify(body) });
    currentQRSession = d;
    $('qrLabel').textContent = d.label;
    $('qrExpiry').textContent = 'Created: ' + new Date(d.created_at).toLocaleString()
      + ' · Expires: ' + new Date(d.expires_at).toLocaleString()
      + ' · Allowed radius: ' + d.radius_m + ' m';
    const dataUrl = 'data:image/png;base64,' + d.qr_png_base64;
    $('qrImage').src = dataUrl;
    const link = $('qrDownload');
    link.href = dataUrl;
    link.download = `attendance-qr-${d.session_id.slice(0, 8)}.png`;
    $('qrResult').classList.remove('hidden');
    startQRCountdown(d.expires_at);
    setMessage(msg, 'QR session created. Display this QR to students in the venue.', 'ok');
    await loadQRSessions();
  } catch (err) {
    setMessage(msg, err.message, 'error');
  } finally {
    setBusy(button, false);
  }
});

$('qrDeactivateCurrent').addEventListener('click', async (event) => {
  if (!currentQRSession) return;
  const button = event.currentTarget;
  setBusy(button, true, 'Deactivating…');
  try {
    await request(`/api/admin/qr-sessions/${encodeURIComponent(currentQRSession.session_id)}/deactivate`, { method: 'POST' });
    stopQRCountdown();
    $('qrCountdown').textContent = 'This QR session is deactivated.';
    setMessage($('qrMessage'), 'QR session deactivated. Students can no longer use it.', 'ok');
    await loadQRSessions();
  } catch (err) {
    setMessage($('qrMessage'), err.message, 'error');
  } finally {
    setBusy(button, false);
  }
});

async function loadQRSessions() {
  const msg = $('qrListMessage');
  setMessage(msg, '');
  try {
    const rows = await request('/api/admin/qr-sessions');
    $('qrSessions').innerHTML = rows.map((x) => {
      const statusClass = x.status === 'active' ? '' : (x.status === 'expired' ? 'warn' : 'danger');
      const statusLabel = x.status === 'active' ? 'Active' : (x.status === 'expired' ? 'Expired' : 'Deactivated');
      const action = x.usable || x.active
        ? `<button type="button" class="quiet" data-qr-deactivate="${esc(x.id)}">Deactivate</button>`
        : '—';
      return `<tr>
        <td>${esc(x.label)}</td>
        <td>${esc(fmtTs(x.created_at))}</td>
        <td>${esc(fmtTs(x.expires_at))}</td>
        <td>${esc(x.radius_m)} m</td>
        <td>${esc(x.attendance_count ?? 0)}</td>
        <td><span class="badge ${statusClass}">${statusLabel}</span></td>
        <td>${action}</td>
      </tr>`;
    }).join('') || '<tr><td colspan="7">No QR sessions created</td></tr>';
  } catch (err) {
    setMessage(msg, err.message, 'error');
  }
}

$('qrSessions').addEventListener('click', async (event) => {
  const button = event.target.closest('button[data-qr-deactivate]');
  if (!button) return;
  const id = button.dataset.qrDeactivate;
  setBusy(button, true);
  try {
    await request(`/api/admin/qr-sessions/${encodeURIComponent(id)}/deactivate`, { method: 'POST' });
    if (currentQRSession && currentQRSession.session_id === id) {
      stopQRCountdown();
      $('qrCountdown').textContent = 'This QR session is deactivated.';
    }
    await loadQRSessions();
    setMessage($('qrListMessage'), 'QR session deactivated.', 'ok');
  } catch (err) {
    setMessage($('qrListMessage'), err.message, 'error');
    setBusy(button, false);
  }
});

$('refreshQr').addEventListener('click', loadQRSessions);

// Keep the QR list fresh while the QR tab is open.
qrRefreshTimer = setInterval(() => {
  if (token && activeTab === 'qr') loadQRSessions();
}, 20000);

boot();
