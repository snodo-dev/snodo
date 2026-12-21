/* Pure geometry for the plan graph; coordinates are canvas-relative. */
(function () {
  "use strict";

  const list = (value) => Array.isArray(value) ? value : [];
  const text = (value, fallback) => typeof value === "string" && value ? value : fallback;
  const label = (value) => value.length > 30 ? value.slice(0, 29) + "…" : value;

  function build(detail, size) {
    detail = detail && typeof detail === "object" ? detail : {};
    size = size && typeof size === "object" ? size : {};
    const width = Number.isFinite(size.width) && size.width > 0 ? size.width : 1100;
    const height = Number.isFinite(size.height) && size.height > 0 ? size.height : 720;
    const nodes = [];
    const edges = [];
    const add = (id, kind, x, y, name, extra) => {
      nodes.push(Object.assign({ id, kind, x, y, label: label(name) }, extra));
      return id;
    };
    const connect = (from, to, kind) => {
      edges.push({ id: "edge-" + edges.length, from, to, kind });
    };
    const planName = text(detail.name, "Plan");
    const intent = add("intent", "intent", width * 0.07, height * 0.45,
      text(detail.intent_text, text(detail.intent, "Intent")));
    const plan = add("plan", "plan", width * 0.2, height * 0.45, planName,
      { planName, selected: true, clickable: false });
    connect(intent, plan, "flow");
    const siblings = list(detail.siblings && detail.siblings.siblings)
      .filter((sibling) => sibling && typeof sibling.name === "string" && sibling.name !== planName);
    siblings.forEach((sibling, index) => {
      const y = height * (0.08 + 0.74 * (index + 1) / (siblings.length + 1));
      const id = add("sibling-" + index, "plan", width * 0.13, y, sibling.name,
        { planName: sibling.name, selected: false, clickable: true });
      connect(intent, id, "flow");
    });

    const waves = list(detail.waves);
    const events = list(detail.events);
    let previous = [plan];
    waves.forEach((wave, wi) => {
      wave = wave && typeof wave === "object" ? wave : {};
      const waveId = wave.id == null ? wi + 1 : wave.id;
      const start = width * (0.28 + 0.57 * wi / Math.max(waves.length, 1));
      const band = width * 0.57 / Math.max(waves.length, 1);
      const waveNode = add("wave-" + wi, "wave", start, height * 0.1,
        "Wave " + String(waveId), { wave: waveId });
      previous.forEach((id) => connect(id, waveNode, "flow"));
      const tasks = list(wave.tasks);
      const merges = [];
      tasks.forEach((rawTask, ti) => {
        const taskId = typeof rawTask === "string" ? rawTask : String(rawTask == null ? ti : rawTask);
        const x = start + band * 0.35;
        const y = height * (0.18 + 0.64 * (ti + 1) / (tasks.length + 1));
        const task = add("task-" + wi + "-" + ti, "task", x, y, taskId, { taskId, wave: waveId });
        connect(waveNode, task, "flow");
        const agents = [];
        const seen = new Set();
        events.forEach((event) => {
          if (!event || event.task !== taskId) return;
          const names = event.type === "dispatch" ? [event.coder] :
            event.type === "validate" ? list(event.validators) : [];
          names.forEach((name) => {
            const role = event.type === "dispatch" ? "coder" : "validator";
            const key = role + "\u0000" + name;
            if (typeof name === "string" && name && !seen.has(key)) {
              seen.add(key);
              agents.push({ name, role });
            }
          });
        });
        // Put the coder first even when events arrive out of order.
        agents.sort((a, b) => (a.role === "coder" ? 0 : 1) - (b.role === "coder" ? 0 : 1));
        const merge = add("merge-" + wi + "-" + ti, "merge", start + band * 0.9, y,
          "Merge", { taskId, wave: waveId });
        merges.push(merge);
        const shown = agents.slice(0, 8);
        if (!shown.length) connect(task, merge, "merge");
        shown.forEach((agent, ai) => {
          const spread = Math.min(height * 0.05, height * 0.28 / (tasks.length + 1));
          const ay = y + (ai - (shown.length - 1) / 2) * spread / 4;
          const id = add("agent-" + wi + "-" + ti + "-" + ai, "agent",
            start + band * 0.65, ay, agent.name, { taskId, wave: waveId, role: agent.role });
          connect(task, id, "spawn");
          connect(id, merge, "merge");
        });
      });
      previous = merges.length ? merges : [waveNode];
    });
    const integration = add("integration", "integration", width * 0.92, height * 0.45,
      text(detail.integration && detail.integration.branch, "Integration"));
    previous.forEach((id) => connect(id, integration, "flow"));
    const main = add("main", "main", width * 0.5, height * 0.94, "main");
    connect(integration, main, "merge");
    return { width, height, nodes, edges };
  }

  window.snodoPlan = window.snodoPlan || {};
  window.snodoPlan.layout = { build };
}());
