// One screen: every action calls the JSON API and redraws in place.
const view = document.getElementById('view');
const dialog = document.getElementById('dialog');
const S = { data: null, progress: null, tab: 'week', week: null, poll: null, drag: null, live: null, pending: false };
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const PHASES = {
  base: ['Base', 'Getting used to regular running. Mostly easy, one tempo.'],
  build: ['Build', 'Distance rises. Threshold reps and intervals build speed.'],
  peak: ['Peak', 'Biggest weeks. Marathon-pace running and the longest long runs.'],
  taper: ['Taper', 'Distance drops so you arrive fresh. A little speed stays.'],
};

// ---------------------------------------------------------------- helpers

const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const num = (value, digits = 0) => Number(value).toFixed(digits).replace(/\.0$/, '');
const asDate = (iso) => new Date(`${iso}T12:00:00`);
const shortDate = (iso) => asDate(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
const longDate = (iso) => asDate(iso).toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' });
const clock = (seconds) => {
  const s = Math.round(seconds);
  return `${Math.floor(s / 3600)}:${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
};

async function api(method, path, body) {
  const options = { method, headers: {} };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error('The app is not responding. Check it is still running.');
  }
  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && data.sign_in) throw Object.assign(new Error(data.detail), { signIn: true });
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'That did not work. Try again.');
  return data;
}

function toast(text, isError = false) {
  const item = document.createElement('div');
  item.className = `toast${isError ? ' error' : ''}`;
  item.textContent = text;
  document.getElementById('toasts').append(item);
  setTimeout(() => item.remove(), isError ? 7000 : 3500);
}

async function refresh() {
  S.data = await api('GET', `/api/state${S.week ? `?week=${S.week}` : ''}`);
  if (S.tab === 'progress') S.progress = await api('GET', '/api/progress');
  render();
}

// Run a change, then redraw from fresh data. Errors are shown, never thrown at the user.
async function act(work, doneText) {
  try {
    await work();
    await refresh();
    if (doneText) toast(doneText);
    return true;
  } catch (error) {
    if (error.signIn) showSignIn();
    else toast(error.message, true);
    return false;
  }
}

function showSignIn(message) {
  disconnectLive();
  if (dialog.open) dialog.close();
  clearInterval(S.poll);
  S.poll = null;
  S.data = null;
  document.getElementById('tabs').hidden = true;
  document.getElementById('sync-pill').hidden = true;
  document.getElementById('race-name').textContent = 'Marathon plan';
  document.getElementById('race-sub').textContent = '';
  view.innerHTML = `<h1>Sign in</h1>${message ? `<div class="banner"><span>${esc(message)}</span></div>` : ''}
    <form class="card" data-form="signin"><label class="field"><span>Password</span>
      <input type="password" name="password" autocomplete="current-password" required autofocus></label>
      <button>Sign in</button></form>`;
  view.querySelector('input[name=password]').focus();
}

function findSession(id) {
  for (const day of S.data.week.days) {
    const session = day.sessions.find((s) => s.id === id);
    if (session) return { session, day };
  }
  return null;
}

const kindClass = (s) => (s.sport === 'strength' ? 'strength' : s.hard ? 'hard' : ['race', 'tuneup'].includes(s.kind) ? 'race' : s.kind);

// ---------------------------------------------------------------- shared blocks

function fitnessBlock(d) {
  const f = d.fitness;
  const r = d.race;
  const left = r.days_left > 13 ? `${r.weeks_left} weeks` : `${Math.max(r.days_left, 0)} days`;
  const shape = f.marathon
    ? [f.marathon, f.gap_min > 0 ? `${f.gap_min} min off your goal` : 'at or ahead of your goal']
    : ['—', 'needs a recorded 5 km'];
  const tiles = [
    ['Goal', r.goal, `${r.goal_pace} on ${shortDate(r.race_date)}`],
    ['To race day', left, esc(r.name)],
    ['Marathon shape today', shape[0], shape[1]],
    ['Recent weekly distance', `${f.capacity_km} km`, `longest recent run ${f.longest_recent_km} km`],
  ].map(([label, value, note]) => `<div class="tile"><small>${label}</small><b>${value}</b><small>${note}</small></div>`).join('');
  const paces = f.paces ? `<ul class="paces" aria-label="Your training paces">
    <li>Easy <b>${f.paces.easy}</b></li><li>Marathon <b>${f.paces.marathon}</b></li>
    <li>Threshold <b>${f.paces.threshold}</b></li><li>Intervals <b>${f.paces.interval}</b></li></ul>` : '';
  const basis = f.basis ? `<p class="sub">Paces come from your ${esc(f.basis.label.toLowerCase())}: ${f.basis.time} on ${shortDate(f.basis.date)}. Run a faster one and they update.</p>`
    : '<p class="sub">Sync a run of 5 km or more to get paces.</p>';
  return `<div class="tiles">${tiles}</div>${paces}${basis}`;
}

function volumeChart(d) {
  const slots = [
    ...d.history.map((h) => ({ start: h.start, planned: h.planned_km, done: h.done_km, week: null })),
    ...d.weeks.map((w) => ({ start: w.start, planned: w.is_race_week ? w.planned_km - 42.2 : w.planned_km,
      done: w.current ? w.done_km : null, week: w })),
  ];
  const top = Math.max(20, ...slots.flatMap((s) => [s.planned || 0, s.done || 0]));
  const ceiling = Math.ceil(top / 20) * 20;
  const every = slots.length <= 10 ? 1 : slots.length <= 20 ? 2 : 4;
  const cols = slots.map((s) => {
    const lines = [`Week of ${shortDate(s.start)}${s.week ? ` · ${PHASES[s.week.phase][0]}` : ''}`];
    if (s.planned) lines.push(`Planned ${num(s.planned)} km${s.week && s.week.is_race_week ? ' + race' : ''}`);
    if (s.done !== null) lines.push(`Done ${num(s.done, 1)} km`);
    if (s.week && s.week.event) lines.push(esc(s.week.event.name));
    const bars = (s.planned ? `<i class="p" style="height:${(s.planned / ceiling * 100).toFixed(1)}%"></i>` : '')
      + (s.done ? `<i class="d" style="height:${(s.done / ceiling * 100).toFixed(1)}%"></i>` : '');
    const attrs = s.week ? `data-action="open-week" data-week="${s.start}"` : 'disabled';
    return `<button type="button" class="col${s.week && s.week.current ? ' now' : ''}" ${attrs} aria-label="${lines.join('. ')}">
      <span class="tip">${lines.join('<br>')}</span>${bars}</button>`;
  }).join('');
  const labels = slots.map((s, i) => `<span${i % (every * 2) ? ' class="dense"' : ''}>${i % every ? '' : shortDate(s.start)}</span>`).join('');
  const grid = [50, 100].map((p) => `<div class="grid" style="bottom:${p}%"><span>${Math.round(ceiling * p / 100)}</span></div>`).join('');
  return `<div class="legend"><span><i style="background:var(--planned)"></i>Planned km</span>
    <span><i style="background:var(--done)"></i>Done km</span></div>
    <div class="plot">${grid}<div class="cols">${cols}</div></div><div class="xaxis">${labels}</div>`;
}

// ---------------------------------------------------------------- this week

function sessionCard(s, day) {
  const movable = !s.fixed && (!day.past || s.status === 'missed');
  const classes = ['session', kindClass(s), `is-${s.status}`].join(' ');
  const size = s.sport === 'strength' ? `${s.minutes} <small>min</small>` : `${num(s.km, 1)} <small>km</small>`;
  const detail = s.sport === 'strength' ? `${s.lines.length} exercises` : s.hard || s.kind === 'tuneup' ? s.lines.join(' · ') : s.effort;
  let state = '';
  const runs = s.sport === 'run' ? day.runs : [];
  if (s.status === 'done') {
    const actual = runs.map((r) => `${num(r.km, 1)} km${r.pace ? ` · ${r.pace}` : ''} <span class="sub">— ${esc(r.name)}</span>`).join('<br>');
    state = `<div class="state ok"><b>✓ Done</b> ${actual || 'ticked off'}${s.feel ? ` · felt ${s.feel}` : ''}</div>`;
  } else if (s.status === 'missed') {
    state = '<div class="state miss"><b>Not done</b> — open it to move, skip or tick it off</div>';
  } else if (s.status === 'skipped') {
    state = '<div class="state">Skipped</div>';
  }
  return `<button type="button" class="${classes}" data-action="open-session" data-id="${esc(s.id)}" ${movable ? 'draggable="true"' : ''}>
    <span><b>${esc(s.title)}</b>${s.edited ? ' <span class="tag">Edited</span>' : ''}
      ${s.pace ? `<p class="pace">${s.pace}</p>` : ''}<p>${esc(detail)}</p></span>
    <span class="km">${size}</span>${state}</button>`;
}

function dayRow(day) {
  const runSession = day.sessions.find((s) => s.sport === 'run');
  const slots = day.sessions.map((s) => sessionCard(s, day));
  if (!runSession) {
    if (day.runs.length) {
      slots.unshift(...day.runs.map((r) => `<div class="extra"><b>✓ Ran</b> ${num(r.km, 1)} km${r.pace ? ` · ${r.pace}` : ''} <span class="sub">— ${esc(r.name)}</span></div>`));
    } else {
      const label = day.unavailable ? 'Not available' : day.easy_only ? 'Rest (easy days only)' : 'Rest';
      const add = day.past || day.unavailable ? '' : `<button type="button" class="quiet small" data-action="add-run" data-date="${day.date}">Add a run</button>`;
      slots.unshift(`<div class="rest"><span>${label}</span>${add}</div>`);
    }
  }
  return `<li class="day${day.today ? ' today' : ''}" data-date="${day.date}" ${day.past ? '' : 'data-drop'}>
    <div class="when"><b>${day.name.slice(0, 3)}</b><span>${shortDate(day.date)}</span>${day.today ? '<br><span class="tag">Today</span>' : ''}</div>
    <div class="slots">${slots.join('')}</div></li>`;
}

function adjustPanel(w) {
  const boxes = w.days.map((day) => `<label><input type="checkbox" name="days" value="${day.weekday}"
    ${day.unavailable && !(w.input.days || []).includes(day.weekday) && w.input.days ? '' : 'checked'} ${day.past ? 'disabled' : ''}>${DAYS[day.weekday]}</label>`).join('');
  const runs = ['', 2, 3, 4, 5, 6, 7].map((n) => `<option value="${n}" ${String(w.input.runs || '') === String(n) ? 'selected' : ''}>${n || 'Plan decides'}</option>`).join('');
  return `<details class="card" ${w.adjusted ? 'open' : ''}><summary>How much can you train this week?</summary>
    <form data-form="adjust">
    <p class="sub">Change any of these and the days still ahead are rebuilt: long run and key session first.</p>
    <span class="field"><b>Days I can run</b></span><div class="daypick">${boxes}</div>
    <div class="fields">
      <label class="field"><span>Number of runs</span><select name="runs">${runs}</select></label>
      <label class="field"><span>Total for the week (km)</span><input type="number" name="total_km" min="0" max="250" step="1"
        inputmode="numeric" value="${w.input.total_km ?? ''}" placeholder="${num(w.planned_km)}"></label>
    </div>
    <div class="row"><button>Rebuild this week</button>
      ${w.adjusted || w.edited ? '<button type="button" class="quiet" data-action="reset-week">Back to the standard week</button>' : ''}</div>
    </form></details>`;
}

function weekView(d) {
  const w = d.week;
  if (!w) {
    return `${fitnessBlock(d)}<div class="banner"><span>This race date has passed. Add your next marathon in Settings to build a new plan.</span>
      <a class="button" href="#/settings">Open settings</a></div>`;
  }
  const index = d.weeks.findIndex((x) => x.start === w.start);
  const previous = index > 0 ? `<a href="#" data-action="open-week" data-week="${d.weeks[index - 1].start}">← Earlier</a>` : '';
  const next = index + 1 < d.weeks.length ? `<a href="#" data-action="open-week" data-week="${d.weeks[index + 1].start}">Later →</a>` : '';
  const back = w.current ? '' : '<a href="#" data-action="open-week" data-week="">This week</a>';
  let tags = `<span class="tag">${PHASES[w.phase][0]}</span>`;
  if (w.cutback) tags += ' <span class="tag">Easier week</span>';
  if (w.adjusted || w.edited) tags += ' <span class="tag">Adjusted</span>';
  const total = w.is_race_week ? `${num(w.planned_km - 42.2)} km + the race` : `${num(w.planned_km)} km`;
  let summary = `${w.run_count} runs`;
  if (w.long_km) summary += ` · long run ${num(w.long_km)} km`;
  if (w.hard.length) summary += ` · ${w.hard.length} hard session${w.hard.length > 1 ? 's' : ''}`;
  if (w.strength_count) summary += ` · ${w.strength_count} strength`;
  const started = w.start <= d.today;
  const share = w.planned_km ? Math.min(100, w.done_km / w.planned_km * 100) : 0;
  const progress = started
    ? `<div class="meter" role="img" aria-label="${num(w.done_km, 1)} of ${num(w.planned_km)} km done"><i style="width:${share.toFixed(0)}%"></i></div>
       <p><b>${num(w.done_km, 1)} km done</b> of ${total} · ${summary}</p>`
    : `<p><b>${total}</b> · ${summary}</p>`;
  const verdict = d.verdict && w.current ? `<div class="banner info"><span><b>${esc(d.verdict.headline)}.</b> ${d.verdict.lines.map(esc).join(' ')}</span></div>` : '';
  const proposals = w.proposals.map((p) => `<div class="banner"><span>${esc(p.text)}</span>
    <button type="button" data-action="accept-move" data-id="${esc(p.session_id)}" data-date="${p.to}">Move it</button>
    <button type="button" class="quiet" data-action="skip-session" data-id="${esc(p.session_id)}">Skip it</button></div>`).join('');
  const why = [...w.why, ...(w.note ? [w.note] : [])].map((text) => `<div class="banner info"><span>${esc(text)}</span></div>`).join('');
  const checkins = d.checkins.filter((c) => c.active).map((c) => `<div class="banner info"><span><b>${esc(c.label)}</b>
    ${c.from === c.to ? shortDate(c.from) : `${shortDate(c.from)} – ${shortDate(c.to)}`}${c.note ? ` — ${esc(c.note)}` : ''}</span>
    <button type="button" class="quiet small" data-action="remove-checkin" data-id="${c.id}">Remove</button></div>`).join('');
  const noRuns = d.fitness.run_count ? '' : `<div class="banner"><span>No runs stored yet, so this is a starter plan. Connect Strava and it rebuilds around your real training.</span>
    <a class="button" href="#/settings">Connect</a></div>`;
  return `<h1>${w.current ? 'What to run this week' : 'Looking ahead'}</h1>${noRuns}${fitnessBlock(d)}${verdict}${proposals}
    <div class="weekhead"><h2>Week ${w.number} of ${w.total}</h2>${tags}
      <span class="sub">${shortDate(w.start)} – ${shortDate(w.end)}</span><span class="weeknav">${previous}${back}${next}</span></div>
    <p class="sub">${PHASES[w.phase][1]}</p>${progress}${why}${checkins}
    <ul class="days">${w.days.map(dayRow).join('')}</ul>
    <p class="sub" style="margin-top:.6rem">Tap a session for the full workout, to tick it off, change it or send it to your watch. Drag a session to another day to move it.</p>
    <div class="row" style="margin-top:1rem"><button type="button" data-action="check-in">Check in: niggle, ill, tired, away…</button></div>
    ${adjustPanel(w)}
    <h2>The whole build-up</h2><div class="card">${volumeChart(d)}
      <p class="sub" style="margin-top:.6rem">Select a week to open it. <a href="#/plan">See every week as a table</a>.</p></div>`;
}

// ---------------------------------------------------------------- plan

function planView(d) {
  if (!d.weeks.length) return weekView(d);
  const c = d.comparison;
  const compare = c.rows.map((r) => `<tr><th scope="row">${esc(r.label)}</th><td>${esc(r.ideal)}</td><td>${esc(r.now)}</td><td>${esc(r.peak)}</td></tr>`).join('');
  const rows = d.weeks.map((w) => {
    const label = PHASES[w.phase][0] + (w.cutback ? ' · easier' : '') + (w.adjusted || w.edited ? ' · adjusted' : '');
    const total = w.is_race_week ? `${num(w.planned_km - 42.2)} + race` : num(w.planned_km);
    const keys = [...w.hard.map((t) => t.toLowerCase()), ...(w.event ? [esc(w.event.name)] : [])].join(', ') || '—';
    return `<tr class="link${w.current ? ' now' : ''}" data-action="open-week" data-week="${w.start}" tabindex="0">
      <td><a href="#" data-action="open-week" data-week="${w.start}">Week ${w.number}</a><br><span class="sub">${shortDate(w.start)}</span></td>
      <td>${label}</td><td class="n">${total}</td><td class="n">${w.long_km ? num(w.long_km) : '—'}</td>
      <td class="n">${w.run_count}</td><td>${keys}</td></tr>`;
  }).join('');
  const approach = d.approaches[d.race.approach];
  const notes = d.plan.notes.map((n) => `<div class="banner"><span>${esc(n)}</span></div>`).join('');
  return `<h1>Plan to race day</h1>${fitnessBlock(d)}
    <h2>A typical week for your goal, and yours</h2>
    <div class="scroll"><table class="compare"><thead><tr><th></th>${c.columns.map((x) => `<th>${esc(x)}</th>`).join('')}</tr></thead>
      <tbody>${compare}</tbody></table></div>
    <p class="sub">The goal column is what runners at that level typically do; treat it as a direction, not this plan's target.</p>
    ${notes}
    <h2>Every week</h2>
    <p class="sub">Approach: <b>${esc(approach.label)}</b>. ${esc(approach.about)} <a href="#/settings">Change</a></p>
    <div class="card" style="margin-top:.6rem">${volumeChart(d)}</div>
    <div class="scroll"><table><thead><tr><th>Week</th><th>Phase</th><th class="n">Total km</th><th class="n">Long run</th>
      <th class="n">Runs</th><th>Key sessions</th></tr></thead><tbody>${rows}</tbody></table></div>
    <details><summary>How this plan is worked out</summary><ul>
      <li>Your paces and “marathon shape” come from your fastest recorded 5 km (a 5 km inside a longer run counts), and from your tune-up race once you have run it. The marathon figure assumes you build the endurance to match that speed.</li>
      <li>Weekly distance starts from what you have actually been running and grows three weeks out of four at the rate your approach sets, up to the biggest week you chose in Settings.</li>
      <li>The long run grows from your longest run of the last 30 days. A jump of more than 10% in a single run was the load measure most linked to injury in a 5,200-runner study (Frandsen et al., 2025); the faster approaches knowingly go past that.</li>
      <li>Most running is easy, with one or two harder sessions a week. The last ${d.plan.phases.taper} week${d.plan.phases.taper > 1 ? 's' : ''} taper the distance down while keeping some speed.</li>
      <li>Weeks ahead are recomputed from your real runs each time you open the app. The current week, and any week you edit, stays as you left it; only the days still ahead are re-planned when you check in or change what you can do.</li>
    </ul></details>`;
}

// ---------------------------------------------------------------- progress

function lineChart(points, goalSeconds, goalText) {
  const W = 640, H = 250, left = 48, right = 78, top = 14, bottom = 28;
  const values = points.flatMap((p) => [p.best_s, p.recent_s]).filter(Boolean).concat(goalSeconds);
  const step = 900 * Math.max(1, Math.ceil((Math.max(...values) - Math.min(...values)) / 900 / 6));
  const low = Math.floor(Math.min(...values) / step) * step - (Math.min(...values) % step === 0 ? step : 0);
  const high = Math.ceil(Math.max(...values) / step) * step;
  const x = (i) => left + (points.length === 1 ? (W - left - right) / 2 : i * (W - left - right) / (points.length - 1));
  const y = (v) => top + (high - v) / (high - low) * (H - top - bottom);
  const label = (v) => `${Math.floor(v / 3600)}:${String(Math.round((v % 3600) / 60)).padStart(2, '0')}`;
  let grid = '';
  for (let v = low; v <= high; v += step) {
    grid += `<line class="gridline" x1="${left}" x2="${W - right}" y1="${y(v)}" y2="${y(v)}"/><text x="${left - 6}" y="${y(v) + 4}" text-anchor="end">${label(v)}</text>`;
  }
  const path = (key) => {
    let out = '', pen = false;
    points.forEach((p, i) => {
      if (!p[key]) { pen = false; return; }
      out += `${pen ? 'L' : 'M'}${x(i).toFixed(1)} ${y(p[key]).toFixed(1)} `;
      pen = true;
    });
    return out;
  };
  const last = points[points.length - 1];
  const end = (key, color) => (last[key] ? `<circle cx="${x(points.length - 1)}" cy="${y(last[key])}" r="5" fill="${color}" stroke="var(--surface)" stroke-width="2"/>` : '');
  const apart = last.recent_s && Math.abs(y(last.recent_s) - y(last.best_s)) > 13;
  const every = Math.max(1, Math.ceil(points.length / 7));
  const ticks = points.map((p, i) => (i % every ? '' : `<text x="${x(i)}" y="${H - 8}" text-anchor="middle">${shortDate(p.week)}</text>`)).join('');
  return `<div class="legend"><span><i style="background:var(--series-1)"></i>From your fastest 5 km so far</span>
      <span><i style="background:var(--series-2)"></i>From your last 6 weeks only</span><span><i class="dash"></i>Goal ${goalText}</span></div>
    <div class="linechart" data-chart><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Predicted marathon time by week, against a goal of ${goalText}">
      ${grid}${ticks}
      <line x1="${left}" x2="${W - right}" y1="${y(goalSeconds)}" y2="${y(goalSeconds)}" stroke="var(--muted)" stroke-width="1.5" stroke-dasharray="6 4"/>
      <text x="${W - right + 8}" y="${y(goalSeconds) + 4}">Goal ${goalText.slice(0, -3)}</text>
      <path d="${path('recent_s')}" fill="none" stroke="var(--series-2)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
      <path d="${path('best_s')}" fill="none" stroke="var(--series-1)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
      ${end('recent_s', 'var(--series-2)')}${end('best_s', 'var(--series-1)')}
      <text x="${W - right + 8}" y="${y(last.best_s) + 4}" style="fill:var(--text);font-weight:600">${label(last.best_s)}</text>
      ${apart ? `<text x="${W - right + 8}" y="${y(last.recent_s) + 4}">${label(last.recent_s)}</text>` : ''}
      <line class="cross" x1="0" x2="0" y1="${top}" y2="${H - bottom}" stroke="var(--muted)" stroke-width="1" visibility="hidden"/>
      <rect class="hit" x="${left}" y="${top}" width="${W - left - right}" height="${H - top - bottom}" fill="transparent"/>
    </svg><div class="tipbox"></div></div>`;
}

function attachChartHover() {
  const chart = view.querySelector('[data-chart]');
  if (!chart || !S.progress) return;
  const points = S.progress.prediction;
  const svg = chart.querySelector('svg');
  const cross = chart.querySelector('.cross');
  const tip = chart.querySelector('.tipbox');
  const W = 640, left = 48, right = 78;
  const move = (event) => {
    const box = svg.getBoundingClientRect();
    const px = (event.clientX - box.left) / box.width * W;
    const i = Math.max(0, Math.min(points.length - 1, Math.round((px - left) / ((W - left - right) / Math.max(1, points.length - 1)))));
    const cx = points.length === 1 ? left + (W - left - right) / 2 : left + i * (W - left - right) / (points.length - 1);
    const p = points[i];
    cross.setAttribute('x1', cx); cross.setAttribute('x2', cx); cross.setAttribute('visibility', 'visible');
    tip.innerHTML = `Week of ${shortDate(p.week)}<br>Fastest 5 km so far ${p.five_k} → ${p.best}${p.recent ? `<br>Last 6 weeks → ${p.recent}` : ''}`;
    tip.style.display = 'block';
    const at = cx / W * box.width;
    tip.style.left = `${Math.min(Math.max(0, at + 10), box.width - tip.offsetWidth)}px`;
    tip.style.top = '0px';
  };
  svg.addEventListener('pointermove', move);
  svg.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); tip.style.display = 'none'; });
}

function progressView(d) {
  const p = S.progress;
  if (!p) return '<p class="sub">Loading…</p>';
  const chart = p.prediction.length
    ? `<div class="card">${lineChart(p.prediction, p.race.goal_s, p.race.goal)}
        <details><summary>Show as a table</summary><div class="scroll"><table><thead><tr><th>Week</th><th class="n">Fastest 5 km so far</th>
        <th class="n">Predicted marathon</th><th class="n">From last 6 weeks</th></tr></thead><tbody>
        ${p.prediction.slice().reverse().map((x) => `<tr><td>${shortDate(x.week)}</td><td class="n">${x.five_k}</td><td class="n">${x.best}</td><td class="n">${x.recent || '—'}</td></tr>`).join('')}
        </tbody></table></div></details></div>`
    : '<div class="banner"><span>No 5 km recorded yet. Sync a run of 5 km or more and the prediction appears.</span></div>';
  const pbs = p.pbs.length ? `<div class="scroll"><table><thead><tr><th>Distance</th><th class="n">Fastest</th><th>When</th><th class="n">Before that</th>
      <th class="n">Times improved</th></tr></thead><tbody>${p.pbs.map((b) => `<tr><th scope="row">${b.label}</th><td class="n"><b>${b.time}</b></td>
      <td>${shortDate(b.date)} ${asDate(b.date).getFullYear()} · ${b.strava_id ? `<a href="https://www.strava.com/activities/${b.strava_id}" target="_blank" rel="noopener">${esc(b.name)}</a>` : esc(b.name)}</td>
      <td class="n">${b.previous || '—'}</td><td class="n">${b.improvements - 1}</td></tr>`).join('')}</tbody></table></div>`
    : '<p class="sub">No best efforts read yet.</p>';
  const weeks = p.weeks.map((w) => `<tr><td>${shortDate(w.start)}</td><td class="n">${w.planned_km === null ? '—' : num(w.planned_km)}</td>
    <td class="n">${num(w.done_km, 1)}</td><td class="n">${w.sessions_planned ? `${w.sessions_done} of ${w.sessions_planned}` : '—'}</td></tr>`).join('');
  const verdict = p.verdict ? `<div class="banner info"><span><b>${esc(p.verdict.headline)}</b> (week of ${shortDate(p.verdict.week_start)}). ${p.verdict.lines.map(esc).join(' ')}</span></div>` : '';
  return `<h1>Progress</h1>${verdict}
    <h2>Predicted marathon time</h2>${chart}
    <p class="sub">This is the marathon your 5 km speed is worth if your endurance catches up with it; the plan's distance is what closes that gap.</p>
    <h2>Personal bests</h2>${pbs}
    <h2>Planned and done</h2>
    <p>${p.streak ? `<b>${p.streak} week${p.streak > 1 ? 's' : ''} in a row</b> at 90% or more of the plan.` : 'Finish a planned week at 90% or more to start a streak.'}</p>
    <div class="card">${volumeChart(d)}</div>
    <div class="scroll"><table><thead><tr><th>Week</th><th class="n">Planned km</th><th class="n">Done km</th><th class="n">Sessions</th></tr></thead>
      <tbody>${weeks}</tbody></table></div>
    <details data-load="runs"><summary>Recent runs</summary><div data-runs class="scroll"><p class="sub">Loading…</p></div></details>`;
}

// ---------------------------------------------------------------- settings

function goalForm(race, approaches, isNew) {
  const r = race || { name: '', race_date: '', goal: '', approach: 'standard', max_days: 6, peak_km: '', long_run_day: 6, strength_per_week: 2 };
  const cards = Object.entries(approaches).map(([key, a]) => `<label><input type="radio" name="approach" value="${key}" ${r.approach === key ? 'checked' : ''}>
    <b>${esc(a.label)}</b><small>${esc(a.about)}</small></label>`).join('');
  const options = (values, selected, label = (v) => v) => values.map((v) => `<option value="${v}" ${String(selected) === String(v) ? 'selected' : ''}>${label(v)}</option>`).join('');
  const days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
  return `<form class="card" data-form="race" data-id="${isNew ? '' : r.id}">
    <div class="fields">
      <label class="field"><span>Race name</span><input type="text" name="name" required maxlength="80" value="${esc(r.name)}"></label>
      <label class="field"><span>Race date</span><input type="date" name="race_date" required value="${esc(r.race_date)}"></label>
      <label class="field"><span>Goal time</span><input type="text" name="goal" required placeholder="3:15:00" value="${esc(r.goal)}"><small>hours:minutes:seconds</small></label>
    </div>
    <span class="field"><b>How hard to push</b></span><div class="cards">${cards}</div>
    <div class="fields">
      <label class="field"><span>Most days a week I'll run</span><select name="max_days">${options([3, 4, 5, 6, 7], r.max_days)}</select>
        <small>The plan adds days as distance grows, up to this.</small></label>
      <label class="field"><span>Biggest week (km)</span><input type="number" name="peak_km" min="20" max="300" step="1" value="${r.peak_km ?? ''}">
        <small>Leave empty to build towards what the goal usually takes.</small></label>
      <label class="field"><span>Long run day</span><select name="long_run_day">${options([0, 1, 2, 3, 4, 5, 6], r.long_run_day, (v) => days[v])}</select></label>
      <label class="field"><span>Strength sessions a week</span><select name="strength_per_week">${options([0, 1, 2, 3], r.strength_per_week)}</select></label>
    </div>
    <div class="row"><button>${isNew ? 'Create plan' : 'Save and rebuild plan'}</button></div></form>`;
}

function settingsView(d) {
  const sync = d.sync;
  const when = (s) => (s.last_sync ? `Last sync ${new Date(s.last_sync.at).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}: ${esc(s.last_sync.detail || s.last_sync.state)}` : 'Not synced yet.');
  const span = (s) => (s.count ? `${s.count} runs (${shortDate(s.first)} ${asDate(s.first).getFullYear()} to ${shortDate(s.last)} ${asDate(s.last).getFullYear()})` : 'No runs yet');
  let strava;
  if (!sync.strava.configured) {
    strava = '<p>Add <code>STRAVA_CLIENT_ID</code> and <code>STRAVA_CLIENT_SECRET</code> to <code>.env</code>, restart the app, then connect here.</p>';
  } else if (!sync.strava.connected) {
    strava = '<p><a class="button" href="/strava/connect">Connect Strava</a></p><p class="sub">You approve access on strava.com and come straight back here.</p>';
  } else {
    strava = `<div class="row"><button type="button" data-action="sync" data-source="strava">Sync Strava now</button>
      <button type="button" class="quiet" data-action="sync" data-source="strava" data-full="1">Re-read all history</button>
      <a href="/strava/connect">Reconnect</a></div>`;
  }
  const garmin = sync.garmin.configured
    ? '<div class="row"><button type="button" data-action="sync" data-source="garmin">Sync Garmin now</button></div>'
    : '<p class="sub">Add <code>GARMIN_PERSONAL_API_KEY</code> to <code>.env</code> to sync Garmin directly. If your Garmin uploads to Strava you do not need it.</p>';
  const events = d.events.map((e) => `<form class="card" data-form="event" data-id="${e.id}" style="margin-bottom:.5rem"><div class="fields">
      <label class="field"><span>Race</span><input type="text" name="name" required value="${esc(e.name)}"></label>
      <label class="field"><span>Date</span><input type="date" name="date" required value="${e.date}"></label>
      <label class="field"><span>Distance (km)</span><input type="number" name="distance_km" step="0.1" min="1" max="50" value="${e.distance_km}"></label>
      <label class="field"><span>Result</span><input type="text" name="result" placeholder="1:35:00" value="${e.typed_result ? esc(e.result) : ''}">
        <small>${e.result && !e.typed_result ? `Read from your run: ${e.result}` : 'Filled in from your run on the day, or type it.'}</small></label></div>
      <div class="row"><button>Save</button><button type="button" class="danger" data-action="remove-event" data-id="${e.id}">Remove</button></div></form>`).join('');
  const races = d.races.map((r) => `<tr><td>${esc(r.name)}</td><td>${shortDate(r.race_date)} ${asDate(r.race_date).getFullYear()}</td><td class="n">${r.goal}</td>
    <td>${r.active ? '<b>Current plan</b>' : `<button type="button" class="quiet small" data-action="activate-race" data-id="${r.id}">Use this plan</button>`}</td>
    <td>${d.races.length > 1 ? `<button type="button" class="danger small" data-action="remove-race" data-id="${r.id}">Remove</button>` : ''}</td></tr>`).join('');
  return `<h1>Settings</h1>
    <h2>Goal and training</h2>${goalForm(d.race, d.approaches, false)}
    <h2>Tune-up race</h2>
    <p class="sub">A shorter race on the way. The plan eases into it, and the result updates your paces.</p>${events}
    <details ${d.events.length ? '' : 'open'}><summary>Add a tune-up race</summary><form class="card" data-form="event" data-id=""><div class="fields">
      <label class="field"><span>Race</span><input type="text" name="name" required value="Half marathon"></label>
      <label class="field"><span>Date</span><input type="date" name="date" required></label>
      <label class="field"><span>Distance (km)</span><input type="number" name="distance_km" step="0.1" min="1" max="50" value="21.1"></label></div>
      <div class="row"><button>Add race</button></div></form></details>
    <h2>Your runs</h2>
    <p class="sub">Stored on this computer only. A run that reaches the app twice is counted once: <b>${sync.combined} runs</b> in total.</p>
    <div class="card"><h3 style="margin-top:0">Strava</h3><p>${span(sync.strava)}. ${sync.strava.connected ? 'Connected.' : 'Not connected.'}</p>
      <p class="sub">${when(sync.strava)}</p>${strava}</div>
    <div class="card" style="margin-top:.6rem"><h3 style="margin-top:0">Garmin</h3><p>${span(sync.garmin)}.</p><p class="sub">${when(sync.garmin)}</p>${garmin}
      <form data-form="fit" style="margin-top:.8rem"><label class="field"><span>Or upload exported FIT files</span>
        <input type="file" name="files" accept=".fit" multiple required></label><button class="quiet">Upload</button>
        ${sync.files ? `<span class="sub"> ${sync.files} from files so far.</span>` : ''}</form></div>
    <h2>Your marathons</h2>
    <div class="scroll"><table><thead><tr><th>Race</th><th>Date</th><th class="n">Goal</th><th></th><th></th></tr></thead><tbody>${races}</tbody></table></div>
    <details><summary>Add another marathon</summary>${goalForm(null, d.approaches, true)}</details>
    ${d.auth && d.auth.enabled ? '<h2>Account</h2><p><button type="button" class="quiet" data-action="sign-out">Sign out</button></p>' : ''}`;
}

// ---------------------------------------------------------------- dialogs

function openDialog(html) {
  dialog.innerHTML = `<button type="button" class="close quiet small" data-action="close-dialog">Close</button>${html}`;
  if (!dialog.open) dialog.showModal();
}

function sessionDialog(id) {
  const found = findSession(id);
  if (!found) return;
  const { session: s, day } = found;
  const w = S.data.week;
  const facts = [longDate(s.date), s.sport === 'strength' ? `about ${s.minutes} min` : `${num(s.km, 1)} km`, s.pace].filter(Boolean).join(' · ');
  const actual = s.sport === 'run' && day.runs.length ? `<p><b>Recorded:</b> ${day.runs.map((r) => `${num(r.km, 2)} km in ${r.time || '—'}${r.pace ? ` (${r.pace})` : ''}`).join(', ')}</p>` : '';
  const radio = (name, value, label, current) => `<label><input type="radio" name="${name}" value="${value}" ${current === value ? 'checked' : ''}>${label}</label>`;
  const stored = ['done', 'skipped'].includes(s.status) && !(s.status === 'done' && day.runs.length && !s.feel && !s.note) ? s.status : (s.status === 'done' ? 'done' : 'planned');
  const status = `<form data-form="status" data-id="${esc(s.id)}"><h3>How did it go?</h3>
    <div class="choice">${radio('status', 'planned', 'Not yet', stored)}${radio('status', 'done', 'Done', stored)}${radio('status', 'skipped', 'Skipped', stored)}</div>
    <div class="choice">${radio('feel', 'easy', 'Felt easy', s.feel)}${radio('feel', 'ok', 'Felt OK', s.feel)}${radio('feel', 'hard', 'Felt hard', s.feel)}</div>
    <label class="field"><span>Note</span><textarea name="note" maxlength="500">${esc(s.note || '')}</textarea></label>
    <button>Save</button></form>`;
  const targets = w.days.filter((x) => !x.past && x.date !== s.date).map((x) => `<option value="${x.date}">${x.name}${x.sessions.some((o) => o.sport === s.sport) ? ' (swap)' : ''}</option>`).join('');
  const canMove = !s.fixed && targets && (!day.past || s.status === 'missed');
  const move = canMove ? `<form data-form="move" data-id="${esc(s.id)}" class="row"><label>Move to <select name="date">${targets}</select></label><button class="quiet">Move</button></form>` : '';
  const kinds = S.data.run_kinds.map((k) => `<option value="${k.kind}" ${k.kind === s.kind ? 'selected' : ''}>${esc(k.label)}</option>`).join('');
  const edit = s.sport === 'run' && !s.fixed && !day.past ? `<form data-form="edit" data-id="${esc(s.id)}"><div class="fields">
      <label class="field"><span>Type of run</span><select name="kind">${kinds}</select></label>
      <label class="field"><span>Distance (km)</span><input type="number" name="km" min="1" max="60" step="1" value="${num(s.km)}"></label></div>
      <div class="row"><button class="quiet">Change this run</button>
      <button type="button" class="danger" data-action="remove-session" data-id="${esc(s.id)}">Make it a rest day</button></div></form>` : '';
  const strengthRemove = s.sport === 'strength' && !day.past ? `<button type="button" class="danger" data-action="remove-session" data-id="${esc(s.id)}">Remove this session</button>` : '';
  const change = move || edit || strengthRemove ? `<hr><h3>Change it</h3>${move}${edit}${strengthRemove}` : '';
  const watch = s.sport === 'run' && s.kind !== 'race' ? `<hr><h3>Send to your watch</h3>
    <p><a class="button quiet" href="/api/sessions/${encodeURIComponent(s.id)}/workout.fit" download>Download workout file</a></p>
    <p class="sub">Connect the watch by USB and copy the file into its <b>GARMIN/NewFiles</b> folder (on a Mac use OpenMTP, with Garmin Express closed). After unplugging it appears on the watch under Training → Workouts. Garmin offers individuals no way to send it automatically.</p>` : '';
  openDialog(`<h2 id="dialog-title">${esc(s.title)}</h2><p class="sub">${esc(facts)}</p>
    <ol>${s.lines.map((line) => `<li>${esc(line)}</li>`).join('')}</ol><p class="sub">${esc(s.effort)}</p>${actual}<hr>${status}${change}${watch}`);
}

function addRunDialog(dateIso) {
  const kinds = S.data.run_kinds.map((k) => `<option value="${k.kind}">${esc(k.label)}</option>`).join('');
  openDialog(`<h2 id="dialog-title">Add a run</h2><p class="sub">${longDate(dateIso)}</p>
    <form data-form="add" data-date="${dateIso}"><div class="fields">
      <label class="field"><span>Type of run</span><select name="kind">${kinds}</select></label>
      <label class="field"><span>Distance (km)</span><input type="number" name="km" min="1" max="60" step="1" value="6" required></label></div>
      <button>Add run</button></form>`);
}

function checkinDialog() {
  const d = S.data;
  const kinds = d.checkin_kinds.map((k, i) => `<label><input type="radio" name="kind" value="${k.kind}" ${i ? '' : 'checked'}><b>${esc(k.label)}</b><small>${esc(k.effect)}</small></label>`).join('');
  openDialog(`<h2 id="dialog-title">Check in</h2><p class="sub">Tell the plan what has changed and the coming days adjust.</p>
    <form data-form="checkin"><div class="cards">${kinds}</div><div class="fields">
      <label class="field"><span>From</span><input type="date" name="from" required value="${d.today}"></label>
      <label class="field"><span>Until</span><input type="date" name="to" required value="${d.today}"></label></div>
      <label class="field"><span>Note</span><textarea name="note" maxlength="500" placeholder="Optional"></textarea></label>
      <button>Save check-in</button></form>`);
}

// ---------------------------------------------------------------- render and routing

function syncPill() {
  const pill = document.getElementById('sync-pill');
  const sync = S.data && S.data.sync;
  if (!sync || !S.data.race) { pill.hidden = true; return; }
  pill.hidden = false;
  const busy = sync.strava.running || sync.garmin.running;
  const stamps = [sync.strava.last_sync, sync.garmin.last_sync].filter(Boolean).sort((a, b) => (a.at < b.at ? 1 : -1));
  pill.classList.toggle('busy', busy);
  pill.disabled = busy;
  if (busy) pill.textContent = 'Syncing runs…';
  else if (!sync.strava.connected && !sync.garmin.configured) pill.textContent = 'Connect Strava';
  else if (stamps[0] && stamps[0].state === 'failed') pill.textContent = 'Sync failed — retry';
  else pill.textContent = stamps[0] ? `Synced ${new Date(stamps[0].at).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })} · sync now` : 'Sync runs';
}

function render() {
  const d = S.data;
  document.querySelectorAll('#tabs a').forEach((a) => (a.dataset.tab === S.tab ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current')));
  document.getElementById('tabs').hidden = !d.race;
  syncPill();
  if (!d.race) {
    document.getElementById('race-name').textContent = 'Marathon plan';
    document.getElementById('race-sub').textContent = '';
    view.innerHTML = `<h1>Set your marathon goal</h1><p>Enter your race and the time you want. The plan builds every week from today to race day and reshapes itself around your real running.</p>${goalForm(null, d.approaches, true)}`;
    return;
  }
  document.getElementById('race-name').textContent = d.race.name;
  document.getElementById('race-sub').textContent = `${shortDate(d.race.race_date)} ${asDate(d.race.race_date).getFullYear()} · goal ${d.race.goal}`;
  const scroll = window.scrollY;
  view.innerHTML = { week: weekView, plan: planView, progress: progressView, settings: settingsView }[S.tab](d);
  window.scrollTo(0, scroll);
  if (S.tab === 'progress') attachChartHover();
}

async function route() {
  const [path, query] = location.hash.replace(/^#\/?/, '').split('?');
  const tab = ['week', 'plan', 'progress', 'settings'].includes(path) ? path : 'week';
  const params = new URLSearchParams(query || '');
  if (params.get('message')) toast(params.get('message'));
  if (params.get('error')) toast(params.get('error'), true);
  if (query) history.replaceState(null, '', `#/${tab}`);
  const changed = tab !== S.tab;
  S.tab = tab;
  if (tab === 'progress' && S.data) S.progress = await api('GET', '/api/progress').catch(() => null);
  if (S.data) { render(); if (changed) window.scrollTo(0, 0); }
  if (params.get('message')) watchSync();
}

// ---------------------------------------------------------------- live updates from the server

// The server tells this page when something changed (runs synced, an edit on another device).
function connectLive() {
  if (S.live || !window.EventSource) return;
  S.live = new EventSource('/api/events');
  S.live.addEventListener('changed', (event) => {
    const change = JSON.parse(event.data);
    if (!S.data || change.version <= (S.data.live_version ?? -1)) return;   // already showing this
    if (change.reason === 'synced') toast(change.detail, change.detail.includes('failed'));
    redrawSoon();
  });
}

function disconnectLive() {
  if (S.live) S.live.close();
  S.live = null;
}

// Redraw with fresh data, but never while you are typing into a form: wait until you leave the field.
function redrawSoon() {
  const active = document.activeElement;
  if (dialog.open || (active && active.closest('form') && active.matches('input, select, textarea'))) {
    S.pending = true;
    return;
  }
  S.pending = false;
  refresh().catch((error) => { if (error.signIn) showSignIn(); });
}

document.addEventListener('focusout', () => setTimeout(() => { if (S.pending) redrawSoon(); }, 0));
dialog.addEventListener('close', () => { if (S.pending) redrawSoon(); });

function watchSync() {
  if (S.live) return;                 // the live connection reports when the sync finishes
  if (S.poll) return;
  S.poll = setInterval(async () => {
    try {
      const sync = await api('GET', '/api/sync');
      S.data.sync = sync;
      syncPill();
      if (!sync.strava.running && !sync.garmin.running) {
        clearInterval(S.poll);
        S.poll = null;
        await refresh();
        const failed = [sync.strava, sync.garmin].map((s) => s.last_sync).filter((s) => s && s.state === 'failed');
        if (failed.length) toast(failed[0].detail, true);
        else toast('Runs are up to date.');
      }
    } catch (error) {
      if (error.signIn) showSignIn();       /* otherwise keep polling; the next tick may succeed */
    }
  }, 1500);
}

async function startSync(body, quiet = false) {
  try {
    const result = await api('POST', '/api/sync', body);
    if (result.started.length) {
      S.data.sync = await api('GET', '/api/sync');
      syncPill();
      watchSync();
    }
  } catch (error) {
    if (!quiet) toast(error.message, true);
  }
}

// ---------------------------------------------------------------- events

const actions = {
  'open-week': (el) => { S.week = el.dataset.week || null; S.tab = 'week'; history.replaceState(null, '', '#/week'); refresh().then(() => window.scrollTo(0, 0)); },
  'open-session': (el) => sessionDialog(el.dataset.id),
  'close-dialog': () => dialog.close(),
  'add-run': (el) => addRunDialog(el.dataset.date),
  'check-in': () => checkinDialog(),
  'reset-week': () => act(() => api('DELETE', `/api/weeks/${S.data.week.start}/input`), 'Back to the standard week.'),
  'accept-move': (el) => act(() => api('POST', `/api/sessions/${encodeURIComponent(el.dataset.id)}/move`, { date: el.dataset.date }), 'Moved.'),
  'skip-session': (el) => act(() => api('POST', `/api/sessions/${encodeURIComponent(el.dataset.id)}/status`, { status: 'skipped' }), 'Skipped.'),
  'remove-session': (el) => act(() => api('DELETE', `/api/sessions/${encodeURIComponent(el.dataset.id)}`), 'Removed.').then((ok) => ok && dialog.close()),
  'remove-checkin': (el) => act(() => api('DELETE', `/api/checkins/${el.dataset.id}`), 'Check-in removed; the week is rebuilt.'),
  'remove-event': (el) => act(() => api('DELETE', `/api/events/${el.dataset.id}`), 'Race removed.'),
  'activate-race': (el) => { S.week = null; act(() => api('POST', `/api/races/${el.dataset.id}/activate`), 'Switched plan.'); },
  reload: () => location.reload(),
  'sign-out': async () => {
    try { await api('DELETE', '/api/session'); } catch { /* signed out either way */ }
    showSignIn('Signed out.');
  },
  'remove-race': (el) => { if (confirm('Remove this marathon and its plan?')) { S.week = null; act(() => api('DELETE', `/api/races/${el.dataset.id}`), 'Removed.'); } },
  sync: (el) => {
    if (!S.data.sync.strava.connected && !S.data.sync.garmin.configured) { location.hash = '#/settings'; return; }
    startSync({ source: el.dataset.source, full: Boolean(el.dataset.full) });
  },
};

document.addEventListener('click', (event) => {
  const el = event.target.closest('[data-action]');
  if (!el || el.disabled) return;
  if (el.tagName === 'A' || el.tagName === 'TR') event.preventDefault();
  actions[el.dataset.action](el, event);
});

document.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && event.target.matches('tr[data-action]')) actions[event.target.dataset.action](event.target, event);
});

const forms = {
  adjust: (form, f) => {
    const boxes = [...form.querySelectorAll('input[name=days]')];
    const days = boxes.filter((b) => b.checked || b.disabled).map((b) => Number(b.value));
    return act(() => api('PUT', `/api/weeks/${S.data.week.start}/input`, {
      days: days.length === 7 ? null : days, runs: f.get('runs') ? Number(f.get('runs')) : null,
      total_km: f.get('total_km') === '' ? null : Number(f.get('total_km')),
    }), 'Week rebuilt around what you can do.');
  },
  status: (form, f) => act(() => api('POST', `/api/sessions/${encodeURIComponent(form.dataset.id)}/status`,
    { status: f.get('status') || 'planned', feel: f.get('feel'), note: f.get('note') }), 'Saved.').then((ok) => ok && dialog.close()),
  move: (form, f) => act(() => api('POST', `/api/sessions/${encodeURIComponent(form.dataset.id)}/move`, { date: f.get('date') }), 'Moved.').then((ok) => ok && dialog.close()),
  edit: (form, f) => act(() => api('PATCH', `/api/sessions/${encodeURIComponent(form.dataset.id)}`, { kind: f.get('kind'), km: Number(f.get('km')) }), 'Run changed.').then((ok) => ok && dialog.close()),
  add: (form, f) => act(() => api('POST', '/api/sessions', { date: form.dataset.date, kind: f.get('kind'), km: Number(f.get('km')) }), 'Run added.').then((ok) => ok && dialog.close()),
  checkin: (form, f) => act(() => api('POST', '/api/checkins', { kind: f.get('kind'), from: f.get('from'), to: f.get('to'), note: f.get('note') }),
    'Checked in. The coming days are adjusted.').then((ok) => ok && dialog.close()),
  event: (form, f) => act(() => api(form.dataset.id ? 'PUT' : 'POST', `/api/events${form.dataset.id ? `/${form.dataset.id}` : ''}`,
    { name: f.get('name'), date: f.get('date'), distance_km: Number(f.get('distance_km')), result: f.get('result') || null }), 'Tune-up race saved.'),
  race: (form, f) => {
    const body = Object.fromEntries(f.entries());
    body.peak_km = body.peak_km === '' ? null : Number(body.peak_km);
    ['max_days', 'long_run_day', 'strength_per_week'].forEach((key) => { body[key] = Number(body[key]); });
    if (!form.dataset.id) S.week = null;
    return act(() => api(form.dataset.id ? 'PUT' : 'POST', `/api/races${form.dataset.id ? `/${form.dataset.id}` : ''}`, body),
      'Saved. Your plan has been rebuilt.').then((ok) => { if (ok && !form.dataset.id) location.hash = '#/week'; });
  },
  signin: async (form, f) => {
    try {
      await api('POST', '/api/session', { password: f.get('password') });
      await refresh();
      await route();
      connectLive();
      startSync({ auto: true }, true);
    } catch (error) {
      form.querySelector('input[name=password]').value = '';
      toast(error.message, true);
    }
  },
  fit: async (form) => {
    try {
      const result = await api('POST', '/api/upload/fit', new FormData(form));
      result.outcomes.forEach((line) => toast(line));
      await refresh();
    } catch (error) { toast(error.message, true); }
  },
};

document.addEventListener('submit', async (event) => {
  const form = event.target.closest('[data-form]');
  if (!form) return;
  event.preventDefault();
  const button = form.querySelector('button:not([type=button])');
  if (button) button.disabled = true;
  await forms[form.dataset.form](form, new FormData(form));
  if (button) button.disabled = false;
});

document.addEventListener('toggle', async (event) => {
  const el = event.target;
  if (!el.matches || !el.matches('details[data-load=runs]') || !el.open || el.dataset.loaded) return;
  el.dataset.loaded = '1';
  const data = await api('GET', '/api/runs').catch(() => null);
  const box = el.querySelector('[data-runs]');
  if (!data || !data.runs.length) { box.innerHTML = '<p class="sub">No runs stored yet.</p>'; return; }
  box.innerHTML = `<table><thead><tr><th>Date</th><th>Run</th><th class="n">km</th><th class="n">Time</th><th class="n">Pace</th><th>From</th></tr></thead><tbody>
    ${data.runs.map((r) => `<tr><td>${shortDate(r.date)}</td><td>${r.strava_id ? `<a href="https://www.strava.com/activities/${r.strava_id}" target="_blank" rel="noopener">${esc(r.name)}</a>` : esc(r.name)}</td>
      <td class="n">${num(r.km, 2)}</td><td class="n">${r.time || '—'}</td><td class="n">${r.pace || '—'}</td><td>${esc(r.source.replace(/\+/g, ' + '))}</td></tr>`).join('')}
    </tbody></table><p class="sub">${data.count} runs in total.</p>`;
}, true);

// Drag a session onto another day to move it.
view.addEventListener('dragstart', (event) => {
  const card = event.target.closest('.session[draggable=true]');
  if (!card) return;
  S.drag = card.dataset.id;
  event.dataTransfer.effectAllowed = 'move';
  event.dataTransfer.setData('text/plain', card.dataset.id);
  card.classList.add('dragging');
});
view.addEventListener('dragend', () => {
  S.drag = null;
  view.querySelectorAll('.dragging, .drop').forEach((el) => el.classList.remove('dragging', 'drop'));
});
view.addEventListener('dragover', (event) => {
  const day = event.target.closest('.day[data-drop]');
  if (!day || !S.drag) return;
  event.preventDefault();
  view.querySelectorAll('.drop').forEach((el) => el !== day && el.classList.remove('drop'));
  day.classList.add('drop');
});
view.addEventListener('drop', (event) => {
  const day = event.target.closest('.day[data-drop]');
  if (!day || !S.drag) return;
  event.preventDefault();
  const id = S.drag;
  const from = findSession(id);
  if (from && from.session.date !== day.dataset.date) {
    act(() => api('POST', `/api/sessions/${encodeURIComponent(id)}/move`, { date: day.dataset.date }), 'Moved.');
  }
});

dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close(); });
window.addEventListener('hashchange', route);

(async function boot() {
  try {
    await refresh();
    await route();
    connectLive();
    startSync({ auto: true }, true);
  } catch (error) {
    if (error.signIn) showSignIn();
    else view.innerHTML = `<div class="banner"><span>${esc(error.message)}</span><button type="button" data-action="reload">Retry</button></div>`;
  }
}());
