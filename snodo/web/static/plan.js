(() => {
  "use strict";
  window.snodoViews = window.snodoViews || {};
  let modulesReady;
  let current;
  let request = 0;

  function loadModules() {
    if (!modulesReady) {
      const files = ["plan-d3", "plan-timeline", "plan-layout", "plan-modal", "plan-render", "plan-legend", "plan-controls"];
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

  function clear() {
    if (current) {
      current.stageRequest++;
      current.modal.close();
      current.controls.destroy();
      current.legend.destroy();
      current.scene.destroy();
      current = null;
    }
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
    title.append(element("span", labels[detail.delivery] || detail.delivery || "no branch on record", "plan-delivery"));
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

  window.snodoViews.plan = async function plan(container) {
    const hash = location.hash;
    const params = new URLSearchParams(hash.split("?")[1] || "");
    const project = params.get("project");
    const name = params.get("plan");
    const serial = ++request;
    if (!project || !name) {
      clear();
      const message = element("p", "Select a project and plan. ", "view-message");
      const link = element("a", "Back to Plans");
      link.href = "#/plans";
      message.append(link);
      container.replaceChildren(message);
      return;
    }
    const query = new URLSearchParams({ project, plan: name });
    try {
      const linksRequest = loadLinks(query);
      const response = await fetch(`/api/plan?${query}`);
      if (!response.ok) {
        if (response.status === 404) throw new Error("not found");
        throw new Error("Request failed");
      }
      const rawDetail = await response.json();
      const detail = { ...rawDetail, links: await linksRequest };
      await loadModules();
      if (serial !== request || location.hash !== hash) return;
      const json = JSON.stringify(detail);
      if (current && current.container === container && current.key === query.toString() && current.json === json && current.root.parentNode === container) return;
      const onSelectPlan = (selected, selectedProject) => {
        location.hash = `/plan?${new URLSearchParams({ project: selectedProject || project, plan: selected })}`;
      };
      const timeline = window.snodoPlan.timeline.build(detail);
      const layout = window.snodoPlan.layout.build(detail);
      if (!current || current.container !== container || current.key !== query.toString() || current.root.parentNode !== container) {
        clear();
        const root = element("section", undefined, "plan-view");
        const heading = header(detail);
        const sceneHost = element("div", undefined, "plan-scene");
        const legendHost = element("div");
        const controlsHost = element("div", undefined, "plan-controls");
        root.append(heading, sceneHost, legendHost, controlsHost);
        container.replaceChildren(root);
        const state = { container, key: query.toString(), json, root, heading, sceneHost,
          modal: window.snodoPlan.modal.create(), stageRequest: 0 };
        state.scene = window.snodoPlan.render.create(sceneHost, layout, timeline, {
          onSelectPlan,
          onSelectStage: (stage) => selectStage(state, project, name, stage),
        });
        state.legend = window.snodoPlan.legend.create(legendHost);
        state.controls = window.snodoPlan.controls.create(controlsHost, {
          duration: timeline.duration, onTime: (time) => state.scene.draw(time),
        });
        current = state;
      } else {
        const nextHeader = header(detail);
        current.heading.replaceWith(nextHeader);
        current.heading = nextHeader;
        current.scene.destroy();
        current.scene = window.snodoPlan.render.create(current.sceneHost, layout, timeline, {
          onSelectPlan,
          onSelectStage: (stage) => selectStage(current, project, name, stage),
        });
        current.controls.setDuration(timeline.duration);
        current.scene.draw(current.controls.getTime());
        current.json = json;
      }
    } catch (_) {
      if (serial !== request || location.hash !== hash) return;
      clear();
      container.replaceChildren(element("p", _.message === "not found" ? "This plan was not found." : "The plan graph could not be loaded.", "view-message"));
    }
  };
})();
