(() => {
  "use strict";
  window.snodoPlan = window.snodoPlan || {};
  let nextId = 0;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function text(value) {
    return typeof value === "string" && value.trim() !== "" ? value : "";
  }

  function isNumber(value) {
    return typeof value === "number" && Number.isFinite(value);
  }

  function formatDuration(seconds) {
    if (!isNumber(seconds) || seconds < 0) return "";
    const duration = window.snodoPlan && window.snodoPlan.duration;
    if (duration && typeof duration.format === "function") return duration.format(seconds);
    if (seconds < 60) return `${Math.round(seconds)} s`;
    const minutes = Math.round(seconds / 60);
    if (seconds < 3600) return `${minutes} min`;
    const hours = Math.floor(minutes / 60);
    const remainder = minutes % 60;
    return remainder ? `${hours} h ${remainder} min` : `${hours} h`;
  }

  function formatRunTime(epochSeconds) {
    if (!isNumber(epochSeconds)) return "";
    const duration = window.snodoPlan && window.snodoPlan.duration;
    if (duration && typeof duration.clock === "function") {
      const clock = duration.clock(epochSeconds);
      if (clock) return clock;
    }
    const date = new Date(epochSeconds * 1000);
    return Number.isFinite(date.getTime()) ? date.toLocaleString() : "";
  }

  function severityClass(severity) {
    const key = String(severity).toLowerCase();
    if (key === "pass") return "plan-modal-severity-pass";
    if (key === "warn" || key === "warning") return "plan-modal-severity-warn";
    if (key === "blocker" || key === "fail" || key === "error") return "plan-modal-severity-fail";
    return "plan-modal-severity-other";
  }

  function appendLatestRun(parent, run, isValidator) {
    const verdict = element("div", undefined, "plan-modal-verdict");
    const outcomeParts = [];
    const phase = text(run.phase);
    if (phase) outcomeParts.push(`Phase: ${phase}`);
    const outcome = text(run.outcome);
    if (outcome) outcomeParts.push(`Outcome: ${outcome}`);
    if (outcomeParts.length) {
      verdict.append(element("span", outcomeParts.join(" · "), "plan-modal-outcome"));
    }
    if (isValidator) {
      const severity = text(run.severity);
      if (severity) {
        verdict.append(element(
          "span", severity, `plan-modal-severity ${severityClass(severity)}`
        ));
      }
      const original = text(run.severity_original);
      if (original) {
        verdict.append(element("span", `Original severity: ${original}`, "plan-modal-original-severity"));
      }
      if (run.reused === true) {
        verdict.append(element("span", "Reused verdict", "plan-modal-reused"));
      }
    }
    if (verdict.children.length) parent.append(verdict);

    const justification = text(run.justification);
    if (justification) {
      const block = element("div", undefined, "plan-modal-justification-block");
      block.append(element("p", "Justification", "plan-modal-label"));
      block.append(element("p", justification, "plan-modal-justification"));
      if (run.justification_truncated === true) {
        block.append(element("p", "Justification was cut", "plan-modal-cut"));
      }
      parent.append(block);
    }
  }

  function appendEarlierRuns(parent, runs, isValidator) {
    parent.append(element("p", "Earlier runs", "plan-modal-label"));
    const list = element("ul", undefined, "plan-modal-runs");
    for (const run of runs) {
      const item = element("li", undefined, "plan-modal-run");
      const parts = [];
      const time = formatRunTime(run.t);
      if (time) parts.push(time);
      const phase = text(run.phase);
      if (phase) parts.push(phase);
      const outcome = text(run.outcome);
      if (outcome) parts.push(outcome);
      if (parts.length) item.append(element("span", parts.join(" · "), "plan-modal-run-summary"));
      if (isValidator) {
        const severity = text(run.severity);
        if (severity) {
          item.append(element(
            "span", severity, `plan-modal-severity ${severityClass(severity)}`
          ));
        }
        const original = text(run.severity_original);
        if (original) item.append(element("span", `Original severity: ${original}`));
        if (run.reused === true) item.append(element("span", "Reused verdict"));
      }
      const justification = text(run.justification);
      if (justification) {
        item.append(element("span", justification, "plan-modal-run-justification"));
        if (run.justification_truncated === true) {
          item.append(element("span", "Justification was cut", "plan-modal-cut"));
        }
      }
      if (item.children.length) list.append(item);
    }
    if (list.children.length) parent.append(list);
  }

  function appendAgent(body, agent) {
    if (!agent || typeof agent !== "object") return;
    const summary = element("div", undefined, "plan-modal-agent");
    const role = text(agent.role);
    const model = text(agent.model);
    const identity = [];
    if (role) identity.push(`Role: ${role}`);
    if (model) identity.push(`Model: ${model}`);
    if (identity.length) {
      summary.append(element("p", identity.join(" · "), "plan-modal-identity"));
    }

    const runs = (Array.isArray(agent.runs) ? agent.runs : [])
      .filter((run) => run && typeof run === "object");
    const latest = runs.length ? runs[runs.length - 1] : null;
    const isValidator = role.toLowerCase() === "validator";
    if (latest) appendLatestRun(summary, latest, isValidator);

    const duration = formatDuration(agent.duration_seconds);
    if (duration) {
      summary.append(element("p", `Task time: ${duration}`, "plan-modal-task-time"));
    }

    if (runs.length > 1) appendEarlierRuns(summary, runs.slice(0, -1), isValidator);

    if (summary.children.length) body.append(summary);
  }

  function appendLog(body, detail) {
    if (detail.log) {
      body.append(element("p", `Log source: ${detail.log.source || "Unknown"}`));
      body.append(element("pre", detail.log.text || "", "plan-modal-log"));
      if (detail.log.truncated) body.append(element("p", "Log was cut to its last part"));
    } else if (detail.note) {
      body.append(element("p", detail.note));
    }
  }

  function create() {
    let backdrop, heading, body, closeButton, previousFocus;

    function close() {
      if (!backdrop) return;
      document.removeEventListener("keydown", onKeydown);
      backdrop.remove();
      backdrop = null;
      if (previousFocus && typeof previousFocus.focus === "function") previousFocus.focus();
      previousFocus = null;
    }

    function onKeydown(event) {
      if (event.key === "Escape") {
        event.preventDefault();
        close();
      } else if (event.key === "Tab") {
        event.preventDefault();
        closeButton.focus();
      }
    }

    function open(title) {
      if (!backdrop) {
        previousFocus = document.activeElement;
        backdrop = element("div", undefined, "plan-modal-backdrop");
        const dialog = element("div", undefined, "plan-modal");
        dialog.setAttribute("role", "dialog");
        dialog.setAttribute("aria-modal", "true");
        const header = element("div", undefined, "plan-modal-header");
        heading = element("h2");
        heading.id = `plan-modal-title-${++nextId}`;
        dialog.setAttribute("aria-labelledby", heading.id);
        closeButton = element("button", "Close", "plan-modal-close");
        closeButton.type = "button";
        closeButton.addEventListener("click", close);
        header.append(heading, closeButton);
        body = element("div", undefined, "plan-modal-body");
        dialog.append(header, body);
        backdrop.append(dialog);
        backdrop.addEventListener("click", (event) => {
          if (event.target === backdrop) close();
        });
        document.body.append(backdrop);
        document.addEventListener("keydown", onKeydown);
      }
      heading.textContent = title || "Stage";
      body.replaceChildren(element("p", "Loading…"));
      closeButton.focus();
    }

    function show(detail) {
      if (!backdrop) return;
      heading.textContent = detail.title || "Stage";
      body.replaceChildren();
      const agent = detail.agent_detail;
      if (agent && typeof agent === "object") {
        appendAgent(body, agent);
      } else {
        if (detail.kind) body.append(element("p", `Kind: ${detail.kind}`));
        const list = element("ul", undefined, "plan-modal-events");
        const events = (detail.events || []).slice().sort((a, b) => a.t - b.t);
        for (const event of events) {
          const parts = [];
          if (event.t != null) parts.push(new Date(event.t * 1000).toLocaleString());
          for (const key of ["type", "task", "phase", "outcome", "validators", "branch", "merge_sha"]) {
            const value = event[key];
            if (value != null && value !== "" && (!Array.isArray(value) || value.length)) {
              parts.push(`${key}: ${typeof value === "object" ? JSON.stringify(value) : value}`);
            }
          }
          list.append(element("li", parts.join(" · ")));
        }
        body.append(list);
      }
      appendLog(body, detail);
    }

    function fail(message) {
      if (backdrop) body.replaceChildren(element("p", message));
    }

    return { open, show, fail, close };
  }

  window.snodoPlan.modal = { create };
})();
