/* Pure geometry for the plan graph; coordinates are canvas-relative. */
(function () {
  "use strict";

  const list = (value) => Array.isArray(value) ? value : [];
  const text = (value, fallback) => typeof value === "string" && value ? value : fallback;
  const label = (value) => value.length > 30 ? value.slice(0, 29) + "…" : value;

  const object = (value) => value && typeof value === "object" && !Array.isArray(value) ? value : null;
  const own = (value, key) => object(value) && Object.prototype.hasOwnProperty.call(value, key) ? value[key] : null;
  const coderPrefix = "coder:";

  // Geometry contract for box labels; renderers should use the supplied w.
  const boxWidth = (name) => Math.max(90, Math.min(210, name.length * 6.2 + 24));
  const boxKinds = new Set(["intent", "plan", "wave", "task", "chip", "noop", "integration", "recon"]);

  function duration(run) {
    if (!run || !Number.isFinite(run.started_at) || !Number.isFinite(run.completed_at)) return "";
    const seconds = Math.round(run.completed_at - run.started_at);
    if (seconds < 0) return "";
    const minutes = Math.floor(seconds / 60);
    return minutes ? minutes + "m " + (seconds % 60) + "s" : seconds + "s";
  }

  function build(detail, size) {
    detail = detail && typeof detail === "object" ? detail : {};
    size = size && typeof size === "object" ? size : {};
    const minWidth = Number.isFinite(size.width) && size.width > 0 ? size.width : 1100;
    const minHeight = Number.isFinite(size.height) && size.height > 0 ? size.height : 720;
    const nodes = [];
    const edges = [];
    const add = (id, kind, x, y, name, extra) => {
      const display = label(name);
      const geometry = boxKinds.has(kind) ? { w: boxWidth(display), title: name } : {};
      nodes.push(Object.assign({ id, kind, x, y, label: display }, geometry, extra));
      return id;
    };
    const connect = (from, to, kind) => {
      edges.push({ id: "edge-" + edges.length, from, to, kind });
    };
    const planName = text(detail.name, "Plan");
    const intentName = text(detail.intent_text, text(detail.intent, "Intent"));
    const siblings = list(detail.siblings && detail.siblings.siblings)
      .filter((sibling) => sibling && typeof sibling.name === "string" && sibling.name !== planName);
    const reconStamp = (item) => Number.isFinite(item.created_at) ? item.created_at : Number.MAX_SAFE_INTEGER;
    const recons = list(detail.recons)
      .filter((item) => object(item) && typeof item.recon_id === "string" && item.recon_id)
      .slice()
      .sort((a, b) => reconStamp(a) - reconStamp(b))
      .slice(0, 20);
    const planWidth = Math.max(boxWidth(label(planName)), ...siblings.map((s) => boxWidth(label(s.name))));
    const intentWidth = boxWidth(label(intentName));
    const intentX = 30 + intentWidth / 2;
    const reconWidth = 64;
    const reconGap = 24;
    const reconShift = recons.length ? reconWidth + reconGap : 0;
    const planX = 30 + intentWidth + 24 + reconShift + planWidth / 2;
    const leftHeight = (siblings.length + 1) * 48;
    const centerY = 40 + leftHeight / 2 - 24;
    const intent = add("intent", "intent", intentX, centerY, intentName);
    const plan = add("plan", "plan", planX, centerY, planName,
      { planName, selected: true, clickable: false, stage: { kind: "plan", ref: planName } });
    let previousPlanStep = intent;
    recons.forEach((item, index) => {
      const status = text(item.status, "unknown");
      const count = (value) => Number.isFinite(value) ? value : 0;
      const succeeded = count(item.succeeded_agents);
      const agents = count(item.agent_count);
      const failed = count(item.failed_agents);
      const title = "recon " + item.recon_id + " · " + status + " · " +
        succeeded + " of " + agents + " agents ok" + (item.inferred ? " · inferred" : "");
      const recon = add("recon-" + index, "recon",
        30 + intentWidth + reconGap + reconWidth / 2, 40 + index * 44, "recon", {
          w: reconWidth,
          title,
          recon_id: item.recon_id,
          status,
          started_at: item.created_at === undefined ? null : item.created_at,
          completed_at: item.completed_at === undefined ? null : item.completed_at,
          failed_agents: failed
        });
      connect(previousPlanStep, recon, "flow");
      previousPlanStep = recon;
    });
    connect(previousPlanStep, plan, "flow");
    siblings.forEach((sibling, index) => {
      const id = add("sibling-" + index, "plan", planX, 40 + (index + 1) * 48, sibling.name,
        { planName: sibling.name, selected: false, clickable: true });
      connect(intent, id, "flow");
    });
    // Put the selected plan at the top of the stack, independently of the intent.
    nodes.find((node) => node.id === plan).y = 40;

    const waves = list(detail.waves);
    const events = list(detail.events);
    const hasRunning = Object.values(object(detail.tasks) || {}).some((task) =>
      task && (task.status === "in_progress" || task.status === "running"));
    let previous = [plan];
    let nextX = planX + planWidth / 2 + 40;
    let bottom = Math.max(57, 40 + siblings.length * 48 + 17,
      recons.length ? 40 + (recons.length - 1) * 44 + 17 : 0);
    waves.forEach((wave, wi) => {
      wave = wave && typeof wave === "object" ? wave : {};
      const waveId = wave.id == null ? wi + 1 : wave.id;
      const tasks = list(wave.tasks);
      const taskNames = tasks.map((task, ti) => typeof task === "string" ? task : String(task == null ? ti : task));
      const waveName = "Wave " + String(waveId);
      const folded = hasRunning && taskNames.length > 0 && taskNames.every((id) =>
        own(own(detail.tasks, id), "status") === "completed");
      const chipNames = folded ? taskNames.map((id) => {
        const runs = list(own(own(detail.tasks, id), "runs"));
        const elapsed = duration(runs[runs.length - 1]);
        return id + (elapsed ? " · " + elapsed : "") + (runs.length > 1 ? " · ×" + runs.length : "");
      }) : [];
      const taskWidth = Math.max(boxWidth(label(waveName)),
        ...(folded ? chipNames : taskNames).map((name) => boxWidth(label(name))));
      const taskX = nextX + taskWidth / 2;
      const agentX = nextX + taskWidth + 36;
      const waveNode = add("wave-" + wi, "wave", taskX, 40,
        waveName, { wave: waveId, stage: { kind: "wave", ref: waveId } });
      previous.forEach((id) => connect(id, waveNode, "flow"));
      if (!tasks.length) {
        const noopWidth = 74;
        const noopX = nextX + taskWidth + 40 + noopWidth / 2;
        const noop = add("noop-" + wi, "noop", noopX, 40, "No-Op",
          { w: noopWidth, wave: waveId, title: "No tasks ran in this wave" });
        connect(waveNode, noop, "flow");
        previous = [noop];
        nextX = noopX + noopWidth / 2 + 50;
        return;
      }
      if (folded) {
        previous = taskNames.map((taskId, ti) => {
          const name = chipNames[ti];
          const chip = add("chip-" + wi + "-" + ti, "chip",
            nextX + boxWidth(label(name)) / 2, 97 + ti * 42, name, { taskId, wave: waveId });
          connect(waveNode, chip, "flow");
          return chip;
        });
        bottom = Math.max(bottom, 114 + (taskNames.length - 1) * 42);
        nextX += taskWidth + 40;
        return;
      }
      const merges = [];
      let rowTop = 80;
      let nameWidth = 0;
      tasks.forEach((rawTask, ti) => {
        const taskId = taskNames[ti];
        const status = own(own(detail.tasks, taskId), "status");
        const running = status === "in_progress" || status === "running";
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
        if (running) {
          Object.keys(object(detail.validators) || {}).forEach((name) => {
            if (name && !seen.has("validator\u0000" + name)) {
              agents.push({ name, role: "validator", pending: true });
            }
          });
        }
        const shown = agents.slice(0, 8);
        const rowHeight = Math.max(34, (shown.length - 1) * 26 + 26);
        const y = rowTop + rowHeight / 2;
        rowTop += rowHeight + 24;
        const taskExtra = { taskId, wave: waveId, stage: { kind: "task", ref: taskId } };
        if (running) taskExtra.running = true;
        const task = add("task-" + wi + "-" + ti, "task",
          nextX + boxWidth(label(taskId)) / 2, y, taskId, taskExtra);
        connect(waveNode, task, "flow");
        const merge = add("merge-" + wi + "-" + ti, "merge", 0, y,
          "Merge", { taskId, wave: waveId });
        merges.push(merge);
        if (!shown.length) connect(task, merge, "merge");
        shown.forEach((agent, ai) => {
          const ay = y + (ai - (shown.length - 1) / 2) * 26;
          const extra = { taskId, wave: waveId, role: agent.role,
            stage: { kind: "agent", ref: taskId, agent: agent.name } };
          if (running) extra.running = true;
          if (agent.pending) extra.pending = true;
          if (agent.role === "coder") extra.prefix = coderPrefix;
          if (agent.role === "validator") {
            extra.category = detail.validators && Object.prototype.hasOwnProperty.call(detail.validators, agent.name)
              ? detail.validators[agent.name] : null;
            const models = detail.validator_models;
            const taskModels = models && typeof models === "object" && !Array.isArray(models) &&
              Object.prototype.hasOwnProperty.call(models, taskId) ? models[taskId] : null;
            if (taskModels && typeof taskModels === "object" && !Array.isArray(taskModels) &&
                Object.prototype.hasOwnProperty.call(taskModels, agent.name) &&
                typeof taskModels[agent.name] === "string" && taskModels[agent.name]) {
              extra.model = taskModels[agent.name];
            }
            const selection = object(own(own(detail.validator_selection, taskId), agent.name));
            const model = extra.model || (selection && text(selection.model, ""));
            if (model) {
              const shortName = model.slice(model.lastIndexOf("/") + 1);
              const decider = selection && text(selection.decided_by, "");
              extra.suffix = decider && decider !== "default" ? decider + ":" + shortName : shortName;
              if (decider && decider !== "default" && Number.isFinite(selection.probability)) {
                extra.suffix += " (p " + selection.probability.toFixed(2) + ")";
              }
            }
          }
          nameWidth = Math.max(nameWidth, (label(agent.name).length +
            (agent.role === "coder" ? coderPrefix.length + 1 : 0) +
            (extra.suffix ? extra.suffix.length + 1 : 0)) * 6.2);
          const id = add("agent-" + wi + "-" + ti + "-" + ai, "agent",
            agentX, ay, agent.name, extra);
          connect(task, id, "spawn");
          connect(id, merge, "merge");
        });
      });
      const mergeX = agentX + 15 + nameWidth + 32;
      nodes.filter((node) => merges.includes(node.id)).forEach((node) => { node.x = mergeX; });
      bottom = Math.max(bottom, rowTop - 24);
      nextX = mergeX + 40;
      previous = merges.length ? merges : [waveNode];
    });
    const integrationName = text(detail.integration && detail.integration.branch, "Integration");
    const integrationWidth = boxWidth(label(integrationName));
    const integrationX = nextX + integrationWidth / 2;
    const integration = add("integration", "integration", integrationX, 40, integrationName);
    let width = Math.max(minWidth, nextX + integrationWidth + 30);
    let height = Math.max(minHeight, bottom + 100);
    previous.forEach((id) => connect(id, integration, "flow"));
    const main = add("main", "main", integrationX, height - 45, "main");
    connect(integration, main, "merge");

    // Keep the link lane clear of the vertical integration-to-main edge.
    const links = detail.links && typeof detail.links === "object" && !Array.isArray(detail.links)
      ? detail.links : {};
    const entries = (direction) => list(links[direction]).filter((entry) =>
      entry && typeof entry === "object" && !Array.isArray(entry));
    const upstream = entries("upstream");
    const downstream = entries("downstream");
    if (upstream.length || downstream.length) {
      const y = height + 50;
      let cursor = 30;
      const linkNode = (id, name, extra) => {
        const w = boxWidth(label(name));
        const node = add(id, "link", cursor + w / 2, y, name, Object.assign({ w, title: name }, extra));
        cursor += w + 24;
        return node;
      };
      const remotePlan = (value) => value && typeof value === "object" && !Array.isArray(value) &&
        typeof value.project === "string" && typeof value.plan === "string";
      upstream.forEach((entry, index) => {
        let remote;
        if (remotePlan(entry.linked_plan)) {
          const item = entry.linked_plan;
          remote = linkNode("link-upstream-plan-" + index, item.project + " / " + item.plan,
            { role: "plan", direction: "upstream", project: item.project, plan: item.plan });
        }
        const message = linkNode("link-upstream-message-" + index,
          text(entry.message_id, "Message"), { role: "message", direction: "upstream", message_id: entry.message_id, sent_at: entry.sent_at,
            from_project: entry.from_project, from_orchestrator: entry.from_orchestrator,
            plan: entry.plan, task: entry.task, linked_plan: entry.linked_plan });
        if (remote) connect(remote, message, "link");
        connect(message, plan, "link");
      });
      downstream.forEach((entry, index) => {
        const message = linkNode("link-downstream-message-" + index,
          text(entry.message_id, "Message"), { role: "message", direction: "downstream", message_id: entry.message_id, sent_at: entry.sent_at,
            to_project: entry.to_project, task: entry.task, plans: entry.plans });
        connect(plan, message, "link");
        list(entry.plans).filter(remotePlan).forEach((item, pi) => {
          const remote = linkNode("link-downstream-plan-" + index + "-" + pi, item.project + " / " + item.plan,
            { role: "plan", direction: "downstream", project: item.project, plan: item.plan });
          connect(message, remote, "link");
        });
      });
      const edgeX = Math.max(integrationX, cursor + integrationWidth / 2 + 6);
      nodes.find((node) => node.id === integration).x = edgeX;
      nodes.find((node) => node.id === main).x = edgeX;
      width = Math.max(width, edgeX + integrationWidth / 2 + 30);
      height = y + 100;
      nodes.find((node) => node.id === main).y = height - 45;
    }
    const strip = { y: nodes.find((node) => node.id === main).y + 70, x1: 20, x2: width - 20 };
    return { width, height: height + 90, nodes, edges, strip };
  }

  window.snodoPlan = window.snodoPlan || {};
  window.snodoPlan.layout = { build };
}());
