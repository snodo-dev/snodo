// Reference sketch of the plan-view scene (D3 selection, master clock, pure stateAt). Not shipped; kept as a design reference for the plan-view tasks.
/* Intent -> plans -> wave -> tasks -> 6 agents each -> merge -> integration -> main.
   One shared scene (nodes, edges, timeline). Three renderers: D3, Cytoscape, vis-network. */
(function () {
  'use strict';

  // ---------- scene ----------
  const ROLES = [
    { k: 'coder', l: 'C', c: '#f59e0b' },
    { k: 'adr', l: 'A', c: '#8b5cf6' },
    { k: 'quality', l: 'Q', c: '#06b6d4' },
    { k: 'security', l: 'S', c: '#ef4444' },
    { k: 'tests', l: 'T', c: '#10b981' },
    { k: 'acceptance', l: '\u2713', c: '#3b82f6' },
  ];
  // pr, eo, eio, eb helpers
  const pr = (t, r) => Math.max(0, Math.min(1, (t - r[0]) / (r[1] - r[0])));
  const eo = (x) => 1 - Math.pow(1 - x, 3);
  const eio = (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2);
  const eb = (x) => { const c1 = 1.70158, c3 = c1 + 1; return 1 + c3 * Math.pow(x - 1, 3) + c1 * Math.pow(x - 1, 2); };

  // plans that belong to the intent (the selected one is expanded, the others are drill-down targets)
  const PLANS = [
    { id: 'planA', label: 'mail-tab', status: 'running', tasks: ['1.1 mail-data', '1.2 mail-widget'] },
    { id: 'planB', label: 'mail-sending', status: 'queued', tasks: ['1.1 send-route', '1.2 send-form'] },
    { id: 'planC', label: 'mail-config', status: 'done', tasks: ['1.1 config-key', '1.2 config-docs'] },
  ];
  let N, byId, E, TASKS, TL, DURATION, SEL = 'planA';
  const W = [[2400, 3600, 3000, 2600, 4200, 3200], [3000, 2400, 3800, 2800, 3300, 4000]];

  function buildScene(sel) {
    SEL = sel;
    N = []; byId = {}; E = [];
    const add = (n) => { N.push(n); byId[n.id] = n; return n; };
    add({ id: 'base', type: 'base', label: 'main', mode: 'static' });
    add({ id: 'intent', type: 'intent', label: 'Intent: Mail tab', mode: 'grow' });
    PLANS.forEach((pl) => add({ id: pl.id, type: 'plan', label: pl.label, parent: 'intent', mode: 'fly', dim: pl.id !== sel, status: pl.status }));
    add({ id: 'wave1', type: 'wave', label: 'Wave 1', parent: sel, mode: 'fly' });
    add({ id: 'intentB', type: 'intentB', label: 'Intent', project: 'snodo-cloud', mode: 'grow' });
    add({ id: 'planR1', type: 'plan', label: 'oauth-lease', parent: 'intentB', mode: 'fly', remote: true, status: 'running' });
    add({ id: 'planR2', type: 'plan', label: 'prod-discovery', parent: 'intentB', mode: 'fly', remote: true, status: 'queued' });
    const plan = PLANS.filter((pl) => pl.id === sel)[0];
    TASKS = [{ id: 't1', label: plan.tasks[0] }, { id: 't2', label: plan.tasks[1] }];
    TASKS.forEach((t) => add({ id: t.id, type: 'task', label: t.label, parent: 'wave1', mode: 'fly' }));
    TASKS.forEach((t, k) => {
      ROLES.forEach((r, i) => add({ id: t.id + 'a' + i, type: 'agent', role: r, task: t.id, k, i, label: r.k, parent: t.id, mode: 'fly' }));
    });
    TASKS.forEach((t) => add({ id: 'm_' + t.id, type: 'merge', label: 'merge', task: t.id, mode: 'grow' }));
    add({ id: 'integ', type: 'integ', label: 'integration branch', mode: 'grow' });
    add({ id: 'done', type: 'done', label: 'main', mode: 'grow' });

    N.forEach((n) => { if (n.parent) E.push({ id: n.parent + '>' + n.id, from: n.parent, to: n.id, kind: 'tree' }); });
    N.filter((n) => n.type === 'agent').forEach((a) => E.push({ id: a.id + '>m_' + a.task, from: a.id, to: 'm_' + a.task, kind: 'merge', agent: a.id }));
    TASKS.forEach((t) => E.push({ id: 'm_' + t.id + '>integ', from: 'm_' + t.id, to: 'integ', kind: 'flow', key: 'f_' + t.id }));
    E.push({ id: 'integ>done', from: 'integ', to: 'done', kind: 'flow', key: 'f_done' });
    E.push({ id: 'm_t1>intentB', from: 'm_t1', to: 'intentB', kind: 'flow', key: 'f_msg', msg: true });
    E.push({ id: 'base>done', from: 'base', to: 'done', kind: 'rail' });

    TL = {};
    TL.intent = { spawn: [0, 500] };
    PLANS.forEach((pl, i) => { TL[pl.id] = { spawn: pl.id === sel ? [500, 1100] : [560 + i * 40, 1160 + i * 40] }; });
    TL.wave1 = { spawn: [1100, 1700] };
    TL.t1 = { spawn: [1700, 2300] };
    TL.t2 = { spawn: [1750, 2350] };
    const MD = [];
    TASKS.forEach((t, k) => {
      let maxEnd = 0;
      ROLES.forEach((r, i) => {
        const s0 = 2300 + k * 60 + i * 90;
        const w0 = s0 + 600;
        TL[t.id + 'a' + i] = { spawn: [s0, s0 + 600], work: [w0, w0 + W[k][i]] };
        maxEnd = Math.max(maxEnd, w0 + W[k][i]);
      });
      const ms = maxEnd + 350;
      ROLES.forEach((r, i) => { TL[t.id + 'a' + i].merge = [ms + i * 80, ms + i * 80 + 700]; });
      TL['m_' + t.id] = { spawn: [ms + 300, ms + 900] };
      const md = ms + 5 * 80 + 700;
      MD.push(md);
      TL['f_' + t.id] = [md + 100, md + 800];
    });
    TL.integ = { spawn: [Math.min.apply(null, MD) + 400, Math.min.apply(null, MD) + 900] };
    const lastMd = Math.max.apply(null, MD);
    TL.f_done = [lastMd + 900, lastMd + 1600];
    TL.done = { spawn: [lastMd + 1400, lastMd + 1900] };
    const m0 = MD[0] + 300;
    TL.f_msg = [m0, m0 + 1100];
    TL.intentB = { spawn: [m0 + 1050, m0 + 1550] };
    TL.planR1 = { spawn: [m0 + 1500, m0 + 2100] };
    TL.planR2 = { spawn: [m0 + 1620, m0 + 2220] };
    DURATION = Math.max(lastMd + 2600, m0 + 3200);
  }
  buildScene('planA');

  function phase(t) {
    if (t >= TL.f_msg[0] && t < TL.planR2.spawn[1] + 400) return 'The orchestrator messages another project; its intent turns into plans of its own';
    if (t < TL.t1.spawn[0]) return 'An intent becomes plans, then waves, then tasks';
    if (t < TL.t1a5.spawn[1]) return 'Each task spawns six agents at once';
    const firstMerge = Math.min(TL.t1a0.merge[0], TL.t2a0.merge[0]);
    if (t < firstMerge) return 'Agents work in parallel, each on its own check';
    if (t < TL.integ.spawn[0]) return 'Agents converge and merge into their task';
    if (t < TL.f_done[0]) return 'Tasks merge into the integration branch';
    if (t < TL.done.spawn[1]) return 'Integration merges to main';
    return 'Plan complete: main is updated';
  }

  // ---------- state at time t ----------
  function stateAt(t, tg) {
    const S = { nodes: {}, edges: {} };
    N.forEach((n) => {
      const T = tg[n.id];
      const tl = TL[n.id] || {};
      const sp = tl.spawn ? pr(t, tl.spawn) : 1;
      let x = T.x, y = T.y, s = 1, o = 1, ring = 0, active = false, txt = '';
      if (n.mode === 'grow') { s = eb(sp); o = Math.min(1, sp * 3); }
      else if (n.mode === 'fly') {
        const p = S.nodes[n.parent];
        const e = eo(sp);
        x = p.x + (T.x - p.x) * e; y = p.y + (T.y - p.y) * e;
        s = 0.35 + 0.65 * e; o = Math.min(1, sp * 3);
      }
      if (n.type === 'agent') {
        ring = pr(t, tl.work);
        active = ring > 0 && ring < 1;
        const m = eio(pr(t, tl.merge));
        if (m > 0) {
          const M = tg['m_' + n.task];
          x = x + (M.x - x) * m; y = y + (M.y - y) * m;
          s *= 1 - 0.65 * m;
          if (m > 0.92) o *= 1 - (m - 0.92) / 0.08;
        }
      }
      S.nodes[n.id] = { id: n.id, x, y, s, o, ring, active, txt };
    });
    // badges
    TASKS.forEach((tk) => {
      let done = 0, arrived = 0;
      ROLES.forEach((r, i) => { const tl = TL[tk.id + 'a' + i]; if (t >= tl.work[1]) done++; if (t >= tl.merge[1]) arrived++; });
      const ready = t >= TL[tk.id + 'a0'].spawn[0];
      S.nodes[tk.id].txt = !ready ? '' : arrived === 6 ? 'merged' : done + '/6 checks';
      S.nodes['m_' + tk.id].txt = arrived + '/6';
    });
    const mergedTasks = TASKS.filter((tk) => t >= TL['f_' + tk.id][1]).length;
    S.nodes.integ.txt = mergedTasks + '/2 tasks';
    S.nodes.done.txt = t >= TL.done.spawn[1] ? 'merged' : '';
    S.nodes.done.glow = t >= TL.done.spawn[0] ? pr(t, [TL.done.spawn[0], TL.done.spawn[1] + 600]) : 0;
    ['planR1', 'planR2'].forEach((id) => { S.nodes[id].txt = t >= TL[id].spawn[1] ? byId[id].status : ''; });
    S.nodes.intentB.txt = '';
    PLANS.forEach((pl) => {
      const tx = pl.id === SEL ? (t >= TL.done.spawn[1] ? 'complete' : t >= TL.wave1.spawn[0] ? 'running' : '') : (t >= TL[pl.id].spawn[1] ? pl.status + ' \u00b7 click' : '');
      S.nodes[pl.id].txt = tx;
    });
    S.nodes.intent.txt = '';
    S.nodes.wave1.txt = '';
    // edges
    E.forEach((e) => {
      const st = { id: e.id, kind: e.kind, from: e.from, to: e.to, p: 1, o: 0 };
      if (e.kind === 'tree') {
        const c = S.nodes[e.to];
        st.o = Math.min(1, pr(t, TL[e.to].spawn) * 2) * 0.9; st.useCur = true;
      } else if (e.kind === 'merge') {
        const mp = pr(t, TL[e.agent].merge);
        st.p = mp; st.o = mp > 0 ? (mp < 1 ? 0.7 : 0.18) : 0;
      } else if (e.kind === 'flow') {
        const p = pr(t, TL[e.key]);
        st.p = p; st.o = p > 0 ? (p < 1 ? 0.9 : 0.5) : 0; st.particle = p > 0 && p < 1;
      } else if (e.kind === 'rail') {
        st.o = 1; st.p = 1; st.hi = pr(t, TL.done.spawn);
      }
      S.edges[e.id] = st;
    });
    return S;
  }

  // ---------- theme ----------
  function theme() {
    const cs = getComputedStyle(document.documentElement);
    const g = (k) => cs.getPropertyValue(k).trim();
    return { bg: g('--bg'), fg: g('--fg'), mute: g('--mute'), line: g('--line'), card: g('--card'), accent: g('--accent'), ok: g('--ok'), rail: g('--rail') };
  }
  const roleColor = (n) => n.role.c;
  const MSG = '#c026d3';

  // fixed layout for the D3 view (hand-placed layered columns)
  const VW = 1100, VH = 720, RAIL_Y = 520;
  const COL = { intent: 80, plan: 220, wave: 360, task: 500, agent: 660, merge: 810, integ: 930, done: 1030 };
  function d3Targets() {
    const tg = {
      base: { x: 60, y: RAIL_Y },
      intent: { x: COL.intent, y: 330 },
      wave1: { x: COL.wave, y: 230 },
      t1: { x: COL.task, y: 125 },
      t2: { x: COL.task, y: 335 },
      integ: { x: COL.integ, y: 230 },
      done: { x: COL.done, y: RAIL_Y },
    };
    tg.intentB = { x: 880, y: 655 }; tg.planR1 = { x: 1010, y: 625 }; tg.planR2 = { x: 1010, y: 685 };
    let sib = 0;
    PLANS.forEach((pl) => { tg[pl.id] = { x: COL.plan, y: pl.id === SEL ? 230 : 405 + 62 * sib++ }; });
    TASKS.forEach((t) => {
      const ty = tg[t.id].y;
      tg['m_' + t.id] = { x: COL.merge, y: ty };
      ROLES.forEach((r, i) => { tg[t.id + 'a' + i] = { x: COL.agent, y: ty + (i - 2.5) * 30 }; });
    });
    return tg;
  }

  // ---------- renderer: D3 ----------
  function makeD3(host) {
    const th = theme();
    const tg = d3Targets();
    const svg = d3.select(host).append('svg').attr('viewBox', '0 0 ' + VW + ' ' + VH).attr('width', '100%').attr('height', '100%').style('display', 'block');
    // column headers
    const heads = [['Intent', COL.intent], ['Plans', COL.plan], ['Wave', COL.wave], ['Tasks', COL.task], ['Agents', COL.agent], ['Merge', COL.merge], ['Integration', COL.integ]];
    svg.append('g').selectAll('text').data(heads).enter().append('text').attr('x', (d) => d[1]).attr('y', 22).attr('text-anchor', 'middle')
      .attr('font-size', 10).attr('letter-spacing', 1).attr('fill', th.mute).text((d) => d[0].toUpperCase());
    svg.append('rect').attr('x', 8).attr('y', 596).attr('width', VW - 16).attr('height', VH - 604).attr('rx', 10).attr('fill', 'none').attr('stroke', th.line).attr('stroke-dasharray', '4 5');
    svg.append('text').attr('x', 22).attr('y', 616).attr('font-size', 10).attr('letter-spacing', 1).attr('fill', th.mute).text('ANOTHER PROJECT: SNODO-CLOUD');
    const gEdge = svg.append('g').attr('fill', 'none');
    const gPart = svg.append('g');
    const gNode = svg.append('g');

    const edgeSel = {};
    E.forEach((e) => {
      const p = gEdge.append('path').attr('stroke-linecap', 'round');
      if (e.kind === 'rail') p.attr('stroke', th.rail).attr('stroke-width', 6);
      else if (e.kind === 'flow') p.attr('stroke', e.msg ? MSG : th.accent).attr('stroke-width', e.msg ? 2 : 2.5);
      else if (e.kind === 'merge') p.attr('stroke', byId[e.agent].role.c).attr('stroke-width', 1.5);
      else p.attr('stroke', th.line).attr('stroke-width', 1.6);
      edgeSel[e.id] = p;
    });
    const railHi = gEdge.append('path').attr('stroke', th.ok).attr('stroke-width', 6).attr('stroke-linecap', 'round');
    const parts = {};
    ['f_t1', 'f_t2', 'f_done'].forEach((k) => { parts[k] = gPart.append('circle').attr('r', 5).attr('fill', th.accent).attr('opacity', 0); });
    parts.f_msg = gPart.append('g').attr('opacity', 0);
    parts.f_msg.append('rect').attr('x', -9).attr('y', -6).attr('width', 18).attr('height', 12).attr('rx', 2).attr('fill', MSG);
    parts.f_msg.append('path').attr('d', 'M-9,-6 L0,1 L9,-6').attr('fill', 'none').attr('stroke', '#fff').attr('stroke-width', 1.4);

    const nodeSel = {};
    N.forEach((n) => {
      const g = gNode.append('g');
      const ty = n.type;
      if (ty === 'intent') {
        g.append('circle').attr('r', 36).attr('fill', th.accent);
        g.append('text').attr('text-anchor', 'middle').attr('y', -2).attr('fill', '#fff').attr('font-size', 11).attr('font-weight', 600).text('Intent');
        g.append('text').attr('text-anchor', 'middle').attr('y', 12).attr('fill', '#fff').attr('font-size', 10).text('Mail tab');
      } else if (ty === 'plan') {
        g.append('rect').attr('x', -48).attr('y', -20).attr('width', 96).attr('height', 40).attr('rx', 11).attr('fill', th.card).attr('stroke', th.accent).attr('stroke-width', n.dim ? 1.4 : 3);
        if (n.dim) g.style('cursor', 'pointer').on('click', () => window.__select(n.id));
        g.append('text').attr('text-anchor', 'middle').attr('y', -2).attr('fill', th.fg).attr('font-size', 11).attr('font-weight', 600).text(n.label);
        n.sub = g.append('text').attr('text-anchor', 'middle').attr('y', 11).attr('fill', th.mute).attr('font-size', 9);
        if (n.remote) { g.select('rect').attr('stroke', MSG).attr('stroke-width', 1.6); g.style('cursor', 'pointer').on('click', () => window.__remote && window.__remote(n)); }
      } else if (ty === 'intentB') {
        g.append('circle').attr('r', 26).attr('fill', MSG);
        g.append('text').attr('text-anchor', 'middle').attr('y', 4).attr('fill', '#fff').attr('font-size', 11).attr('font-weight', 600).text('Intent');
        g.append('text').attr('text-anchor', 'middle').attr('y', 42).attr('fill', th.mute).attr('font-size', 10).text(n.project);
      } else if (ty === 'wave') {
        g.append('rect').attr('x', -34).attr('y', -17).attr('width', 68).attr('height', 34).attr('rx', 9).attr('fill', th.card).attr('stroke', th.accent).attr('stroke-width', 1.6);
        g.append('text').attr('text-anchor', 'middle').attr('y', 4).attr('fill', th.fg).attr('font-size', 11).attr('font-weight', 600).text(n.label);
      } else if (ty === 'task') {
        g.append('rect').attr('x', -58).attr('y', -22).attr('width', 116).attr('height', 44).attr('rx', 11).attr('fill', th.card).attr('stroke', th.accent).attr('stroke-width', 1.8);
        g.append('text').attr('text-anchor', 'middle').attr('y', -3).attr('fill', th.fg).attr('font-size', 11).attr('font-weight', 600).text(n.label);
        n.sub = g.append('text').attr('text-anchor', 'middle').attr('y', 12).attr('fill', th.mute).attr('font-size', 9.5);
      } else if (ty === 'agent') {
        const c = n.role.c, C = 2 * Math.PI * 14;
        g.append('circle').attr('r', 14).attr('fill', 'none').attr('stroke', th.line).attr('stroke-width', 3);
        n.ringEl = g.append('circle').attr('r', 14).attr('fill', 'none').attr('stroke', c).attr('stroke-width', 3).attr('stroke-linecap', 'round')
          .attr('transform', 'rotate(-90)').attr('stroke-dasharray', '0 ' + C);
        n.core = g.append('circle').attr('r', 9).attr('fill', c).attr('fill-opacity', 0.18);
        g.append('text').attr('text-anchor', 'middle').attr('y', 3.5).attr('fill', c).attr('font-size', 10).attr('font-weight', 700).text(n.role.l);
        g.append('text').attr('x', 20).attr('y', 3.5).attr('fill', th.mute).attr('font-size', 9.5).text(n.label);
        n.C = C;
      } else if (ty === 'merge') {
        g.append('rect').attr('x', -11).attr('y', -11).attr('width', 22).attr('height', 22).attr('rx', 3).attr('fill', th.accent).attr('transform', 'rotate(45)');
        n.sub = g.append('text').attr('text-anchor', 'middle').attr('y', 30).attr('fill', th.mute).attr('font-size', 9.5);
      } else if (ty === 'integ') {
        g.append('rect').attr('x', -62).attr('y', -22).attr('width', 124).attr('height', 44).attr('rx', 11).attr('fill', th.card).attr('stroke', th.ok).attr('stroke-width', 1.8);
        g.append('text').attr('text-anchor', 'middle').attr('y', -3).attr('fill', th.fg).attr('font-size', 11).attr('font-weight', 600).text('integration branch');
        n.sub = g.append('text').attr('text-anchor', 'middle').attr('y', 12).attr('fill', th.mute).attr('font-size', 9.5);
      } else if (ty === 'done') {
        n.glowEl = g.append('circle').attr('r', 20).attr('fill', th.ok).attr('opacity', 0);
        g.append('circle').attr('r', 15).attr('fill', th.ok);
        g.append('text').attr('text-anchor', 'middle').attr('y', 5).attr('fill', '#fff').attr('font-size', 15).attr('font-weight', 700).text('\u2713');
        g.append('text').attr('text-anchor', 'middle').attr('y', 34).attr('fill', th.fg).attr('font-size', 11).attr('font-weight', 600).text('main');
        n.sub = g.append('text').attr('text-anchor', 'middle').attr('y', 47).attr('fill', th.mute).attr('font-size', 9.5);
      } else if (ty === 'base') {
        g.append('circle').attr('r', 8).attr('fill', th.rail);
        g.append('text').attr('x', 0).attr('y', -16).attr('text-anchor', 'start').attr('fill', th.mute).attr('font-size', 10).text('main (base)');
      }
      nodeSel[n.id] = g;
    });

    const curve = (a, b) => {
      const mx = (a.x + b.x) / 2;
      return 'M' + a.x + ',' + a.y + 'C' + mx + ',' + a.y + ' ' + mx + ',' + b.y + ' ' + b.x + ',' + b.y;
    };
    function render(t) {
      const S = stateAt(t, tg);
      N.forEach((n) => {
        const s = S.nodes[n.id];
        const dim = n.dim ? 0.72 : 1;
        nodeSel[n.id].attr('transform', 'translate(' + s.x + ',' + s.y + ') scale(' + Math.max(0.001, s.s) + ')').attr('opacity', s.o * dim);
        if (n.sub) n.sub.text(s.txt);
        if (n.type === 'agent') {
          n.ringEl.attr('stroke-dasharray', (n.C * s.ring) + ' ' + n.C);
          n.core.attr('fill-opacity', s.ring >= 1 ? 0.9 : 0.18 + 0.2 * (s.active ? 0.5 + 0.5 * Math.sin(t / 120 + n.i) : 0));
        }
        if (n.type === 'done') n.glowEl.attr('opacity', (s.glow || 0) * (0.35 + 0.25 * Math.sin(t / 220)) * (s.glow >= 1 ? 1 : 1)).attr('r', 20 + 12 * (s.glow || 0));
      });
      E.forEach((e) => {
        const es = S.edges[e.id];
        const A = es.useCur ? S.nodes[e.from] : (tg[e.from] && e.kind !== 'tree' ? tg[e.from] : S.nodes[e.from]);
        const B = es.useCur ? S.nodes[e.to] : (tg[e.to] && e.kind !== 'tree' ? tg[e.to] : S.nodes[e.to]);
        const el = edgeSel[e.id];
        let d;
        if (e.kind === 'rail') d = 'M' + A.x + ',' + A.y + 'L' + B.x + ',' + B.y;
        else d = curve(A, B);
        el.attr('d', d).attr('opacity', es.o * (byId[e.to].dim ? 0.72 : 1));
        if (e.kind === 'merge' || e.kind === 'flow') {
          const L = el.node().getTotalLength();
          el.attr('stroke-dasharray', (L * es.p) + ' ' + (L + 5));
          if (e.kind === 'flow') {
            const pc = parts[e.key];
            if (es.particle) {
              const pt = el.node().getPointAtLength(L * eio(es.p));
              if (e.msg) pc.attr('transform', 'translate(' + pt.x + ',' + pt.y + ')').attr('opacity', 1);
              else pc.attr('cx', pt.x).attr('cy', pt.y).attr('opacity', 1);
            } else pc.attr('opacity', 0);
          }
        }
        if (e.kind === 'rail') {
          railHi.attr('d', d).attr('opacity', es.hi > 0 ? 1 : 0);
          const L = railHi.node().getTotalLength();
          railHi.attr('stroke-dasharray', (L * es.hi) + ' ' + (L + 5));
        }
      });
    }
    return { render, destroy: () => { host.innerHTML = ''; } };
  }

  // ---------- shared positions for Cytoscape / vis ----------
  function show(key) {
    if (cur) { cur.destroy(); cur = null; }
    Object.keys(hosts).forEach((k) => { hosts[k].style.display = k === key ? 'block' : 'none'; });
    document.querySelectorAll('.tab').forEach((b) => b.setAttribute('aria-selected', b.dataset.k === key ? 'true' : 'false'));
    document.querySelectorAll('.note').forEach((b) => { b.hidden = b.dataset.k !== key; });
    curKey = key;
    hosts[key].innerHTML = '';
    cur = builders[key](hosts[key]);
    cur.render(T);
    try { localStorage.setItem('spawn.tab', key); } catch (e) { /* ignore */ }
  }
  function frame(now) {
    const dt = now - last; last = now;
    if (playing) { T += dt * speed; if (T >= DURATION) { T = DURATION; playing = false; syncBtn(); } }
    if (cur) cur.render(T);
    scrub.value = T; tlabel.textContent = (T / 1000).toFixed(1) + ' s'; phaseEl.textContent = phase(T);
    requestAnimationFrame(frame);
  }
  function syncBtn() { playBtn.textContent = playing ? 'Pause' : (T >= DURATION ? 'Replay' : 'Play'); }
  playBtn.onclick = () => { if (T >= DURATION) T = 0; playing = !playing; syncBtn(); };
  el('restart').onclick = () => { T = 0; playing = true; syncBtn(); };
  scrub.oninput = () => { T = +scrub.value; playing = false; syncBtn(); };
  document.querySelectorAll('.spd').forEach((b) => { b.onclick = () => { speed = +b.dataset.s; document.querySelectorAll('.spd').forEach((x) => x.setAttribute('aria-pressed', x === b ? 'true' : 'false')); }; });
  document.querySelectorAll('.tab').forEach((b) => { b.onclick = () => show(b.dataset.k); });
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => show(curKey));
  window.__select = (id) => { el('hint').textContent = 'Click a dimmed plan to follow it instead'; buildScene(id); T = 0; playing = true; syncBtn(); scrub.max = DURATION; show(curKey); };
  window.__remote = (n) => { el('hint').textContent = 'That plan belongs to ' + byId.intentB.project + '. The real view opens it here with the same layout.'; };
  window.__seek = (ms) => { T = ms; playing = false; syncBtn(); if (cur) cur.render(T); };
  window.__tab = show;
  window.__DURATION = DURATION;

  let startTab = 'd3';
  try { const s = localStorage.getItem('spawn.tab'); if (s && builders[s]) startTab = s; } catch (e) { /* ignore */ }
  show(startTab);
  syncBtn();
  requestAnimationFrame((n) => { last = n; frame(n); });
})();
