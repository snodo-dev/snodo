/* Getting-started view for the local dashboard.  It loads the shared parts
   and panels, reads /api/start, draws the chosen step and sends every write
   through one small function that carries the page token.  Server text is
   always inserted as text, never as markup. */
(() => {
  "use strict";

  window.snodoViews = window.snodoViews || {};
  window.snodoStart = window.snodoStart || {};

  const START_PATH = "/api/start";
  const FAST_POLL_MS = 2000;
  const USUAL_POLL_MS = 10000;
  const MODULE_PATHS = [
    "/static/start-parts.js",
    "/static/start-models.js",
    "/static/start-project.js",
    "/static/start-agent.js",
  ];
  const FALLBACK_STEPS = [
    { id: "model_access", title: "Model access" },
    { id: "models", title: "Models" },
    { id: "project", title: "Project" },
    { id: "house_rules", title: "House rules" },
    { id: "your_agent", title: "Your agent" },
    { id: "watch", title: "Watch it work" },
  ];

  const state = {
    step: null,
    pinned: false,
    following: true,
    focusKey: null,
    lastRoot: null,
    lastData: null,
    lastError: null,
    container: null,
    timer: null,
    inFlight: null,
    modulesPromise: null,
    awaitingKey: false,
    awaitingModels: false,
    reloadSeq: 0,
    paintedSignature: null,
  };

  function isObject(value) {
    return Boolean(value) && typeof value === "object" && !Array.isArray(value);
  }

  function stringOf(value, fallback) {
    if (value === undefined || value === null) return fallback === undefined ? "" : fallback;
    return String(value);
  }

  function hasClass(node, className) {
    return String((node && node.className) || "")
      .split(/\s+/)
      .includes(className);
  }

  function allNodes(root) {
    if (!root) return [];
    const result = [];
    const stack = [root];
    while (stack.length) {
      const node = stack.pop();
      if (!node) continue;
      result.push(node);
      const children = Array.isArray(node.children)
        ? node.children
        : (node.children && typeof node.children.length === "number"
          ? Array.from(node.children)
          : []);
      for (let index = children.length - 1; index >= 0; index -= 1) {
        stack.push(children[index]);
      }
    }
    return result;
  }

  function simpleElement(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }

  function moduleReady(path) {
    const ns = window.snodoStart || {};
    if (path === "/static/start-parts.js") return Boolean(ns.parts);
    if (path === "/static/start-models.js") return Boolean(ns.models);
    if (path === "/static/start-project.js") return Boolean(ns.project);
    if (path === "/static/start-agent.js") return Boolean(ns.agent);
    return true;
  }

  function modulesReady() {
    const ns = window.snodoStart || {};
    return Boolean(ns.parts && ns.models && ns.project && ns.agent);
  }

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      if (
        typeof document === "undefined" ||
        !document ||
        typeof document.createElement !== "function"
      ) {
        reject(new Error("The getting-started files could not be loaded."));
        return;
      }
      const script = document.createElement("script");
      script.src = src;
      let settled = false;
      const finish = (ok) => {
        if (settled) return;
        settled = true;
        if (ok) resolve();
        else reject(new Error("The getting-started files could not be loaded."));
      };
      script.onload = () => finish(true);
      script.onerror = () => finish(false);
      const host = document.head || document.body || document.documentElement;
      try {
        if (host && typeof host.append === "function") host.append(script);
        else if (host && typeof host.appendChild === "function") host.appendChild(script);
        else if (document && typeof document.append === "function") document.append(script);
        else finish(false);
      } catch (_) {
        finish(false);
      }
    });
  }

  function loadStartModules() {
    if (modulesReady()) return Promise.resolve();
    if (state.modulesPromise) return state.modulesPromise;
    const run = (async () => {
      for (const src of MODULE_PATHS) {
        if (moduleReady(src)) continue;
        await loadScript(src);
      }
      if (!modulesReady()) {
        throw new Error("The getting-started files could not be loaded.");
      }
    })();
    state.modulesPromise = run.catch((error) => {
      state.modulesPromise = null;
      throw error;
    });
    return state.modulesPromise;
  }

  function stepList(data) {
    const raw = data && Array.isArray(data.steps) ? data.steps.filter(isObject) : [];
    const source = raw.length ? raw : FALLBACK_STEPS;
    return source.map((step, index) => {
      const id = step.id !== undefined && step.id !== null && String(step.id) !== ""
        ? String(step.id)
        : String(index + 1);
      const rawTitle = step.title !== undefined && step.title !== null
        ? step.title
        : step.label;
      return {
        ...step,
        id,
        title: rawTitle !== undefined && rawTitle !== null ? String(rawTitle) : "",
        done: step.done === true,
      };
    });
  }

  function findStep(steps, id) {
    if (!Array.isArray(steps) || id === null || id === undefined) return null;
    const wanted = String(id);
    for (const step of steps) {
      if (step && String(step.id) === wanted) return step;
    }
    return null;
  }

  function serverCurrent(data, steps) {
    if (isObject(data) && data.current !== undefined && data.current !== null) {
      const wanted = String(data.current);
      if (findStep(steps, wanted)) return wanted;
    }
    if (isObject(data) && Object.prototype.hasOwnProperty.call(data, "current") && data.current === null) {
      return null;
    }
    for (const step of steps) {
      if (step && !step.done) return String(step.id);
    }
    return null;
  }

  function nextStepAfter(steps, id) {
    if (!Array.isArray(steps)) return null;
    const index = steps.findIndex((step) => step && String(step.id) === String(id));
    if (index === -1) return null;
    for (let position = index + 1; position < steps.length; position += 1) {
      if (steps[position] && !steps[position].done) return String(steps[position].id);
    }
    if (index + 1 < steps.length) return String(steps[index + 1].id);
    return null;
  }

  function selectStepForData(data, steps, previousData) {
    const ids = steps.map((step) => String(step.id));
    const current = serverCurrent(data, steps);
    if (!state.step || !ids.includes(String(state.step))) {
      state.step = current || (ids.length ? ids[ids.length - 1] : null);
      state.pinned = false;
      state.following = true;
      return state.step;
    }
    const previousSteps = stepList(previousData);
    const before = findStep(previousSteps, state.step);
    const after = findStep(steps, state.step);
    if (state.pinned) return state.step;
    if (before && after && !before.done && after.done) {
      const next = nextStepAfter(steps, state.step) || current || state.step;
      state.step = next;
      state.following = true;
      return state.step;
    }
    if (state.following && current && current !== String(state.step)) {
      state.step = current;
      return state.step;
    }
    if (!after) {
      state.step = current || (ids.length ? ids[ids.length - 1] : null);
      state.following = true;
      return state.step;
    }
    return state.step;
  }

  function panelFor(stepId) {
    const ns = window.snodoStart || {};
    const models = isObject(ns.models) ? ns.models : {};
    const project = isObject(ns.project) ? ns.project : {};
    const agent = isObject(ns.agent) ? ns.agent : {};
    const id = stringOf(stepId);
    if (id === "model_access") {
      return models.model_access || models.modelAccess || models.access || null;
    }
    if (id === "models") return models.models || null;
    if (id === "project") {
      return project.project || project.projectStep || project.projectPanel || null;
    }
    if (id === "house_rules") {
      return project.house_rules || project.houseRules || project.rules || project.houseRulesPanel || null;
    }
    if (id === "your_agent") return agent.yourAgent || agent.your_agent || null;
    if (id === "watch" || id === "watch_it_work") {
      return agent.watchItWork || agent.watch || agent.watch_it_work || null;
    }
    for (const group of [models, project, agent]) {
      if (isObject(group) && typeof group[id] === "function") return group[id];
    }
    return null;
  }

  function focusInfoOf(node) {
    if (!node || typeof node.getAttribute !== "function") return null;
    const startKey = node.getAttribute("data-start-focus");
    if (startKey) return { kind: "start", value: String(startKey) };
    const agentKey = node.getAttribute("data-focus-key");
    if (agentKey) return { kind: "agent", value: String(agentKey) };
    return null;
  }

  function encodeFocus(info) {
    if (!info) return null;
    return `${info.kind}:${info.value}`;
  }

  function decodeFocus(key) {
    if (!key || typeof key !== "string") return null;
    const at = key.indexOf(":");
    if (at === -1) return null;
    return { kind: key.slice(0, at), value: key.slice(at + 1) };
  }

  function focusMatches(node, info) {
    const found = focusInfoOf(node);
    return Boolean(found && info && found.kind === info.kind && found.value === info.value);
  }

  function captureFocusKey() {
    if (state.lastRoot) {
      const nodes = allNodes(state.lastRoot);
      for (const node of nodes) {
        if (node && node.focused === true) {
          const found = encodeFocus(focusInfoOf(node));
          if (found) return found;
        }
      }
    }
    try {
      const active = typeof document !== "undefined" && document ? document.activeElement : null;
      const found = encodeFocus(focusInfoOf(active));
      if (found) return found;
    } catch (_) {
      /* focus capture is best effort */
    }
    return state.focusKey;
  }

  function rememberFocus(node, key) {
    if (!node || !key) return node;
    node.setAttribute("data-start-focus", key);
    if (typeof node.addEventListener === "function") {
      node.addEventListener("focus", () => {
        state.focusKey = `start:${key}`;
      });
    }
    return node;
  }

  function restoreFocusKey(root, encoded) {
    const info = decodeFocus(encoded);
    if (!root || !info) return;
    const target = allNodes(root).find((node) => focusMatches(node, info));
    if (!target || typeof target.focus !== "function") return;
    try {
      target.focus();
    } catch (_) {
      /* focus is best effort */
    }
    try {
      if (typeof Promise !== "undefined" && typeof Promise.resolve === "function") {
        Promise.resolve().then(() => {
          try {
            target.focus();
          } catch (_) {
            /* focus is best effort */
          }
        });
      }
    } catch (_) {
      /* focus is best effort */
    }
  }

  function locationOf() {
    try {
      if (typeof window !== "undefined" && window && window.location) return window.location;
    } catch (_) {
      /* fall through to the global location */
    }
    try {
      if (typeof location !== "undefined" && location) return location;
    } catch (_) {
      /* no location is available */
    }
    return null;
  }

  function currentLocationIsStart() {
    try {
      const loc = locationOf();
      if (!loc) return true;
      const hash = stringOf(loc.hash);
      if (!hash) return true;
      return hash === "#/start" || hash.startsWith("#/start/") || hash.startsWith("#/start?");
    } catch (_) {
      return true;
    }
  }

  function containerIsActive(container) {
    if (!container) return false;
    if (container.hidden === true) return false;
    if (container.isConnected === false) return false;
    return currentLocationIsStart();
  }

  function documentIsHidden() {
    try {
      if (typeof document === "undefined" || !document) return false;
      return document.hidden === true || document.visibilityState === "hidden";
    } catch (_) {
      return false;
    }
  }

  function setTimer(callback, delay) {
    try {
      if (typeof window !== "undefined" && window && typeof window.setTimeout === "function") {
        return window.setTimeout(callback, delay);
      }
    } catch (_) {
      /* fall through to the global timer */
    }
    if (typeof setTimeout === "function") return setTimeout(callback, delay);
    return null;
  }

  function clearTimerHandle(handle) {
    if (handle === null || handle === undefined) return;
    try {
      if (typeof window !== "undefined" && window && typeof window.clearTimeout === "function") {
        window.clearTimeout(handle);
        return;
      }
    } catch (_) {
      /* fall through to the global timer */
    }
    if (typeof clearTimeout === "function") clearTimeout(handle);
  }

  function stopPoll() {
    if (state.timer === null || state.timer === undefined) return;
    const handle = state.timer;
    state.timer = null;
    clearTimerHandle(handle);
  }

  function updateAwaiting(data) {
    const steps = stepList(data);
    const work = isObject(data) && isObject(data.work) ? data.work : null;
    if (state.awaitingKey) {
      const modelAccess = findStep(steps, "model_access");
      if (
        (modelAccess && modelAccess.done) ||
        (work && work.name === "use-key" && (work.running || work.result || work.error))
      ) {
        state.awaitingKey = false;
      }
    }
    if (state.awaitingModels) {
      if (work && work.running === false) state.awaitingModels = false;
      const modelsStep = findStep(steps, "models");
      if (modelsStep && modelsStep.done && !(work && work.running)) {
        state.awaitingModels = false;
      }
    }
  }

  function needsFastPoll(data, stepId, errorMessage) {
    if (errorMessage) return true;
    if (!isObject(data)) return true;
    if (state.awaitingKey || state.awaitingModels) return true;
    const work = isObject(data.work) ? data.work : null;
    if (work && work.running === true) return true;
    const arrived = data.arrived;
    if (isObject(arrived) && Array.isArray(arrived.stages)) {
      const going = arrived.stages.some((stage) => {
        if (!isObject(stage)) return false;
        const word = stringOf(stage.state).trim().toLowerCase();
        return word === "now" || word === "later";
      });
      if (going) return true;
    }
    const steps = stepList(data);
    const step = findStep(steps, stepId);
    const done = Boolean(step && step.done);
    if ((stepId === "watch" || stepId === "watch_it_work") && !done && data.project) {
      return true;
    }
    return false;
  }

  function schedulePoll(data, stepId, errorMessage) {
    stopPoll();
    const container = state.container;
    if (!container) return;
    if (documentIsHidden() || !containerIsActive(container)) return;
    const delay = needsFastPoll(data, stepId, errorMessage) ? FAST_POLL_MS : USUAL_POLL_MS;
    state.timer = setTimer(() => {
      state.timer = null;
      const live = state.container;
      if (!live || documentIsHidden() || !containerIsActive(live)) return;
      renderStart(live);
    }, delay);
  }

  async function fetchStartData() {
    const response = await fetch(START_PATH, {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!response || response.ok === false) {
      throw new Error("The server could not be reached.");
    }
    const data = await response.json();
    if (!isObject(data)) throw new Error("The server could not be reached.");
    return data;
  }

  function writePathAllowed(path) {
    return typeof path === "string" && path.startsWith("/") && !path.startsWith("//");
  }

  function reloadAfterAction(container) {
    if (!container) return;
    state.reloadSeq += 1;
    const seq = state.reloadSeq;
    /* Start the read right away, then let the panel's own callback settle
       before the fresh data is drawn, so panel state and focus survive. */
    const pending = fetchStartData().then(
      (data) => ({ ok: true, data }),
      () => ({ ok: false }),
    );
    Promise.resolve()
      .then(() => undefined)
      .then(() => undefined)
      .then(() => pending)
      .then((result) => {
        if (seq !== state.reloadSeq) return;
        if (state.container !== container) return;
        if (result.ok) {
          const previousData = state.lastData;
          const steps = stepList(result.data);
          selectStepForData(result.data, steps, previousData);
          state.lastData = result.data;
          state.lastError = null;
          updateAwaiting(result.data);
          paint(container, result.data, null);
          schedulePoll(result.data, state.step, null);
        } else {
          state.lastError = "The server could not be reached. Trying again.";
          paint(container, state.lastData, state.lastError);
          schedulePoll(null, state.step, state.lastError);
        }
      })
      .catch(() => {});
  }

  function performAct(path, body) {
    if (!writePathAllowed(path)) {
      return Promise.reject(new Error("The action could not be completed."));
    }
    const payload = isObject(body) ? { ...body } : {};
    const token = isObject(state.lastData) && typeof state.lastData.page_token === "string"
      ? state.lastData.page_token
      : "";
    payload.page_token = token;

    let request;
    try {
      request = fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(payload),
      });
    } catch (_) {
      return Promise.reject(new Error("The server could not be reached."));
    }

    return Promise.resolve(request).then(
      async (response) => {
        let answer = null;
        try {
          answer = await response.json();
        } catch (_) {
          answer = null;
        }
        if (!response || response.ok === false) {
          if (isObject(answer) && typeof answer.error === "string" && answer.error) {
            reloadAfterAction(state.container);
            return answer;
          }
          throw new Error("The action could not be completed.");
        }
        if (path === "/api/start/models/use-key" && isObject(answer) && answer.waiting === true) {
          state.awaitingKey = true;
        } else if (
          path === "/api/start/models/check" ||
          path === "/api/start/models/choose" ||
          (path === "/api/start/models/use-key" && !(isObject(answer) && answer.waiting === true))
        ) {
          state.awaitingModels = true;
          state.awaitingKey = false;
        }
        reloadAfterAction(state.container);
        return isObject(answer) ? answer : {};
      },
      () => {
        throw new Error("The server could not be reached.");
      },
    );
  }

  function leaveToDashboard(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    stopPoll();
    try {
      const loc = locationOf();
      if (loc) loc.hash = "#/now";
    } catch (_) {
      /* the link still carries the address */
    }
  }

  function paintCurrent() {
    const container = state.container;
    if (!container) return;
    paint(container, state.lastData, state.lastError);
    schedulePoll(state.lastData, state.step, state.lastError);
  }

  function openStep(id) {
    const steps = stepList(state.lastData);
    const step = findStep(steps, id);
    if (!step) return;
    const current = serverCurrent(state.lastData, steps);
    state.step = String(step.id);
    state.pinned = step.done === true;
    state.following = !state.pinned && current !== null && String(step.id) === String(current);
    paintCurrent();
  }

  function handleGo(key, hash) {
    const raw = stringOf(key);
    if (raw === "now" || raw === "#/now") {
      leaveToDashboard();
      return;
    }
    const steps = stepList(state.lastData);
    let target = raw;
    if (!findStep(steps, target) && raw === "watch" && findStep(steps, "watch_it_work")) {
      target = "watch_it_work";
    } else if (!findStep(steps, target) && raw === "watch_it_work" && findStep(steps, "watch")) {
      target = "watch";
    } else if ((raw === "agent" || raw === "your-agent") && findStep(steps, "your_agent")) {
      target = "your_agent";
    } else if ((raw === "rules" || raw === "house-rules") && findStep(steps, "house_rules")) {
      target = "house_rules";
    }
    if (!findStep(steps, target)) {
      if (hash && raw !== "now") {
        try {
          const loc = locationOf();
          if (loc) loc.hash = stringOf(hash);
        } catch (_) {
          /* ignore */
        }
      }
      return;
    }
    const current = serverCurrent(state.lastData, steps);
    state.step = target;
    state.pinned = false;
    state.following = current !== null && target === String(current);
    paintCurrent();
  }

  window.snodoStart.go = handleGo;

  function buildHeader() {
    const parts = window.snodoStart.parts;
    const header = parts.el("header", undefined, "start-header");
    const inner = parts.el("div", undefined, "start-header-inner");
    const brand = parts.el("span", undefined, "start-brand");
    brand.append(document.createTextNode("snod"));
    brand.append(parts.el("span", "o", "start-brand-o"));
    inner.append(brand);
    inner.append(parts.el("span", "local", "start-local"));
    const skip = parts.el("a", "Skip to the dashboard", "start-skip");
    skip.href = "#/now";
    skip.setAttribute("href", "#/now");
    rememberFocus(skip, "skip");
    skip.addEventListener("click", leaveToDashboard);
    inner.append(skip);
    header.append(inner);
    return header;
  }

  function buildRoot(data, errorMessage) {
    const parts = window.snodoStart.parts;
    const steps = stepList(data);
    const current = state.step;
    const root = parts.el("div", undefined, "start-page");
    root.append(buildHeader());

    const layout = parts.el("div", undefined, "start-layout");
    const dataCurrent = serverCurrent(data, steps);
    const navCurrent = state.pinned && dataCurrent ? dataCurrent : current;
    const nav = parts.steps(steps, navCurrent, (id) => openStep(id));
    const navButtons = allNodes(nav).filter(
      (node) => node && node.tagName === "button" && hasClass(node, "start-step"),
    );
    navButtons.forEach((button, index) => {
      const step = steps[index];
      if (!step) return;
      if (current && String(step.id) !== String(navCurrent)) {
        if (String(step.id) === String(current)) {
          button.className = String(button.className || "")
            .split(/\s+/)
            .filter(Boolean)
            .filter((name) => name !== "start-step-current")
            .concat("start-step-current")
            .join(" ");
          button.setAttribute("aria-current", "step");
        }
      } else if (current && String(step.id) === String(current) && String(step.id) === String(navCurrent)) {
        if (!hasClass(button, "start-step-current")) {
          button.className = (String(button.className || "") + " start-step-current").trim();
        }
        button.setAttribute("aria-current", "step");
      }
      rememberFocus(button, `step:${step.id}`);
    });
    if (current && dataCurrent && String(current) !== String(navCurrent)) {
      navButtons.forEach((button, index) => {
        const step = steps[index];
        if (!step || String(step.id) !== String(dataCurrent)) return;
        button.className = String(button.className || "")
          .split(/\s+/)
          .filter(Boolean)
          .filter((name) => name !== "start-step-current")
          .join(" ");
        button.setAttribute("aria-current", "false");
      });
    }
    layout.append(nav);

    const main = parts.el("main", undefined, "start-main");
    if (errorMessage) main.append(parts.error(errorMessage));

    if (isObject(data) && current) {
      const panel = panelFor(current);
      if (typeof panel === "function") {
        try {
          const work = isObject(data.work) ? data.work : null;
          const node = panel(data, work, performAct, {
            go: handleGo,
            navigate: (hash) => {
              try {
                const loc = locationOf();
                if (loc) loc.hash = stringOf(hash);
              } catch (_) {
                /* ignore */
              }
            },
          });
          if (node) main.append(node);
        } catch (_) {
          main.append(parts.error("This step could not be shown."));
        }
      } else {
        main.append(parts.el("p", "This step could not be shown.", "start-note"));
      }
    } else if (!errorMessage) {
      main.append(parts.el("p", "No steps were found.", "start-note"));
    }

    layout.append(main);
    root.append(layout);
    return root;
  }

  function replaceContent(container, node) {
    if (!container) return;
    if (typeof container.replaceChildren === "function") {
      container.replaceChildren(node);
    } else {
      if (Array.isArray(container.children)) container.children = [];
      if (typeof container.append === "function") container.append(node);
    }
  }

  function paint(container, data, errorMessage) {
    if (!container) return;
    const parts = window.snodoStart && window.snodoStart.parts;
    let signature = null;
    try {
      signature = JSON.stringify([state.step, errorMessage || "", data || null]);
    } catch (_) {
      signature = null;
    }
    if (
      signature !== null &&
      state.paintedSignature === signature &&
      state.lastRoot &&
      state.container === container
    ) {
      return;
    }
    const focusKey = captureFocusKey();
    if (!parts || typeof parts.el !== "function") {
      const fallback = simpleElement(
        "p",
        errorMessage || "The getting-started page could not be loaded. Trying again.",
        "view-message",
      );
      replaceContent(container, fallback);
      state.lastRoot = fallback;
      state.paintedSignature = signature;
      return;
    }
    const root = buildRoot(data, errorMessage);
    replaceContent(container, root);
    state.lastRoot = root;
    state.paintedSignature = signature;
    if (focusKey) {
      try {
        state.focusKey = focusKey;
      } catch (_) {
        /* ignore */
      }
      restoreFocusKey(root, focusKey);
    }
  }

  async function renderStart(container) {
    if (!container) return undefined;
    state.container = container;
    stopPoll();
    if (state.inFlight) return state.inFlight;
    const run = (async () => {
      let loadError = null;
      try {
        await loadStartModules();
      } catch (_) {
        loadError = "The getting-started page could not be loaded. Trying again.";
      }
      let data = null;
      let errorMessage = loadError;
      if (!loadError) {
        try {
          data = await fetchStartData();
        } catch (_) {
          errorMessage = "The server could not be reached. Trying again.";
        }
      }
      if (data) {
        const previousData = state.lastData;
        const steps = stepList(data);
        selectStepForData(data, steps, previousData);
        state.lastData = data;
        state.lastError = null;
        updateAwaiting(data);
        paint(container, data, null);
        schedulePoll(data, state.step, null);
      } else {
        state.lastError = errorMessage;
        if (state.lastData) {
          paint(container, state.lastData, errorMessage);
        } else {
          stopStepIfMissing();
          paint(container, null, errorMessage);
        }
        schedulePoll(null, state.step, errorMessage);
      }
    })();
    state.inFlight = run;
    try {
      await run;
    } finally {
      if (state.inFlight === run) state.inFlight = null;
    }
    return undefined;
  }

  function stopStepIfMissing() {
    const steps = stepList(null);
    if (!state.step || !findStep(steps, state.step)) {
      state.step = steps.length ? String(steps[0].id) : null;
    }
  }

  function installListeners() {
    try {
      if (
        typeof document !== "undefined" &&
        document &&
        typeof document.addEventListener === "function"
      ) {
        document.addEventListener("visibilitychange", () => {
          if (documentIsHidden()) {
            stopPoll();
          } else if (
            state.container &&
            containerIsActive(state.container) &&
            (state.timer === null || state.timer === undefined)
          ) {
            schedulePoll(state.lastError ? null : state.lastData, state.step, state.lastError);
          }
        });
      }
    } catch (_) {
      /* listeners are best effort */
    }
    try {
      if (
        typeof window !== "undefined" &&
        window &&
        typeof window.addEventListener === "function"
      ) {
        window.addEventListener("hashchange", () => {
          if (!currentLocationIsStart()) stopPoll();
        });
        window.addEventListener("pagehide", stopPoll);
        window.addEventListener("beforeunload", stopPoll);
      }
    } catch (_) {
      /* listeners are best effort */
    }
  }

  installListeners();

  window.snodoViews.start = renderStart;
})();
