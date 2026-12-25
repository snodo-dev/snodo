/* Current work beneath the plan graph. */
(function () {
  "use strict";

  function element(tag, text, className) {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function elapsed(seconds) {
    const total = Math.max(0, Math.floor(seconds));
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor(total % 3600 / 60);
    const remainder = total % 60;
    return (hours ? hours + "h " : "") + (minutes ? minutes + "m " : "") + remainder + "s";
  }

  function create(host) {
    let clocks = [];

    function tick(nowSeconds) {
      if (!Number.isFinite(nowSeconds)) return;
      clocks.forEach(({ node, start }) => { node.textContent = elapsed(nowSeconds - start); });
    }

    function update(detail) {
      host.replaceChildren();
      clocks = [];
      const tasks = (detail && detail.tasks) || {};
      const now = (detail && detail.now) || {};
      Object.keys(tasks).forEach((id) => {
        const task = tasks[id];
        if (!task || !["in_progress", "running"].includes(task.status)) return;
        host.classList.add("plan-now");
        const card = element("section", "", "plan-now-card");
        card.append(element("h3", id, "plan-now-title"));
        const info = now[id] || {};
        const row = (value, name) => {
          if (value) card.append(element("div", value, "plan-now-" + name));
        };
        row([info.model, info.source ? "via " + info.source : ""].filter(Boolean).join(" "), "model");
        const runs = Array.isArray(task.runs) ? task.runs : [];
        row("attempt " + runs.length, "attempt");
        row(info.job_id, "job");
        const latest = runs[runs.length - 1];
        const start = latest && latest.started_at;
        if (Number.isFinite(start)) {
          const date = new Date(start * 1000);
          if (Number.isFinite(date.getTime())) {
            row(date.toLocaleTimeString(), "start");
            const clock = element("div", "", "plan-now-clock");
            card.append(clock);
            clocks.push({ node: clock, start });
          }
        }
        if (Array.isArray(info.files)) row(info.files.filter(Boolean).join(", "), "files");
        row(info.last_line, "log");
        host.append(card);
      });
      tick(Date.now() / 1000);
    }

    function destroy() {
      clocks = [];
      host.replaceChildren();
    }

    return { update, tick, destroy };
  }

  window.snodoPlan = window.snodoPlan || {};
  window.snodoPlan.now = { create };
}());
