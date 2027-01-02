/* Timeline-driven SVG plan scene. */
(function () {
  "use strict";

  const clamp = (x) => Math.max(0, Math.min(1, x));
  const progress = (t, start, end) => start == null ? 0 :
    end == null || end <= start ? (t >= start ? 1 : 0) : clamp((t - start) / (end - start));
  // Layout owns box widths; this fallback supports older layout producers.
  const boxWidth = (n) => n.w == null ? Math.max(90, Math.min(210, (n.label || "").length * 6.2 + 24)) : n.w;
  const MIN_WIDTH_RATIO = 0.75;
  const colors = {
    text: "var(--text, #202938)", muted: "var(--muted, #667085)",
    surface: "var(--surface, #ffffff)", line: "var(--border, #98a2b3)",
    intent: "var(--plan-intent, #526bd4)", plan: "var(--plan-plan, #526bd4)",
    wave: "var(--plan-wave, #7c5cbf)", noop: "var(--muted, #667085)", task: "var(--plan-task, #2876a3)",
    coder: "var(--plan-coder, #2876a3)", validator: "var(--plan-validator, #8755a4)",
    merge: "var(--plan-merge, #4f5d6a)", integration: "var(--plan-integration, #b65b37)",
    main: "var(--plan-main, #16805d)", pass: "var(--plan-pass, #16805d)",
    linkMessage: "var(--plan-link-message, #2876a3)", linkPlan: "var(--plan-link-plan, #7c5cbf)",
    warn: "var(--plan-warn, #a76808)", fail: "var(--plan-fail, #bd3535)"
  };

  const nodeColor = (n) => n.kind === "link" ? (n.role === "plan" ? colors.linkPlan : colors.linkMessage) :
    colors[n.kind === "agent" ? n.role : n.kind] || colors.task;
  const validatorColors = new Map([
    ["security", "var(--plan-validator-security, #a8470f)"],
    ["architecture", "var(--plan-validator-architecture, #245d99)"],
    ["quality", "var(--plan-validator-quality, #626900)"],
    ["acceptance", "var(--plan-validator-acceptance, #6d3fb0)"],
    ["review", "var(--plan-validator-acceptance, #6d3fb0)"]
  ]);
  const agentColor = (n) => n.role === "validator" ?
    validatorColors.get(n.category) || "var(--plan-validator-other, #625b70)" : nodeColor(n);
  const reconColor = (n) => (Number(n.failed_agents) || 0) > 0 || n.status === "failed" ?
    colors.fail : colors.merge;
  const outcomeColor = (outcome, fallback) => {
    if (["pass", "passed", "success", "completed", "done"].includes(outcome)) return colors.pass;
    if (["warn", "warning"].includes(outcome)) return colors.warn;
    if (["fail", "failed", "blocker", "blocked", "errored", "error"].includes(outcome)) return colors.fail;
    return fallback;
  };
  const pie = (p) => {
    if (p <= 0) return "";
    if (p >= 1) return "M0,-11 A11,11 0 1,1 0,11 A11,11 0 1,1 0,-11 Z";
    const angle = 2 * Math.PI * p;
    return "M0,0 L0,-11 A11,11 0 " + (p > 0.5 ? 1 : 0) + ",1 " +
      (11 * Math.sin(angle)) + "," + (-11 * Math.cos(angle)) + " Z";
  };

  function create(host, layout, timeline, options) {
    options = options || {};
    const nodes = layout.nodes || [];
    const edges = layout.edges || [];
    const tasks = timeline.tasks || {};
    const waves = timeline.waves || [];
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const plan = nodes.find((n) => n.kind === "plan" && n.selected);
    const svg = d3.select(host).append("svg")
      .attr("viewBox", "0 0 " + layout.width + " " + layout.height)
      .attr("width", "100%").attr("height", "auto")
      .attr("role", "img").attr("aria-label", "Plan graph: " + (plan ? plan.planName : "Plan"))
      .style("display", "block").style("min-width", (layout.width * MIN_WIDTH_RATIO) + "px");
    const base = { x: 0, y: 0, w: layout.width, h: layout.height };
    let view = { ...(options.view || base) };
    let drag = null;
    let dragged = false;
    const applyView = () => svg.attr("viewBox", [view.x, view.y, view.w, view.h].join(" "));
    applyView();
    const boxOf = () => {
      const el = svg.node();
      const box = el && el.getBoundingClientRect ? el.getBoundingClientRect() : null;
      return box && box.width > 0 && box.height > 0 ? box : null;
    };
    svg.style("cursor", "grab");
    svg.on("wheel", (event) => {
      const box = boxOf();
      if (!box) return;
      event.preventDefault();
      const w = Math.min(base.w * 1.5, Math.max(base.w / 8, view.w * Math.exp(event.deltaY * 0.0015)));
      const k = w / view.w;
      const px = (event.clientX - box.left) / box.width;
      const py = (event.clientY - box.top) / box.height;
      const h = view.h * k;
      view = { x: view.x + px * (view.w - w), y: view.y + py * (view.h - h), w, h };
      applyView();
    });
    svg.on("mousedown", (event) => {
      if (event.button !== 0) return;
      dragged = false;
      drag = { x: event.clientX, y: event.clientY, vx: view.x, vy: view.y };
    });
    svg.on("mousemove", (event) => {
      const box = boxOf();
      if (!drag || !box) return;
      const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
      if (!dragged && Math.hypot(dx, dy) < 4) return;
      dragged = true;
      view = { ...view, x: drag.vx - dx * view.w / box.width, y: drag.vy - dy * view.h / box.height };
      applyView();
    });
    const endDrag = () => { drag = null; };
    svg.on("mouseup", endDrag);
    svg.on("mouseleave", endDrag);
    svg.on("click", (event) => {
      if (dragged && event.stopPropagation) event.stopPropagation();
      dragged = false;
    }, true);
    svg.on("dblclick", () => { view = { ...base }; applyView(); });
    const edgeLayer = svg.append("g").attr("fill", "none");
    const main = nodes.find((n) => n.kind === "main");
    if (main) edgeLayer.append("line").attr("x1", main.x).attr("x2", layout.width - 20)
      .attr("y1", main.y).attr("y2", main.y).attr("stroke", colors.line).attr("stroke-width", 3);
    const edge = edgeLayer.selectAll("path").data(edges).join("path")
      .attr("class", (e) => (byId.get(e.to) || {}).running ? "plan-edge-flow" : null)
      .attr("stroke", (e) => agentColor(byId.get(e.to) || {})).attr("stroke-width", 1.5)
      .attr("stroke-dasharray", (e) => e.kind === "link" ? "5 4" : null);
    const arrows = edgeLayer.selectAll("path.arrow").data(edges).join("path")
      .attr("class", "arrow").attr("fill", (e) => agentColor(byId.get(e.to) || {}));
    const node = svg.append("g").selectAll("g").data(nodes).join("g")
      .attr("class", (n) => "plan-node plan-node-" + n.kind +
        (n.running ? " plan-node-running" : "") + (n.pending ? " plan-node-pending" : ""));
    node.filter((n) => n.clickable).attr("tabindex", 0).attr("role", "button")
      .attr("aria-label", (n) => "Select plan " + n.planName).style("cursor", "pointer")
      .on("click", (event, n) => { if (options.onSelectPlan) options.onSelectPlan(n.planName); })
      .on("keydown", (event, n) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          if (options.onSelectPlan) options.onSelectPlan(n.planName);
        }
      });
    const linkedPlans = node.filter((n) => n.kind === "link" && n.role === "plan" && n.project && n.plan);
    linkedPlans.attr("tabindex", 0).attr("role", "button")
      .attr("aria-label", (n) => "Select plan " + n.project + " / " + n.plan).style("cursor", "pointer")
      .on("click", (event, n) => { if (options.onSelectPlan) options.onSelectPlan(n.plan, n.project); })
      .on("keydown", (event, n) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          if (options.onSelectPlan) options.onSelectPlan(n.plan, n.project);
        }
      });
    const stageFor = (n) => n.stage || (n.kind === "chip" && n.taskId ? { kind: "task", ref: n.taskId } : null);
    node.filter((n) => stageFor(n)).attr("tabindex", 0).attr("role", "button")
      .attr("aria-label", (n) => "Show what happened in " + n.label).style("cursor", "pointer")
      .on("click", (event, n) => { if (options.onSelectStage) options.onSelectStage(stageFor(n)); })
      .on("keydown", (event, n) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          if (options.onSelectStage) options.onSelectStage(stageFor(n));
        }
      });
    const boxes = node.filter((n) => !["agent", "merge", "main", "chip", "recon"].includes(n.kind));
    boxes.append("rect").attr("x", (n) => -boxWidth(n) / 2).attr("y", -17).attr("width", boxWidth).attr("height", 34)
      .attr("rx", 9).attr("fill", colors.surface).attr("stroke", nodeColor)
      .attr("stroke-width", (n) => n.selected ? 3 : 1.5)
      .attr("stroke-dasharray", (n) => n.kind === "noop" ? "5 4" : null);
    boxes.append("text").attr("text-anchor", "middle").attr("y", 4)
      .attr("fill", colors.text).attr("font-size", 10).text((n) => n.label);
    boxes.filter((n) => n.title != null).append("title").text((n) => n.title);
    const chips = node.filter((n) => n.kind === "chip").append("g").attr("class", "plan-chip");
    chips.append("rect").attr("x", (n) => -boxWidth(n) / 2).attr("y", -12)
      .attr("width", boxWidth).attr("height", 24).attr("rx", 8)
      .attr("fill", colors.surface).attr("stroke", colors.pass);
    chips.append("text").attr("x", (n) => -boxWidth(n) / 2 + 9).attr("y", 4)
      .attr("fill", colors.pass).attr("font-size", 10).text("✓");
    chips.append("text").attr("x", (n) => -boxWidth(n) / 2 + 23).attr("y", 4)
      .attr("fill", colors.text).attr("font-size", 10).text((n) => n.label);
    const recons = node.filter((n) => n.kind === "recon");
    recons.append("rect").attr("x", -10).attr("y", -10).attr("width", 20).attr("height", 20)
      .attr("rx", 5).attr("fill", colors.surface).attr("stroke", reconColor)
      .attr("stroke-width", 1.5)
      .attr("stroke-dasharray", (n) => n.status === "running" ? "5 4" : null);
    recons.append("text").attr("text-anchor", "middle").attr("y", 4)
      .attr("fill", colors.text).attr("font-size", 10).text("R");
    recons.append("title").text((n) => n.title == null ? "" : n.title);
    const agents = node.filter((n) => n.kind === "agent");
    agents.append("circle").attr("class", "agent-body").attr("r", 12).attr("fill", colors.surface).attr("stroke", agentColor).attr("stroke-width", 2);
    agents.append("path").attr("class", "progress").attr("fill", agentColor);
    agents.append("text").attr("text-anchor", "middle").attr("y", 4).attr("font-size", 10)
      .attr("fill", colors.text).attr("stroke", colors.surface).attr("stroke-width", 3)
      .attr("paint-order", "stroke").text((n) => n.role === "coder" ? "C" : "V");
    const agentLabels = agents.append("text").attr("x", 15).attr("y", 4).attr("font-size", 9)
      .attr("fill", (n) => n.role === "validator" ? agentColor(n) : colors.muted)
      .attr("stroke", colors.surface).attr("stroke-width", 3).attr("paint-order", "stroke")
      .text((n) => (n.prefix ? n.prefix + " " : "") + n.label);
    agentLabels.filter((n) => n.role === "validator" && (n.suffix || n.model))
      .append("tspan").attr("dx", 4).attr("fill", colors.muted).text((n) => n.suffix || n.model);
    const merges = node.filter((n) => n.kind === "merge");
    merges.append("rect").attr("x", -9).attr("y", -9).attr("width", 18).attr("height", 18)
      .attr("transform", "rotate(45)").attr("stroke", colors.merge);
    merges.append("text").attr("text-anchor", "middle").attr("y", 27)
      .attr("font-size", 10).attr("fill", colors.text);
    const mainNode = node.filter((n) => n.kind === "main");
    mainNode.append("circle").attr("r", 14).attr("fill", colors.surface).attr("stroke", colors.main);
    mainNode.append("text").attr("class", "check").attr("text-anchor", "middle").attr("y", 5)
      .attr("fill", colors.main).attr("font-size", 16);
    mainNode.append("text").attr("text-anchor", "middle").attr("y", 30)
      .attr("fill", colors.text).attr("font-size", 10).text((n) => n.label);
    if (window.snodoPlan.strip && timeline.timing) window.snodoPlan.strip.draw(svg, layout, timeline.timing);
    const phase = d3.select(host).append("p").attr("class", "plan-phase").style("color", colors.muted);

    function draw(t) {
      t = Number.isFinite(t) ? Math.max(0, Math.min(t, timeline.duration)) : 0;
      const intro = timeline.introEnd || 2500;
      const taskFor = (n) => tasks[n.taskId] || {};
      const nameMatches = (name, n) => name === n.label || (name && name.length > 30 && name.slice(0, 29) + "…" === n.label);
      const agentFor = (n) => (taskFor(n).agents || []).find((a) => nameMatches(a.name, n) && a.role === n.role) || {};
      const waveFor = (n) => waves.find((w) => w.id === n.wave) || {};
      const waveStartFor = (wave) => wave.start == null ? intro * 0.45 : Math.max(intro * 0.45, wave.start - 400);
      const startFor = (n) => {
        if (n.kind === "intent" || n.kind === "main" || n.kind === "recon") return 0;
        if (n.kind === "plan") return intro * 0.2;
        if (n.kind === "wave" || n.kind === "noop") return waveStartFor(waveFor(n));
        if (n.kind === "chip") return taskFor(n).start == null ? 0 : taskFor(n).start;
        if (n.kind === "task" || n.kind === "merge") {
          const start = taskFor(n).start;
          return start == null ? waveStartFor(waveFor(n)) : start;
        }
        if (n.kind === "agent") return agentFor(n).start;
        return timeline.rail && timeline.rail.at != null ? timeline.rail.at : null;
      };
      const appear = (n) => {
        if (n.kind === "link") return 1;
        const start = startFor(n);
        return start == null ? 0 : progress(t, start, Math.min(start + 300, timeline.duration));
      };
      const delivered = timeline.state === "done" && timeline.rail && timeline.rail.at != null && t >= timeline.rail.at;
      const live = timeline.live || {};
      const dots = new Map();
      if (live.running) (live.active || []).forEach((entry) => {
        let target = nodes.find((n) => n.kind === "agent" && n.taskId === entry.task &&
          n.role === entry.role && nameMatches(entry.name, n));
        if (!target && entry.role === "coder") target = nodes.find((n) => n.kind === "task" && n.taskId === entry.task);
        if (target) dots.set(target, (dots.get(target) || []).concat([{ target, entry }]));
      });
      const liveDots = node.selectAll("g.plan-live-dot").data((n) => dots.get(n) || []).join("g")
        .attr("class", "plan-live-dot")
        .attr("transform", (d) => "translate(" + (d.target.kind === "agent" ? 9 : boxWidth(d.target) / 2) + "," + (d.target.kind === "agent" ? -9 : -17) + ")");
      liveDots.selectAll("circle").data((d) => [d]).join("circle").attr("r", 4).attr("fill", colors.pass);
      node.attr("opacity", (n) => appear(n) * (n.clickable ? 0.6 : 1))
        .attr("transform", (n) => "translate(" + n.x + "," + n.y + ") scale(" + (0.65 + 0.35 * appear(n)) + ")");
      const finished = (n) => agentFor(n).end != null && t >= agentFor(n).end;
      agents.select("circle.agent-body").attr("stroke", (n) =>
        finished(n) ? outcomeColor(agentFor(n).outcome, agentColor(n)) : agentColor(n));
      agents.select("path.progress").attr("d", (n) => {
        const a = agentFor(n);
        return pie(progress(t, a.start, a.end));
      });
      merges.select("rect").attr("fill", (n) => taskFor(n).mergeAt != null && t >= taskFor(n).mergeAt ? colors.merge : colors.surface);
      merges.select("text").text((n) => {
        const list = taskFor(n).agents || [];
        const merged = taskFor(n).mergeAt != null && t >= taskFor(n).mergeAt;
        return (merged ? list.length : list.filter((a) => a.end != null && t >= a.end).length) + "/" + list.length;
      });
      mainNode.select("text.check").text(delivered ? "✓" : "");
      edge.attr("d", (e) => {
        const a = byId.get(e.from), b = byId.get(e.to);
        if (!a || !b) return "";
        if (e.kind === "link") return "M" + a.x + "," + a.y + "L" + b.x + "," + b.y;
        if (a.kind === "agent" && b.kind === "merge") {
          const agent = agentFor(a), task = taskFor(a);
          const p = agent.end == null || task.mergeAt == null ? 0 : progress(t, agent.end, task.mergeAt);
          return "M" + a.x + "," + a.y + "L" + (a.x + (b.x - a.x) * p) + "," + (a.y + (b.y - a.y) * p);
        }
        if (a.kind === "integration" && b.kind === "main") {
          const startY = a.y + 17, endY = b.y - 15;
          if (a.x === b.x) return "M" + a.x + "," + startY + "V" + endY;
          const channel = (startY + endY) / 2;
          return "M" + a.x + "," + startY + "V" + channel + "H" + b.x + "V" + endY;
        }
        if (a.kind === "wave" && (b.kind === "task" || b.kind === "chip")) {
          return "M" + a.x + "," + (a.y + 17) + "V" + b.y + "H" + (b.x - boxWidth(b) / 2);
        }
        if (a.kind === "merge" && (b.kind === "wave" || b.kind === "integration")) {
          const endX = b.kind === "integration" ? b.x - boxWidth(b) / 2 : b.x;
          const endY = b.kind === "wave" ? b.y + 17 : b.y;
          const channel = (a.x + endX) / 2;
          return "M" + a.x + "," + a.y + "H" + channel + "V" + endY + "H" + endX;
        }
        const p = appear(b);
        return "M" + a.x + "," + a.y + "L" + (a.x + (b.x - a.x) * p) + "," + (a.y + (b.y - a.y) * p);
      }).attr("opacity", (e) => {
        const a = byId.get(e.from), b = byId.get(e.to);
        return a && b ? (e.kind === "link" ? 0.7 : Math.min(appear(a), appear(b)) * (b.clickable ? 0.6 : 0.7)) : 0;
      });
      arrows.attr("d", (e) => {
        const a = byId.get(e.from), b = byId.get(e.to);
        if (!a || !b) return "";
        let complete = e.kind === "link" || appear(b) >= 1, x = b.x, y = b.y, dx = b.x - a.x, dy = b.y - a.y;
        let straight = true;
        if (a.kind === "agent" && b.kind === "merge") {
          const agent = agentFor(a), task = taskFor(a);
          complete = agent.end != null && task.mergeAt != null && progress(t, agent.end, task.mergeAt) >= 1;
        } else if (e.kind !== "link" && a.kind === "integration" && b.kind === "main") {
          straight = false; y = b.y - 15; dx = 0; dy = 1;
        } else if (a.kind === "wave" && (b.kind === "task" || b.kind === "chip")) {
          straight = false; x = b.x - boxWidth(b) / 2; dx = x - a.x; dy = 0;
        } else if (a.kind === "merge" && (b.kind === "wave" || b.kind === "integration")) {
          straight = false; x = b.kind === "integration" ? b.x - boxWidth(b) / 2 : b.x;
          y = b.kind === "wave" ? b.y + 17 : b.y;
          dx = x - a.x; dy = 0;
        }
        if (!complete || (e.kind !== "link" && !appear(a))) return "";
        const length = Math.hypot(dx, dy);
        if (!length) return "";
        dx /= length; dy /= length;
        if (straight) {
          const radius = b.kind === "agent" ? 13 : b.kind === "merge" ? 13 : b.kind === "main" ? 15 :
            Math.min(Math.abs(dx) > 1e-9 ? boxWidth(b) / 2 / Math.abs(dx) : Infinity,
              Math.abs(dy) > 1e-9 ? 17 / Math.abs(dy) : Infinity);
          x -= dx * radius; y -= dy * radius;
        }
        return "M" + x + "," + y + "L" + (x - 7 * dx + 3 * dy) + "," +
          (y - 7 * dy - 3 * dx) + "L" + (x - 7 * dx - 3 * dy) + "," +
          (y - 7 * dy + 3 * dx) + "Z";
      }).attr("opacity", (e) => {
        const a = byId.get(e.from), b = byId.get(e.to);
        return a && b ? (e.kind === "link" ? 0.7 : Math.min(appear(a), appear(b)) * (b.clickable ? 0.6 : 0.7)) : 0;
      });
      const activeWave = waves.filter((w) => w.start != null && t >= w.start).at(-1);
      const merging = Object.values(tasks).some((task) => task.mergeAt != null && t >= task.mergeAt);
      const running = Object.values(tasks).some((task) => task.start != null && t >= task.start);
      phase.text(live.running ? "Running" : delivered ? "Delivered" : merging ? "Merging" : running ? "Tasks running" :
        activeWave ? "Wave " + activeWave.id : t >= intro * 0.45 ? "Wave 1" : t >= intro * 0.2 ? "Plans" : "Intent");
    }
    return { draw, getView: () => ({ ...view }), destroy: () => { svg.remove(); phase.remove(); } };
  }
  window.snodoPlan = window.snodoPlan || {};
  window.snodoPlan.render = { create };
}());
