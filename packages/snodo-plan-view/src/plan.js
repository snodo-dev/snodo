(() => {
  "use strict";
  window.snodoViews = window.snodoViews || {};
  let modulesReady;
  window.snodoPlan = window.snodoPlan || {};
  let viewMount;
  let boundProjectChoice = null;
  let leavingGraphKey = "";

  function projectChoice() {
    try {
      const choice = window.snodoProject;
      if (choice && typeof choice === "object") return choice;
    } catch (_) {
      // The graph still reads its project from the address when the choice is unavailable.
    }
    return null;
  }

  function chosenProject(choice) {
    if (!choice || typeof choice.chosen !== "function") return "";
    try {
      const value = choice.chosen();
      return typeof value === "string" ? value : "";
    } catch (_) {
      return "";
    }
  }

  function addressProject() {
    const params = new URLSearchParams((location.hash || "").split("?")[1] || "");
    return params.get("project") || "";
  }

  function isPlanAddress() {
    const route = String(location.hash || "").split("?")[0].replace(/^#\/?/, "");
    return route === "plan";
  }

  function leaveGraph() {
    const key = viewMount && viewMount.key;
    if (key) {
      leavingGraphKey = key;
      const clear = () => { if (leavingGraphKey === key) leavingGraphKey = ""; };
      if (typeof setTimeout === "function") setTimeout(clear, 0);
      else Promise.resolve().then(clear);
    }
    if (viewMount && viewMount.handle && typeof viewMount.handle.destroy === "function") viewMount.handle.destroy();
    viewMount = null;
    location.hash = "#/plans";
  }

  function handleProjectChange(value) {
    if (!viewMount || !isPlanAddress()) return;
    const current = addressProject();
    if (!current || value === current) return;
    leaveGraph();
  }

  function bindProjectChoice() {
    const choice = projectChoice();
    if (!choice || typeof choice.onChange !== "function" || choice === boundProjectChoice) return;
    boundProjectChoice = choice;
    try {
      choice.onChange(handleProjectChange);
    } catch (_) {
      // A missing listener does not stop the graph.
    }
  }

  function loadModules() {
    if (!modulesReady) {
      const present = ["timeline", "layout", "modal", "render", "legend", "controls"];
      if (present.every((name) => window.snodoPlan && window.snodoPlan[name])) {
        modulesReady = Promise.resolve();
      } else {
        const files = ["plan-d3", "plan-timeline", "plan-layout", "plan-modal", "plan-duration", "plan-strip", "plan-render", "plan-legend", "plan-controls", "plan-now", "plan-facts"];
        modulesReady = files.reduce((ready, name) => ready.then(() => new Promise((resolve, reject) => {
          const script = document.createElement("script");
          script.src = `/static/${name}.js`;
          script.onload = resolve;
          script.onerror = () => { script.remove(); reject(new Error("Script failed")); };
          document.head.append(script);
        })), Promise.resolve());
      }
    }
    return modulesReady;
  }

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  async function selectStage(state, loadStage, stage) {
    const serial = ++state.stageRequest;
    const title = `${stage.kind.charAt(0).toUpperCase()}${stage.kind.slice(1)} ${stage.ref || stage.agent || ""}`.trim();
    state.modal.open(title);
    try {
      const detail = await loadStage(stage);
      if (!detail || detail.error) throw new Error("Request failed");
      if (serial === state.stageRequest) state.modal.show(detail);
    } catch (_) {
      if (serial === state.stageRequest) state.modal.fail("Stage details could not be loaded.");
    }
  }

  function header(detail) {
    const node = element("header", undefined, "plan-header");
    const title = element("div", undefined, "plan-title");
    title.append(element("h2", detail.name || "Plan"));
    const labels = { in_main: "in main", not_in_main: "not in main", no_branch: "no branch on record" };
    const tasks = detail.tasks || {};
    const active = Object.keys(tasks).filter((id) => tasks[id] && ["in_progress", "running"].includes(tasks[id].status));
    if (active.length) {
      const waves = Array.isArray(detail.waves) ? detail.waves : [];
      const index = waves.findIndex((wave) => wave && active.some((id) =>
        (Array.isArray(wave.tasks) && wave.tasks.includes(id)) || (wave.id != null && tasks[id].wave === wave.id)));
      const suffix = index < 0 ? "" : ` · wave ${index + 1} of ${waves.length}`;
      title.append(element("span", `running${suffix}`, "plan-delivery plan-running"));
    } else {
      title.append(element("span", labels[detail.delivery] || detail.delivery || "no branch on record", "plan-delivery"));
    }
    node.append(title);
    if (detail.intent_text || detail.intent) node.append(element("p", detail.intent_text || detail.intent));
    const siblings = detail.siblings || {};
    if (siblings.intent_known && Array.isArray(siblings.siblings) && siblings.siblings.length) {
      node.append(element("p", `This intent has ${siblings.siblings.length} other plans`, "plan-intent-note"));
    }
    return node;
  }

  async function loadLinks(loader) {
    try {
      const links = await loader();
      if (!links || links.error || !Array.isArray(links.upstream) || !Array.isArray(links.downstream)) return undefined;
      return links;
    } catch (_) {
      return undefined;
    }
  }

  window.snodoPlan.mount = function mount(container, { project, plan: name, onSelectPlan, withLinks = false, autoplay = false, source } = {}) {
    let current;
    let request = 0;
    let destroyed = false;
    let timer;
    let running = false;
    const query = new URLSearchParams({ project, plan: name });
    const dataSource = source || {
      detail: async () => {
        const response = await fetch(`/api/plan?${query}`);
        if (!response.ok) {
          if (response.status === 404) throw new Error("not found");
          throw new Error("Request failed");
        }
        return response.json();
      },
      links: async () => {
        const response = await fetch(`/api/plan/links?${query}`);
        if (!response.ok) return undefined;
        return response.json();
      },
      stage: async (stage) => {
        const stageQuery = new URLSearchParams({ project, plan: name, kind: stage.kind, ref: stage.ref || "" });
        if (stage.agent) stageQuery.set("agent", stage.agent);
        const response = await fetch(`/api/plan/stage?${stageQuery}`);
        if (!response.ok) throw new Error("Request failed");
        return response.json();
      },
    };
    onSelectPlan = onSelectPlan || ((selected, selectedProject) => {
      location.hash = `/plan?${new URLSearchParams({ project: selectedProject || project, plan: selected })}`;
    });

    function syncTimer() {
      if (running && !document.hidden && current && current.now) {
        if (timer === undefined) timer = setInterval(() => current.now.tick(Date.now() / 1000), 1000);
      } else if (timer !== undefined) {
        clearInterval(timer);
        timer = undefined;
      }
    }

    function updateNow(detail) {
      if (!current.now) return;
      if (!detail.now) {
        current.now.update({ tasks: {} });
        running = false;
        syncTimer();
        return;
      }
      current.now.update(detail);
      running = Object.values(detail.tasks || {}).some((task) => task && ["in_progress", "running"].includes(task.status));
      syncTimer();
    }

    function updateFacts(detail, timeline) {
      if (current.facts) current.facts.update(detail, timeline, Date.now() / 1000);
    }

    function positionFacts(state, layout) {
      if (!state.factsHost || !state.factsHost.style || !Number.isFinite(state.sceneHost.offsetTop)) return;
      const nodes = layout && Array.isArray(layout.nodes) ? layout.nodes : [];
      const leftNodes = nodes.filter((node) => node && (node.kind === "intent" || node.kind === "plan") && Number.isFinite(node.y));
      const bottom = leftNodes.length ? Math.max(...leftNodes.map((node) => node.y + 17)) : 57;
      const width = layout && layout.width;
      const sceneWidth = state.sceneHost.clientWidth;
      const scale = Number.isFinite(width) && width > 0 && Number.isFinite(sceneWidth) && sceneWidth > 0
        ? Math.max(sceneWidth, width * 0.75, 700) / width : 1;
      state.factsHost.style.top = `${state.sceneHost.offsetTop + (bottom + 20) * scale}px`;
      state.factsHost.style.left = `${(Number.isFinite(state.sceneHost.offsetLeft) ? state.sceneHost.offsetLeft : 0) + 30 * scale}px`;
    }

    function clear() {
      if (!current) return;
      running = false;
      syncTimer();
      if (current.now) {
        document.removeEventListener("visibilitychange", syncTimer);
        current.now.destroy();
      }
      if (current.facts) current.facts.destroy();
      if (current.factsHost) current.factsHost.remove();
      current.stageRequest++;
      current.modal.close();
      current.controls.destroy();
      current.legend.destroy();
      current.scene.destroy();
      current = null;
    }

    async function refresh() {
      if (destroyed) return;
      const serial = ++request;
      try {
        const linksRequest = withLinks && dataSource.links ? loadLinks(dataSource.links) : undefined;
        const rawDetail = await dataSource.detail();
        const detail = linksRequest ? { ...rawDetail, links: await linksRequest } : rawDetail;
        await loadModules();
        if (destroyed || serial !== request) return;
        const json = JSON.stringify(detail);
        if (current && current.json === json && current.root.parentNode === container) {
          updateNow(detail);
          updateFacts(detail, current.timeline);
          return;
        }
        const timeline = window.snodoPlan.timeline.build(detail);
        const layout = window.snodoPlan.layout.build(detail);
        if (!current || current.root.parentNode !== container) {
          clear();
          const root = element("section", undefined, "plan-view");
          const heading = header(detail);
          const sceneHost = element("div", undefined, "plan-scene");
          const nowHost = element("div", undefined, "plan-now-host");
          const legendHost = element("div");
          const controlsHost = element("div", undefined, "plan-controls");
          root.append(heading, sceneHost, nowHost, legendHost, controlsHost);
          let factsHost;
          if (window.snodoPlan.facts && typeof window.snodoPlan.facts.create === "function") {
            factsHost = element("div", undefined, "plan-facts-host");
            root.append(factsHost);
          }
          container.replaceChildren(root);
          const state = { json, root, heading, sceneHost, duration: timeline.duration,
            modal: window.snodoPlan.modal.create(), stageRequest: 0 };
          state.scene = window.snodoPlan.render.create(sceneHost, layout, timeline, {
            onSelectPlan,
            ...(dataSource.stage ? { onSelectStage: (stage) => selectStage(state, dataSource.stage, stage) } : {}),
          });
          state.factsHost = factsHost;
          if (factsHost && window.snodoPlan.facts && typeof window.snodoPlan.facts.create === "function") {
            state.facts = window.snodoPlan.facts.create(factsHost);
          }
          state.now = window.snodoPlan.now && window.snodoPlan.now.create(nowHost);
          state.legend = window.snodoPlan.legend.create(legendHost);
          state.controls = window.snodoPlan.controls.create(controlsHost, {
            duration: timeline.duration, autoplay, onTime: (time) => state.scene.draw(time),
          });
          current = state;
          if (state.now) document.addEventListener("visibilitychange", syncTimer);
        } else {
          const state = current;
          const nextHeader = header(detail);
          state.heading.replaceWith(nextHeader);
          state.heading = nextHeader;
          const view = state.scene.getView();
          const follow = timeline.live && timeline.live.running && state.controls.getTime() >= state.duration;
          state.scene.destroy();
          state.scene = window.snodoPlan.render.create(state.sceneHost, layout, timeline, {
            view, onSelectPlan,
            ...(dataSource.stage ? { onSelectStage: (stage) => selectStage(state, dataSource.stage, stage) } : {}),
          });
          state.controls.setDuration(timeline.duration);
          if (follow) state.controls.setTime(timeline.duration);
          state.scene.draw(state.controls.getTime());
          state.duration = timeline.duration;
          state.json = json;
        }
        current.timeline = timeline;
        positionFacts(current, layout);
        updateNow(detail);
        updateFacts(detail, timeline);
      } catch (error) {
        if (destroyed || serial !== request) return;
        if (error.message !== "not found") {
          try { console.error("plan refresh failed:", error); } catch (_) {}
        }
        clear();
        container.replaceChildren(element("p", error.message === "not found" ? "This plan was not found." : "The plan graph could not be loaded.", "view-message"));
      }
    }

    function destroy() {
      if (destroyed) return;
      destroyed = true;
      request++;
      const root = current && current.root;
      clear();
      if (root && root.parentNode === container) root.remove();
    }
    return { refresh, destroy };
  };

  window.snodoViews.plan = function plan(container) {
    const params = new URLSearchParams(location.hash.split("?")[1] || "");
    const project = params.get("project");
    const plan = params.get("plan");
    const autoplay = params.get("autoplay") === "1";
    const key = new URLSearchParams({ project, plan }).toString();
    bindProjectChoice();
    if (!project || !plan) {
      if (viewMount) viewMount.handle.destroy();
      viewMount = null;
      const message = element("p", "Select a project and plan. ", "view-message");
      const link = element("a", "Back to Plans");
      link.href = "#/plans";
      message.append(link);
      container.replaceChildren(message);
      return;
    }
    const choice = projectChoice();
    if (choice && typeof choice.choose === "function" && chosenProject(choice) !== project) {
      if (leavingGraphKey === key && isPlanAddress()) {
        location.hash = "#/plans";
        return;
      }
      try {
        choice.choose(project);
      } catch (_) {
        // Keep reading the project from the address when the choice cannot change.
      }
    }
    if (!viewMount || viewMount.container !== container || viewMount.key !== key) {
      if (viewMount) viewMount.handle.destroy();
      viewMount = { container, key, handle: window.snodoPlan.mount(container, { project, plan, withLinks: true, autoplay }) };
    }
    return viewMount.handle.refresh();
  };
  bindProjectChoice();
})();
