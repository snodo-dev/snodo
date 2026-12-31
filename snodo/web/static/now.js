(() => {
  window.snodoViews = window.snodoViews || {};

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function elapsed(seconds) {
    return `${Math.floor(Math.max(0, Number(seconds) || 0) / 60)}m`;
  }

  function statusClass(status) {
    const normalized = String(status || "").toLowerCase().replace(/[^a-z]+/g, "-");
    const known = ["running", "in-progress", "completed", "pending", "blocked", "unmerged", "errored", "failed"];
    return known.includes(normalized) ? `now-status-${normalized}` : "now-status-neutral";
  }

  function ageLabel(generatedAt) {
    const seconds = Math.max(0, Math.floor((Date.now() - Date.parse(generatedAt)) / 1000));
    if (!Number.isFinite(seconds)) return "as of an unknown time";
    if (seconds < 60) return `as of ${seconds}s ago`;
    if (seconds < 3600) return `as of ${Math.floor(seconds / 60)}m ago`;
    return `as of ${Math.floor(seconds / 3600)}h ago`;
  }

  function stoppedAgo(seconds) {
    if (seconds == null) return "time unknown";
    const total = Number(seconds);
    if (!Number.isFinite(total)) return "time unknown";
    const value = Math.max(0, Math.floor(total));
    if (value < 60) return `${value}s ago`;
    if (value < 3600) return `${Math.floor(value / 60)}m ago`;
    return `${Math.floor(value / 3600)}h ago`;
  }

  function stopSeconds(task) {
    if (task.seconds_since_stop == null) return Number.POSITIVE_INFINITY;
    const seconds = Number(task.seconds_since_stop);
    return Number.isFinite(seconds) ? seconds : Number.POSITIVE_INFINITY;
  }

  function requestSeconds(request, generatedAt) {
    if (request.seconds_since_asked != null) {
      const seconds = Number(request.seconds_since_asked);
      return Number.isFinite(seconds) ? Math.max(0, seconds) : null;
    }
    const asked = Date.parse(request.asked_at);
    if (!Number.isFinite(asked)) return null;
    const reference = Date.parse(generatedAt);
    const end = Number.isFinite(reference) ? reference : Date.now();
    return Math.max(0, Math.floor((end - asked) / 1000));
  }

  function requestAgo(request, generatedAt) {
    return stoppedAgo(requestSeconds(request, generatedAt));
  }

  function requestOrder(request) {
    const asked = Date.parse(request.asked_at);
    return Number.isFinite(asked) ? asked : Number.POSITIVE_INFINITY;
  }

  function reviewComparison(review) {
    if (review.base || review.head) return `${review.base || "?"}..${review.head || "?"}`;
    if (review.pull_request != null) return `PR #${review.pull_request}`;
    return "change unknown";
  }

  function reviewModels(models) {
    const rows = Array.isArray(models) ? models : [];
    if (!rows.length) return "no models";
    return rows.map((model) => {
      const steps = Math.max(0, Number(model.steps) || 0);
      return `${model.model || "model"} (${steps} ${steps === 1 ? "step" : "steps"}, ${model.answered ? "answered" : "not answered"})`;
    }).join(" · ");
  }

  function collectRequests(data, projects) {
    const rows = [];
    const seen = new Set();
    const add = (request, project) => {
      if (!request || typeof request !== "object") return;
      const row = { ...request, project: request.project || project || "" };
      const key = row.id ? `id:${row.id}` : `${row.project}\u0000${row.asked_at || ""}\u0000${row.text || ""}`;
      if (seen.has(key)) return;
      seen.add(key);
      rows.push(row);
    };
    if (Array.isArray(data.requests)) {
      for (const request of data.requests) add(request, "");
    }
    for (const project of projects) {
      if (!Array.isArray(project.requests)) continue;
      for (const request of project.requests) add(request, project.name);
    }
    return rows.map((request, index) => ({ request, index }))
      .sort((left, right) => {
        const order = requestOrder(left.request) - requestOrder(right.request);
        return order || left.index - right.index;
      })
      .map((item) => item.request);
  }

  function requestCard(request, generatedAt) {
    const card = element("div", undefined, "now-request");
    const head = element("div", undefined, "now-request-head");
    head.append(element("span", "Needs you", "now-request-status"));
    if (request.asked_by) head.append(element("span", request.asked_by, "now-request-asked-by"));
    head.append(element("span", requestAgo(request, generatedAt), "now-request-age"));
    card.append(head);
    card.append(element("p", String(request.text || ""), "now-request-text"));
    if (request.command) {
      const commandRow = element("div", undefined, "now-request-command-row");
      commandRow.append(element("code", request.command, "now-request-command"));
      const copy = element("button", "Copy command", "now-request-copy");
      copy.type = "button";
      copy.setAttribute("aria-label", "Copy command");
      const feedback = element("span", "", "now-request-copy-feedback");
      copy.addEventListener("click", async () => {
        try {
          if (!navigator.clipboard || !navigator.clipboard.writeText) throw new Error("Clipboard unavailable");
          await navigator.clipboard.writeText(request.command);
          feedback.textContent = "Copied.";
        } catch (_) {
          feedback.textContent = "Could not copy.";
        }
      });
      commandRow.append(copy, feedback);
      card.append(commandRow);
    }
    return card;
  }

  function attentionRank(task) {
    if (task.stop_label === "Needs you") return 0;
    if (task.stop_label === "Stopped, not picked up") return 1;
    return 2;
  }

  function orderedAttention(tasks) {
    return [...tasks].sort((left, right) => {
      const rank = attentionRank(left.task) - attentionRank(right.task);
      if (rank) return rank;
      return stopSeconds(left.task) - stopSeconds(right.task);
    });
  }

  const expandedRows = new Map();
  let selectedTaskKey = null;
  let selectedTaskDetails = null;
  let taskOpenerKey = null;
  let currentData = null;
  let currentContainer = null;
  let nowRequestInFlight = false;
  let loadedProjectQuery = null;
  let nowRequestToken = 0;
  const specCache = new Map();
  const specDurationStorageKey = "snodo-now-spec-load-durations";
  let specDurations = [];
  try {
    const saved = window.localStorage.getItem(specDurationStorageKey);
    const parsed = saved ? JSON.parse(saved) : [];
    if (Array.isArray(parsed)) specDurations = parsed.filter((duration) => Number.isFinite(duration) && duration > 0).slice(-10);
  } catch (_) { /* Storage may be unavailable; in-memory history still works. */ }

  function projectQuery() {
    const project = window.snodoProject;
    if (!project || typeof project.query !== "function") return "";
    try {
      const query = project.query();
      return typeof query === "string" ? query : "";
    } catch (_) {
      return "";
    }
  }

  function chosenProject(fallback) {
    try {
      const project = window.snodoProject;
      if (project && typeof project.chosen === "function") {
        const value = project.chosen();
        if (typeof value === "string" && value) return value;
      }
    } catch (_) {
      // Keep the folder name when the project choice is unavailable.
    }
    return typeof fallback === "string" ? fallback : "";
  }

  function resetProjectState() {
    expandedRows.clear();
    selectedTaskKey = null;
    selectedTaskDetails = null;
    taskOpenerKey = null;
    currentData = null;
    specCache.clear();
  }

  function expectedSpecDuration() {
    return specDurations.length ? specDurations.reduce((sum, duration) => sum + duration, 0) / specDurations.length : 10_000;
  }

  function recordSpecDuration(duration) {
    specDurations = [...specDurations, Math.max(1, duration)].slice(-10);
    try { window.localStorage.setItem(specDurationStorageKey, JSON.stringify(specDurations)); } catch (_) { /* Keep the in-memory history. */ }
  }

  function showSpecProgress(body, entry) {
    if (entry.progressTimer) window.clearInterval(entry.progressTimer);
    const progress = element("div", undefined, "now-task-panel-progress");
    progress.setAttribute("role", "progressbar");
    progress.setAttribute("aria-label", "Loading task spec");
    progress.setAttribute("aria-valuemin", "0");
    progress.setAttribute("aria-valuemax", "100");
    const track = element("div", undefined, "now-task-panel-progress-track");
    const fill = element("div", undefined, "now-task-panel-progress-fill");
    const caption = element("p", "Loading spec…", "now-task-panel-loading");
    track.append(fill);
    progress.append(track, caption);
    body.replaceChildren(progress);
    entry.progressStarted = entry.progressStarted || Date.now();
    entry.expectedDuration = entry.expectedDuration || expectedSpecDuration();
    entry.progressFill = fill;
    entry.progressTimer = window.setInterval(() => {
      const duration = Date.now() - entry.progressStarted;
      const percent = duration <= entry.expectedDuration
        ? Math.min(90, duration / entry.expectedDuration * 90)
        : Math.min(98, 90 + (duration - entry.expectedDuration) / entry.expectedDuration * 2);
      fill.style.width = `${percent}%`;
      progress.setAttribute("aria-valuenow", String(Math.round(percent)));
      const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      caption.textContent = duration > entry.expectedDuration
        ? "Taking longer than usual…"
        : reducedMotion ? `Loading spec… ${Math.floor(duration / 1000)}s` : "Loading spec…";
    }, 100);
  }

  function finishSpecProgress(entry) {
    if (entry.progressTimer) window.clearInterval(entry.progressTimer);
    entry.progressTimer = null;
    if (entry.progressFill) {
      entry.progressFill.style.width = "100%";
      entry.progressFill.setAttribute("aria-valuenow", "100");
    }
  }

  function expandableRow(label, key, defaultExpanded, className = "now-tree-row") {
    const row = element("div", undefined, className);
    const button = element("button", undefined, "now-expand");
    button.type = "button";
    const expanded = expandedRows.has(key) ? expandedRows.get(key) : defaultExpanded;
    button.setAttribute("aria-expanded", String(expanded));
    button.append(element("span", expanded ? "▾" : "▸", "now-disclosure"), label);
    button.addEventListener("click", () => {
      const next = button.getAttribute("aria-expanded") !== "true";
      expandedRows.set(key, next);
      button.setAttribute("aria-expanded", String(next));
      button.querySelector(".now-disclosure").textContent = next ? "▾" : "▸";
      const children = row.parentElement.querySelector(":scope > .now-tree-children");
      if (children) children.hidden = !next;
    });
    row.append(button);
    return { row, button, expanded };
  }

  let graphScriptsReady;

  function loadGraphScripts() {
    if (!graphScriptsReady) {
      const loadScript = (name, available) => {
        if (available()) return Promise.resolve();
        return new Promise((resolve, reject) => {
          const src = `/static/${name}.js`;
          let script = document.querySelector(`script[src="${src}"]`);
          const existing = !!script;
          if (!script) {
            script = document.createElement("script");
            script.src = src;
          }
          script.addEventListener("load", () => available() ? resolve() : reject(new Error("Script unavailable")), { once: true });
          script.addEventListener("error", () => { script.remove(); reject(new Error("Script failed")); }, { once: true });
          if (!existing) document.head.append(script);
        });
      };
      if (!document.querySelector('link[href="/static/plan.css"]')) {
        const stylesheet = document.createElement("link");
        stylesheet.rel = "stylesheet";
        stylesheet.href = "/static/plan.css";
        document.head.append(stylesheet);
      }
      graphScriptsReady = loadScript("plan", () => typeof window.snodoPlan?.mount === "function")
        .then(() => loadScript("plan-live-modal", () => typeof window.snodoPlan?.liveModal?.open === "function"))
        .catch((error) => { graphScriptsReady = null; throw error; });
    }
    return graphScriptsReady;
  }

  function taskRow(task, context) {
    const superseded = task.superseded === true;
    const row = element("li", undefined, `now-task ${statusClass(task.status)}`);
    if (superseded) row.classList.add("now-task-superseded");
    const key = `${context.project}:${task.task_id}`;
    if (selectedTaskKey === key) selectedTaskDetails = { task, context, key };
    const button = element("button", undefined, `now-task-button${selectedTaskKey === key ? " now-task-selected" : ""}`);
    button.type = "button";
    button.setAttribute("role", "option");
    button.setAttribute("aria-selected", String(selectedTaskKey === key));
    button.dataset.taskKey = key;
    const normalizedStatus = String(task.status || "pending").toLowerCase().replace(/[ _]+/g, "-");
    const failed = ["failed", "blocked", "errored"].includes(normalizedStatus);
    const running = ["running", "in-progress"].includes(normalizedStatus);
    const iconStatus = superseded ? "superseded" : task.status === "completed" ? "completed" : failed ? "failed" : running ? "running" : "pending";
    const mark = superseded ? "superseded" : task.status === "completed" ? "✓" : failed ? "×" : "";
    button.append(element("span", mark, `now-task-mark now-task-icon-${iconStatus}`));
    const id = element("span", undefined, "now-task-id");
    id.title = task.task_id;
    const separator = task.task_id.indexOf("_");
    if (separator >= 0) {
      id.append(element("span", task.task_id.slice(0, separator + 1), "now-task-id-prefix"));
      id.append(document.createTextNode(task.task_id.slice(separator + 1)));
    } else id.textContent = task.task_id;
    button.append(id);
    const jobId = task.job && task.job.job_id; // Reads task.job.job_id from the API contract.
    if (jobId) button.dataset.jobId = jobId;
    button.append(element("span", task.status, `now-status ${statusClass(task.status)}`));
    button.append(element("span", task.elapsed_seconds == null ? "—" : elapsed(task.elapsed_seconds), "now-elapsed"));
    button.addEventListener("click", () => {
      selectedTaskKey = key;
      taskOpenerKey = key;
      currentContainer.replaceChildren(render(currentData, currentContainer));
      const close = currentContainer.querySelector(".now-task-panel-close");
      if (close) close.focus();
    });
    row.append(button);
    return row;
  }

  function showSpecMessage(body, message, className = "now-task-panel-message") {
    body.replaceChildren(element("p", message, className));
  }

  function renderSpec(body, markdown) {
    body.replaceChildren();
    if (window.snodoMarkdown && typeof window.snodoMarkdown.render === "function") {
      body.append(window.snodoMarkdown.render(markdown));
    } else {
      const pre = element("pre", undefined, "now-task-panel-plain");
      pre.textContent = markdown;
      body.append(pre);
    }
  }

  function loadSpec(body, task, context, key, retry = false) {
    if (context.plan === "Outside a plan") {
      showSpecMessage(body, "This task ran outside a plan and has no spec.");
      return;
    }
    let entry = specCache.get(key);
    if (entry && !retry) {
      if (entry.state === "loaded") renderSpec(body, entry.markdown);
      else if (entry.state === "missing") showSpecMessage(body, "No spec on this machine for this task.");
      else if (entry.state === "failed") showRetry(body, task, context, key);
      else showSpecProgress(body, entry);
      return;
    }
    entry = { state: "loading", scrollTop: body.scrollTop };
    specCache.set(key, entry);
    showSpecProgress(body, entry);
    const url = `/api/now/spec?project=${encodeURIComponent(context.project)}&plan=${encodeURIComponent(context.plan)}&task=${encodeURIComponent(task.task_id)}`;
    fetch(url).then((response) => {
      if (response.status === 404) return { missing: true };
      if (!response.ok) throw new Error("Spec request failed");
      return response.json();
    }).then((result) => {
      if (specCache.get(key) !== entry) return;
      recordSpecDuration(Date.now() - entry.progressStarted);
      finishSpecProgress(entry);
      if (result.missing) entry.state = "missing";
      else { entry.state = "loaded"; entry.markdown = result.markdown; }
      if (selectedTaskKey !== key || !body.isConnected) return;
      if (entry.state === "missing") showSpecMessage(body, "No spec on this machine for this task.");
      else renderSpec(body, entry.markdown);
      body.scrollTop = entry.scrollTop;
    }).catch(() => {
      if (specCache.get(key) !== entry) return;
      recordSpecDuration(Date.now() - entry.progressStarted);
      finishSpecProgress(entry);
      entry.state = "failed";
      if (selectedTaskKey === key && body.isConnected) showRetry(body, task, context, key);
    });
  }

  function showRetry(body, task, context, key) {
    body.replaceChildren();
    body.append(element("p", "The spec could not be loaded.", "now-task-panel-error"));
    const retry = element("button", "Retry", "now-task-panel-retry");
    retry.type = "button";
    retry.addEventListener("click", () => loadSpec(body, task, context, key, true));
    body.append(retry);
  }

  function render(data, container) {
    selectedTaskDetails = null;
    const fragment = document.createDocumentFragment();
    const counters = data.counters || {};
    const projects = Array.isArray(data.projects) ? data.projects : [];
    const waiting = Array.isArray(data.waiting) ? data.waiting : [];
    const working = projects.filter((project) => project.liveness === "working");
    const idle = projects.filter((project) => project.liveness !== "working");

    const header = element("div", undefined, "now-header");
    header.dataset.windowHours = String(data.window_hours || 24);
    const heading = element("div", undefined, "now-heading");
    heading.append(element("p", "Last 24 hours", "now-eyebrow"));
    heading.append(element("h1", "Now", "now-title"));
    header.append(heading);
    const freshness = element("div", undefined, "now-freshness");
    const live = element("span", undefined, "now-live");
    live.append(element("span", undefined, "now-live-dot"), element("span", "Refreshes every ten seconds", "now-refresh-text"));
    freshness.append(live);
    const age = element("span", ageLabel(data.generated_at), "now-age");
    age.dataset.generatedAt = data.generated_at || "";
    freshness.append(age);
    const refetch = element("button", "Refetch", "now-refetch");
    refetch.type = "button";
    refetch.addEventListener("click", () => window.snodoViews.now(refetch.closest("[data-now-root]"), true));
    const refetchFeedback = element("span", "", "now-refetch-feedback");
    freshness.append(refetch, refetchFeedback);
    header.append(freshness);
    fragment.append(header);

    const attentionStatuses = new Set(["failed", "blocked", "errored"]);
    const attentionTasks = [];
    for (const project of projects) {
      const projectId = chosenProject(project.name);
      for (const plan of project.plans || []) {
        for (const [waveIndex, group] of (plan.wave_groups || []).entries()) {
          for (const task of group.tasks || []) if (attentionStatuses.has(String(task.status).toLowerCase()) && !task.superseded && task.stop_label) attentionTasks.push({ task, project: projectId, plan: plan.name, wave: waveIndex + 1, projectKey: `project:${projectId}`, planKey: `project:${projectId}:plan:${plan.name}`, waveKey: `project:${projectId}:plan:${plan.name}:wave:${group.id || waveIndex}` });
        }
      }
      for (const task of project.outside_plan || []) if (attentionStatuses.has(String(task.status).toLowerCase()) && !task.superseded && task.stop_label) attentionTasks.push({ task, project: projectId, plan: "Outside a plan", wave: null, projectKey: `project:${projectId}`, outsideKey: `project:${projectId}:outside` });
    }
    const counts = element("div", undefined, "now-counts");
    const tile = (label, value, detail, unavailable = false) => {
      const item = element("div", undefined, "now-count");
      item.append(element("span", label, "now-count-label"));
      item.append(element("strong", unavailable ? "—" : String(value), "now-count-number"));
      if (detail) item.append(detail);
      if (unavailable) item.append(element("span", "unavailable", "now-unavailable"));
      counts.append(item);
    };
    const plansDetail = element("span", counters.queues == null ? "Queues —" : `Queues ${counters.queues}`, "now-count-detail");
    tile("Plans / Queues", counters.plans ?? 0, plansDetail);
    tile("Waves", counters.waves ?? 0);
    const taskDetail = element("span", undefined, "now-status-breakdown");
    for (const [status, count] of Object.entries((counters.tasks && counters.tasks.by_status) || {})) {
      taskDetail.append(element("span", `${status} ${count}`, `now-status-detail ${statusClass(status)}`));
    }
    const supersededCount = Number((counters.tasks && counters.tasks.superseded) || 0);
    if (supersededCount > 0) taskDetail.append(element("span", `superseded ${supersededCount}`, "now-status-detail now-status-superseded"));
    const hasAttentionCount = attentionTasks.length > 0;
    const tasksTile = element("div", undefined, `now-count${hasAttentionCount ? " now-count-attention" : ""}`);
    tasksTile.append(element("span", "Tasks", "now-count-label"));
    tasksTile.append(element("strong", String((counters.tasks && counters.tasks.count) ?? 0), "now-count-number"));
    if (taskDetail) tasksTile.append(taskDetail);
    counts.append(tasksTile);
    const recons = counters.recons;
    const reconDetail = recons ? element("span", `Running ${recons.running} · Completed ${recons.completed}`, "now-count-detail") : undefined;
    tile("Recons", recons ? recons.count : null, reconDetail, recons == null);
    const reviews = counters.reviews;
    const reviewDetail = reviews ? element("span", `Running ${reviews.running} · Completed ${reviews.completed}`, "now-count-detail") : undefined;
    tile("Reviews", reviews ? reviews.count : null, reviewDetail, reviews == null);
    tile("Commits", counters.commits, undefined, counters.commits == null);
    fragment.append(counts);
    const requests = collectRequests(data, projects);
    const hasNeedsYouStop = attentionTasks.some((entry) => entry.task.stop_label === "Needs you");
    if (requests.length) {
      const requestSection = element("section", undefined, "now-requests");
      requestSection.setAttribute("aria-label", "Requests from orchestrators");
      requestSection.append(requestCard(requests[0], data.generated_at));
      if (requests.length > 1) {
        const more = element("span", `and ${requests.length - 1} more`, "now-requests-more");
        const toggle = element("button", "Show all requests", "now-requests-toggle");
        toggle.type = "button";
        toggle.setAttribute("aria-expanded", "false");
        const rest = element("div", undefined, "now-requests-list");
        rest.hidden = true;
        for (const request of requests.slice(1)) rest.append(requestCard(request, data.generated_at));
        toggle.addEventListener("click", () => {
          const next = toggle.getAttribute("aria-expanded") !== "true";
          toggle.setAttribute("aria-expanded", String(next));
          rest.hidden = !next;
          toggle.textContent = next ? "Show oldest only" : "Show all requests";
        });
        requestSection.append(more, toggle, rest);
      }
      fragment.append(requestSection);
    }
    if (!requests.length && !hasNeedsYouStop && waiting.length === 0) {
      fragment.append(element("p", "Nothing is waiting on you.", "now-empty"));
    }
    if (attentionTasks.length) {
      const first = orderedAttention(attentionTasks)[0];
      const strip = element("div", undefined, "now-attention-strip");
      strip.append(element("span", first.task.stop_label, "now-attention-status"));
      strip.append(element("span", stoppedAgo(first.task.seconds_since_stop), "now-attention-more"));
      strip.append(element("span", `${first.task.task_id} · ${first.plan}`, "now-attention-task"));
      if (attentionTasks.length > 1) strip.append(element("span", `and ${attentionTasks.length - 1} more`, "now-attention-more"));
      const show = element("button", "Show task", "now-attention-show");
      show.type = "button";
      show.addEventListener("click", () => {
        expandedRows.set(first.projectKey, true);
        if (first.planKey) expandedRows.set(first.planKey, true);
        if (first.waveKey) expandedRows.set(first.waveKey, true);
        if (first.outsideKey) expandedRows.set(first.outsideKey, true);
        selectedTaskKey = `${first.project}:${first.task.task_id}`;
        taskOpenerKey = selectedTaskKey;
        currentContainer.replaceChildren(render(currentData, currentContainer));
        const row = currentContainer.querySelector(`[data-task-key="${CSS.escape(selectedTaskKey)}"]`);
        if (row) { row.scrollIntoView({ behavior: "smooth", block: "center" }); row.focus(); }
        const close = currentContainer.querySelector(".now-task-panel-close");
        if (close) close.focus();
      });
      strip.append(show);
      fragment.append(strip);
    }
    if (Object.values(counters).every((value) => value === 0 || (value && value.count === 0))) {
      fragment.append(element("p", "Nothing moved in the last 24 hours.", "now-quiet-note"));
    }

    fragment.append(element("h2", "In flight"));
    const flightNote = element("div", undefined, "now-flight-note");
    flightNote.append(element("span", "ordered by last activity — deepest first"));
    flightNote.append(element("span", "state", "now-column-label"));
    flightNote.append(element("span", "elapsed", "now-column-label"));
    fragment.append(flightNote);
    const flight = element("ul", undefined, "now-projects now-fleet");
    if (!projects.length) flight.append(element("li", "Nothing is running.", "now-empty"));
    for (const projectRow of [...working, ...idle]) {
      const projectName = projectRow.name;
      const projectId = chosenProject(projectName);
      const key = `project:${projectId}`;
      const project = { ...projectRow, name: projectId };
      const plans = project.plans || [];
      const outside = project.outside_plan || [];
      const reviews = Array.isArray(project.reviews) ? project.reviews : [];
      const activeTasks = [...plans.flatMap((plan) => (plan.wave_groups || []).flatMap((group) => group.tasks || [])), ...outside].length;
      const labels = { working: "Working", reporting_not_progressing: "Reporting, not progressing", no_recent_signal: "No recent signal" };
      const projectItem = element("li", undefined, "now-project");
      const statusRow = element("div", undefined, "now-project-status");
      statusRow.append(element("strong", projectName, "now-project-name"));
      statusRow.append(element("span", labels[project.liveness] || labels.no_recent_signal, `now-liveness now-liveness-${project.liveness || "no_recent_signal"}`));
      statusRow.append(element("span", `${plans.length} plans · ${activeTasks} tasks`, "now-project-summary"));
      statusRow.append(element("span", project.last_activity_at ? ageLabel(project.last_activity_at).replace("as of ", "") : "", "now-project-age"));
      projectItem.append(statusRow);
      const planList = element("ul", undefined, "now-plans");
      for (const plan of plans) {
        const planKey = `${key}:plan:${plan.name}`;
        const groups = plan.wave_groups || [];
        const total = groups.reduce((sum, group) => sum + (group.total || (group.tasks || []).length), 0);
        const planItem = element("li", undefined, "now-plan");
        const tasksInPlan = groups.flatMap((group) => group.tasks || []);
        const taskStatuses = tasksInPlan.map((task) => String(task.status).toLowerCase());
        const failedLike = taskStatuses.some((status) => ["failed", "blocked", "errored"].includes(status));
        const runningLike = taskStatuses.some((status) => ["in_progress", "in progress", "in-progress", "running"].includes(status));
        const completed = tasksInPlan.length > 0 && taskStatuses.every((status) => status === "completed");
        const stateTask = tasksInPlan.find((task) => failedLike ? ["failed", "blocked", "errored"].includes(String(task.status).toLowerCase()) : runningLike ? ["in_progress", "in progress", "in-progress", "running"].includes(String(task.status).toLowerCase()) : completed && String(task.status).toLowerCase() === "completed");
        const planState = stateTask ? stateTask.status : "pending";
        const planRow = expandableRow(element("span", undefined, "now-plan-label"), planKey, failedLike || runningLike, "now-plan-title");
        const nameBlock = element("span", undefined, "now-plan-name-block");
        nameBlock.append(element("strong", plan.name, "now-plan-name"), element("span", `${total} tasks · wave ${plan.wave} of ${plan.waves}`, "now-plan-summary"));
        planRow.button.querySelector(".now-plan-label").append(nameBlock);
        const segments = element("span", undefined, "now-wave-segments");
        segments.setAttribute("role", "img");
        const statusCounts = {};
        for (const group of groups) for (const task of group.tasks || []) { segments.append(element("span", undefined, `now-wave-segment ${statusClass(task.status)}`)); statusCounts[task.status] = (statusCounts[task.status] || 0) + 1; }
        segments.setAttribute("aria-label", Object.entries(statusCounts).map(([status, count]) => `${count} ${status}`).join(", ") || "No tasks");
        planRow.button.append(segments, element("span", planState, `now-status now-plan-state ${statusClass(planState)}`), element("span", plan.last_activity_at ? ageLabel(plan.last_activity_at).replace("as of ", "") : "", "now-plan-age"));
        const graph = element("button", "View graph", "now-plan-graph");
        graph.type = "button";
        graph.setAttribute("aria-label", `View graph for ${plan.name}`);
        const graphNote = element("span", "", "now-plan-graph-note");
        graphNote.setAttribute("role", "status");
        graph.addEventListener("click", async (event) => {
          event.stopPropagation();
          graphNote.textContent = "";
          try {
            await loadGraphScripts();
            window.snodoPlan.liveModal.open({ project: project.name, plan: plan.name });
          } catch (_) {
            graphNote.textContent = "The graph could not be opened";
          }
        });
        planRow.row.append(graph, graphNote);
        const openPlan = element("a", "Open plan", "now-plan-open");
        openPlan.href = `#/plan?project=${encodeURIComponent(project.name)}&plan=${encodeURIComponent(plan.name)}&autoplay=1`;
        openPlan.setAttribute("aria-label", `Open plan ${plan.name}`);
        openPlan.addEventListener("click", (event) => event.stopPropagation());
        planRow.row.append(openPlan);
        planItem.append(planRow.row);
        const waveList = element("ul", undefined, "now-waves");
        for (const [waveIndex, group] of groups.entries()) {
          const tasks = group.tasks || [];
          const counts = group.status_counts || {};
          const statusSummary = Object.entries(counts).filter(([, count]) => count).map(([status, count]) => `${count} ${status}`).join(", ") || "0 completed";
          const allCompleted = tasks.length > 0 && tasks.every((task) => task.status === "completed");
          const waveItem = element("li", undefined, "now-wave");
          const waveLabel = element("span", undefined, "now-wave-label");
          waveLabel.append(element("span", "Wave", "now-wave-kicker"), element("span", String(waveIndex + 1), "now-wave-number"));
          const waveRow = expandableRow(waveLabel, `${planKey}:wave:${group.id || waveIndex}`, !allCompleted, "now-wave-title");
          waveRow.button.append(element("span", `${group.total ?? tasks.length} tasks · ${statusSummary}`, "now-wave-summary"));
          waveItem.append(waveRow.row);
          const taskList = element("ul", undefined, "now-tasks now-tree-children");
          taskList.setAttribute("role", "listbox");
          taskList.setAttribute("aria-label", `Wave ${waveIndex + 1} tasks`);
          taskList.hidden = !waveRow.expanded;
          for (const task of tasks) taskList.append(taskRow(task, { project: project.name, plan: plan.name, wave: waveIndex + 1 }));
          waveItem.append(taskList);
          waveList.append(waveItem);
        }
        const waveChildren = element("div", undefined, "now-tree-children");
        waveChildren.hidden = !planRow.expanded;
        waveChildren.append(waveList);
        planItem.append(waveChildren);
        planList.append(planItem);
      }
      projectItem.append(planList);
      if (outside.length) {
        const outsideItem = element("li", undefined, "now-outside");
        const outsideRow = expandableRow(element("span", `Outside a plan · ${outside.length} tasks`, "now-outside-label"), `${key}:outside`, false, "now-outside-title");
        outsideItem.append(outsideRow.row);
        const outsideTasks = element("ul", undefined, "now-tasks now-tree-children");
        outsideTasks.hidden = !outsideRow.expanded;
        for (const task of outside) outsideTasks.append(taskRow(task, { project: project.name, plan: "Outside a plan", wave: null }));
        outsideItem.append(outsideTasks);
        projectItem.append(outsideItem);
      }
      if (reviews.length) {
        const reviewList = element("ul", undefined, "now-reviews");
        for (const review of reviews) {
          const item = element("li", undefined, "now-review");
          item.dataset.reviewId = review.id || "";
          item.append(element("span", "Review", "now-review-label"));
          item.append(element("span", reviewComparison(review), "now-review-change"));
          item.append(element("span", reviewModels(review.models), "now-review-models"));
          item.append(element("span", review.elapsed_seconds == null ? "—" : elapsed(review.elapsed_seconds), "now-review-elapsed"));
          if (review.ci) item.append(element("span", "CI", "now-review-ci"));
          reviewList.append(item);
        }
        projectItem.append(reviewList);
      }
      if (!plans.length && !outside.length && !reviews.length) {
        projectItem.append(element("p", "Nothing is running.", "now-empty"));
      }
      flight.append(projectItem);
    }
    if (selectedTaskKey && !selectedTaskDetails) {
      selectedTaskKey = null;
      selectedTaskDetails = null;
      taskOpenerKey = null;
    }
    const flightLayout = element("div", undefined, `now-flight-layout${selectedTaskDetails ? " now-flight-layout-open" : ""}`);
    flightLayout.append(flight);
    if (selectedTaskDetails) {
      const { task, context, key } = selectedTaskDetails;
      const panel = element("aside", undefined, "now-task-panel");
      panel.setAttribute("role", "complementary");
      panel.setAttribute("aria-label", `Task ${task.task_id} details`);
      panel.addEventListener("keydown", (event) => {
        if (event.key === "Escape") closeButton.click();
      });
      const panelHeader = element("div", undefined, "now-task-panel-header");
      const headerCopy = element("div", undefined, "now-task-panel-heading");
      const jobId = task.job && task.job.job_id; // Reads task.job.job_id from the API contract.
      const status = element("span", task.status, `now-status ${statusClass(task.status)}`);
      panelHeader.append(status);
      const closeButton = element("button", "Close", "now-task-panel-close");
      closeButton.type = "button";
      closeButton.addEventListener("click", () => {
        selectedTaskKey = null;
        currentContainer.replaceChildren(render(currentData, currentContainer));
        const openerKey = taskOpenerKey || key;
        taskOpenerKey = null;
        const row = currentContainer.querySelector(`[data-task-key="${CSS.escape(openerKey)}"]`);
        if (row) row.focus();
      });
      panelHeader.append(closeButton);
      headerCopy.append(element("h3", task.task_id, "now-task-panel-id"));
      headerCopy.append(element("p", context.plan === "Outside a plan" ? "Outside a plan" : `${context.plan} · wave ${context.wave}`, "now-task-panel-location"));
      panel.append(panelHeader, headerCopy);
      const facts = element("div", undefined, "now-task-panel-facts");
      const fact = (label, value, className = "") => {
        const cell = element("div", undefined, `now-task-panel-fact ${className}`.trim());
        cell.append(element("span", label, "now-task-panel-fact-label"), element("strong", value, "now-task-panel-fact-value"));
        facts.append(cell);
      };
      fact("Elapsed", task.elapsed_seconds == null ? "—" : elapsed(task.elapsed_seconds));
      fact("Wave", context.wave == null ? "—" : String(context.wave));
      fact("Job", jobId ? `${jobId.slice(0, 8)}…` : "—", "now-task-panel-job");
      panel.append(facts);
      panel.append(element("h4", "Spec", "now-task-panel-spec-title"));
      const specBody = element("div", undefined, "now-task-panel-spec");
      const cachedSpec = specCache.get(key);
      if (cachedSpec) specBody.scrollTop = cachedSpec.scrollTop || 0;
      specBody.addEventListener("scroll", () => {
        const entry = specCache.get(key);
        if (entry) entry.scrollTop = specBody.scrollTop;
      });
      panel.append(specBody);
      const actions = element("div", undefined, "now-task-panel-actions");
      const feedback = element("p", "", "now-task-panel-copy-feedback");
      const copyText = (label, value) => {
        const button = element("button", label, "now-task-panel-copy");
        button.type = "button";
        button.addEventListener("click", async () => {
          try {
            if (!navigator.clipboard || !navigator.clipboard.writeText) throw new Error("Clipboard unavailable");
            await navigator.clipboard.writeText(value);
            feedback.textContent = `${label.replace("Copy ", "")} copied.`;
          } catch (_) {
            feedback.textContent = value;
          }
        });
        actions.append(button);
      };
      copyText("Copy task id", task.task_id);
      if (jobId) copyText("Copy log path", `${context.project}/.snodo/jobs/${jobId}/stdout.log`);
      panel.append(actions, feedback);
      loadSpec(specBody, task, context, key);
      flightLayout.append(panel);
    }
    fragment.append(flightLayout);

    if (waiting.length) {
      fragment.append(element("h2", "Not in main yet"));
      const waitingList = element("ul", undefined, "now-waiting");
      for (const item of waiting) {
        const entryClass = item.kind === "not_in_main" ? "now-waiting-entry now-waiting-unmerged" : "now-waiting-entry now-waiting-files";
        const entry = element("li", undefined, entryClass);
        if (item.kind === "not_in_main") entry.textContent = `${item.plan}: all tasks completed, not merged into main`;
        else if (item.kind === "uncommitted") {
          entry.append(document.createTextNode(`${(item.files || []).length} files differ from the last commit`));
          const files = element("ul", undefined, "now-waiting-files-list");
          for (const file of item.files || []) files.append(element("li", file, "now-waiting-file"));
          entry.append(files);
        }
        waitingList.append(entry);
      }
      fragment.append(waitingList);
    }
    return fragment;
  }

  window.snodoViews.now = async function now(container, manual = false) {
    if (!container) return;
    const requestQuery = projectQuery();
    const projectChanged = loadedProjectQuery !== null && loadedProjectQuery !== requestQuery;
    if (projectChanged) {
      resetProjectState();
      container.replaceChildren();
    }
    if (nowRequestInFlight && !projectChanged) return;
    loadedProjectQuery = requestQuery;
    container.dataset.nowRoot = "true";
    const requestToken = ++nowRequestToken;
    nowRequestInFlight = true;
    const refetch = container.querySelector(".now-refetch");
    const age = container.querySelector(".now-age");
    const feedback = container.querySelector(".now-refetch-feedback");
    if (manual && refetch) {
      refetch.disabled = true;
      refetch.classList.add("now-refetching");
      refetch.textContent = "";
      refetch.append(element("span", undefined, "now-spinner"), document.createTextNode("Refetching"));
      container.classList.add("now-refreshing");
      if (age) age.textContent = "Refreshing data…";
      if (feedback) feedback.textContent = "";
    }
    try {
      const url = requestQuery ? `/api/now?${requestQuery}` : "/api/now";
      const response = await fetch(url);
      if (requestToken !== nowRequestToken || projectQuery() !== requestQuery) return;
      if (!response.ok) throw new Error("Request failed");
      const data = await response.json();
      if (requestToken !== nowRequestToken || projectQuery() !== requestQuery) return;
      currentData = data;
      currentContainer = container;
      const content = render(data, container);
      container.replaceChildren(content);
    } catch (_) {
      if (requestToken !== nowRequestToken) return;
      if (manual && currentData && currentContainer === container) {
        const message = container.querySelector(".now-refetch-feedback");
        if (message) message.textContent = "Refresh failed; showing earlier data.";
      } else if (!currentData) {
        let notice = container.querySelector("[data-now-error]");
        if (!notice) {
          notice = element("p", "The dashboard could not be reached.", "view-message");
          notice.dataset.nowError = "true";
          container.append(notice);
        }
      }
    } finally {
      if (requestToken === nowRequestToken) {
        nowRequestInFlight = false;
        container.classList.remove("now-refreshing");
        const button = container.querySelector(".now-refetch");
        if (button) {
          button.disabled = false;
          button.classList.remove("now-refetching");
          button.textContent = "Refetch";
        }
        const currentAge = container.querySelector(".now-age");
        if (currentAge && currentData && container === currentContainer) {
          currentAge.textContent = ageLabel(currentData.generated_at);
        }
      }
    }
  };

  if (!window.__snodoNowAgeTimer) {
    window.__snodoNowAgeTimer = window.setInterval(() => {
      document.querySelectorAll(".now-age[data-generated-at]").forEach((node) => {
        if (!node.closest("[data-now-root]")?.classList.contains("now-refreshing")) {
          node.textContent = ageLabel(node.dataset.generatedAt);
        }
      });
    }, 1000);
  }
})();
