(function () {
  "use strict";

  function object(value) {
    return value && typeof value === "object" && !Array.isArray(value) ? value : {};
  }

  function count(value) {
    return Number.isSafeInteger(value) && value >= 0;
  }

  function compute(detail, timeline, nowSeconds) {
    detail = object(detail);
    timeline = object(timeline);
    const rows = [];
    const add = (label, value, unit) => {
      const row = { label, value: String(value) };
      if (unit) row.unit = unit;
      rows.push(row);
    };
    if (Array.isArray(detail.waves)) add("Waves", detail.waves.length);
    const tasksValid = detail.tasks && typeof detail.tasks === "object" && !Array.isArray(detail.tasks);
    const tasks = object(detail.tasks);
    if (tasksValid) add("Tasks", Object.keys(tasks).length);
    const timelineTasks = timeline.tasks;
    if (timelineTasks && typeof timelineTasks === "object" && !Array.isArray(timelineTasks)) {
      const entries = Object.values(timelineTasks);
      if (entries.every((task) => Array.isArray(object(task).agents))) {
        add("Agents dispatched", entries.reduce((sum, task) => sum + task.agents.length, 0));
      }
    }
    const timing = object(timeline.timing);
    const seconds = timing.running ? nowSeconds - timing.start : timing.seconds;
    const duration = window.snodoPlan.duration;
    if ((!timing.running || (Number.isFinite(nowSeconds) && Number.isFinite(timing.start))) &&
        duration && typeof duration.format === "function") {
      const formatted = duration.format(seconds);
      if (formatted) add("Elapsed", formatted);
    }
    const usage = object(detail.usage);
    function tokens(label, value) {
      if (!count(value)) return;
      if (value < 1000) add(label, value);
      else if (value < 1000000) add(label, (value / 1000).toFixed(1), "k");
      else add(label, (value / 1000000).toFixed(1), "M");
    }
    tokens("Tokens in", usage.input_tokens);
    tokens("Tokens out", usage.output_tokens);
    if (count(usage.output_tokens) && Number.isFinite(usage.generation_seconds) && usage.generation_seconds > 0) {
      const rate = usage.output_tokens / usage.generation_seconds;
      if (Number.isFinite(rate)) add("Throughput", Math.round(rate), "tok/s");
    }
    const latest = new Map();
    if (Array.isArray(detail.events)) {
      detail.events.forEach((item) => {
        const event = object(item);
        if (event.type === "task_merged" && typeof event.task === "string" &&
            Object.prototype.hasOwnProperty.call(tasks, event.task)) latest.set(event.task, event);
      });
    }
    const merges = Array.from(latest.values());
    if (merges.length && merges.every((event) => count(event.files_changed))) {
      add("Files changed", merges.reduce((sum, event) => sum + event.files_changed, 0));
    }
    if (merges.length && merges.every((event) => count(event.insertions) && count(event.deletions))) {
      const added = merges.reduce((sum, event) => sum + event.insertions, 0);
      const deleted = merges.reduce((sum, event) => sum + event.deletions, 0);
      rows.push({ label: "Lines changed", value: `+${added} -${deleted}`, added, deleted });
    }
    return rows;
  }

  function create(host) {
    const card = document.createElement("section");
    card.className = "plan-facts";
    card.hidden = true;
    const title = document.createElement("h3");
    title.className = "plan-facts-title";
    title.textContent = "Plan facts";
    const table = document.createElement("table");
    table.className = "plan-facts-table";
    const body = document.createElement("tbody");
    table.appendChild(body);
    card.appendChild(title);
    card.appendChild(table);
    host.appendChild(card);
    return {
      update(detail, timeline, nowSeconds) {
        const rows = compute(detail, timeline, nowSeconds);
        while (body.firstChild) body.removeChild(body.firstChild);
        rows.forEach((row) => {
          const tr = document.createElement("tr");
          const heading = document.createElement("th");
          heading.setAttribute("scope", "row");
          heading.textContent = row.label;
          const cell = document.createElement("td");
          cell.className = "plan-facts-value";
          if (row.label === "Lines changed") {
            const added = document.createElement("span");
            added.className = "plan-facts-add";
            added.textContent = `+${row.added}`;
            const deleted = document.createElement("span");
            deleted.className = "plan-facts-del";
            deleted.textContent = ` -${row.deleted}`;
            cell.appendChild(added);
            cell.appendChild(deleted);
          } else {
            const value = document.createElement("span");
            value.textContent = row.value;
            cell.appendChild(value);
            if (row.unit) {
              const unit = document.createElement("span");
              unit.className = "plan-facts-unit";
              unit.textContent = ` ${row.unit}`;
              cell.appendChild(unit);
            }
          }
          tr.appendChild(heading);
          tr.appendChild(cell);
          body.appendChild(tr);
        });
        card.hidden = !rows.length;
      },
      destroy() { if (card.parentNode === host) host.removeChild(card); },
    };
  }

  window.snodoPlan = window.snodoPlan || {};
  window.snodoPlan.facts = { compute, create };
}());
