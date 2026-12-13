/* pmsched web UI — single-page app, no build step, no external resources. */
'use strict';

/* ------------------------------------------------------------------ helpers */
const $ = (s, r = document) => r.querySelector(s);
const DAY = 86400000;
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const D = s => (s ? new Date(s + 'T00:00:00Z') : null);
const iso = d => d.toISOString().slice(0, 10);
const addD = (d, n) => new Date(d.getTime() + n * DAY);
const fmtD = s => (s ? `${s.slice(8, 10)}-${MON[+s.slice(5, 7) - 1]}-${s.slice(2, 4)}` : '');
const fmtN = (v, d = 0) => (v === null || v === undefined || v === '' || Number.isNaN(+v) ? '–' : Number(v).toLocaleString('en-US', { maximumFractionDigits: d }));
const fmtB = v => (v === null || v === undefined ? '–' : '฿' + fmtN(v));
const pct = v => (v === null || v === undefined ? '–' : (+v).toFixed(1) + '%');

function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k === 'style') e.style.cssText = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'value') e.value = v;
    else if (v === true) e.setAttribute(k, '');
    else e.setAttribute(k, v);
  }
  for (const k of kids.flat(9)) {
    if (k === null || k === undefined || k === false) continue;
    e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
  return e;
}
const td = (v, cls, attrs) => h('td', { class: cls || '', ...(attrs || {}) }, v === null || v === undefined ? '' : v);
const tr = (cls, ...cells) => h('tr', { class: cls || '' }, ...cells);
const thRow = cells => h('tr', {}, ...cells.map(c => h('th', {}, c)));
const tbl = (head, rows, foot, cls) => {
  const first = rows && rows[0];
  const numeric = i => !!(first && first.children[i] && first.children[i].classList.contains('num'));
  return h('table', { class: 'grid' + (cls ? ' ' + cls : '') },
    h('thead', {}, h('tr', {}, ...head.map((c, i) => h('th', { style: numeric(i) ? 'text-align:right' : null }, c)))),
    h('tbody', {}, ...(rows || [])), foot && foot.length ? h('tfoot', {}, ...foot) : null);
};
const svgEl = (tag, attrs, ...kids) => {
  const e = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined) e.setAttribute(k, v);
  for (const k of kids.flat(9)) {
    if (k === null || k === undefined || k === false) continue;
    e.append(k instanceof Node ? k : document.createTextNode(String(k)));   // strings become <text> content
  }
  return e;
};
const txt = (x, y, s, fill, size, weight, anchor) => svgEl('text', { x, y, 'font-size': size || 11, fill: fill || '#000',
  'font-weight': weight || null, 'text-anchor': anchor || null }, s);
const acts = () => S.rows.filter(r => r.kind === 'activity');
const wbsRows = () => S.rows.filter(r => r.kind === 'wbs');
const costOf = id => (S.cost && S.cost.activities || []).find(a => a.id === id) || { budget: 0, actual: 0 };
const short = s => String(s || '').split(' / ')[0];

let toastT;
function toast(msg, err) {
  const t = $('#toast');
  t.textContent = msg;
  t.className = err ? 'err' : '';
  clearTimeout(toastT);
  toastT = setTimeout(() => (t.className = 'hidden'), err ? 6000 : 2600);
}
async function api(method, path, body) {
  const opt = { method, headers: {} };
  if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  const res = await fetch(path, opt);
  let data;
  try { data = await res.json(); } catch { data = {}; }
  if (!res.ok || data.error) throw new Error(data.error || `${res.status} ${res.statusText}`);
  return data;
}
const guard = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } };

/* ------------------------------------------------------------------ state */
const S = {
  pid: null, view: 'dashboard', projects: [], rows: [], project: null, calendars: [], baselines: [],
  baseline: localStorage.getItem('ps_baseline') || '', auto: localStorage.getItem('ps_auto') !== '0',
  zoom: Math.max(3, Math.min(16, +localStorage.getItem('ps_zoom') || 6)), logic: localStorage.getItem('ps_logic') !== '0',
  report: null, scurve: null, critical: null, lookahead: null, cost: null, sel: null, dbPath: '',
};

async function loadProjects() {
  S.projects = (await api('GET', '/api/projects')).projects;
  const sel = $('#project');
  sel.textContent = '';
  for (const p of S.projects) sel.append(h('option', { value: p.id, selected: p.id === S.pid ? '' : null }, p.name));
  sel.disabled = !S.projects.length;
}

async function load() {
  if (!S.pid) return;
  const b = S.baseline ? `?baseline=${encodeURIComponent(S.baseline)}` : '';
  const P = `/api/projects/${S.pid}`;
  const [rows, baselines, calendars, report, sc, cp, la, cost] = await Promise.all([
    api('GET', `${P}/rows${b}`), api('GET', `${P}/baselines`), api('GET', `${P}/calendars`),
    api('GET', `${P}/schedule-report`).catch(() => null), api('GET', `${P}/scurve${b}`),
    api('GET', `${P}/critical-path`).catch(() => null), api('GET', `${P}/lookahead?weeks=2`).catch(() => null), api('GET', `${P}/cost`),
  ]);
  Object.assign(S, { rows: rows.rows, project: rows.project, baselines: baselines.baselines, calendars: calendars.calendars,
    report, scurve: sc, critical: cp, lookahead: la, cost });
  if (S.baseline && !S.baselines.some(x => x.name === S.baseline)) S.baseline = '';
  const sel = $('#baseline');
  sel.textContent = '';
  sel.append(h('option', { value: '' }, 'Baseline: none'));
  for (const x of S.baselines) sel.append(h('option', { value: x.name, selected: x.name === S.baseline ? '' : null }, 'Baseline: ' + x.name));
  sel.value = S.baseline;
  const i = S.projects.findIndex(p => p.id === S.pid);
  if (i >= 0 && S.project) { S.projects[i] = { ...S.projects[i], ...S.project }; $('#project').options[i].text = S.project.name; }
  if (S.view === 'resources') {
    const [r, a, u] = await Promise.all([api('GET', `${P}/resources`), api('GET', `${P}/assignments`), api('GET', `${P}/resource-usage`)]);
    S.resources = r.resources; S.assignments = a.assignments; S.usage = u;
  }
}

async function refresh(keep) {
  const sc = keep ? { t: $('.g-body') ? $('.g-body').scrollTop : 0, l: $('.g-body') ? $('.g-body').scrollLeft : 0, v: $('#view').scrollTop } : null;
  try { await load(); } catch (e) { toast(e.message, true); return; }
  render();
  if (sc) { if ($('.g-body')) { $('.g-body').scrollTop = sc.t; $('.g-body').scrollLeft = sc.l; } $('#view').scrollTop = sc.v; }
}

async function runSchedule(quiet) {
  if (!S.pid) return;
  const log = await api('POST', `/api/projects/${S.pid}/schedule`, {});
  await refresh(true);
  if (!quiet) {
    const late = log.n_negative_float ? ` · ${log.n_negative_float} with negative float` : '';
    toast(`Scheduled · finish ${fmtD(log.finish)} · ${log.critical} critical${late}`, !!log.n_negative_float);
  }
  return log;
}

async function afterEdit() {
  if (S.auto) await runSchedule(true); else await refresh(true);
  if (S.sel !== null && $('#inspector').classList.contains('open')) openInspector(S.sel);
}

const saveAct = guard(async (id, fields) => {
  await api('PATCH', `/api/activities/${id}`, { ...fields, schedule: false });
  await afterEdit();
});
const saveCost = guard(async (id, fields) => { await api('PATCH', `/api/activities/${id}/cost`, fields); await refresh(true); });
const setProgress = guard(async (code, p) => { await api('POST', `/api/projects/${S.pid}/progress`, { updates: [{ id: code, pct: p }] }); await afterEdit(); });
const dragTo = guard(async (id, body) => { await api('POST', `/api/activities/${id}/drag`, body); await refresh(true); });

/* ------------------------------------------------------------------ editable cell */
function editCell(value, commit, o = {}) {
  const raw = o.raw !== undefined ? o.raw : (value ?? '');
  const shown = o.show ? o.show(value) : (value ?? '');
  const x = h('td', { class: 'editable ' + (o.cls || ''), title: o.title || 'Click to edit' }, shown === '' ? '' : String(shown));
  x.onclick = () => {
    if (x.querySelector('input,select,textarea')) return;
    let inp;
    if (o.options) {
      inp = h('select', { class: 'cell-in' });
      for (const [v, label] of o.options) inp.append(h('option', { value: v, selected: String(v) === String(raw) ? '' : null }, label));
    } else inp = h('input', { class: 'cell-in', value: raw });
    if (o.type) inp.type = o.type;
    x.textContent = '';
    x.append(inp);
    inp.focus();
    if (inp.select) inp.select();
    let done = false;
    const finish = async save => {
      if (done) return;
      done = true;
      const v = inp.value;
      x.textContent = shown === '' ? '' : String(shown);
      if (!save || v === String(raw)) return;
      try { await commit(o.num ? (v === '' ? null : Number(v)) : v); } catch (e) { toast(e.message, true); }
    };
    inp.onblur = () => finish(true);
    inp.onkeydown = e => {
      if (e.key === 'Enter') { e.preventDefault(); inp.blur(); }
      if (e.key === 'Escape') finish(false);
    };
  };
  return x;
}

function statusChip(st) {
  const m = { planned: ['Planned', ''], active: ['Active', 'ip'], on_hold: ['On hold', ''], completed: ['Completed', 'done'],
    not_started: ['Not started', ''], in_progress: ['In progress', 'ip'] };
  const [t, c] = m[st] || [String(st), ''];
  return h('span', { class: 'chip ' + c }, t);
}
const varCell = v => (v === null || v === undefined ? td('–', 'num') : td((v > 0 ? '+' : '') + v + ' d', 'num', { style: v > 0 ? 'color:var(--pink);font-weight:bold' : null }));
const calendarOptions = () => [['', '(project default)']].concat(S.calendars.map(c => [c.name, c.name]));
const wbsOptions = () => [['', '(no WBS)']].concat(wbsRows().map(w => [w.code, w.code + ' ' + short(w.name)]));

/* ------------------------------------------------------------------ routing / header */
const TABS = [['dashboard', 'Dashboard'], ['activities', 'Activities'], ['gantt', 'Gantt'], ['cost', 'Cost มูลค่างาน'],
  ['resources', 'Resources'], ['scurve', 'S-Curve'], ['baselines', 'Baselines'], ['settings', 'Settings']];
const go = v => { location.hash = `#/p/${S.pid}/${v}`; };

async function route() {
  const m = location.hash.match(/^#\/p\/(\d+)\/(\w+)$/);
  const box = $('#tabs');
  box.textContent = '';
  if (!m) {
    if (S.projects.length) { S.pid = S.projects[0].id; location.hash = `#/p/${S.pid}/dashboard`; return; }
    S.pid = null;
    box.append(h('button', { class: 'tab on' }, 'Projects'));
    renderProjects();
    return;
  }
  S.pid = +m[1];
  S.view = TABS.some(t => t[0] === m[2]) ? m[2] : 'dashboard';
  for (const [v, t] of TABS) box.append(h('button', { class: 'tab' + (v === S.view ? ' on' : ''), onclick: () => go(v) }, t));
  $('#project').value = S.pid;
  $('#view').textContent = '';
  $('#view').append(h('div', { class: 'muted' }, 'Loading…'));
  try { await load(); } catch (e) { $('#view').textContent = ''; $('#view').append(h('div', { class: 'warn' }, e.message)); return; }
  render();
}

function render() {
  const v = $('#view');
  v.textContent = '';
  if (S.view === 'projects') return renderProjects();
  const fn = { dashboard: renderDashboard, activities: renderActivities, gantt: renderGantt, cost: renderCost, resources: renderResources,
    scurve: renderScurve, baselines: renderBaselines, settings: renderSettings }[S.view] || renderDashboard;
  v.append(fn());
}

function head(title, sub, ...tools) {
  return h('div', { class: 'page-head' }, h('h1', {}, title), sub ? h('span', { class: 'sub' }, sub) : null, h('span', { class: 'spacer' }), ...tools);
}
const kpi = (k, v, s, color) => h('div', { class: 'kpi' }, h('div', { class: 'k' }, k),
  h('div', { class: 'v', style: color ? `color:${color}` : null }, v), s ? h('div', { class: 's' }, s) : null);

/* ------------------------------------------------------------------ projects list */
function renderProjects() {
  $('#view').textContent = '';
  const name = h('input', { type: 'text', placeholder: 'Project name', style: 'width:260px' });
  const start = h('input', { type: 'date', value: iso(new Date()) });
  const must = h('input', { type: 'date' });
  const rows = S.projects.map(p => tr('', td(h('b', {}, p.name)), td(statusChip(p.status)), td(fmtD(p.data_date)), td(fmtD(p.start)), td(fmtD(p.finish)),
    td(fmtD(p.must_finish_by)), td(p.n_activities, 'num'), td(p.n_critical, 'num'),
    td(p.n_negative_float ? h('span', { class: 'warn' }, p.n_negative_float) : 0, 'num'), td(pct(p.pct_complete), 'num')));
  rows.forEach((r, i) => { r.style.cursor = 'pointer'; r.onclick = () => { S.pid = S.projects[i].id; go('dashboard'); }; });
  $('#view').append(head('Projects', `${S.projects.length} in the database`),
    h('h2', {}, 'New project · โครงการใหม่'),
    h('div', { class: 'form' }, h('label', { class: 'fld' }, 'Name', name), h('label', { class: 'fld' }, 'Plan start', start),
      h('label', { class: 'fld' }, 'Must finish by (optional)', must),
      h('button', { class: 'btn primary', onclick: guard(async () => {
        const p = await api('POST', '/api/projects', { name: name.value.trim(), plan_start: start.value, must_finish_by: must.value || null });
        await loadProjects(); S.pid = p.id; go('dashboard');
      }) }, 'Create project')),
    h('h2', {}, 'All projects'),
    S.projects.length ? tbl(['Project', 'Status', 'Data date', 'Start', 'Forecast finish', 'Must finish by', 'Activities', 'Critical', 'Late (neg. float)', 'Progress'], rows)
      : h('p', { class: 'muted' }, 'No projects yet — create the first one above.'));
}

/* ------------------------------------------------------------------ dashboard */
function renderDashboard() {
  const r = S.report, sc = S.scurve, p = S.project || {};
  if (!r) return h('div', { class: 'warn' }, 'Not scheduled yet — press Schedule ▶');
  const late = r.finish_vs_must_finish_by;
  const cards = h('div', { class: 'kpis five' },
    kpi('Forecast finish', fmtD(r.finish), r.must_finish_by ? (late > 0 ? `${late} working days LATE vs ${fmtD(r.must_finish_by)}` : `${-late} working days before ${fmtD(r.must_finish_by)}`) : 'No must-finish-by date', late > 0 ? 'var(--pink)' : null),
    kpi('Data date', fmtD(r.data_date), 'Status date of the schedule'),
    kpi('Progress ความก้าวหน้า', pct(r.pct_complete), sc ? `Planned ${pct(sc.planned_pct)} at the data date` : ''),
    kpi('SPI · schedule', sc && sc.spi !== null ? sc.spi.toFixed(2) : '–', sc && sc.spi !== null ? (sc.spi < 1 ? 'Earned ÷ Planned · behind' : 'Earned ÷ Planned · on/ahead') : 'Earned ÷ Planned (needs cost + progress)', sc && sc.spi !== null && sc.spi < 1 ? 'var(--pink)' : null),
    kpi('CPI · cost', sc && sc.cpi > 0 ? sc.cpi.toFixed(2) : '–', sc && sc.cpi === 0 ? 'Money spent, nothing earned yet' : 'Earned ÷ Actual cost', sc && sc.cpi !== null && sc.cpi < 1 ? 'var(--pink)' : null),
    kpi('Budget · BAC', fmtB(sc ? sc.bac : null), sc ? `${sc.n_loaded} of ${acts().length} activities cost-loaded` : ''),
    kpi('Actual cost · AC', fmtB(sc ? sc.ac : null), sc && sc.eac !== null ? `Estimate at completion ${fmtB(sc.eac)}` : ''),
    kpi('Critical path', String(r.critical), `of ${r.counts.total} activities · ${r.counts.completed} done, ${r.counts.in_progress} running`),
    kpi('Duration', `${r.duration_workdays} wd`, `${r.counts.milestones} milestones · critical by ${r.critical_method === 'total_float' ? 'float ≤ 0' : 'longest path'}`),
    kpi('Negative float', String(r.n_negative_float ?? (r.negative_float || []).length), (r.negative_float || []).length ? r.negative_float.join(', ') : 'None — no constraint or deadline missed', (r.negative_float || []).length ? 'var(--pink)' : null));
  const li = [];
  for (const x of r.negative_float || []) li.push(h('li', {}, `Negative float: ${typeof x === 'string' ? x : x.code + ' (TF ' + x.total_float + ')'}`));
  for (const x of r.constraint_violations || []) li.push(h('li', {}, `Constraint violated: ${typeof x === 'string' ? x : x.code + ' ' + (x.constraint_type || '')}`));
  for (const x of r.out_of_sequence || []) li.push(h('li', {}, `Out of sequence: ${typeof x === 'string' ? x : x.code}`));
  for (const x of (r.open_ends && r.open_ends.no_predecessor) || []) li.push(h('li', {}, `Open start (no predecessor): ${x}`));
  for (const x of (r.open_ends && r.open_ends.no_successor) || []) li.push(h('li', {}, `Open end (no successor): ${x}`));
  const cp = (S.critical && S.critical.activities) || [];
  const la = (S.lookahead && S.lookahead.activities) || [];
  const cpTable = tbl(['ID', 'Activity', 'Finish', 'TF'],
    cp.slice(0, 14).map(a => tr('crit', td(a.code, 'code'), td(a.name, 'name'), td(fmtD(a.finish)), td(fmtN(a.total_float, 1), 'num'))));
  const laTable = tbl(['ID', 'Activity', 'Start', 'Finish', '%', 'Blocked by'],
    la.map(a => tr('', td(a.code, 'code'), td(a.name), td(fmtD(a.start)), td(fmtD(a.finish)), td(pct(a.pct), 'num'), td((a.blocked_by || []).join(', ')))));
  const chartBox = h('div', { class: 'panel' }, h('h2', {}, 'S-Curve · แผน vs ผลงานจริง'), scurveChart(sc, 640, 250),
    null);
  const tot = Math.max(1, r.counts.total), bar = h('div', { style: 'display:flex;height:16px;border:1px solid var(--line-2);border-radius:3px;overflow:hidden;margin:6px 0 4px' },
    h('div', { style: `width:${r.counts.completed / tot * 100}%;background:#548235`, title: 'Completed' }),
    h('div', { style: `width:${r.counts.in_progress / tot * 100}%;background:#126D74`, title: 'In progress' }),
    h('div', { style: 'flex:1;background:#E6E8EB', title: 'Not started' }));
  const issueBox = h('div', { class: 'panel' }, h('h2', {}, 'Status สถานะงาน'), bar,
    h('p', { class: 'muted' }, `${r.counts.completed} completed · ${r.counts.in_progress} in progress · ${r.counts.not_started} not started · value earned ${pct(sc ? sc.earned_pct : null)}`),
    h('h2', {}, 'Schedule issues ปัญหาของแผน'),
    li.length ? h('ul', { class: 'list' }, ...li) : h('p', { class: 'ok-t' }, 'No issues: no negative float, no violated constraint.'));
  const cpBox = h('div', { class: 'panel' }, h('h2', {}, 'Critical path เส้นทางวิกฤต'), cpTable,
    cp.length > 14 ? h('p', { class: 'muted' }, `… and ${cp.length - 14} more`) : null);
  const laBox = h('div', { class: 'panel' }, h('h2', {}, `Lookahead · 2 weeks from ${fmtD(r.data_date)}`), laTable);
  return h('div', {},
    head(p.name || 'Dashboard', `${r.counts.total} activities · ${S.baselines.length} baseline(s)${S.baseline ? ' · comparing ' + S.baseline : ''}`,
      h('button', { class: 'btn', onclick: () => exportDlg() }, 'PDF report'), h('button', { class: 'btn', onclick: () => go('scurve') }, 'S-Curve →')),
    cards,
    h('div', { class: 'cols' }, chartBox, issueBox),
    h('div', { class: 'cols' }, cpBox, laBox));
}

/* ------------------------------------------------------------------ activities spreadsheet */
function renderActivities() {
  const code = h('input', { type: 'text', placeholder: 'ID e.g. A300', style: 'width:84px' });
  const name = h('input', { type: 'text', placeholder: 'Activity name', style: 'width:250px' });
  const wbs = h('select', {}, ...wbsOptions().map(([v, l]) => h('option', { value: v }, l)));
  const dur = h('input', { type: 'number', value: 5, min: 0, style: 'width:64px' });
  const preds = h('input', { type: 'text', placeholder: 'e.g. A200FS+2', style: 'width:170px' });
  const rows = [];
  for (const r of S.rows) {
    if (r.kind === 'wbs') {
      rows.push(tr('wbs', td(r.code, 'code'), td([r.name, h('span', { class: 'muted' },
        `  · ${r.n_activities} activities · ${fmtD(r.start)} → ${fmtD(r.finish)} · ${r.critical ? 'critical' : 'float ' + fmtN(r.total_float, 0) + ' d'}`)], '', { colspan: 13 })));
      continue;
    }
    const c = costOf(r.id);
    rows.push(tr((r.critical ? 'crit ' : '') + (S.sel === r.id ? 'sel' : ''),
      td(r.wbs || '', 'code'), td(h('b', {}, r.code), 'code'),
      editCell(r.name, v => saveAct(r.id, { name: v }), { cls: 'name', title: r.type.replace(/_/g, ' ') }),
      editCell(r.responsible || '', v => saveAct(r.id, { responsible: v || null })),
      editCell(r.calendar || '', v => saveAct(r.id, { calendar: v || '' }), { options: calendarOptions(), raw: r.calendar || '', show: () => r.calendar || '(default)' }),
      editCell(r.duration, v => saveAct(r.id, { duration: v }), { num: true, cls: 'num right', type: 'number' }),
      editCell(r.start, v => (v ? dragTo(r.id, { start: v }) : saveAct(r.id, { constraint_type: '' })), { type: 'date', title: 'Set the start = constraint "start on" (clear the date to remove the constraint)' }),
      editCell(r.finish, v => (v ? dragTo(r.id, { finish: v }) : null), { type: 'date', title: 'Set the finish = new duration in working days' }),
      td(r.total_float === null ? '–' : fmtN(r.total_float, 1), 'num', { title: 'Total float in working days' }),
      editCell(r.pct, v => setProgress(r.code, v), { num: true, cls: 'num right', type: 'number', title: '% complete (duration)' }),
      editCell(r.predecessors || '', v => saveAct(r.id, { predecessors: v || '', remove_predecessors: true }), { title: 'A100FS+2, A200SS — replaces the existing logic' }),
      editCell(c.budget || 0, v => saveCost(r.id, { budget: v }), { num: true, cls: 'num right', type: 'number', show: v => fmtN(v), title: 'Budget in THB' }),
      td(h('button', { class: 'btn small', onclick: () => openInspector(r.id) }, 'Open')),
      td(statusChip(r.status))));
  }
  return h('div', {},
    head('Activities กิจกรรม', 'Click a cell to edit · Start / Finish work like dragging the Gantt bar · Enter saves, Esc cancels',
      h('button', { class: 'btn', onclick: () => openInspector(null) }, '+ Activity')),
    tbl(['WBS', 'ID', 'Activity', 'Resp.', 'Calendar', 'Orig. Dur', 'Start', 'Finish', 'TF', '%', 'Predecessors', 'Budget (THB)', '', 'Status'], rows),
    h('div', { class: 'form', style: 'margin-top:10px' }, h('label', { class: 'fld' }, 'ID', code), h('label', { class: 'fld' }, 'Activity name', name),
      h('label', { class: 'fld' }, 'WBS', wbs), h('label', { class: 'fld' }, 'Duration (working days)', dur), h('label', { class: 'fld' }, 'Predecessors', preds),
      h('button', { class: 'btn primary', onclick: guard(async () => {
        const a = await api('POST', `/api/projects/${S.pid}/activities`, { code: code.value.trim(), name: name.value.trim(), wbs: wbs.value || null, duration: +dur.value, predecessors: preds.value });
        code.value = ''; name.value = ''; preds.value = '';
        await afterEdit(); openInspector(a.id);
      }) }, 'Add activity')));
}

/* ------------------------------------------------------------------ inspector */
const CTYPES = [['', '(none)'], ['start_on_or_after', 'Start on or after'], ['start_on', 'Start on'], ['finish_on_or_before', 'Finish on or before'],
  ['finish_on', 'Finish on'], ['as_late_as_possible', 'As late as possible'], ['mandatory_start', 'Mandatory start'], ['mandatory_finish', 'Mandatory finish']];
const selEl = (opts, val) => h('select', {}, ...opts.map(([v, l]) => h('option', { value: v, selected: String(v) === String(val === null || val === undefined ? '' : val) ? '' : null }, l)));
const inpEl = (val, type) => h('input', { type: type || 'text', value: val === null || val === undefined ? '' : val });

async function openInspector(id) {
  const box = $('#inspector');
  const closeBtn = h('button', { class: 'btn small', onclick: () => box.classList.remove('open') }, '✕');
  if (id === null) {
    const code = inpEl(''), name = inpEl(''), wbs = selEl(wbsOptions(), ''), dur = inpEl(5, 'number'), preds = inpEl('');
    code.placeholder = 'ID'; name.placeholder = 'Activity name'; preds.placeholder = 'A100FS+2';
    box.replaceChildren(h('div', { class: 'ins-head' }, h('b', {}, 'New activity'), h('span', { class: 'spacer' }), closeBtn),
      h('div', { class: 'ins-body' }, h('div', { class: 'grid2' }, 'ID', code, 'Activity', name, 'WBS', wbs, 'Duration (wd)', dur, 'Predecessors', preds)),
      h('div', { class: 'ins-foot' }, h('button', { class: 'btn primary', onclick: guard(async () => {
        const a = await api('POST', `/api/projects/${S.pid}/activities`, { code: code.value.trim(), name: name.value.trim(), wbs: wbs.value || null, duration: +dur.value, predecessors: preds.value });
        await afterEdit(); openInspector(a.id);
      }) }, 'Add activity')));
    box.classList.add('open');
    code.focus();
    return;
  }
  let a;
  try { a = await api('GET', `/api/activities/${id}`); } catch (e) { toast(e.message, true); return; }
  S.sel = id;
  const row = acts().find(r => r.id === id) || {};
  const c = costOf(id);
  const ct = (a.constraint || '').split(' ');
  const f = {
    name: inpEl(a.name), wbs: selEl(wbsOptions(), row.wbs || ''),
    type: selEl([['task', 'Task'], ['start_milestone', 'Start milestone'], ['finish_milestone', 'Finish milestone'], ['loe', 'Level of effort']], a.type),
    duration: inpEl(a.duration, 'number'), calendar: selEl(calendarOptions(), row.calendar || ''), responsible: inpEl(a.responsible),
    status: selEl([['', '(keep)'], ['not_started', 'Not started'], ['in_progress', 'In progress'], ['completed', 'Completed']], ''),
    pct: inpEl(a.pct, 'number'), astart: inpEl(a.actual_start, 'date'), afin: inpEl(a.actual_finish, 'date'),
    ctype: selEl(CTYPES, ct[0] || ''), cdate: inpEl(ct[1], 'date'), notes: h('textarea', { rows: 2 }, a.notes || ''),
    budget: inpEl(c.budget || '', 'number'), actual: inpEl(c.actual || '', 'number'),
  };
  const pd = a.pred_detail || a.predecessor_detail || [];
  const sd = a.successor_detail || [];
  const others = acts().filter(x => x.id !== id);
  const psel = h('select', {}, ...others.map(x => h('option', { value: x.code }, `${x.code}  ${x.name}`)));
  const ptype = selEl([['FS', 'FS'], ['SS', 'SS'], ['FF', 'FF'], ['SF', 'SF']], 'FS');
  const plag = inpEl(0, 'number');
  const predRows = pd.map(p => tr('', td(p.code, 'code'), td(p.type), td(p.lag, 'num'),
    td(h('button', { class: 'btn small danger', title: 'Remove link', onclick: guard(async () => {
      await api('DELETE', `/api/projects/${S.pid}/logic?pred=${encodeURIComponent(p.code)}&succ=${encodeURIComponent(a.code)}&type=${p.type}`);
      await afterEdit();
    }) }, '✕'))));
  const body = h('div', { class: 'ins-body' },
    h('h2', {}, 'Dates'),
    tbl(['Planned', '', '', 'Late', '', '', 'Float', 'Critical'], [tr('', td(fmtD(a.start)), td('→'), td(fmtD(a.finish)), td(fmtD(a.late_start)), td('→'), td(fmtD(a.late_finish)),
      td(fmtN(a.total_float, 1), 'num'), td(a.critical ? 'YES' : 'no'))], null, 'mini'),
    h('h2', {}, 'General'),
    h('div', { class: 'grid2' }, 'Activity', f.name, 'WBS', f.wbs, 'Type', f.type, 'Duration (wd)', f.duration, 'Calendar', f.calendar, 'Responsible', f.responsible),
    h('h2', {}, 'Constraint'),
    h('div', { class: 'grid2' }, 'Type', f.ctype, 'Date', f.cdate),
    h('h2', {}, 'Progress'),
    h('div', { class: 'grid2' }, 'Status', f.status, '% complete', f.pct, 'Actual start', f.astart, 'Actual finish', f.afin),
    h('h2', {}, 'Logic · predecessors'),
    predRows.length ? tbl(['Predecessor', 'Type', 'Lag', ''], predRows, null, 'mini') : h('p', { class: 'muted' }, 'No predecessor — open start'),
    h('div', { class: 'form' }, h('label', { class: 'fld' }, 'Add predecessor', psel), h('label', { class: 'fld' }, 'Type', ptype), h('label', { class: 'fld' }, 'Lag (wd)', plag),
      h('button', { class: 'btn small', onclick: guard(async () => {
        if (!psel.value) return;
        await api('POST', `/api/projects/${S.pid}/logic`, { pred: psel.value, succ: a.code, type: ptype.value, lag: +plag.value });
        await afterEdit();
      }) }, 'Add')),
    h('p', { class: 'muted' }, sd.length ? 'Successors: ' + sd.map(s => `${s.code} (${s.type}${s.lag ? ' ' + s.lag : ''})`).join(', ') : 'No successor — open end'),
    h('h2', {}, 'Cost มูลค่า (THB)'),
    h('div', { class: 'grid2' }, 'Budget', f.budget, 'Actual cost', f.actual),
    h('h2', {}, 'Notes'),
    f.notes);
  const foot = h('div', { class: 'ins-foot' },
    h('button', { class: 'btn danger', onclick: guard(async () => {
      if (!confirm(`Delete activity ${a.code} "${a.name}" and its logic? This cannot be undone.`)) return;
      await api('DELETE', `/api/activities/${id}`);
      box.classList.remove('open'); S.sel = null;
      await afterEdit();
    }) }, 'Delete'),
    h('button', { class: 'btn primary', onclick: guard(async () => {
      const fields = { name: f.name.value, wbs: f.wbs.value || '', type: f.type.value, duration: +f.duration.value, calendar: f.calendar.value || '',
        responsible: f.responsible.value || null, notes: f.notes.value, constraint_type: f.ctype.value, constraint_date: f.cdate.value || null, schedule: false };
      if (f.status.value) fields.status = f.status.value;
      if (f.pct.value !== '' && +f.pct.value !== a.pct) fields.pct = +f.pct.value;
      if (f.astart.value && f.astart.value !== a.actual_start) fields.actual_start = f.astart.value;
      if (f.afin.value && f.afin.value !== a.actual_finish) fields.actual_finish = f.afin.value;
      await api('PATCH', `/api/activities/${id}`, fields);
      const cost = {};
      if (f.budget.value !== '' && +f.budget.value !== (c.budget || 0)) cost.budget = +f.budget.value;
      if (f.actual.value !== '' && +f.actual.value !== (c.actual || 0)) cost.actual = +f.actual.value;
      if (Object.keys(cost).length) await api('PATCH', `/api/activities/${id}/cost`, cost);
      toast('Saved ' + a.code);
      await afterEdit();
    }) }, 'Save'));
  box.replaceChildren(h('div', { class: 'ins-head' }, h('span', { class: 'code' }, a.code), h('b', {}, a.name), statusChip(a.status), h('span', { class: 'spacer' }), closeBtn), body, foot);
  box.classList.add('open');
}

/* ------------------------------------------------------------------ Gantt */
const GCOLS = [['ID', 66], ['Activity', 238], ['Resp.', 66], ['Dur', 40], ['Start', 70], ['Finish', 70], ['TF', 40], ['%', 54]];
const HEAD = 46;

function renderGantt() {
  const rows = S.rows, z = S.zoom;
  let dates = [];
  for (const r of rows) for (const k of ['start', 'finish']) if (r[k]) dates.push(D(r[k]));
  for (const r of acts()) if (r.baseline) dates.push(D(r.baseline.start), D(r.baseline.finish));
  if (!dates.length) dates = [new Date()];
  const x0 = addD(new Date(Math.min(...dates)), -3);
  const end = new Date(Math.max(...dates));
  if (S.project && S.project.must_finish_by && D(S.project.must_finish_by) > end) end.setTime(D(S.project.must_finish_by).getTime());
  const nDays = Math.round((addD(end, 16) - x0) / DAY);
  const dayX = d => Math.round((d - x0) / DAY) * z;
  const isoX = s => dayX(D(s));
  const dcal = S.calendars.find(c => c.is_default);
  const mask = dcal ? dcal.week_mask : '1111100';
  const LW = GCOLS.reduce((a, c) => a + c[1], 0);
  const colg = () => h('colgroup', {}, ...GCOLS.map(c => h('col', { width: c[1] })));
  const hleft = h('div', { class: 'g-hleft', style: `width:${LW + 2}px` }, h('table', {}, colg(), h('tbody', {}, tr('', ...GCOLS.map(c => h('th', {}, c[0]))))));
  const tlIn = h('div', { class: 'g-tl-in', style: `width:${nDays * z}px` });
  const chart = h('div', { class: 'g-chart', style: `left:${LW + 2}px;width:${nDays * z}px` });
  const tb = h('tbody');
  rows.forEach((r, i) => {
    const cls = (r.kind === 'wbs' ? 'wbs' : '') + (r.critical ? ' crit' : '') + (S.sel === r.id ? ' sel' : '');
    if (r.kind === 'wbs') {
      tb.append(h('tr', { class: cls },
        td(r.code, 'code'), td(short(r.name), 'name', { colspan: 3, style: 'padding-left:' + (r.level * 12 + 6) + 'px' }),
        td(fmtD(r.start)), td(fmtD(r.finish)), td('', 'num'), td(pct(r.pct), 'num')));
    } else {
      const trEl = h('tr', { class: cls },
        td(h('b', {}, r.code), 'code'), td(r.name, 'name', { title: r.name }), td(r.responsible || ''), td(r.duration, 'num'), td(fmtD(r.start)), td(fmtD(r.finish)),
        td(r.total_float === null ? '' : fmtN(r.total_float, 0), 'num', { title: 'Total float' }), td(Math.round(r.pct) + '%', 'num'));
      trEl.onclick = () => { S.sel = r.id; openInspector(r.id); };
      tb.append(trEl);
    }
  });
  const left = h('table', { class: 'g-table', style: `width:${LW}px` }, colg(), tb);
  const body = h('div', { class: 'g-body' }, h('div', { style: `position:absolute;left:0;top:0;width:${LW + 2 + nDays * z}px;height:1px` }), chart, left);
  body.onscroll = () => { tlIn.style.transform = `translateX(${-body.scrollLeft}px)`; };
  const wrap = h('div', { class: 'gantt' }, h('div', { class: 'g-head' }, hleft, h('div', { class: 'g-tl' }, tlIn)), body);
  setTimeout(() => {                                   // after the element is attached: rows can be measured
    if (!tb.querySelector('tr')) return;
    const first = tb.querySelector('tr');
    const RH = Math.max(22, first ? Math.round(first.getBoundingClientRect().height) : 26);
    drawHeader(tlIn, nDays, z, x0, mask);
    drawChart(chart, rows, RH, nDays, z, x0, mask, isoX, dayX);
  });
  const setZ = v => { S.zoom = Math.max(3, Math.min(16, v)); localStorage.setItem('ps_zoom', S.zoom); render(); };
  const tools = h('div', { class: 'g-tools' },
    h('button', { class: 'btn small', onclick: () => setZ(S.zoom - 1) }, '−'),
    h('span', { class: 'nowrap muted' }, S.zoom + ' px / day'),
    h('button', { class: 'btn small', onclick: () => setZ(S.zoom + 1) }, '+'),
    h('button', { class: 'btn small', onclick: () => setZ(Math.floor((wrap.clientWidth - LW - 20) / nDays)) }, 'Fit'),
    h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: S.logic ? '' : null,
      onchange: e => { S.logic = e.target.checked; localStorage.setItem('ps_logic', S.logic ? '1' : '0'); render(); } }), 'Logic arrows'),
    h('span', { class: 'muted' }, 'Drag a bar = fix its start (constraint) · drag the right edge = change duration · click a row = details'));
  const png = `/api/projects/${S.pid}/gantt.png?logic=${S.logic ? 1 : 0}${S.baseline ? '&baseline=' + encodeURIComponent(S.baseline) : ''}`;
  return h('div', {},
    head('Gantt Chart', `${acts().length} activities · ${fmtD(S.project && S.project.start)} → ${fmtD(S.project && S.project.finish)}${S.baseline ? ' · baseline ' + S.baseline : ''}`,
      h('button', { class: 'btn', onclick: () => window.open(png) }, 'Export PNG'), h('button', { class: 'btn', onclick: () => exportDlg() }, 'PDF report')),
    tools, wrap);
}

function drawHeader(tl, nDays, z, x0, mask) {
  const s = svgEl('svg', { width: nDays * z, height: HEAD });
  for (let i = 0; i < nDays; i++) if (mask[addD(x0, i).getUTCDay()] === '0') s.append(svgEl('rect', { x: i * z, y: 0, width: z, height: HEAD, fill: '#F3F5F7' }));
  for (let i = 0; i < nDays; i++) {
    const d = addD(x0, i), x = i * z;
    if (d.getUTCDate() === 1 || i === 0) {
      s.append(svgEl('line', { x1: x, y1: 0, x2: x, y2: HEAD, stroke: '#B9BEC5' }));
      s.append(txt(x + 4, 17, `${MON[d.getUTCMonth()]} ${d.getUTCFullYear()}`, '#153451', 11, 'bold'));
    }
    if (d.getUTCDay() === 1 || z >= 9) {
      s.append(svgEl('line', { x1: x, y1: 24, x2: x, y2: HEAD, stroke: '#DDE1E5' }));
      if (z >= 6) s.append(txt(x + 3, 39, String(d.getUTCDate()), '#3A3F47', 10));
    }
  }
  tl.append(s);
}

function drawChart(chart, rows, RH, nDays, z, x0, mask, isoX, dayX) {
  const H = rows.length * RH;
  const s = svgEl('svg', { width: nDays * z, height: H, style: `height:${H}px` });
  s.append(svgEl('defs', {}, svgEl('marker', { id: 'arr', viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' },
    svgEl('path', { d: 'M0,0 L10,5 L0,10 z', fill: '#595959' }))));
  const shade = [];
  for (let i = 0; i < nDays; i++) if (mask[addD(x0, i).getUTCDay()] === '0') shade.push(svgEl('rect', { x: i * z, y: 0, width: z, height: H, fill: '#F3F5F7' }));
  s.append(...shade);
  for (let i = 0; i <= rows.length; i++) s.append(svgEl('line', { x1: 0, y1: i * RH + 0.5, x2: nDays * z, y2: i * RH + 0.5, stroke: '#F0F2F4' }));
  const p = S.project || {};
  const dd = p.data_date ? D(p.data_date) : null;
  if (dd) { s.append(svgEl('line', { x1: dayX(dd) + z, y1: 0, x2: dayX(dd) + z, y2: H, stroke: '#00B050', 'stroke-dasharray': '5 4', 'stroke-width': 1.4 }));
    s.append(txt(dayX(dd) + z + 4, 11, 'Data date ' + fmtD(p.data_date), '#008000', 10, 'bold')); }
  if (p.must_finish_by) { const mx = dayX(D(p.must_finish_by)) + z;
    s.append(svgEl('line', { x1: mx, y1: 0, x2: mx, y2: H, stroke: '#C00000', 'stroke-dasharray': '2 3', 'stroke-width': 1.4 }));
    s.append(txt(mx - 4, 24, 'Must finish by ' + fmtD(p.must_finish_by), '#C00000', 10, 'bold', 'end')); }
  const today = new Date(); today.setUTCHours(0, 0, 0, 0);
  if (today >= x0 && today <= addD(x0, nDays)) s.append(svgEl('line', { x1: dayX(today), y1: 0, x2: dayX(today), y2: H, stroke: '#989AA5' }));
  if (S.logic) {
    rows.forEach((r, i) => {
      if (r.kind !== 'activity') return;
      for (const pd of r.pred_detail || []) {
        const pi = rows.findIndex(x => x.kind === 'activity' && x.code === pd.code);
        if (pi < 0 || pi === i || !rows[pi].start) continue;
        const pr = rows[pi], y1 = pi * RH + RH / 2, y2 = i * RH + RH / 2;
        let ax, bx, bus;
        if (pd.type === 'SS') { ax = isoX(pr.start); bx = isoX(r.start); bus = ax - 8; }
        else if (pd.type === 'FF') { ax = isoX(pr.finish) + z; bx = isoX(r.finish) + z; bus = ax + 8; }
        else if (pd.type === 'SF') { ax = isoX(pr.start); bx = isoX(r.finish) + z; bus = ax - 8; }
        else { ax = isoX(pr.finish) + z; bx = isoX(r.start); bus = ax + 8; }
        s.append(svgEl('path', { d: `M${ax},${y1} L${bus},${y1} L${bus},${y2} L${bx},${y2}`, fill: 'none', stroke: '#595959', 'stroke-width': 1, 'marker-end': 'url(#arr)', opacity: 0.85 }));
        if (pd.lag) s.append(txt(bus + 2, (y1 + y2) / 2 + 4, String(pd.lag), '#3A3F47', 9));
      }
    });
  }
  rows.forEach((r, i) => {
    const y = i * RH;
    if (r.kind === 'wbs') {
      if (r.start) { const a = isoX(r.start), b = isoX(r.finish) + z, m = y + RH / 2;
        s.append(svgEl('path', { d: `M${a},${m + 4} L${a},${m} L${b},${m} L${b},${m + 4}`, fill: 'none', stroke: '#000', 'stroke-width': 1.4 })); }
      return;
    }
    if (!r.start) return;
    const x = isoX(r.start), w = Math.max(z, isoX(r.finish) + z - x), barH = RH - 12, by = y + 6;
    if (r.baseline) s.append(svgEl('rect', { x: isoX(r.baseline.start), y: y + RH - 7, width: Math.max(z, isoX(r.baseline.finish) + z - isoX(r.baseline.start)), height: 3, fill: '#7F7F7F' }));
    if (r.type === 'start_milestone' || r.type === 'finish_milestone') {
      const cx = x + z / 2, cy = y + RH / 2;
      s.append(svgEl('path', { d: `M${cx},${cy - 6} L${cx + 6},${cy} L${cx},${cy + 6} L${cx - 6},${cy} z`, fill: r.critical ? '#C00000' : '#2F5597' }));
      return;
    }
    const g = svgEl('g', { class: 'g-bar' + (r.status === 'completed' ? ' done' : '') });
    g.append(svgEl('rect', { x, y: by, width: w, height: barH, rx: 2, fill: r.critical ? '#C00000' : '#2F5597',
      stroke: r.type === 'loe' ? '#000' : null, 'stroke-dasharray': r.type === 'loe' ? '3 2' : null }));
    if (r.pct > 0) g.append(svgEl('rect', { x, y: by, width: Math.max(2, w * Math.min(100, r.pct) / 100), height: barH, rx: 2, fill: r.status === 'completed' ? '#548235' : '#3BCEBD' }));
    if (r.constraint) g.append(svgEl('circle', { cx: x, cy: by + barH / 2, r: 3.2, fill: '#126D74', stroke: '#fff', 'stroke-width': 1 }));
    if (z >= 10 && w > 60) g.append(txt(x + 4, by + barH - 3, String(Math.round(r.duration)), '#000', 10));
    g.addEventListener('pointerdown', e => startDrag(e, r, g, x, w, z));
    s.append(g);
  });
  chart.append(s);
}

function startDrag(e, r, g, x, w, z) {
  if (r.status === 'completed' || e.button !== 0) return;
  const local = e.clientX - g.ownerSVGElement.getBoundingClientRect().left;
  const grab = Math.min(9, Math.max(4, w * 0.3));                 // right-edge grab zone, never more than 30 % of a short bar
  const mode = local > x + w - grab ? 'resize' : 'move';
  const sx = e.clientX;
  let ghost = null, tip = null, dx = 0;
  const base = g.querySelector('rect');
  try { g.setPointerCapture(e.pointerId); } catch { /* ignore */ }
  g.classList.add('ghost');
  const move = ev => {
    dx = Math.round((ev.clientX - sx) / z);
    if (!ghost && Math.abs(ev.clientX - sx) < 3) return;
    if (!ghost) {
      ghost = svgEl('rect', { y: +base.getAttribute('y'), height: +base.getAttribute('height'), rx: 2, fill: 'none', stroke: '#126D74', 'stroke-width': 2, 'stroke-dasharray': '4 2' });
      tip = h('div', { class: 'g-tip' });
      document.body.append(tip);
      g.ownerSVGElement.append(ghost);
    }
    const ns = iso(addD(D(r.start), dx)), nf = iso(addD(D(r.finish), dx));
    ghost.setAttribute('x', mode === 'move' ? x + dx * z : x);
    ghost.setAttribute('width', Math.max(z, mode === 'resize' ? w + dx * z : w));
    tip.textContent = `${r.code}  ${fmtD(ns)} → ${fmtD(nf)}  (${dx >= 0 ? '+' : ''}${dx} d${mode === 'resize' ? '' : ' shift'})`;
    tip.style.left = ev.clientX + 14 + 'px';
    tip.style.top = ev.clientY - 30 + 'px';
  };
  const up = async () => {
    g.removeEventListener('pointermove', move); g.removeEventListener('pointerup', up); g.removeEventListener('pointercancel', up);
    if (ghost) ghost.remove();
    if (tip) tip.remove();
    g.classList.remove('ghost');
    if (!dx) { S.sel = r.id; openInspector(r.id); return; }
    try {
      await api('POST', `/api/activities/${r.id}/drag`, mode === 'move' ? { start: iso(addD(D(r.start), dx)) } : { finish: iso(addD(D(r.finish), dx)) });
      await refresh(true);
      if (mode === 'move') toast(`${r.code}: start fixed at ${fmtD(iso(addD(D(r.start), dx)))} (constraint "start on") — clear it in the row details to let logic drive again`);
    } catch (err) { toast(err.message, true); }
  };
  g.addEventListener('pointermove', move); g.addEventListener('pointerup', up); g.addEventListener('pointercancel', up);
  e.preventDefault();
}

/* ------------------------------------------------------------------ S-curve chart */
const tri = (x, y) => `M${x},${y - 6} L${x + 6},${y + 5} L${x - 6},${y + 5} z`;

function scurveChart(sc, W, H) {
  if (!sc || !sc.daily || !sc.daily.length) return h('p', { class: 'muted' }, 'No schedule yet.');
  if (!sc.bac && !sc.ev && !sc.ac)                                          // nothing cost-loaded: no misleading empty grid
    return h('div', { class: 'dropzone' }, h('div', {}, h('b', {}, 'ยังไม่ได้ใส่มูลค่างาน · no budget loaded')),
      h('div', { style: 'margin:4px 0 10px' }, 'ใส่มูลค่ารายกิจกรรมหรือรายหัวข้อ WBS แล้ว S-Curve และ SPI/CPI จะคำนวณให้ทันที'),
      h('button', { class: 'btn primary', onclick: () => go('cost') }, 'เปิดหน้า Cost มูลค่างาน'));
  const pl = 62, pr = 16, pt = 16, pb = 34;
  const x0 = D(sc.daily[0].date), n = sc.daily.length;
  const ymax = Math.max(sc.bac, sc.ev, sc.ac, 1) * 1.08;
  const X = d => pl + ((d - x0) / DAY) * (W - pl - pr) / n;
  const Y = v => pt + (H - pt - pb) * (1 - v / ymax);
  const s = svgEl('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}` });
  for (let k = 0; k <= 4; k++) {
    const y = Y(ymax * k / 4);
    s.append(svgEl('line', { x1: pl, y1: y, x2: W - pr, y2: y, stroke: '#E3E6EA' }), txt(pl - 6, y + 4, fmtN(ymax * k / 4, ymax < 10 ? 1 : 0), '#3A3F47', 11, null, 'end'));
  }
  let lastM = -1;
  for (let i = 0; i < n; i++) {
    const d = addD(x0, i);
    if (d.getUTCMonth() !== lastM) { lastM = d.getUTCMonth(); s.append(txt(X(d) + 3, H - 14, MON[lastM] + ' ' + String(d.getUTCFullYear()).slice(2), '#3A3F47', 11)); }
  }
  let line = '';
  sc.daily.forEach((r, i) => { line += (i ? 'L' : 'M') + X(D(r.date)).toFixed(1) + ',' + Y(r.pv).toFixed(1) + ' '; });
  s.append(svgEl('path', { d: `${line}L${X(addD(x0, n - 1)).toFixed(1)},${Y(0)} L${pl},${Y(0)} z`, fill: '#DBEFF6', opacity: 0.8 }));
  s.append(svgEl('path', { d: line, fill: 'none', stroke: '#153451', 'stroke-width': 2.4 }));
  const dd = D(sc.data_date);
  if (dd && dd >= x0 && dd <= addD(x0, n - 1)) s.append(svgEl('line', { x1: X(dd), y1: pt, x2: X(dd), y2: H - pb, stroke: '#00B050', 'stroke-dasharray': '5 4', 'stroke-width': 1.3 }));
  const close = sc.ac && sc.ev && Math.abs(Y(sc.ev) - Y(sc.ac)) < 11;      // side by side when the two values nearly coincide
  if (dd && sc.ac) s.append(svgEl('path', { d: tri(X(dd) + (close ? 8 : 0), Y(sc.ac)), fill: '#6E7B8B', stroke: '#fff' }));
  if (dd && sc.ev) s.append(svgEl('rect', { x: X(dd) - (close ? 13 : 5), y: Y(sc.ev) - 5, width: 10, height: 10, fill: '#126D74', stroke: '#fff' }));
  s.append(svgEl('line', { x1: pl, y1: H - pb, x2: W - pr, y2: H - pb, stroke: '#989AA5' }), svgEl('line', { x1: pl, y1: pt, x2: pl, y2: H - pb, stroke: '#989AA5' }));
  const dot = (c, shape) => h('i', { class: 'dot' + (shape ? ' ' + shape : ''), style: shape === 'sq' ? 'background:' + c : shape === 'tri' ? null : 'background:' + c });
  return h('div', {}, s, h('div', { class: 'legend' },
    h('span', {}, h('i', { style: 'background:#153451' }), `Planned Value (PV) · แผน ${fmtB(sc.pv)} = ${pct(sc.planned_pct)}`),
    h('span', {}, dot('#126D74', 'sq'), `Earned Value (EV) · ผลงานจริง ${fmtB(sc.ev)} = ${pct(sc.earned_pct)}`),
    h('span', {}, dot('#6E7B8B', 'tri'), `Actual Cost (AC) · ต้นทุนจริง ${fmtB(sc.ac)}`),
    h('span', {}, h('i', { style: 'background:#00B050;height:0;border-top:2px dashed #00B050' }), `Data date ${fmtD(sc.data_date)}`)));
}

/* ------------------------------------------------------------------ cost */
function spreadDlg(wbsCode, label) {
  const total = h('input', { type: 'number', min: 0, placeholder: 'THB' });
  const rule = h('select', {}, h('option', { value: 'duration' }, 'By duration (working days)'), h('option', { value: 'equal' }, 'Equal share'), h('option', { value: 'weight' }, 'By activity weight'));
  const overlay = h('div', { class: 'overlay', style: 'position:fixed;inset:0;background:rgba(0,0,0,.35);z-index:70;display:flex;align-items:center;justify-content:center',
    onclick: e => { if (e.target === overlay) overlay.remove(); } },
    h('div', { class: 'panel', style: 'width:440px' }, h('h2', {}, `Budget of ${label}`),
      h('p', { class: 'muted' }, 'The amount replaces the THB budget of every duration activity under this heading (milestones get no value). Other resources assigned to those activities are not touched.'),
      h('div', { class: 'form' }, h('label', { class: 'fld' }, 'Budget (THB)', total), h('label', { class: 'fld' }, 'Spread rule', rule)),
      h('div', { style: 'display:flex;gap:8px;margin-top:12px;justify-content:flex-end' },
        h('button', { class: 'btn', onclick: () => overlay.remove() }, 'Cancel'),
        h('button', { class: 'btn primary', onclick: guard(async () => {
          const r = await api('POST', `/api/projects/${S.pid}/cost/spread`, { wbs: wbsCode, total: +total.value, rule: rule.value });
          overlay.remove();
          toast(`Spread ฿${fmtN(r.total)} over ${r.n_activities} activities`);
          await refresh();
        }) }, 'Apply'))));
  document.body.append(overlay);
  total.focus();
}

function renderCost() {
  const c = S.cost, sc = S.scurve;
  if (!c) return h('div', { class: 'warn' }, 'No cost data');
  const total = c.summary.total;
  const sumOf = w => {
    const ids = new Set(acts().filter(a => a.wbs === w.code || String(a.wbs || '').startsWith(w.code + '.')).map(a => a.id));
    return c.activities.filter(a => ids.has(a.id)).reduce((o, a) => ({ b: o.b + (a.budget || 0), a: o.a + (a.actual || 0) }), { b: 0, a: 0 });
  };
  const wRows = wbsRows().map(w => {
    const sm = sumOf(w);
    return tr(w.code.includes('.') ? '' : 'wbs', td(w.code, 'code'), td(short(w.name), '', { style: 'padding-left:' + (w.level * 12 + 6) + 'px' }), td(w.n_activities, 'num'),
      editCell(sm.b, () => { spreadDlg(w.code, `${w.code} ${short(w.name)}`); }, { cls: 'num right', show: v => fmtB(v), title: 'Click to set this heading\u2019s budget and spread it over its activities' }),
      td(fmtB(sm.a), 'num'), td(total.budget_cost ? (sm.b / total.budget_cost * 100).toFixed(1) + '%' : '', 'num'));
  });
  const aRows = acts().map(r => {
    const a = c.activities.find(x => x.id === r.id) || {};
    return tr(r.critical ? 'crit' : '', td(r.wbs || '', 'code'), td(r.code, 'code'), td(r.name, 'name'), td(r.duration, 'num'),
      editCell(a.budget || 0, v => saveCost(r.id, { budget: v }), { num: true, cls: 'num right', type: 'number', show: v => fmtN(v) }),
      editCell(a.actual || 0, v => saveCost(r.id, { actual: v }), { num: true, cls: 'num right', type: 'number', show: v => fmtN(v) }),
      td(fmtN((a.budget || 0) * (a.pct || 0) / 100), 'num'), td(pct(a.pct), 'num'));
  });
  return h('div', {},
    head('Cost มูลค่างาน', `Budget and actual cost per activity in THB · data date ${fmtD(c.data_date)} · click a heading\u2019s budget to spread it over its activities by duration`,
      h('button', { class: 'btn', onclick: () => spreadDlg('', 'the whole project') }, 'Spread project budget…'), h('button', { class: 'btn', onclick: () => go('scurve') }, 'S-Curve →')),
    h('div', { class: 'kpis' },
      kpi('Budget · BAC', fmtB(total.budget_cost), `${c.activities.filter(a => a.budget).length} of ${acts().length} activities loaded`),
      kpi('Earned · EV', fmtB(sc ? sc.ev : null), pct(sc ? sc.earned_pct : null)), kpi('Actual · AC', fmtB(total.actual_cost)),
      kpi('CPI', sc && sc.cpi > 0 ? sc.cpi.toFixed(2) : '–', 'Earned ÷ Actual'), kpi('EAC', fmtB(sc ? sc.eac : null), sc && sc.eac !== null ? `VAC ${fmtB(sc.vac)}` : 'Needs CPI')),
    h('h2', {}, 'By WBS heading · มูลค่าตามหัวข้องาน'),
    tbl(['WBS', 'Heading', 'Activities', 'Budget (THB)', 'Actual (THB)', '% of budget'], wRows,
      [tr('sum', td(''), td('Total'), td(acts().length, 'num'), td(fmtB(total.budget_cost), 'num'), td(fmtB(total.actual_cost), 'num'), td('100%', 'num'))]),
    h('h2', {}, 'By activity · มูลค่ารายกิจกรรม'),
    tbl(['WBS', 'ID', 'Activity', 'Dur', 'Budget (THB)', 'Actual (THB)', 'Earned', '%'], aRows));
}

/* ------------------------------------------------------------------ resources */
function renderResources() {
  const res = S.resources || [], assigns = S.assignments || [], usage = S.usage || {};
  const saveRes = guard(async (id, f) => { await api('PATCH', `/api/resources/${id}`, f); await refresh(true); });
  const rRows = res.map(r => tr('',
    editCell(r.code, v => saveRes(r.id, { code: v }), { cls: 'code' }), editCell(r.name, v => saveRes(r.id, { name: v })),
    editCell(r.rtype, v => saveRes(r.id, { rtype: v }), { options: [['labor', 'labor'], ['nonlabor', 'non-labor']], raw: r.rtype, show: () => r.rtype }),
    editCell(r.unit, v => saveRes(r.id, { unit: v }), { options: [['h', 'h'], ['d', 'd'], ['ea', 'ea']], raw: r.unit, show: () => r.unit }),
    editCell(r.rate, v => saveRes(r.id, { rate: v }), { num: true, cls: 'num right', type: 'number', show: v => fmtN(v, 2), title: 'Cost per unit in THB' }),
    editCell(r.max_per_day === null || r.max_per_day === undefined ? '' : r.max_per_day, v => saveRes(r.id, { max_per_day: v === null ? 'none' : v }), { num: true, cls: 'num right', type: 'number' }),
    td(h('button', { class: 'btn small danger', onclick: guard(async () => { if (confirm(`Delete resource ${r.code}?`)) { await api('DELETE', `/api/resources/${r.id}`); refresh(); } }) }, '✕'))));
  const nCode = inpEl(''), nName = inpEl(''), nRate = inpEl(0, 'number');
  const nUnit = selEl([['h', 'h'], ['d', 'd'], ['ea', 'ea']], 'h'), nType = selEl([['labor', 'labor'], ['nonlabor', 'non-labor']], 'labor');
  nCode.placeholder = 'Code'; nName.placeholder = 'Resource name';
  const aAct = h('select', {}, ...acts().map(a => h('option', { value: a.code }, `${a.code}  ${a.name}`)));
  const aRes = h('select', {}, ...res.map(r => h('option', { value: r.code }, `${r.code}  ${r.name}`)));
  const aB = inpEl(0, 'number'), aA = inpEl(0, 'number');
  const xRows = assigns.map(x => tr('', td(x.activity, 'code'), td(x.resource), td(x.unit), td(fmtN(x.rate, 2), 'num'),
    editCell(x.budget_units, v => saveAssign(x, { budget_units: v }), { num: true, cls: 'num right', type: 'number' }),
    editCell(x.actual_units, v => saveAssign(x, { budget_units: x.budget_units, actual_units: v }), { num: true, cls: 'num right', type: 'number' }),
    td(fmtB(x.budget_units * x.rate), 'num'), td(fmtB(x.actual_units * x.rate), 'num'),
    td(h('button', { class: 'btn small danger', onclick: guard(async () => { await api('DELETE', `/api/projects/${S.pid}/assignments?activity=${encodeURIComponent(x.activity)}&resource=${encodeURIComponent(x.resource)}`); refresh(); }) }, '✕'))));
  const wk = usage.weekly || [];
  const ucols = wk.length ? Object.keys(wk[0]) : [];
  const uRows = wk.slice(0, 400).map(u => tr('', ...ucols.map(k => td(typeof u[k] === 'number' ? fmtN(u[k], 1) : u[k], typeof u[k] === 'number' ? 'num' : '',
    { style: /over/i.test(k) && u[k] ? 'color:var(--pink);font-weight:bold' : null }))));
  return h('div', {},
    head('Resources ทรัพยากร', 'Labour, material and expenses with a rate per unit · cost = units × rate',
      h('button', { class: 'btn', onclick: () => go('cost') }, 'Cost มูลค่างาน →')),
    h('h2', {}, 'Resources'),
    tbl(['Code', 'Name', 'Type', 'Unit', 'Rate (THB)', 'Max / day', ''], rRows),
    h('div', { class: 'form', style: 'margin:8px 0 18px' }, h('label', { class: 'fld' }, 'Code', nCode), h('label', { class: 'fld' }, 'Name', nName), h('label', { class: 'fld' }, 'Type', nType),
      h('label', { class: 'fld' }, 'Unit', nUnit), h('label', { class: 'fld' }, 'Rate (THB)', nRate),
      h('button', { class: 'btn primary', onclick: guard(async () => {
        await api('POST', `/api/projects/${S.pid}/resources`, { name: nName.value.trim(), code: nCode.value.trim() || null, type: nType.value, unit: nUnit.value, rate: +nRate.value });
        nName.value = ''; nCode.value = ''; refresh();
      }) }, 'Add resource')),
    h('h2', {}, 'Assignments · การจัดสรรทรัพยากร'),
    tbl(['Activity', 'Resource', 'Unit', 'Rate', 'Budget units', 'Actual units', 'Budget THB', 'Actual THB', ''], xRows),
    h('div', { class: 'form', style: 'margin:8px 0 18px' }, h('label', { class: 'fld' }, 'Activity', aAct), h('label', { class: 'fld' }, 'Resource', aRes),
      h('label', { class: 'fld' }, 'Budget units', aB), h('label', { class: 'fld' }, 'Actual units', aA),
      h('button', { class: 'btn primary', onclick: guard(async () => {
        await api('POST', `/api/projects/${S.pid}/assignments`, { activity: aAct.value, resource: aRes.value, budget_units: +aB.value, actual_units: +aA.value });
        refresh();
      }) }, 'Assign')),
    h('h2', {}, 'Weekly loading · ปริมาณการใช้ทรัพยากรรายสัปดาห์' + (usage.n_over_allocation_days ? ` · ${usage.n_over_allocation_days} day(s) over the maximum` : '')),
    wk.length ? tbl(ucols.map(k => k.replace(/_/g, ' ')), uRows) : h('p', { class: 'muted' }, 'No loading — assign a resource with budget units first.'),
    (usage.over_allocation || []).length ? h('div', {}, h('h2', {}, 'Over-allocation · ใช้เกินกำลัง'),
      tbl(['Resource', 'Date', 'Units / day', 'Maximum / day'], usage.over_allocation.map(o => tr('crit', td(o.resource, 'code'), td(fmtD(o.date)), td(fmtN(o.units, 1), 'num'), td(fmtN(o.max_per_day, 1), 'num'))))) : null);
}
const saveAssign = guard(async (x, f) => { await api('POST', `/api/projects/${S.pid}/assignments`, Object.assign({ activity: x.activity, resource: x.resource }, f)); await refresh(true); });

/* ------------------------------------------------------------------ S-curve page */
function renderScurve() {
  const sc = S.scurve;
  const b = S.baseline ? '?baseline=' + encodeURIComponent(S.baseline) : '';
  return h('div', {},
    head('S-Curve', `Planned Value from the ${S.baseline ? 'baseline "' + S.baseline + '"' : 'current schedule'} · EV and AC read at the data date`,
      h('a', { class: 'btn', href: `/api/projects/${S.pid}/scurve.png${b}` }, 'Export PNG'), h('button', { class: 'btn', onclick: () => exportDlg() }, 'PDF report')),
    h('div', { class: 'panel' }, scurveChart(sc, 980, 380)),
    h('div', { class: 'kpis' }, kpi('BAC · budget', fmtB(sc ? sc.bac : null)), kpi('PV · planned', fmtB(sc ? sc.pv : null), pct(sc ? sc.planned_pct : null)),
      kpi('EV · earned', fmtB(sc ? sc.ev : null), pct(sc ? sc.earned_pct : null)), kpi('AC · actual', fmtB(sc ? sc.ac : null)),
      kpi('SPI', sc && sc.spi !== null && sc.spi !== undefined ? sc.spi.toFixed(3) : '–', sc && sc.spi < 1 ? 'Behind plan' : 'On / ahead of plan'),
      kpi('CPI', sc && sc.cpi > 0 ? sc.cpi.toFixed(3) : '–', 'Earned ÷ actual'), kpi('EAC', fmtB(sc ? sc.eac : null), 'BAC ÷ CPI'), kpi('VAC', fmtB(sc ? sc.vac : null), 'BAC − EAC')),
    h('h2', {}, 'Monthly · รายเดือน'),
    tbl(['Month', 'PV this month', 'PV cumulative', 'PV %', 'EV (at data date)', 'AC (at data date)'], ((sc && sc.monthly) || []).map(m => tr(m.is_data_date ? 'sum' : '',
      td(m.label + (m.is_data_date ? '  ◀ data date' : '')), td(fmtB(m.pv_month), 'num'), td(fmtB(m.pv_cum), 'num'),
      td(sc.bac ? (m.pv_cum / sc.bac * 100).toFixed(1) + '%' : '', 'num'), td(m.ev === null || m.ev === undefined ? '' : fmtB(m.ev), 'num'),
      td(m.ac === null || m.ac === undefined ? '' : fmtB(m.ac), 'num')))),
    sc && sc.unscheduled_budget ? h('p', { class: 'warn' }, `${fmtB(sc.unscheduled_budget)} belongs to activities without dates (not scheduled yet).`) : null,
    h('p', { class: 'muted' }, 'PV spreads each activity\u2019s budget evenly over its working days on its own calendar. EV = budget × % complete and AC = actual cost, both read at the data date (one point — no history of past data dates yet).'));
}

/* ------------------------------------------------------------------ baselines */
function renderBaselines() {
  const cmp = S._cmp;
  const name = h('input', { type: 'text', value: 'BL' + (S.baselines.length + 1), style: 'width:150px' });
  const selB = h('select', {}, ...S.baselines.map(b => h('option', { value: b.name, selected: b.name === S._cmpName ? '' : null }, b.name)));
  let cmpBox;
  if (!cmp) {
    cmpBox = h('p', { class: 'muted' }, S.baselines.length ? 'Comparing…' : 'Save a baseline first, then compare the current schedule against it.');
    if (S.baselines.length && !S._cmpBusy) {
      S._cmpBusy = true;
      const firstB = S.baselines[0].name;
      api('GET', `/api/projects/${S.pid}/baselines/${encodeURIComponent(firstB)}/compare`).then(r => { S._cmp = r; S._cmpName = firstB; S._cmpBusy = false; if (S.view === 'baselines') render(); })
        .catch(e => { S._cmpBusy = false; toast(e.message, true); });
    }
  }
  else {
    const fv = cmp.project_finish_variance;
    cmpBox = h('div', {},
      h('div', { class: 'kpis' }, kpi('Baseline finish', fmtD(cmp.project_baseline_finish)), kpi('Current finish', fmtD(cmp.project_current_finish)),
        kpi('Finish variance', fv === null ? '–' : (fv > 0 ? '+' : '') + fv + ' wd', fv > 0 ? 'Late against the baseline' : 'On or ahead of the baseline', fv > 0 ? 'var(--pink)' : null),
        kpi('SPI', cmp.spi === null ? '–' : cmp.spi, `Earned ${pct(cmp.earned_pct)} · planned ${pct(cmp.planned_pct)}`),
        kpi('Late / on time / early', `${cmp.counts.late} / ${cmp.counts.on_time} / ${cmp.counts.early}`, `${cmp.n_compared} activities compared`)),
      tbl(['ID', 'Activity', 'Baseline start', 'Baseline finish', 'Current start', 'Current finish', 'Start var.', 'Finish var.', 'Baseline TF', 'TF'],
        cmp.activities.map(a => tr(a.finish_variance > 0 ? 'crit' : '', td(a.code, 'code'), td(a.name, 'name'), td(fmtD(a.baseline_start)), td(fmtD(a.baseline_finish)),
          td(fmtD(a.start)), td(fmtD(a.finish)), varCell(a.start_variance), varCell(a.finish_variance), td(fmtN(a.baseline_float, 0), 'num'), td(fmtN(a.total_float, 0), 'num')))),
      cmp.not_in_baseline && cmp.not_in_baseline.length ? h('p', { class: 'muted' }, 'Not in baseline: ' + cmp.not_in_baseline.join(', ')) : null);
  }
  const rows = S.baselines.map(b => tr('', td(h('b', {}, b.name)), td(fmtD(b.data_date)), td(fmtD(b.start)), td(fmtD(b.finish)), td(b.n_activities, 'num'),
    td(b.created_at ? fmtD(b.created_at.slice(0, 10)) + ' ' + b.created_at.slice(11, 16) : ''),
    td(h('span', { class: 'nowrap' },
      h('button', { class: 'btn small', onclick: () => { S.baseline = b.name; localStorage.setItem('ps_baseline', S.baseline); refresh(); } }, S.baseline === b.name ? 'Shown in Gantt ✓' : 'Show in Gantt'), ' ',
      h('button', { class: 'btn small danger', onclick: guard(async () => {
        if (!confirm(`Delete baseline ${b.name}?`)) return;
        await api('DELETE', `/api/projects/${S.pid}/baselines/${encodeURIComponent(b.name)}`);
        if (S.baseline === b.name) { S.baseline = ''; localStorage.setItem('ps_baseline', ''); }
        S._cmp = null; refresh();
      }) }, 'Delete')))));
  return h('div', {},
    head('Baselines แผนเดิม', 'A baseline is a snapshot of the schedule used for variance and the S-Curve',
      h('div', { class: 'form' }, name, h('button', { class: 'btn primary', onclick: guard(async () => {
        await api('POST', `/api/projects/${S.pid}/baselines`, { name: name.value.trim() }); toast('Baseline saved'); refresh();
      }) }, 'Save current schedule as baseline'))),
    h('h2', {}, 'Saved baselines'),
    tbl(['Name', 'Data date', 'Start', 'Finish', 'Activities', 'Saved', ''], rows),
    h('h2', {}, 'Compare · เปรียบเทียบกับแผนเดิม'),
    h('div', { class: 'form', style: 'margin-bottom:12px' }, h('label', { class: 'fld' }, 'Baseline', selB),
      h('button', { class: 'btn primary', onclick: guard(async () => {
        S._cmp = await api('GET', `/api/projects/${S.pid}/baselines/${encodeURIComponent(selB.value)}/compare`); S._cmpName = selB.value; render();
      }) }, 'Compare')),
    cmpBox);
}

/* ------------------------------------------------------------------ PDF export dialog */
function exportDlg() {
  const doc = inpEl(''), author = inpEl('');
  const notes = h('textarea', { rows: 3, placeholder: 'Assumption lines shown in the report (one per line)', style: 'width:100%' });
  const fin = h('input', { type: 'checkbox' });
  const link = h('div', { style: 'margin-top:8px' });
  const overlay = h('div', { class: 'overlay', style: 'position:fixed;inset:0;background:rgba(0,0,0,.35);z-index:70;display:flex;align-items:center;justify-content:center',
    onclick: e => { if (e.target === overlay) overlay.remove(); } },
    h('div', { class: 'panel', style: 'width:min(480px,94vw)' }, h('h2', {}, 'Project schedule · PDF'),
      h('div', { class: 'form' }, h('label', { class: 'fld' }, 'Document number', doc),
        h('label', { class: 'fld' }, 'Prepared by (optional)', author),
        h('label', { class: 'check', style: 'margin-bottom:2px' }, fin, ' Final (no DRAFT watermark)'),
        h('label', { class: 'fld', style: 'width:100%' }, 'Assumptions / notes', notes)),
      h('p', { class: 'muted' }, `Baseline: ${S.baseline || 'none'} · Document number is optional.`),
      h('div', { style: 'display:flex;gap:8px;margin-top:12px;align-items:center;flex-wrap:wrap' }, h('button', { class: 'btn', onclick: () => overlay.remove() }, 'Close'),
        h('button', { class: 'btn primary', onclick: guard(async () => {
          const res = await api('POST', `/api/projects/${S.pid}/export`, { fmt: 'pdf', doc_no: doc.value.trim() || null, final: fin.checked, baseline: S.baseline || null,
            logic: true, prepared_by: author.value.trim(), notes: notes.value.split('\n').filter(x => x.trim()) });
          link.textContent = '';
          link.append(h('a', { href: res.url, target: '_blank', style: 'font-weight:bold' }, `Open PDF · ${res.name} (${res.n_pages} pages)`));
        }) }, 'Create PDF'), link)));
  document.body.append(overlay);
  doc.focus();
}

/* ------------------------------------------------------------------ settings */
function renderSettings() {
  const p = S.project || {}, full = S.projects.find(x => x.id === S.pid) || {};
  const f = { name: inpEl(p.name), status: selEl(['planned', 'active', 'on_hold', 'completed'].map(s => [s, s]), full.status),
    start: inpEl(p.plan_start || '', 'date'), dd: inpEl(p.data_date || '', 'date'), must: inpEl(p.must_finish_by || '', 'date'),
    cm: selEl([['longest_path', 'longest path (P6 default)'], ['total_float', 'total float ≤ 0']], p.critical_method), desc: h('textarea', { rows: 3, style: 'width:100%' }, p.description || '') };
  const defName = (S.calendars.find(c => c.is_default) || {}).name || '';
  const defSel = selEl(S.calendars.map(c => [c.name, c.name]), defName);
  const makeDef = h('input', { type: 'checkbox', checked: '' });
  const cRows = S.calendars.map(c => {
    const wkOpts = [['mon-fri', 'Mon–Fri (5d)'], ['mon-sat', 'Mon–Sat (6d)'], ['sun-thu', 'Sun–Thu'], ['7d', 'All week (7d)']].filter(o => o[0] !== c.week_mask);
    const wk = selEl(wkOpts.concat([[c.week_mask, c.week_days || c.week_mask]]), c.week_mask);
    const hol = h('textarea', { rows: 2, style: 'width:100%;min-width:260px' }, (c.holidays || []).join(', '));
    return tr('', td([h('b', {}, c.name), ' ', c.is_default ? h('span', { class: 'chip ip' }, 'default') : '']), td(wk, '', { style: 'white-space:normal' }),
      td(hol, '', { style: 'white-space:normal' }), td(c.n_activities, 'num'),
      td(h('button', { class: 'btn small', onclick: guard(async () => {
        await api('POST', `/api/projects/${S.pid}/calendars`, { name: c.name, week_mask: wk.value, holidays: hol.value, set_default: makeDef.checked && defSel.value === c.name });
        toast('Calendar saved'); await runSchedule(true); loadProjects();
      }) }, 'Save')));
  });
  const nName = inpEl(''), nWk = selEl([['mon-fri', 'Mon–Fri'], ['mon-sat', 'Mon–Sat'], ['7d', 'All week']], 'mon-fri');
  nName.placeholder = 'Calendar name';
  const file = h('input', { type: 'file', accept: '.csv,.xlsx,.xls,.xml,.json' });
  const impName = inpEl('');
  impName.placeholder = 'New project name (blank = new)';
  return h('div', {},
    head('Settings ตั้งค่า', 'Project fields, calendars, import and export'),
    h('div', { class: 'cols' },
      h('div', { class: 'panel' }, h('h2', {}, 'Project'),
        h('div', { class: 'grid2' }, 'Name', f.name, 'Status', f.status, 'Plan start', f.start, 'Data date (status date)', f.dd, 'Must finish by', f.must, 'Critical by', f.cm, 'Description', f.desc),
        h('div', { style: 'margin-top:10px;display:flex;gap:8px' }, h('button', { class: 'btn primary', onclick: guard(async () => {
          await api('PATCH', `/api/projects/${S.pid}`, { name: f.name.value.trim(), status: f.status.value, must_finish_by: f.must.value || 'none' });
          await api('POST', `/api/projects/${S.pid}/schedule`, f.dd.value ? { data_date: f.dd.value } : {});
          await loadProjects(); toast('Saved'); refresh();
        }) }, 'Save and reschedule'))),
      h('div', { class: 'panel' }, h('h2', {}, 'Import / Export'),
        h('p', { class: 'muted' }, 'Import replaces the activities of the target: a CSV / XLSX table, MS Project XML (also read by Primavera P6) or a pmsched JSON backup. Leave the name blank to create a new project.'),
        h('div', { class: 'form' }, h('label', { class: 'fld' }, 'File', file), h('label', { class: 'fld' }, impName),
          h('button', { class: 'btn primary', onclick: guard(async () => {
            const f0 = file.files[0];
            if (!f0) return toast('Choose a file first', true);
            const buf = new Uint8Array(await f0.arrayBuffer());
            let bin = '';
            for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
            const r = await api('POST', '/api/import', { filename: f0.name, content_b64: btoa(bin), name: impName.value.trim() || null });
            toast('Imported into project ' + r.project_id);
            await loadProjects(); S.pid = r.project_id; go('activities');
          }) }, 'Import')),
        h('div', { style: 'display:flex;gap:6px;flex-wrap:wrap;margin-top:12px' },
          ...['xlsx', 'mspdi', 'json', 'csv'].map(fm => h('button', { class: 'btn', onclick: guard(async () => {
            const r = await api('POST', `/api/projects/${S.pid}/export`, { fmt: fm }); window.open(r.url, '_blank');
          }) }, 'Export ' + fm.toUpperCase())),
          h('button', { class: 'btn primary', onclick: () => exportDlg() }, 'PDF report')))),
    h('div', { class: 'panel', style: 'margin-top:18px' }, h('h2', {}, 'Calendars ปฏิทินทำงาน'),
      tbl(['Calendar', 'Working days', 'Holidays (YYYY-MM-DD, comma separated or range 2027-04-13..2027-04-15)', 'Activities', ''], cRows),
      h('div', { class: 'form', style: 'margin-top:10px' }, h('label', { class: 'check' }, makeDef, ' Make this the project default: '), defSel,
        h('label', { class: 'fld' }, 'New calendar', nName), h('label', { class: 'fld' }, 'Working days', nWk),
        h('button', { class: 'btn primary', onclick: guard(async () => {
          await api('POST', `/api/projects/${S.pid}/calendars`, { name: nName.value.trim(), week_mask: nWk.value }); nName.value = ''; toast('Calendar added'); refresh();
        }) }, 'Add calendar'))),
    h('div', { class: 'panel danger-zone', style: 'margin-top:18px' }, h('h2', {}, 'Danger zone'),
      h('p', { class: 'muted' }, `Database file: ${S.dbPath} · a daily copy is kept in data/backups/`),
      h('button', { class: 'btn danger', onclick: guard(async () => {
        if (!confirm(`Delete the project "${p.name}" with ALL its activities, baselines and cost?`)) return;
        if (!confirm('Really delete? This cannot be undone from the UI.')) return;
        await api('DELETE', `/api/projects/${S.pid}`);
        await loadProjects(); S.pid = null; location.hash = '#/';
      }) }, 'Delete this project')));
}

/* ------------------------------------------------------------------ header wiring + boot */
$('#project').onchange = e => { S.pid = +e.target.value; go('dashboard'); };
$('#baseline').onchange = e => { S.baseline = e.target.value; localStorage.setItem('ps_baseline', S.baseline); refresh(true); };
$('#auto').onchange = e => { S.auto = e.target.checked; localStorage.setItem('ps_auto', S.auto ? '1' : '0'); };
$('#run').onclick = () => guard(runSchedule)();
document.addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); guard(runSchedule)(); } });
window.addEventListener('hashchange', () => { guard(route)(); });
const syncTop = () => document.documentElement.style.setProperty('--top-h', $('.top').offsetHeight + 'px');
window.addEventListener('resize', syncTop);

(async () => {
  $('#auto').checked = S.auto;
  try { const hlt = await api('GET', '/api/health'); S.dbPath = hlt.db; }
  catch (e) { document.body.append(h('div', { class: 'warn', style: 'padding:20px' }, 'API not reachable: ' + e.message)); return; }
  await loadProjects();
  route();
  syncTop();
})();
