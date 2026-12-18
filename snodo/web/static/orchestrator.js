(() => {
  window.snodoViews = window.snodoViews || {};

  let projects = null;
  let selectedProject = "";
  let containerForView = null;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function request(url) {
    return fetch(url);
  }

  function textOf(value) {
    if (value === null || value === undefined) return "n/a";
    if (Array.isArray(value)) {
      return value.length ? value.map((item) => String(item)).join(", ") : "n/a";
    }
    return String(value);
  }

  function formatCommands(commands) {
    if (Array.isArray(commands)) {
      return commands.length ? commands.map((item) => String(item)).join(" ") : "";
    }
    return textOf(commands);
  }

  function section(heading) {
    const block = element("section", undefined, "orchestrator-section");
    block.append(element("h2", heading));
    return block;
  }

  function renderRows(values) {
    const list = element("dl", undefined, "orchestrator-list");
    let rows = 0;
    if (values && typeof values === "object") {
      for (const [key, value] of Object.entries(values)) {
        list.append(
          element("dt", key, "orchestrator-key"),
          element("dd", textOf(value), "orchestrator-value")
        );
        rows += 1;
      }
    }
    return rows ? list : null;
  }

  function renderProjectSelect(fragment) {
    const names = Array.isArray(projects)
      ? projects.map((project) => (typeof project === "string" ? project : project && project.name)).filter(Boolean)
      : [];
    if (names.length <= 1) return;
    const label = element("label", "Project ", "orchestrator-project");
    const select = element("select", undefined, "orchestrator-select");
    if (typeof select.setAttribute === "function") select.setAttribute("aria-label", "Project");
    for (const name of names) {
      const option = element("option", name);
      option.value = name;
      option.selected = name === selectedProject;
      select.append(option);
    }
    if (typeof select.addEventListener === "function") {
      select.addEventListener("change", () => {
        selectedProject = select.value;
        if (containerForView) window.snodoViews.orchestrator(containerForView);
      });
    }
    label.append(select);
    fragment.append(label);
  }

  function render(data) {
    const fragment = document.createDocumentFragment();
    if (!data || typeof data !== "object" || (typeof data.error === "string" && data.error)) {
      const reason = data && typeof data.error === "string" && data.error
        ? data.error
        : "The orchestrator view could not be reached.";
      fragment.append(element("p", reason, "view-message"));
      return fragment;
    }

    renderProjectSelect(fragment);

    if (typeof data.label === "string" && data.label) {
      fragment.append(element("p", data.label, "orchestrator-label"));
    }

    const mode = data.mode && typeof data.mode === "object" ? data.mode : {};
    const modeBlock = section("Mode");
    modeBlock.append(element("p", textOf(mode.id), "orchestrator-mode"));
    if (!mode.found) {
      modeBlock.append(
        element("p", "This mode was not found in the protocol.", "orchestrator-message")
      );
    }
    fragment.append(modeBlock);

    const tools = Array.isArray(data.tools) ? data.tools : [];
    const toolsBlock = section("Tools");
    if (tools.length === 0) {
      toolsBlock.append(element("p", "No tools are listed for this mode.", "orchestrator-message"));
    } else {
      const table = element("table", undefined, "orchestrator-table");
      const thead = element("thead");
      const heading = element("tr");
      for (const title of ["Name", "Origin", "Note"]) {
        heading.append(element("th", title));
      }
      thead.append(heading);
      table.append(thead);
      const tbody = element("tbody");
      for (const tool of tools) {
        const row = element("tr");
        row.append(element("td", textOf(tool && tool.name), "orchestrator-tool-name"));
        row.append(element("td", textOf(tool && tool.origin), "orchestrator-tool-origin"));
        row.append(element("td", tool && tool.note ? String(tool.note) : "", "orchestrator-tool-note"));
        tbody.append(row);
      }
      table.append(tbody);
      toolsBlock.append(table);
    }
    fragment.append(toolsBlock);

    const launch = data.launch && typeof data.launch === "object" ? data.launch : null;
    const launchBlock = section("Launch");
    if (!launch) {
      launchBlock.append(element("p", "No launch contract is available.", "orchestrator-message"));
    } else {
      if (typeof launch.scope === "string" && launch.scope) {
        launchBlock.append(element("p", launch.scope, "orchestrator-scope"));
      }
      if (launch.program !== undefined && launch.program !== null) {
        const programRows = renderRows({ Program: launch.program });
        if (programRows) {
          programRows.className = "orchestrator-list orchestrator-program";
          launchBlock.append(programRows);
        }
      }

      const commands = launch.commands && typeof launch.commands === "object" ? launch.commands : {};
      const commandsBlock = element("div", undefined, "orchestrator-commands");
      commandsBlock.append(element("h3", "Commands"));
      const versions = Object.keys(commands);
      if (versions.length === 0) {
        commandsBlock.append(element("p", "No commands are listed.", "orchestrator-message"));
      }
      for (const version of versions) {
        const block = element("div", undefined, "orchestrator-command-block");
        block.append(
          element("span", `Version ${version}`, "orchestrator-version"),
          element("pre", formatCommands(commands[version]), "orchestrator-command")
        );
        commandsBlock.append(block);
      }
      launchBlock.append(commandsBlock);

      const confinementBlock = element("div", undefined, "orchestrator-confinement");
      confinementBlock.append(element("h3", "Confinement"));
      const confinementRows = renderRows(launch.confinement);
      if (confinementRows) confinementBlock.append(confinementRows);
      else confinementBlock.append(element("p", "No confinement is listed.", "orchestrator-message"));
      launchBlock.append(confinementBlock);

      const environmentBlock = element("div", undefined, "orchestrator-environment");
      environmentBlock.append(element("h3", "Environment variables"));
      const environment = Array.isArray(launch.environment_variables) ? launch.environment_variables : [];
      if (environment.length === 0) {
        environmentBlock.append(element("p", "No environment variables are listed.", "orchestrator-message"));
      } else {
        const list = element("ul", undefined, "orchestrator-env-list");
        for (const name of environment) {
          list.append(element("li", textOf(name)));
        }
        environmentBlock.append(list);
      }
      launchBlock.append(environmentBlock);

      const notesBlock = element("div", undefined, "orchestrator-notes");
      notesBlock.append(element("h3", "Notes"));
      const notes = Array.isArray(launch.notes) ? launch.notes : [];
      if (notes.length === 0) {
        notesBlock.append(element("p", "No notes are listed.", "orchestrator-message"));
      } else {
        const list = element("ul", undefined, "orchestrator-note-list");
        for (const note of notes) {
          list.append(element("li", textOf(note)));
        }
        notesBlock.append(list);
      }
      launchBlock.append(notesBlock);
    }
    fragment.append(launchBlock);

    return fragment;
  }

  async function loadProjects() {
    if (projects !== null) return projects;
    try {
      const response = await request("/api/projects");
      if (!response.ok) {
        projects = [];
        return projects;
      }
      const data = await response.json();
      projects = Array.isArray(data) ? data : (data && Array.isArray(data.projects) ? data.projects : []);
      if (projects.length && !selectedProject) {
        const first = projects[0];
        selectedProject = typeof first === "string" ? first : (first && first.name) || "";
      }
    } catch (_) {
      projects = [];
    }
    return projects;
  }

  window.snodoViews.orchestrator = async function orchestrator(container) {
    containerForView = container;
    try {
      await loadProjects();
      const query = selectedProject ? `?project=${encodeURIComponent(selectedProject)}` : "";
      const response = await request(`/api/orchestrator${query}`);
      let data = null;
      try {
        data = await response.json();
      } catch (_) {
        data = null;
      }
      if (data && typeof data === "object" && typeof data.error === "string" && data.error) {
        container.replaceChildren(render(data));
        return;
      }
      if (!response.ok) throw new Error("Request failed");
      container.replaceChildren(render(data));
    } catch (_) {
      container.replaceChildren(
        element("p", "The orchestrator view could not be reached.", "view-message")
      );
    }
  };
})();
