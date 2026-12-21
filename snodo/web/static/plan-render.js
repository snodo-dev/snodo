/* Timeline-driven SVG plan scene. */
(function () {
  "use strict";

  const clamp = (x) => Math.max(0, Math.min(1, x));
  const progress = (t, start, end) => start == null ? 0 :
    end == null || end <= start ? (t >= start ? 1 : 0) : clamp((t - start) / (end - start));
  const colors = {
    text: "var(--text, #202938)", muted: "var(--muted, #667085)",
    surface: "var(--surface, #ffffff)", line: "var(--border, #98a2b3)",
    accent: "var(--accent, #526bd4)", ok: "var(--ok, #16805d)"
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
      .style("display", "block");
    const edgeLayer = svg.append("g").attr("fill", "none");
    const main = nodes.find((n) => n.kind === "main");
    if (main) edgeLayer.append("line").attr("x1", 20).attr("x2", layout.width - 20)
      .attr("y1", main.y).attr("y2", main.y).attr("stroke", colors.line).attr("stroke-width", 3);
    const edge = edgeLayer.selectAll("path").data(edges).join("path")
      .attr("stroke", colors.accent).attr("stroke-width", 1.5);
    const node = svg.append("g").selectAll("g").data(nodes).join("g")
      .attr("class", (n) => "plan-node plan-node-" + n.kind);
    node.filter((n) => n.clickable).attr("tabindex", 0).attr("role", "button")
      .attr("aria-label", (n) => "Select plan " + n.planName).style("cursor", "pointer")
      .on("click", (event, n) => { if (options.onSelectPlan) options.onSelectPlan(n.planName); })
      .on("keydown", (event, n) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          if (options.onSelectPlan) options.onSelectPlan(n.planName);
        }
      });
    const boxes = node.filter((n) => !["agent", "merge", "main"].includes(n.kind));
    boxes.append("rect").attr("x", -45).attr("y", -17).attr("width", 90).attr("height", 34)
      .attr("rx", 9).attr("fill", colors.surface).attr("stroke", colors.accent)
      .attr("stroke-width", (n) => n.selected ? 3 : 1.5);
    boxes.append("text").attr("text-anchor", "middle").attr("y", 4)
      .attr("fill", colors.text).attr("font-size", 10).text((n) => n.label);
    const agents = node.filter((n) => n.kind === "agent");
    agents.append("circle").attr("r", 12).attr("fill", colors.surface).attr("stroke", colors.line).attr("stroke-width", 3);
    agents.append("circle").attr("class", "progress").attr("r", 12).attr("fill", "none")
      .attr("stroke", colors.accent).attr("stroke-width", 3).attr("transform", "rotate(-90)");
    agents.append("text").attr("text-anchor", "middle").attr("y", 4).attr("font-size", 10)
      .attr("fill", colors.text).text((n) => n.role === "coder" ? "C" : "V");
    agents.append("text").attr("x", 15).attr("y", 4).attr("font-size", 9)
      .attr("fill", colors.muted).text((n) => n.label);
    const merges = node.filter((n) => n.kind === "merge");
    merges.append("rect").attr("x", -9).attr("y", -9).attr("width", 18).attr("height", 18)
      .attr("transform", "rotate(45)").attr("stroke", colors.accent);
    merges.append("text").attr("text-anchor", "middle").attr("y", 27)
      .attr("font-size", 10).attr("fill", colors.text);
    const mainNode = node.filter((n) => n.kind === "main");
    mainNode.append("circle").attr("r", 14).attr("fill", colors.surface).attr("stroke", colors.ok);
    mainNode.append("text").attr("class", "check").attr("text-anchor", "middle").attr("y", 5)
      .attr("fill", colors.ok).attr("font-size", 16);
    mainNode.append("text").attr("text-anchor", "middle").attr("y", 30)
      .attr("fill", colors.text).attr("font-size", 10).text((n) => n.label);
    const phase = d3.select(host).append("p").attr("class", "plan-phase").style("color", colors.muted);

    function draw(t) {
      t = Number.isFinite(t) ? Math.max(0, Math.min(t, timeline.duration)) : 0;
      const intro = timeline.introEnd || 2500;
      const taskFor = (n) => tasks[n.taskId] || {};
      const agentFor = (n) => (taskFor(n).agents || []).find((a) => (a.name === n.label || (a.name && a.name.length > 30 && a.name.slice(0, 29) + "…" === n.label)) && a.role === n.role) || {};
      const waveFor = (n) => waves.find((w) => w.id === n.wave) || {};
      const startFor = (n) => {
        if (n.kind === "intent" || n.kind === "main") return 0;
        if (n.kind === "plan") return intro * 0.2;
        if (n.kind === "wave") return waveFor(n).start == null ? intro * 0.45 : Math.max(intro * 0.45, waveFor(n).start - 400);
        if (n.kind === "task" || n.kind === "merge") return taskFor(n).start;
        if (n.kind === "agent") return agentFor(n).start;
        return timeline.rail && timeline.rail.at != null ? timeline.rail.at : null;
      };
      const appear = (n) => {
        const start = startFor(n);
        return start == null ? 0 : progress(t, start, Math.min(start + 300, timeline.duration));
      };
      const delivered = timeline.rail && timeline.rail.at != null && t >= timeline.rail.at;
      node.attr("opacity", (n) => appear(n) * (n.clickable ? 0.6 : 1))
        .attr("transform", (n) => {
          let x = n.x, y = n.y, scale = 0.65 + 0.35 * appear(n);
          if (n.kind === "agent") {
            const a = agentFor(n), task = taskFor(n);
            const target = nodes.find((m) => m.kind === "merge" && m.taskId === n.taskId);
            if (target && task.mergeAt != null && a.end != null) {
              const p = progress(t, a.end, Math.max(a.end, task.mergeAt));
              x += (target.x - x) * p; y += (target.y - y) * p; scale *= 1 - 0.5 * p;
            }
          }
          return "translate(" + x + "," + y + ") scale(" + scale + ")";
        });
      agents.select("circle.progress").attr("stroke-dasharray", (n) => {
        const a = agentFor(n), circumference = 2 * Math.PI * 12;
        return (circumference * progress(t, a.start, a.end)) + " " + circumference;
      });
      merges.select("rect").attr("fill", (n) => taskFor(n).mergeAt != null && t >= taskFor(n).mergeAt ? colors.accent : colors.surface);
      merges.select("text").text((n) => {
        const list = taskFor(n).agents || [];
        const merged = taskFor(n).mergeAt != null && t >= taskFor(n).mergeAt;
        return (merged ? list.length : list.filter((a) => a.end != null && t >= a.end).length) + "/" + list.length;
      });
      mainNode.select("text.check").text(delivered ? "✓" : "");
      edge.attr("d", (e) => {
        const a = byId.get(e.from), b = byId.get(e.to);
        if (!a || !b) return "";
        const p = appear(b);
        return "M" + a.x + "," + a.y + "L" + (a.x + (b.x - a.x) * p) + "," + (a.y + (b.y - a.y) * p);
      }).attr("opacity", (e) => {
        const a = byId.get(e.from), b = byId.get(e.to);
        return a && b ? Math.min(appear(a), appear(b)) * (b.clickable ? 0.6 : 0.7) : 0;
      });
      const activeWave = waves.filter((w) => w.start != null && t >= w.start).at(-1);
      const merging = Object.values(tasks).some((task) => task.mergeAt != null && t >= task.mergeAt);
      const running = Object.values(tasks).some((task) => task.start != null && t >= task.start);
      phase.text(delivered ? "Delivered" : merging ? "Merging" : running ? "Tasks running" :
        activeWave ? "Wave " + activeWave.id : t >= intro * 0.45 ? "Wave 1" : t >= intro * 0.2 ? "Plans" : "Intent");
    }
    return { draw, destroy: () => { svg.remove(); phase.remove(); } };
  }
  window.snodoPlan = window.snodoPlan || {};
  window.snodoPlan.render = { create };
}());
