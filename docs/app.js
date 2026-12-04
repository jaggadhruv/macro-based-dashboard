// Shared helpers for every page. No dependencies, no build step.

const MARKETS = ['india', 'us'];
let DATA = {};
let market = new URLSearchParams(location.search).get('m') || 'india';

const pct = (v, d = 1) => v == null ? '—' : (v * 100).toFixed(d) + '%';
const sgn = (v, d = 1) => v == null ? '—' : (v >= 0 ? '+' : '') + (v * 100).toFixed(d) + '%';
const cls = v => v == null ? 'muted' : (v >= 0 ? 'pos' : 'neg');
const num = (v, d = 2) => v == null ? '—' : v.toFixed(d);
const arrow = r => r == null ? '' : (r ? '▲' : '▼');

async function loadMarket(m) {
  if (DATA[m]) return DATA[m];

  // Browsers block fetch() on file:// URLs. Opening this page by
  // double-clicking it will always fail here, whatever the data looks like,
  // so name that cause specifically rather than reporting a generic error.
  if (location.protocol === 'file:') {
    const err = new Error('This page must be served over http, not opened directly from disk.');
    err.kind = 'file-protocol';
    throw err;
  }

  let res;
  try {
    res = await fetch(`data/${m}.json?v=${Date.now()}`);
  } catch (e) {
    const err = new Error(`Could not reach data/${m}.json (${e.message}).`);
    err.kind = 'network';
    throw err;
  }
  if (res.status === 404) {
    const err = new Error(`No snapshot has been generated for ${m.toUpperCase()} yet.`);
    err.kind = 'missing';
    err.market = m;
    throw err;
  }
  if (!res.ok) {
    const err = new Error(`Server returned ${res.status} for data/${m}.json.`);
    err.kind = 'http';
    throw err;
  }
  try {
    DATA[m] = await res.json();
  } catch (e) {
    const err = new Error(`data/${m}.json exists but is not valid JSON (${e.message}).`);
    err.kind = 'parse';
    throw err;
  }
  return DATA[m];
}

// One place that decides what a failure should say, so both pages agree.
function failureHtml(e, m) {
  const cmd = `python run.py`;
  if (e.kind === 'file-protocol') {
    return `<div class="card"><h2>Open this over http, not from disk</h2>
      <p class="hint">Browsers refuse to let a page loaded from
      <code>file://</code> read a local data file, so the dashboard has nothing to show.
      This is a browser security rule, not a problem with your data.</p>
      <p class="hint"><strong>Run this from the project folder:</strong></p>
      <pre class="cmd">python run.py</pre>
      <p class="hint">Then open <code>http://localhost:8000</code>. Leave that window
      running while you use the dashboard.</p></div>`;
  }
  if (e.kind === 'missing') {
    return `<div class="card"><h2>No snapshot yet</h2>
      <p class="hint">${e.message} Generate one:</p>
      <pre class="cmd">${cmd}</pre>
      <p class="hint">The first run downloads about ten years of prices and takes
      3-5 minutes. Then refresh this page.</p></div>`;
  }
  return `<div class="card"><h2>Could not load data</h2>
    <p class="hint">${e.message}</p>
    <pre class="cmd">${cmd}</pre></div>`;
}

function marketChips(onSwitch) {
  const el = document.getElementById('market-chips');
  if (!el) return;
  el.innerHTML = MARKETS.map(m =>
    `<button class="chip" aria-pressed="${m === market}" data-m="${m}">${m.toUpperCase()}</button>`
  ).join('');
  el.querySelectorAll('.chip').forEach(b => b.onclick = () => {
    market = b.dataset.m;
    history.replaceState(null, '', `?m=${market}`);
    el.querySelectorAll('.chip').forEach(x =>
      x.setAttribute('aria-pressed', x.dataset.m === market));
    onSwitch();
  });
}

function relativeAge(iso) {
  if (!iso) return null;
  const then = new Date(iso), mins = (Date.now() - then.getTime()) / 60000;
  if (mins < 0) return { text: 'just now', hours: 0 };
  const hours = mins / 60;
  let text;
  if (mins < 2) text = 'just now';
  else if (mins < 60) text = `${Math.round(mins)} min ago`;
  else if (hours < 24) text = `${Math.round(hours)} hour${Math.round(hours) === 1 ? '' : 's'} ago`;
  else {
    const days = Math.round(hours / 24);
    text = `${days} day${days === 1 ? '' : 's'} ago`;
  }
  return { text, hours, local: then.toLocaleString(undefined, {
    weekday: 'short', day: 'numeric', month: 'short',
    hour: '2-digit', minute: '2-digit' }) };
}

// Freshness is the one thing a hosted page must never lie about: a stale
// snapshot that looks current is worse than no page at all.
// Thresholds scale with how often the site is meant to refresh, so a weekly
// site is green all week and only turns red once a scheduled run is missed.
//   green: within one cycle plus a day and a half of slack for queue delays
//   amber: up to two cycles  (one run missed)
//   red:   beyond that       (the schedule has stopped)
function freshness(hours, everyDays) {
  const cyc = Math.max(1, everyDays || 1) * 24;
  if (hours == null) return { cls: 'stale-unknown', label: 'unknown' };
  if (hours <= cyc + 36) return { cls: 'fresh-ok', label: 'current' };
  if (hours <= cyc * 2 + 36) return { cls: 'fresh-warn', label: 'one refresh missed' };
  return { cls: 'fresh-bad', label: 'stale' };
}

function stamp(d) {
  const every = (d.config && d.config.refresh_every_days) || 1;
  const age = relativeAge(d.generated_iso);
  const f = freshness(age ? age.hours : null, every);
  const el = document.getElementById('stamp');
  if (el) {
    el.innerHTML =
      `<span class="freshdot ${f.cls}" title="Snapshot is ${f.label}"></span>` +
      `<span>Updated&nbsp;<b>${age ? age.text : d.generated_utc}</b>&nbsp;</span>` +
      `<span class="dim">· data through <b>${d.data_through}</b>` +
      ` · refreshes ${every === 7 ? 'weekly' : every === 1 ? 'daily' : 'every ' + every + ' days'}` +
      ` · ${d.counts.pool} of ${d.counts.universe} companies in the pool` +
      (d.code_version ? ` · code ${d.code_version}` : ' · code: old version') + `</span>`;
    el.title = age
      ? `Snapshot generated ${age.local} your time (${d.generated_utc}).\n` +
        `Latest closing prices are from ${d.data_through}.`
      : d.generated_utc;
  }

  const w = document.getElementById('warnings');
  if (!w) return;
  let html = '';

  // Prices lag the run: a Monday morning refresh still shows Friday's close.
  // Say so rather than letting the reader assume the data is intraday.
  const dataAgeDays = Math.floor(
    (Date.now() - new Date(d.data_through + 'T00:00:00Z').getTime()) / 86400000);
  // Prices can legitimately be up to one cycle old, plus a weekend and a
  // holiday. Beyond that the refresh has failed, and the reader must know.
  if (dataAgeDays > every + 4) {
    html += `<div class="warn warn-bad"><strong>Prices are ${dataAgeDays} days old.</strong>
      The latest close in this snapshot is ${d.data_through}. Either the scheduled refresh
      has stopped running, or the data source is failing. Check before acting on anything
      below.</div>`;
  } else if (f.cls === 'fresh-bad') {
    html += `<div class="warn"><strong>This snapshot was generated ${age.text}.</strong>
      The automatic refresh may have stopped. Prices shown are from ${d.data_through}.</div>`;
  }

  if (d.warnings && d.warnings.length) {
    html += `<div class="warn"><strong>Data warnings</strong><ul>` +
      d.warnings.map(x => `<li>${x}</li>`).join('') + `</ul></div>`;
  }
  w.innerHTML = html;
}

// Sortable tables. Sort key lives in data-sort on each cell so display
// formatting never affects ordering.
function makeSortable(table) {
  const ths = table.querySelectorAll('thead th');
  ths.forEach((th, i) => {
    if (th.dataset.nosort !== undefined) return;
    th.onclick = () => {
      const asc = !(th.classList.contains('sorted') && !th.classList.contains('asc'));
      ths.forEach(x => x.classList.remove('sorted', 'asc'));
      th.classList.add('sorted');
      if (asc) th.classList.add('asc');
      const tb = table.querySelector('tbody');
      const groups = [];
      let cur = null;
      // Keep detail rows attached to their parent row when sorting.
      tb.querySelectorAll('tr').forEach(tr => {
        if (tr.classList.contains('detail')) { if (cur) cur.push(tr); }
        else { cur = [tr]; groups.push(cur); }
      });
      groups.sort((A, B) => {
        const a = A[0].children[i]?.dataset.sort, b = B[0].children[i]?.dataset.sort;
        const na = parseFloat(a), nb = parseFloat(b);
        const bothNum = !isNaN(na) && !isNaN(nb);
        if (bothNum) return asc ? na - nb : nb - na;
        return asc ? String(a ?? '').localeCompare(String(b ?? ''))
                   : String(b ?? '').localeCompare(String(a ?? ''));
      });
      tb.innerHTML = '';
      groups.forEach(g => g.forEach(tr => tb.appendChild(tr)));
    };
  });
}

// ---- shared by the Plan, Pool and History pages ---------------------------

const CUR = () => (market === 'india' ? '\u20B9' : '$');
const money = (v, d = 2) => v == null ? '\u2014'
  : v.toLocaleString(market === 'india' ? 'en-IN' : 'en-US',
                     { minimumFractionDigits: d, maximumFractionDigits: d });
const short = t => t.replace(/\.(NS|BO)$/, '');
const dfmt = s => s ? new Date(s + 'T00:00:00Z').toLocaleDateString(undefined,
  { day: 'numeric', month: 'short', year: '2-digit', timeZone: 'UTC' }) : '\u2014';
const daysAgo = s => Math.round((Date.now() - new Date(s + 'T00:00:00Z').getTime()) / 86400000);
const esc = s => String(s ?? '').replace(/[&<>"]/g,
  c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

// Browser storage is a per-device convenience only (capital, which names you
// own, when you last looked). It can be missing or blocked, so every access is
// guarded and the page works without it. Nothing here is ever uploaded.
const store = {
  get(k, dflt) { try { const v = localStorage.getItem(k); return v == null ? dflt : JSON.parse(v); }
                 catch (e) { return dflt; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* ignore */ } },
};
const owned = () => new Set(store.get('owned-' + market, []));
function toggleOwned(t) {
  const s = owned();
  s.has(t) ? s.delete(t) : s.add(t);
  store.set('owned-' + market, [...s]);
}
const zoneTag = z => !z ? '' : `<span class="tag ${z === 'leading' ? 's-pullback'
  : z === 'building' ? 's-extended' : z === 'avoid' ? 's-broken' : 's-neutral'}">${z}</span>`;


// ---- line chart: indexed series (1.0 = start), crosshair + tooltip ----------
// rows: [{d: 'YYYY-MM-DD', v: {key: number}}] oldest first
// series: [{key, label, cls}] cls is s1/s2/s3 (colours defined in style.css)
function lineChart(el, rows, series, opts = {}) {
  el.innerHTML = '';
  if (!rows || rows.length < 2) {
    el.innerHTML = '<p class="hint">Not enough history to draw yet. The chart fills in week by week.</p>';
    return;
  }
  const W = 1000, H = opts.height || 280, pl = 52, pr = 120, pt = 12, pb = 26;
  const pw = W - pl - pr, ph = H - pt - pb, n = rows.length;
  const vals = rows.flatMap(r => series.map(s => r.v[s.key])).filter(v => v != null && isFinite(v));
  // round tick steps (in % points) so the axis reads +0%, +50%, +100% ...
  const rawLo = Math.min(1, ...vals), rawHi = Math.max(1, ...vals);
  const span = (rawHi - rawLo) * 100 || 5;
  const step = [1, 2, 2.5, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000].find(s => span / s <= 5) || 2000;
  // the plot hugs the data; ticks sit on round values inside it
  let lo = Math.min(1, rawLo) - span / 100 * 0.04;
  let hi = 1 + Math.ceil((rawHi - 1) * 100 / step) * step / 100;
  if (hi - rawHi < step / 400) hi += step / 100;
  const tick0 = 1 + Math.ceil((lo - 1) * 100 / step) * step / 100;
  const X = i => pl + (n === 1 ? 0 : i / (n - 1) * pw);
  const Y = v => pt + (1 - (v - lo) / (hi - lo)) * ph;
  const fmt = v => (v >= 1 ? '+' : '') + ((v - 1) * 100).toFixed(Math.abs(v - 1) < 0.1 && Math.abs(v - 1) > 1e-9 ? 1 : 0) + '%';
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', opts.label || 'Growth of 1.0 over time');
  const add = (tag, attrs, text) => {
    const e = document.createElementNS(ns, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    if (text != null) e.textContent = text;
    svg.appendChild(e); return e;
  };
  // grid: 5 recessive lines, baseline (start value) emphasised
  for (let v = tick0; v <= hi + 1e-9; v += step / 100) {
    add('line', { x1: pl, x2: pl + pw, y1: Y(v), y2: Y(v), class: 'grid' });
    add('text', { x: pl - 8, y: Y(v) + 4, 'text-anchor': 'end', class: 'axis' }, fmt(v));
  }
  add('line', { x1: pl, x2: pl + pw, y1: Y(1), y2: Y(1), class: 'base' });
  const xstep = Math.max(1, Math.floor(n / 6));
  for (let i = 0; i < n; i += xstep)
    add('text', { x: X(i), y: H - 6, 'text-anchor': 'middle', class: 'axis' },
      new Date(rows[i].d + 'T00:00:00Z').toLocaleDateString(undefined, { month: 'short', year: '2-digit', timeZone: 'UTC' }));
  // lines + end labels (identity is never colour alone)
  const ends = [];
  series.forEach(s => {
    const pts = rows.map((r, i) => r.v[s.key] == null ? null : `${X(i).toFixed(1)},${Y(r.v[s.key]).toFixed(1)}`)
      .filter(Boolean).join(' ');
    add('polyline', { points: pts, class: 'ln ' + s.cls });
    const last = [...rows].reverse().find(r => r.v[s.key] != null);
    if (last) ends.push({ s, y: Y(last.v[s.key]), v: last.v[s.key] });
  });
  ends.sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 15) ends[i].y = ends[i - 1].y + 15;
  ends.forEach(e => {
    add('circle', { cx: pl + pw + 8, cy: e.y - 4, r: 4, class: 'dotc ' + e.s.cls });
    add('text', { x: pl + pw + 16, y: e.y, class: 'endl' }, `${e.s.label} ${fmt(e.v)}`);
  });
  // crosshair
  const hair = add('line', { x1: 0, x2: 0, y1: pt, y2: pt + ph, class: 'hair', visibility: 'hidden' });
  const hit = add('rect', { x: pl, y: pt, width: pw, height: ph, fill: 'transparent' });
  el.appendChild(svg);
  const tip = document.createElement('div');
  tip.className = 'tip'; tip.hidden = true; el.appendChild(tip);
  el.style.position = 'relative';
  const show = evt => {
    const r = svg.getBoundingClientRect();
    const x = (evt.clientX - r.left) / r.width * W;
    const i = Math.max(0, Math.min(n - 1, Math.round((x - pl) / pw * (n - 1))));
    hair.setAttribute('x1', X(i)); hair.setAttribute('x2', X(i)); hair.setAttribute('visibility', 'visible');
    tip.textContent = '';
    const h = document.createElement('div'); h.className = 'tiph'; h.textContent = dfmt(rows[i].d); tip.appendChild(h);
    series.forEach(s => {
      const v = rows[i].v[s.key];
      const line = document.createElement('div'); line.className = 'tipr';
      const sw = document.createElement('span'); sw.className = 'sw ' + s.cls;
      const b = document.createElement('strong'); b.textContent = v == null ? '—' : fmt(v);
      const l = document.createElement('span'); l.textContent = ' ' + s.label;
      line.append(sw, b, l); tip.appendChild(line);
    });
    tip.hidden = false;
    const px = X(i) / W * r.width;
    tip.style.left = Math.min(Math.max(px + 12, 0), r.width - 180) + 'px';
    tip.style.top = '8px';
  };
  hit.addEventListener('pointermove', show);
  hit.addEventListener('pointerleave', () => { tip.hidden = true; hair.setAttribute('visibility', 'hidden'); });
}

// value label with its meaning carried by text, not only colour
const valTag = l => !l ? '' : `<span class="tag ${l === 'good value' ? 's-pullback' : l === 'expensive' || l === 'priced for perfection' ? 's-broken' : 's-neutral'}">${l}</span>`;
// three thin bars for the score parts
const parts = x => `<div class="parts" title="Quality ${num(x.quality, 0)} · Value ${num(x.value, 0)} · Technical ${num(x.tech, 0)}">
  ${[['Q', x.quality], ['V', x.value], ['T', x.tech]].map(([k, v]) =>
    `<span class="pt"><em>${k}</em><i><b style="width:${v == null ? 0 : Math.max(2, Math.min(100, v))}%"></b></i><span>${v == null ? '—' : Math.round(v)}</span></span>`).join('')}</div>`;
