(() => {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const GLOBAL_KINDS = new Set(['config', 'database', 'sql_file', 'network', 'internal']);
  const FIELD_NAMES = ['device_id', 'metric_code', 'value', 'date', 'time'];
  const FIELD_IDS = { device_id: 'f-device', metric_code: 'f-metric', value: 'f-value', date: 'f-date', time: 'f-time' };
  const STALE_SAVED = 'Data changed since this result — run again.';
  const INPUT_CHANGED = { Q5: 'The date changed since this result — run again.', Q6: 'The alert changed since this result — run again.' };

  const state = {
    view: 'explore',
    qid: null,
    questions: [],
    configError: null,
    connection: null,
    dbChanged: false,
    results: {},
    inputs: {},
    alerts: null,
    alertsFailed: false,
    options: null,
    optionsFailed: false,
    touched: new Set(),
    lastSaved: null,
    seq: 0,
    checkTimer: 0,
    checkCtl: null,
    lastCheck: null,
    messagesKey: '',
    saving: false,
    running: false,
    retry: null,
    checkFailed: false,
    connTest: null,
    paramTimer: 0,
  };

  const $ = (id) => document.getElementById(id);
  const runButton = $('run');

  function build(el, props, kids) {
    for (const [name, value] of Object.entries(props || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (/^on/i.test(name) || /^style$/i.test(name)) throw new Error('Attribute not allowed: ' + name);
      el.setAttribute(name, value === true ? '' : String(value));
    }
    for (const kid of kids.flat(Infinity)) {
      if (kid === null || kid === undefined || kid === false) continue;
      el.append(kid);
    }
    return el;
  }
  const h = (tag, props, ...kids) => build(document.createElement(tag), props, kids);
  const s = (tag, attrs, ...kids) => build(document.createElementNS(SVG_NS, tag), attrs, kids);
  const clear = (el) => el.replaceChildren();
  const num = (n) => String(Math.round(n * 100) / 100);
  const pct = (frac) => `${Math.round(frac * 10000) / 100}%`;

  const ICONS = {
    error: [['circle', { cx: 10, cy: 10, r: 8.5 }], ['path', { d: 'M10 5.5v6M10 14v.5' }]],
    warn: [['path', { d: 'M10 2.5 18.5 17h-17z' }], ['path', { d: 'M10 8v4M10 14.2v.3' }]],
    info: [['circle', { cx: 10, cy: 10, r: 8.5 }], ['path', { d: 'M10 9v5M10 5.8v.3' }]],
    ok: [['circle', { cx: 10, cy: 10, r: 8.5 }], ['path', { d: 'm6 10.3 2.8 2.8L14 7.6' }]],
  };
  function icon(kind) {
    return s('svg', { class: 'icon', viewBox: '0 0 20 20', 'aria-hidden': 'true', fill: 'none', stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' },
      ICONS[kind].map(([tag, attrs]) => s(tag, attrs)));
  }
  function msgBox(kind, ...kids) {
    return h('div', { class: `msg msg-${kind}` }, icon(kind), h('div', { class: 'msg-body' }, kids));
  }

  function richText(text) {
    return String(text).split('`').map((part, i) => (i % 2 === 1 ? h('code', null, part) : part)).filter((part) => part !== '');
  }

  function announce(text) { $('sr-status').textContent = text; }

  const tip = $('tooltip');
  function showTip(event, strong, rest) {
    clear(tip);
    tip.append(h('strong', null, strong));
    if (rest) tip.append(rest);
    tip.hidden = false;
    moveTip(event);
  }
  function moveTip(event) {
    const x = Math.min(event.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
    const y = event.clientY + 18 + tip.offsetHeight > window.innerHeight ? event.clientY - tip.offsetHeight - 12 : event.clientY + 18;
    tip.style.left = `${Math.max(8, x)}px`;
    tip.style.top = `${Math.max(8, y)}px`;
  }
  function hideTip() { tip.hidden = true; }
  function attachTip(el, strong, rest) {
    el.addEventListener('pointerenter', (e) => showTip(e, strong, rest));
    el.addEventListener('pointermove', moveTip);
    el.addEventListener('pointerleave', hideTip);
  }
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') hideTip(); });
  window.addEventListener('scroll', hideTip, { passive: true });

  function failure(kind, title, hints) {
    return { ok: false, error: { kind, title, hints, fields: {}, errno: null } };
  }

  async function api(method, path, body, opts = {}) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 15000);
    if (opts.signal) opts.signal.addEventListener('abort', () => ctl.abort(), { once: true });
    let status = 0;
    let data;
    try {
      const res = await fetch(path, {
        method,
        cache: 'no-store',
        signal: ctl.signal,
        headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      status = res.status;
      try {
        data = await res.json();
      } catch (_) {
        data = failure('internal', 'The server sent a reply this page could not read.', ['Look at the terminal that runs app_v2/server.py for details, then click Try again.']);
      }
    } catch (err) {
      if (opts.signal && opts.signal.aborted) throw err;
      data = failure('network', "Can't reach the CareTrack server. Is it still running in the terminal?", ['Check that this page uses the same address and port as the server, then click Try again.']);
    } finally {
      clearTimeout(timer);
    }
    applyConnection(data.connection);
    const ok = status >= 200 && status < 300 && data.ok !== false;
    if (!ok && data.error && GLOBAL_KINDS.has(data.error.kind)) showGlobalError(data.error, opts.retry);
    else if (ok && opts.db) {
      clearGlobalError();
      if (state.checkFailed) scheduleCheck(0);
    }
    return { ok, status, data };
  }

  function applyConnection(conn) {
    if (conn === undefined) return;
    if (conn === null) {
      $('live-line').textContent = 'Live data: no database is configured.';
      return;
    }
    const prev = state.connection;
    if (prev && (prev.database !== conn.database || prev.host !== conn.host || prev.port !== conn.port)) {
      state.dbChanged = true;
      state.lastSaved = null;
      const changed = prev.database !== conn.database ? 'The database' : 'The connection';
      const target = prev.database !== conn.database ? conn.database : `${conn.database} on ${conn.host}:${conn.port}`;
      markStale(`${changed} changed to ${target} since this result — run again.`, () => true);
    }
    state.connection = conn;
    $('live-line').textContent = `Live data: ${conn.database} on ${conn.host}:${conn.port}`;
    $('add-db').textContent = conn.database;
    $('add-host').textContent = `${conn.host}:${conn.port}`;
  }

  function showGlobalError(error, retry) {
    state.retry = retry || retryEnvironment;
    const title = $('global-error-title');
    clear(title);
    title.append(...richText(error.title));
    const list = $('global-error-hints');
    clear(list);
    for (const hint of error.hints || []) list.append(h('li', null, richText(hint)));
    list.hidden = !(error.hints || []).length;
    $('global-error').hidden = false;
  }
  function clearGlobalError() { $('global-error').hidden = true; }

  async function retryEnvironment() {
    if (state.configError || !state.questions.length) await loadQuestions();
    await testConnection();
    if (state.options === null || state.optionsFailed) await loadOptions();
    if (state.qid === 'Q6' && (state.alerts === null || state.alertsFailed)) await loadAlerts();
    scheduleCheck(0);
  }

  function showView(view, focusTab) {
    state.view = view;
    for (const name of ['explore', 'add']) {
      const tab = $(`tab-${name}`);
      const on = name === view;
      tab.setAttribute('aria-selected', String(on));
      tab.tabIndex = on ? 0 : -1;
      $(`view-${name}`).hidden = !on;
    }
    if (focusTab) $(`tab-${view}`).focus();
    if (location.hash !== `#${view}`) history.replaceState(null, '', `#${view}`);
    if (view === 'add' && state.options === null) loadOptions();
  }

  function onTabKey(event) {
    const order = ['explore', 'add'];
    const at = order.indexOf(state.view);
    let next = null;
    if (event.key === 'ArrowRight') next = order[(at + 1) % order.length];
    else if (event.key === 'ArrowLeft') next = order[(at + order.length - 1) % order.length];
    else if (event.key === 'Home') next = order[0];
    else if (event.key === 'End') next = order[order.length - 1];
    if (next) {
      event.preventDefault();
      showView(next, true);
    }
  }

  async function loadQuestions() {
    const [status, questions] = await Promise.all([
      api('GET', '/api/status', undefined, { retry: retryEnvironment }),
      api('GET', '/api/questions', undefined, { retry: retryEnvironment }),
    ]);
    if (!questions.ok) {
      $('q-title').textContent = 'The questions could not be loaded.';
      return;
    }
    state.questions = questions.data.questions;
    state.configError = questions.data.config_error || (status.ok && status.data.config_error) || null;
    if (state.configError) showGlobalError(state.configError, retryEnvironment);
    renderQuestionList();
    selectQuestion(state.qid || state.questions[0].qid, false);
  }

  function renderQuestionList() {
    const list = $('question-list');
    clear(list);
    for (const q of state.questions) {
      const button = h('button', { type: 'button', 'data-qid': q.qid }, h('span', { class: 'qn' }, String(q.number)), h('span', null, q.short_title));
      button.addEventListener('click', () => selectQuestion(q.qid, true));
      button.addEventListener('keydown', (e) => {
        const buttons = [...list.querySelectorAll('button')];
        const at = buttons.indexOf(button);
        const step = e.key === 'ArrowDown' ? 1 : e.key === 'ArrowUp' ? -1 : 0;
        if (step && buttons[at + step]) {
          e.preventDefault();
          buttons[at + step].focus();
        }
      });
      list.append(h('li', null, button));
    }
  }

  const question = (qid) => state.questions.find((q) => q.qid === qid);

  function selectQuestion(qid, userAction) {
    const q = question(qid);
    if (!q) return;
    if (state.qid !== qid) state.results = {};
    state.qid = qid;
    for (const b of $('question-list').querySelectorAll('button')) {
      if (b.dataset.qid === qid) b.setAttribute('aria-current', 'true');
      else b.removeAttribute('aria-current');
    }
    $('q-number').textContent = `Question ${q.number}`;
    const badge = $('q-source');
    badge.textContent = q.source_label;
    badge.className = `badge badge-${q.source}`;
    $('q-title').textContent = q.title;
    $('q-what').textContent = q.what_it_shows;
    renderInputs(q);
    const result = state.results[qid];
    $('q-note').textContent = (result && result.data.note) || (q.inputs.find((i) => i.note) || {}).note || '';
    renderResult();
    updateRunState();
    if (qid === 'Q6' && (state.alerts === null || state.alertsFailed)) loadAlerts();
    if (userAction && window.matchMedia('(max-width: 899px)').matches) {
      const title = $('q-title');
      title.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
      title.focus({ preventScroll: true });
    }
  }

  function renderInputs(q) {
    const box = $('q-inputs');
    clear(box);
    if (!state.inputs[q.qid]) state.inputs[q.qid] = {};
    const values = state.inputs[q.qid];
    if (!q.inputs.length) $('q-form').append(runButton);
    for (const input of q.inputs) {
      const id = `q-input-${input.name}`;
      const errorId = `q-error-${input.name}`;
      const helpId = `q-help-${input.name}`;
      let control;
      if (input.kind === 'date') {
        if (values[input.name] === undefined) values[input.name] = input.default;
        control = h('input', { id, type: 'text', autocomplete: 'off', spellcheck: 'false', 'aria-describedby': `${helpId} ${errorId}` });
        control.value = values[input.name];
        control.addEventListener('input', () => onParamInput(q, input, control));
      } else {
        control = h('select', { id, 'aria-describedby': `${helpId} ${errorId}` });
        control.addEventListener('change', () => onParamInput(q, input, control));
      }
      box.append(h('div', { class: 'field q-field' },
        h('label', { for: id }, input.label), control, runButton,
        h('p', { class: 'help', id: helpId }, input.help || ''),
        h('p', { class: 'field-error', id: errorId, hidden: true })));
    }
    if (q.qid === 'Q6') fillAlertSelect();
  }

  function setParamError(name, message) {
    const p = $(`q-error-${name}`);
    const control = $(`q-input-${name}`);
    if (!p || !control) return;
    clear(p);
    if (message) p.append(icon('error'), h('span', { class: 'sr-only' }, 'Error: '), h('span', null, message));
    p.hidden = !message;
    if (message) control.setAttribute('aria-invalid', 'true');
    else control.removeAttribute('aria-invalid');
  }

  function currentParams(qid) {
    const values = state.inputs[qid] || {};
    if (qid === 'Q5') return { cutoff_date: values.cutoff_date };
    if (qid === 'Q6') return { alert_id: values.alert_id };
    return {};
  }

  function onParamInput(q, input, control) {
    state.inputs[q.qid][input.name] = control.value;
    setParamError(input.name, '');
    if (input.kind === 'alert') showAlertHelp();
    const result = state.results[q.qid];
    if (result) {
      const same = JSON.stringify(currentParams(q.qid)) === JSON.stringify(result.used);
      if (!same && !result.stale) {
        result.stale = { kind: 'input', text: INPUT_CHANGED[q.qid] };
        renderResult();
      } else if (same && result.stale && result.stale.kind === 'input') {
        result.stale = null;
        renderResult();
      }
    }
    if (input.kind === 'date') {
      clearTimeout(state.paramTimer);
      state.paramTimer = setTimeout(() => checkParams(q, input), 300);
    }
  }

  async function checkParams(q, input) {
    const sent = state.inputs[q.qid][input.name];
    const r = await api('POST', '/api/params/check', { qid: q.qid, params: currentParams(q.qid) });
    if (state.inputs[q.qid][input.name] !== sent) return;
    if (r.ok) {
      $('q-note').textContent = r.data.note || '';
    } else if (r.status === 422 && r.data.error.fields[input.name]) {
      setParamError(input.name, r.data.error.fields[input.name]);
      $('q-note').textContent = '';
    }
  }

  async function loadAlerts() {
    state.alerts = null;
    state.alertsFailed = false;
    fillAlertSelect();
    const r = await api('GET', '/api/alerts', undefined, { db: true });
    if (r.ok) state.alerts = r.data.alerts;
    else state.alertsFailed = true;
    fillAlertSelect();
    updateRunState();
  }

  function fillAlertSelect() {
    const select = $('q-input-alert_id');
    if (!select) return;
    clear(select);
    const help = $('q-help-alert_id');
    if (state.alertsFailed) {
      select.append(h('option', { value: '' }, "Couldn't load alerts"));
      select.disabled = true;
      help.textContent = 'Click Try again in the red box on this page.';
    } else if (state.alerts === null) {
      select.append(h('option', { value: '' }, 'Loading alerts…'));
      select.disabled = true;
      help.textContent = '';
    } else if (!state.alerts.length) {
      select.append(h('option', { value: '' }, 'No alerts'));
      select.disabled = true;
      help.textContent = 'There are no alerts in the database yet, so there is nothing to look up.';
    } else {
      const values = state.inputs.Q6;
      let group = null;
      let current = null;
      for (const a of state.alerts) {
        if (a.group !== group) {
          group = a.group;
          current = h('optgroup', { label: group });
          select.append(current);
        }
        current.append(h('option', { value: a.alert_id }, a.short_label));
      }
      if (!state.alerts.some((a) => a.alert_id === values.alert_id)) {
        const preferred = (state.questions.find((q) => q.qid === 'Q6').inputs[0] || {}).default;
        values.alert_id = state.alerts.some((a) => a.alert_id === preferred) ? preferred : state.alerts[0].alert_id;
      }
      select.value = values.alert_id;
      select.disabled = false;
      showAlertHelp();
    }
  }

  function showAlertHelp() {
    const a = (state.alerts || []).find((x) => x.alert_id === $('q-input-alert_id').value);
    $('q-help-alert_id').textContent = a ? a.label : '';
  }

  function updateRunState() {
    const noAlert = state.qid === 'Q6' && !(state.alerts && state.alerts.length);
    if (state.running || noAlert) runButton.setAttribute('aria-disabled', 'true');
    else runButton.removeAttribute('aria-disabled');
    runButton.textContent = state.running ? 'Running…' : 'Run query';
  }

  async function runQuery(qid, refocus) {
    if (state.running) return;
    const hadFocus = refocus || document.activeElement === runButton;
    state.running = true;
    const q = question(qid);
    const params = currentParams(qid);
    $('result').setAttribute('aria-busy', 'true');
    updateRunState();
    const r = await api('POST', '/api/query', { qid, params }, { db: true, retry: async () => { await retryEnvironment(); runQuery(qid); } });
    state.running = false;
    $('result').setAttribute('aria-busy', 'false');
    updateRunState();
    if (r.ok) {
      if (state.qid === qid) {
        state.results[qid] = { data: r.data, used: params, stale: null };
        $('q-note').textContent = r.data.note || '';
        for (const input of q.inputs) setParamError(input.name, '');
        renderResult();
      }
      announce(`Question ${q.number}: ${r.data.answer ? sentenceText(r.data.answer) : r.data.empty_message || r.data.receipt}`);
    } else if (r.status === 422) {
      for (const [name, message] of Object.entries(r.data.error.fields || {})) setParamError(name, message);
      announce(r.data.error.title);
    } else {
      reportRunFailure(qid, r.data.error);
    }
    if (hadFocus) runButton.focus();
  }

  function reportRunFailure(qid, error) {
    const box = $('global-error');
    const title = /[.?!]$/.test(error.title) ? error.title : `${error.title}.`;
    const text = `Could not run this question: ${title}${box.hidden ? '' : ' See the red box at the top of the page.'}`;
    if (state.qid === qid) $('q-note').textContent = text;
    announce(text);
    if (box.hidden) return;
    const rect = box.getBoundingClientRect();
    if (rect.bottom < 0 || rect.top > window.innerHeight) box.scrollIntoView({ block: 'nearest' });
  }

  const sentenceText = (answer) => answer.segments.map((seg) => seg.text).join('');

  const dependsOnReadings = (qid) => {
    const q = question(qid);
    return q && typeof q.depends_on_readings === 'boolean' ? q.depends_on_readings : qid === 'Q4';
  };

  function markStale(text, applies) {
    for (const [qid, result] of Object.entries(state.results)) {
      if (applies(qid)) result.stale = { kind: 'data', text };
    }
    renderResult();
  }

  const resizeObserver = new ResizeObserver((entries) => {
    for (const entry of entries) {
      if (entry.target.classList.contains('table-wrap')) fitTable(entry.target);
      else fitSegments(entry.target);
    }
  });

  function renderResult() {
    const box = $('result');
    resizeObserver.disconnect();
    clear(box);
    const result = state.results[state.qid];
    if (!result) {
      box.append(h('p', { class: 'placeholder' }, 'Pick a question, then click Run query.'));
      return;
    }
    const data = result.data;
    const q = question(state.qid);
    if (result.stale) {
      const again = h('button', { type: 'button', class: 'btn-quiet' }, 'Run again');
      again.addEventListener('click', () => runQuery(state.qid, true));
      box.append(h('div', { class: 'stale' }, msgBox('info', h('p', null, h('strong', null, 'Note: '), result.stale.text), again)));
    }
    box.append(h('p', { class: 'receipt' }, data.receipt + (state.dbChanged ? ` Database ${data.connection.database}.` : '')));
    if (data.answer) {
      box.append(h('p', { class: 'answer' }, data.answer.segments.map((seg) => h('span', { class: seg.tone === 'bad' ? 'tone-bad' : null }, seg.text))));
    }
    let figure = null;
    try {
      figure = data.figure ? drawFigure(data.figure) : null;
    } catch (err) {
      console.error('Figure could not be drawn', err);
      figure = h('p', { class: 'note' }, 'The chart could not be drawn; the rows are below.');
    }
    if (data.empty_message && !(data.figure && data.figure.empty_text)) box.append(h('p', { class: 'empty' }, data.empty_message));
    if (data.notice) box.append(msgBox('info', h('p', null, h('strong', null, 'Note: '), data.notice)));
    if (figure) box.append(figure);
    box.append(h('p', { class: 'scope' }, h('strong', null, 'Scope: '), q.scope));
    if (data.row_count > 0) box.append(h('h3', null, 'Rows returned by MySQL'), ...drawTable(data.table));
    box.append(drawSql(data));
  }

  function drawFigure(spec) {
    const draw = { kpi_span: drawQ1, ranked_bars: drawRankedBars, segmented: drawQ4, window_list: drawQ5, chain: drawQ6 }[spec.type];
    return draw ? draw(spec) : null;
  }

  function drawQ1(spec) {
    const fig = h('div', { class: 'fig', role: 'img', 'aria-label': spec.alt });
    fig.append(h('div', { class: 'kpi-tiles' }, spec.tiles.map((t) => h('div', null, h('p', { class: 'kpi-label' }, t.label), h('p', { class: 'kpi-value' }, t.display)))));
    const span = spec.span;
    if (!span) return fig;
    const line = h('div', { class: 'span-line' });
    for (const at of [0, 1]) {
      const dot = h('span', { class: 'span-dot' });
      dot.style.left = pct(at);
      line.append(dot);
    }
    const ticks = h('div', { class: 'span-ticks' });
    for (const t of span.ticks) {
      const tick = h('span', { class: t.minor ? 'span-tick minor' : 'span-tick' }, t.label);
      tick.style.left = pct(t.pos);
      ticks.append(tick);
    }
    fig.append(h('div', { class: 'span-ends' }, h('span', null, span.start_label), h('span', null, span.end_label)), line, ticks);
    return fig;
  }

  function drawRankedBars(spec) {
    const fig = h('div', { class: 'fig', role: 'img', 'aria-label': spec.alt });
    fig.append(h('p', { class: 'fig-caption' }, spec.axis_label));
    for (const bar of spec.bars) {
      const plot = h('div', { class: 'rb-plot' });
      for (const g of spec.grid) {
        const line = h('span', { class: 'rb-gridline' });
        line.style.left = pct(g.pos);
        plot.append(line);
      }
      const mark = h('span', { class: 'rb-bar' });
      mark.style.width = pct(bar.frac);
      const value = h('span', { class: 'rb-value' }, bar.display);
      value.style.left = pct(bar.frac);
      plot.append(mark, value);
      const row = h('div', { class: 'rb-row' },
        h('div', { class: 'rb-label' }, h('span', { class: 'rb-name' }, bar.label), bar.secondary ? h('span', { class: 'rb-secondary' }, bar.secondary) : null),
        h('div', { class: 'rb-track' }, plot));
      attachTip(row, bar.display, bar.title);
      fig.append(row);
    }
    const axis = h('div', { class: 'rb-plot' });
    for (const g of spec.grid) {
      const tick = h('span', { class: 'rb-tick' }, g.label);
      tick.style.left = pct(g.pos);
      axis.append(tick);
    }
    fig.append(h('div', { class: 'rb-axis' }, h('div'), axis));
    return fig;
  }

  function drawQ4(spec) {
    const fig = h('div', { class: 'fig strip', role: 'img', 'aria-label': spec.alt });
    for (const bar of spec.bars) {
      const track = h('div', { class: 'seg-track' });
      for (const part of bar.parts) {
        const seg = h('div', { class: `seg seg-${part.key}` }, h('span', { class: 'seg-num' }, part.display));
        seg.style.flex = `${part.share} 1 0%`;
        attachTip(seg, part.title, bar.label);
        track.append(seg);
      }
      resizeObserver.observe(track);
      fig.append(h('div', { class: 'seg-bar' }, h('p', { class: 'seg-name' }, bar.label), track,
        h('div', { class: 'seg-values' }, bar.parts.map((part) =>
          h('span', null, h('i', { class: 'swatch seg-' + part.key }), part.title)))));
    }
    fig.append(h('ul', { class: 'legend' }, spec.legend.map((l) => h('li', null, h('span', { class: `swatch seg-${l.key}` }), l.label))));
    return fig;
  }

  function fitSegments(track) {
    for (const seg of track.children) {
      const label = seg.firstElementChild;
      label.classList.remove('hide');
      if (label.offsetWidth + 20 > seg.clientWidth) label.classList.add('hide');
    }
  }

  function drawQ5(spec) {
    const fig = h('div', { class: 'fig' });
    const w = spec.window;
    fig.append(h('div', { class: 'win', role: 'img', 'aria-label': w.aria },
      h('div', { class: 'win-track' }, h('div', { class: 'win-band' }, w.band_label), h('div', { class: 'win-cut' })),
      h('div', { class: 'win-labels' }, h('span', null, w.start_label), h('span', null, w.end_label))));
    if (spec.people.length) {
      fig.append(h('ul', { class: 'people' }, spec.people.map((p) => h('li', null, h('span', { class: 'person-name' }, p.name), p.detail))));
    } else if (spec.empty_text) {
      fig.append(h('p', { class: 'empty' }, spec.empty_text));
    }
    return fig;
  }

  function drawQ6(spec) {
    const fig = h('div', { class: 'fig' });
    const card = spec.card;
    if (card) {
      fig.append(h('div', { class: 'q6-card' },
        h('p', { class: 'q6-caption' }, 'Billed amount'),
        h('p', { class: 'q6-amount' }, card.amount),
        h('p', { class: 'q6-status' }, `Claim status: ${card.status}`),
        card.count > 1 ? h('p', { class: 'q6-total' }, `${card.count} claims, total ${card.total}`) : null));
    }
    spec.chains.forEach((chain, i) => {
      if (spec.chains.length > 1) fig.append(h('p', { class: 'chain-title' }, `Row ${i + 1}`));
      const label = spec.chains.length > 1 ? `${spec.alt} (row ${i + 1})` : spec.alt;
      fig.append(h('div', { class: 'chain-wrap', role: 'img', 'aria-label': label }, h('ol', { class: 'chain' }, chain.nodes.map(drawNode))));
    });
    return fig;
  }

  function drawNode(node) {
    return h('li', { class: node.missing ? 'node node-missing' : 'node' },
      h('p', { class: 'node-label' }, node.role === 'alert' ? h('span', { class: 'node-dot' }) : null, node.label),
      h('p', { class: 'node-main' }, node.status ? `${node.main} (${node.status})` : node.main),
      node.sub ? h('p', { class: 'node-sub' }, node.sub) : null);
  }

  function drawTable(table) {
    const kinds = table.columns.map((c) => (c.numeric ? 'num' : /\bID$/.test(c.label) ? 'id' : null));
    const head = h('tr', null, table.columns.map((c, i) => h('th', { scope: 'col', class: kinds[i] }, c.label)));
    const rows = table.cells.map((cells) => h('tr', null, cells.map((cell, i) => h('td', { class: kinds[i] }, cell))));
    const wrap = h('div', { class: 'table-wrap', role: 'region', tabindex: '0', 'aria-label': 'Rows returned by MySQL' }, h('table', null, h('thead', null, head), h('tbody', null, rows)));
    const hint = h('p', { class: 'scroll-hint', hidden: true }, 'Scroll sideways to see all columns.');
    resizeObserver.observe(wrap);
    return [wrap, hint];
  }

  function fitTable(wrap) {
    const scrolls = wrap.scrollWidth > wrap.clientWidth + 1;
    wrap.classList.remove('sticky-first');
    const firstWidth = wrap.querySelector('th').getBoundingClientRect().width;
    wrap.classList.toggle('sticky-first', scrolls && firstWidth <= wrap.clientWidth * 0.4);
    wrap.nextElementSibling.hidden = !scrolls;
  }

  function drawSql(data) {
    const details = h('details', null, h('summary', null, 'SQL sent to MySQL'), h('pre', null, h('code', null, data.sql)));
    if (data.params.length) {
      details.append(h('p', { class: 'scope' }, 'Values sent with the query'),
        h('dl', { class: 'params' }, data.params.flatMap((p) => [h('dt', null, p.name), h('dd', null, p.value)])));
    }
    return details;
  }

  async function testConnection() {
    const r = await api('GET', '/api/connection/test', undefined, { db: true });
    state.connTest = r;
    renderConnPanel();
  }

  function renderConnPanel() {
    const panel = $('conn-panel');
    clear(panel);
    const r = state.connTest;
    panel.append(h('h2', null, 'Connection test'));
    if (!r) {
      panel.append(h('p', null, 'Testing…'));
      return;
    }
    if (!r.ok) {
      panel.append(h('p', null, h('strong', null, 'Error: '), richText(r.data.error.title)), h('p', { class: 'help' }, 'The red box on this page says how to fix it.'));
      return;
    }
    const words = { success: 'OK', warning: 'Warning', error: 'Error', info: 'Note' };
    const kinds = { success: 'ok', warning: 'warn', error: 'error', info: 'info' };
    panel.append(h('ul', null, r.data.messages.map((m) => h('li', null, msgBox(kinds[m.level] || 'info', h('p', null, h('strong', null, `${words[m.level] || 'Note'}: `), richText(m.text)))))));
  }

  async function toggleConnPanel() {
    const button = $('test-conn');
    const open = button.getAttribute('aria-expanded') !== 'true';
    button.setAttribute('aria-expanded', String(open));
    $('conn-panel').hidden = !open;
    if (open) {
      state.connTest = null;
      renderConnPanel();
      await testConnection();
    }
  }

  const snapshot = () => ({ device_id: $('f-device').value, metric_code: $('f-metric').value, value: $('f-value').value, date: $('f-date').value, time: $('f-time').value });

  async function loadOptions() {
    state.options = null;
    state.optionsFailed = false;
    setAddEnabled(false, 'Loading devices and metrics…');
    const r = await api('GET', '/api/reading/options', undefined, { db: true });
    if (!r.ok) {
      state.optionsFailed = true;
      setAddEnabled(false, "Can't save until the devices and metrics load. Click Try again in the red box on this page.");
      fillSelect($('f-device'), [], "Couldn't load devices");
      fillSelect($('f-metric'), [], "Couldn't load metrics");
      return;
    }
    state.options = r.data;
    const { devices, metrics, now_utc: now } = r.data;
    $('f-date-help').textContent = `YYYY-MM-DD. Today in UTC is ${now.date}.`;
    $('f-time-help').textContent = `24-hour HH:MM. It is ${now.time} UTC now.`;
    if (!devices.length || !metrics.length) {
      fillSelect($('f-device'), [], 'No devices');
      fillSelect($('f-metric'), [], 'No metrics');
      setAddEnabled(false, 'Nothing to save yet.');
      $('fill-note').replaceChildren(msgBox('warn', h('p', null, h('strong', null, 'Warning: '), 'The database has no devices or no metrics yet, so a reading cannot be added.')));
      return;
    }
    fillSelect($('f-device'), devices.map((d) => [d.device_id, d.short_label || d.label]), 'Choose a device');
    fillSelect($('f-metric'), metrics.map((m) => [m.code, m.label]), 'Choose a metric');
    setAddEnabled(true);
    updateAddHelp();
    scheduleCheck(0);
  }

  function fillSelect(select, pairs, placeholder) {
    clear(select);
    select.append(h('option', { value: '' }, placeholder));
    for (const [value, label] of pairs) select.append(h('option', { value }, label));
    select.disabled = !pairs.length;
  }

  function setAddEnabled(on, reason) {
    for (const id of ['fill-demo', 'fill-dup']) $(id).disabled = !on;
    const save = $('save');
    if (on) save.removeAttribute('aria-disabled');
    else save.setAttribute('aria-disabled', 'true');
    $('f-value').disabled = !on;
    $('f-date').disabled = !on;
    $('f-time').disabled = !on;
    if (!on) {
      $('will-store').textContent = reason;
      showGauge(null);
    }
  }

  function updateAddHelp() {
    const device = (state.options.devices || []).find((d) => d.device_id === $('f-device').value);
    $('f-device-help').textContent = device ? device.label : '';
    const metric = (state.options.metrics || []).find((m) => m.code === $('f-metric').value);
    $('f-value-label').textContent = metric ? `Value (${metric.unit})` : 'Value';
  }

  function setFieldError(id, message) {
    const p = $(`${id}-error`);
    const control = $(id);
    clear(p);
    if (message) p.append(icon('error'), h('span', { class: 'sr-only' }, 'Error: '), h('span', null, message));
    p.hidden = !message;
    if (control) {
      if (message) control.setAttribute('aria-invalid', 'true');
      else control.removeAttribute('aria-invalid');
    }
  }

  function showFieldErrors(fields) {

    const showing = (id) => !$(`${id}-error`).hidden;
    for (const name of FIELD_NAMES) {
      const id = FIELD_IDS[name];
      setFieldError(id, state.touched.has(name) || showing(id) ? fields[name] : '');
    }
    const p = $('f-observed-error');
    const observed = fields.observed_at && ((state.touched.has('date') && state.touched.has('time')) || !p.hidden) ? fields.observed_at : '';
    clear(p);
    if (observed) p.append(icon('error'), h('span', { class: 'sr-only' }, 'Error: '), h('span', null, observed));
    p.hidden = !observed;
    for (const id of ['f-date', 'f-time']) {
      if (observed) $(id).setAttribute('aria-invalid', 'true');
      else if (!fields[id === 'f-date' ? 'date' : 'time']) $(id).removeAttribute('aria-invalid');
    }
  }

  function scheduleCheck(delay) {
    state.seq += 1;
    state.checkFailed = false;
    if (state.checkCtl) state.checkCtl.abort();
    clearTimeout(state.checkTimer);
    if (!state.options || state.optionsFailed) return;
    $('will-store').textContent = 'Checking…';
    state.checkTimer = setTimeout(sendCheck, delay);
  }

  async function sendCheck() {
    const seq = state.seq;
    state.checkCtl = new AbortController();
    let r;
    try {
      r = await api('POST', '/api/reading/check', { ...snapshot(), seq, last_saved: state.lastSaved }, { signal: state.checkCtl.signal, db: true });
    } catch (_) {
      return;
    }
    if (seq !== state.seq) return;
    if (!r.ok) {
      checkUnavailable();
      return;
    }
    if (r.data.seq !== state.seq) return;
    applyCheck(r.data);
  }

  function checkUnavailable() {
    state.checkFailed = true;
    state.lastCheck = null;
    state.messagesKey = '';
    $('will-store').textContent = 'Could not check just now. Edit a field or click Try again.';
    clear($('check-messages'));
    showGauge(null);
  }

  function showNotReady() {
    const shown = !!document.querySelector('#view-add .field-error:not([hidden])');
    $('will-store').textContent = shown ? 'Not ready to save: fix the field marked in red.' : 'Not ready to save yet.';
  }

  function applyCheck(data) {
    state.lastCheck = data;
    showFieldErrors(data.fields);
    if (data.valid) {
      $('will-store').textContent = data.will_store;
    } else {
      showNotReady();
    }
    renderCheckMessages(data.messages);
    showGauge(data.valid ? data.gauge : null);
  }

  function renderCheckMessages(messages) {
    const key = JSON.stringify(messages);
    if (key === state.messagesKey) return;
    state.messagesKey = key;
    const box = $('check-messages');
    clear(box);
    for (const m of messages) {
      const warn = m.level === 'warning';
      box.append(msgBox(warn ? 'warn' : 'info', h('p', null, h('strong', null, warn ? 'Warning: ' : 'Note: '), m.text)));
    }
  }

  let gaugeSpec = null;
  function showGauge(spec) {
    gaugeSpec = spec;
    const box = $('gauge');
    clear(box);
    box.classList.remove('strip');
    if (!spec) {
      box.append(h('p', { class: 'gauge-empty' }, 'Enter a value, date and time to see the goal check.'));
      return;
    }
    drawGauge(spec, box);
  }

  function drawGauge(spec, box) {
    box.classList.add('strip');
    const inner = box.clientWidth - 24;
    const v = inner >= 440 ? spec.wide : spec.narrow;
    const m = v.marker;
    const svg = s('svg', { class: 'gauge-svg', viewBox: `0 0 ${v.width} ${v.height}`, role: 'img', 'aria-label': spec.alt, 'data-variant': v.width }, s('title', null, spec.alt));
    if (v.band) {
      svg.append(s('rect', { class: 'g-band', x: v.band.x, y: 70, width: v.band.w, height: 44, rx: 4 }),
        s('text', { class: v.band.inside ? 'g-band-text' : 'g-label', x: v.band.label_x, y: v.band.label_y, 'text-anchor': 'middle' }, v.band.label));
    }
    svg.append(s('line', { class: 'g-axis', x1: v.axis.x1, x2: v.axis.x2, y1: v.axis.y, y2: v.axis.y }));
    for (const t of v.ticks) {
      svg.append(s('line', { class: 'g-tick', x1: t.x, x2: t.x, y1: v.axis.y, y2: v.axis.y + 8 }),
        s('text', { class: 'g-tick-text', x: t.x, y: v.axis.y + 28, 'text-anchor': t.anchor || 'middle' }, t.label));
    }
    const marker = s('g', { class: m.outside ? 'g-out' : null },
      s('polygon', { class: 'g-marker', points: `${m.x - 11},40 ${m.x + 11},40 ${m.x},66` }),
      s('text', { class: 'g-marker-text', x: m.text_x, y: 30, 'text-anchor': m.anchor }, m.text));
    attachTip(marker, m.text, spec.alt);
    svg.append(marker);
    clear(box);
    box.append(svg);
  }

  new ResizeObserver(() => {
    const svg = $('gauge').querySelector('svg');
    if (!gaugeSpec || !svg) return;
    const wanted = $('gauge').clientWidth - 24 >= 440 ? gaugeSpec.wide.width : gaugeSpec.narrow.width;
    if (String(wanted) !== svg.dataset.variant) drawGauge(gaugeSpec, $('gauge'));
  }).observe($('gauge'));

  const clearSaveResult = () => clear($('save-result'));

  function onFieldEdited(name) {

    if ($(FIELD_IDS[name]).tagName === 'SELECT') state.touched.add(name);
    else state.touched.delete(name);
    clearSaveResult();
    clear($('fill-note'));
    if (state.options) updateAddHelp();
    scheduleCheck(300);
  }

  function renderStoredRow(row) {
    return h('div', { class: 'table-wrap stored kv-table' }, h('table', { class: 'kv-table' },
      h('caption', null, 'Stored row, re-read from MySQL'),
      h('thead', null, h('tr', null, h('th', { scope: 'col' }, 'Field'), h('th', { scope: 'col' }, 'Value'))),
      h('tbody', null, row.fields.map((f) => h('tr', null, h('th', { scope: 'row' }, f.name), h('td', null, f.value))))));
  }

  function drawTrace() {
    return h('div', { class: 'strip trace-box' }, s('svg', { class: 'trace', viewBox: '0 0 160 40', 'aria-hidden': 'true' },
      s('path', { pathLength: 1, d: 'M2 24 H38 L46 24 L54 6 L64 36 L72 24 H96 L102 17 L108 24 H158' })));
  }

  function afterSave(kind, data, withTrace) {
    const box = $('save-result');
    clear(box);
    box.append(msgBox(kind, h('p', null, h('strong', null, data.message))));
    if (data.note) box.append(msgBox('warn', h('p', null, h('strong', null, 'Warning: '), data.note)));
    if (data.stored_row) box.append(renderStoredRow(data.stored_row));
    const after = h('div', { class: 'after-save' });
    if (withTrace) after.append(drawTrace());
    const see = h('button', { type: 'button', class: 'btn', id: 'see-q4' }, 'See it in question 4');
    see.addEventListener('click', seeInQ4);
    after.append(see);
    box.append(after);
  }

  async function seeInQ4() {
    showView('explore', false);
    selectQuestion('Q4', false);
    await runQuery('Q4');
    $('q-title').focus();
  }

  async function saveReading(event) {
    event.preventDefault();
    if (state.saving || $('save').getAttribute('aria-disabled') === 'true') return;
    state.saving = true;
    clearTimeout(state.checkTimer);
    state.seq += 1;
    if (state.checkCtl) state.checkCtl.abort();
    const save = $('save');
    save.setAttribute('aria-disabled', 'true');
    save.textContent = 'Saving…';
    clearSaveResult();
    const r = await api('POST', '/api/reading/save', { ...snapshot(), last_saved: state.lastSaved }, { db: true });
    state.saving = false;
    save.textContent = 'Save reading';
    save.removeAttribute('aria-disabled');
    const box = $('save-result');
    if (r.ok && r.data.status === 'saved') {
      const conn = r.data.connection;
      state.lastSaved = { reading_id: r.data.reading_id, database: conn.database, host: conn.host, port: conn.port };
      afterSave('ok', r.data, true);
      markStale(STALE_SAVED, dependsOnReadings);
      scheduleCheck(0);
      return;
    }
    if (r.ok) {
      afterSave('info', r.data, false);
    } else {
      const error = r.data.error;
      if (error.kind === 'duplicate') {
        box.append(msgBox('warn', h('p', null, error.title)));
      } else if (error.kind === 'validation') {
        FIELD_NAMES.forEach((n) => state.touched.add(n));
        showFieldErrors(error.fields || {});
        box.append(msgBox('error', h('p', null, h('strong', null, 'Error: '), error.title)));
      } else if (error.kind === 'database') {
        box.append(msgBox('error', h('p', null, h('strong', null, 'Error: '), error.rolled_back ? 'Nothing was saved (transaction rolled back).' : 'Nothing was saved.')));
      } else {
        box.append(msgBox('error', h('p', null, h('strong', null, 'Error: '), error.title)));
      }
    }
    scheduleCheck(0);
  }

  async function fillExample(example) {
    if (!state.options) return;
    const r = await api('POST', '/api/reading/demo', { example }, { db: true });
    const note = $('fill-note');
    clear(note);
    if (!r.ok) {
      if (r.data.error && !GLOBAL_KINDS.has(r.data.error.kind)) note.append(msgBox('warn', h('p', null, h('strong', null, 'Warning: '), r.data.error.title)));
      return;
    }
    const fill = r.data.fill;
    $('f-device').value = fill.device_id;
    $('f-metric').value = fill.metric_code;
    $('f-value').value = fill.value;
    $('f-date').value = fill.date;
    $('f-time').value = fill.time;
    FIELD_NAMES.forEach((n) => state.touched.add(n));
    clearSaveResult();
    updateAddHelp();
    note.append(msgBox('info', h('p', null, r.data.message)));
    scheduleCheck(0);
  }

  function init() {
    $('tab-explore').addEventListener('click', () => showView('explore', false));
    $('tab-add').addEventListener('click', () => showView('add', false));
    for (const tab of document.querySelectorAll('[role="tab"]')) tab.addEventListener('keydown', onTabKey);
    window.addEventListener('hashchange', () => {
      if (location.hash === '#add') showView('add', false);
      else if (location.hash === '#explore') showView('explore', false);
    });
    document.querySelector('.skip').addEventListener('click', (e) => {
      e.preventDefault();
      $('main').focus();
    });
    $('test-conn').addEventListener('click', toggleConnPanel);
    $('retry').addEventListener('click', () => (state.retry || retryEnvironment)());
    $('q-form').addEventListener('submit', (e) => {
      e.preventDefault();
      if (runButton.getAttribute('aria-disabled') !== 'true') runQuery(state.qid);
    });

    for (const [name, id] of Object.entries(FIELD_IDS)) {
      const el = $(id);
      el.addEventListener(el.tagName === 'SELECT' ? 'change' : 'input', () => onFieldEdited(name));
      el.addEventListener('blur', () => {
        if (el.value === '') return;
        state.touched.add(name);

        if (state.lastCheck && state.lastCheck.seq === state.seq) {
          showFieldErrors(state.lastCheck.fields);
          if (!state.lastCheck.valid) showNotReady();
        }
      });
    }
    $('reading-form').addEventListener('submit', saveReading);
    $('fill-demo').addEventListener('click', () => fillExample('demo'));
    $('fill-dup').addEventListener('click', () => fillExample('duplicate'));

    showGauge(null);
    showView(location.hash === '#add' ? 'add' : 'explore', false);
    loadQuestions().then(testConnection);
  }

  init();
})();
