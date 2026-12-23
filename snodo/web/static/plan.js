(() => {
  "use strict";
  window.snodoViews = window.snodoViews || {};
  let modulesReady;
  window.snodoPlan = window.snodoPlan || {};
  let viewMount;

  function loadModules() {
    if (!modulesReady) {
      const files = ["plan-d3", "plan-timeline", "plan-layout", "plan-modal", "plan-duration", "plan-strip", "plan-render", "plan-legend", "plan-controls", "plan-now"];
      modulesReady = files.reduce((ready, name) => ready.then(() => new Promise((resolve, reject) => {
        const script = document.createElement("script");
        script.src = `/static/${name}.js`;
        script.onload = resolve;
        script.onerror = () => { script.remove(); reject(new Error("Script failed")); };
        document.head.append(script);
      })), Promise.resolve());
    }
    return modulesReady;
  }

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  async function selectStage(state, project, plan, stage) {
    const serial = ++state.stageRequest;
    const title = `${stage.kind.charAt(0).toUpperCase()}${stage.kind.slice(1)} ${stage.ref || stage.agent || ""}`.trim();
    state.modal.open(title);
    const query = new URLSearchParams({ project, plan, kind: stage.kind, ref: stage.ref || "" });
    if (stage.agent) query.set("agent", stage.agent);
    try {
      const response = await fetch(`/api/plan/stage?${query}`);
      if (!response.ok) throw new Error("Request failed");
      const detail = await response.json();
      if (detail.error) throw new Error("Request failed");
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
    if (!siblings.intent_known) {
      node.append(element("p", "This plan has no recorded intent.", "plan-intent-note"));
    } else if (Array.isArray(siblings.siblings) && siblings.siblings.length) {
      node.append(element("p", `This intent has ${siblings.siblings.length} other plans`, "plan-intent-note"));
    }
    return node;
  }

  async function loadLinks(query) {
    try {
      const fetchLinks = fetch;
      const response = await fetchLinks(`/api/plan/links?${query}`);
      if (!response.ok) return undefined;
      const links = await response.json();
      if (!links || links.error || !Array.isArray(links.upstream) || !Array.isArray(links.downstream)) return undefined;
      return links;
    } catch (_) {
      return undefined;
    }
  }

  window.snodoPlan.mount = function mount(container, { project, plan: name, onSelectPlan, withLinks = false, autoplay = false } = {}) {
    let current;
    let request = 0;
    let destroyed = false;
    let timer;
    let running = false;
    const query = new URLSearchParams({ project, plan: name });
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
      current.now.update(detail);
      running = Object.values(detail.tasks || {}).some((task) => task && ["in_progress", "running"].includes(task.status));
      syncTimer();
    }

    function clear() {
      if (!current) return;
      running = false;
      syncTimer();
      if (current.now) {
        document.removeEventListener("visibilitychange", syncTimer);
        current.now.destroy();
      }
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
        const linksRequest = withLinks ? loadLinks(query) : undefined;
        const response = await fetch(`/api/plan?${query}`);
        if (!response.ok) {
          if (response.status === 404) throw new Error("not found");
          throw new Error("Request failed");
        }
        const rawDetail = await response.json();
        const detail = withLinks ? { ...rawDetail, links: await linksRequest } : rawDetail;
        await loadModules();
        if (destroyed || serial !== request) return;
        const json = JSON.stringify(detail);
        if (current && current.json === json && current.root.parentNode === container) {
          updateNow(detail);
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
          container.replaceChildren(root);
          const state = { json, root, heading, sceneHost, duration: timeline.duration,
            modal: window.snodoPlan.modal.create(), stageRequest: 0 };
          state.scene = window.snodoPlan.render.create(sceneHost, layout, timeline, {
            onSelectPlan,
            onSelectStage: (stage) => selectStage(state, project, name, stage),
          });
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
            onSelectStage: (stage) => selectStage(state, project, name, stage),
          });
          state.controls.setDuration(timeline.duration);
          if (follow) state.controls.setTime(timeline.duration);
          state.scene.draw(state.controls.getTime());
          state.duration = timeline.duration;
          state.json = json;
        }
        updateNow(detail);
      } catch (error) {
        if (destroyed || serial !== request) return;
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
    if (!viewMount || viewMount.container !== container || viewMount.key !== key) {
      if (viewMount) viewMount.handle.destroy();
      viewMount = { container, key, handle: window.snodoPlan.mount(container, { project, plan, withLinks: true, autoplay }) };
    }
    return viewMount.handle.refresh();
  };
})();
