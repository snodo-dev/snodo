(() => {
  const renderers = [];
  const subscribers = new Set();
  const state = {
    original: null,
    validators: [],
    scalars: {},
    openValidator: null,
    data: null,
    project: "",
    projects: [],
    loaded: false,
    container: null,
    proposal: null,
    proposalTimestamp: null,
    proposalReviewed: null,
  };

  let proposalSection = null;
  let backupsOpen = false;
  let backupsLoaded = false;
  let backupsBusy = false;
  let backups = [];
  let backupsNotice = "";
  let boundProjectChoice = null;
  let revertingProject = false;
  let pendingProtocol = null;
  let pendingProtocolProject = "";

  function projectChoice() {
    try {
      const choice = window.snodoProject;
      if (choice && typeof choice === "object") return choice;
    } catch (_) {
      // The page still works when the project choice is unavailable.
    }
    return null;
  }

  function chosenProject() {
    const choice = projectChoice();
    if (!choice || typeof choice.chosen !== "function") return "";
    try {
      const value = choice.chosen();
      return typeof value === "string" ? value : "";
    } catch (_) {
      return "";
    }
  }

  function allProjectsChosen() {
    const choice = projectChoice();
    if (!choice || typeof choice.isAll !== "function") return false;
    try {
      return Boolean(choice.isAll());
    } catch (_) {
      return false;
    }
  }

  function resetProjectState(project) {
    state.project = project;
    state.loaded = false;
    state.data = null;
    state.original = null;
    state.validators = [];
    state.scalars = {};
    state.openValidator = null;
    state.proposal = null;
    state.proposalTimestamp = null;
    state.proposalReviewed = null;
    resetBackups();
  }

  function hasUnsavedChanges() {
    return Boolean(state.original) && changes().length > 0;
  }

  function handleProjectChange(next) {
    if (revertingProject) return;
    const value = typeof next === "string" ? next : "";
    const allChosen = value === "" && allProjectsChosen();
    if (!allChosen && !value) return;
    if (value === state.project) return;
    const choice = projectChoice();
    if (hasUnsavedChanges()) {
      let leave = false;
      const target = value || "All projects";
      try {
        leave = typeof window.confirm === "function"
          ? window.confirm(`This protocol has unsaved changes. Leave them and switch to ${target}?`)
          : false;
      } catch (_) {
        leave = false;
      }
      if (!leave) {
        revertingProject = true;
        try {
          if (choice && typeof choice.choose === "function") choice.choose(state.project);
        } catch (_) {
          // Keep the project and its changes when the choice cannot be put back.
        } finally {
          revertingProject = false;
        }
        return;
      }
    }
    resetProjectState(value);
    if (state.container) renderView(state.container, value);
  }

  function bindProjectChoice() {
    const choice = projectChoice();
    if (!choice || typeof choice.onChange !== "function" || choice === boundProjectChoice) return;
    boundProjectChoice = choice;
    try {
      choice.onChange(handleProjectChange);
    } catch (_) {
      // A missing listener does not stop the protocol page.
    }
  }

  const clone = (value) => JSON.parse(JSON.stringify(value));
  const equal = (left, right) => JSON.stringify(left) === JSON.stringify(right);
  const INT_FIELDS = new Set(["max_retries", "branch_ttl_days", "max_recovery_depth", "max_total_fix_attempts", "parallel_runs"]);
  const STRING_FIELDS = new Set(["branch_prefix", "base_branch"]);

  function scalarValue(field, value) {
    if (STRING_FIELDS.has(field) && value === "") return null;
    if (INT_FIELDS.has(field) && typeof value === "string" && value.trim() !== "") {
      const number = Number(value);
      if (Number.isFinite(number)) return number;
    }
    return value;
  }

  function originalScalar(section, field) {
    const execution = state.original.execution || {};
    if (section === "execution") return execution[field];
    if (section === "queue") return field in execution ? execution[field] : (state.original.queue || {})[field];
    return undefined;
  }

  function scalarChanges() {
    const edits = [];
    for (const [key, raw] of Object.entries(state.scalars)) {
      const dot = key.indexOf(".");
      if (dot < 0) continue;
      const section = key.slice(0, dot);
      const field = key.slice(dot + 1);
      const value = scalarValue(field, raw);
      const before = originalScalar(section, field);
      if (value === before || (value == null && before == null)) continue;
      edits.push({ section, field, value });
    }
    return edits;
  }

  function setScalar(key, value) {
    state.scalars[key] = value;
    notify();
  }

  function clearScalars() {
    state.scalars = {};
    notify();
  }

  function changes() {
    if (!state.original) return [];
    const originalById = new Map((state.original.validators || []).map((row) => [row.id, row]));
    const edits = [];
    for (const row of state.validators) {
      const before = originalById.get(row.id);
      if (!before) continue;
      for (const [key, field] of [["type", "type"], ["phase", "phase"], ["severity_cap", "severity_cap"], ["tools", "tools"], ["criteria", "criteria"]]) {
        if (!equal(row[key], before[key])) edits.push({ validator_id: row.id, [field]: clone(row[key]) });
      }
    }
    edits.push(...scalarChanges());
    return edits;
  }

  function isChanged(id) {
    return changes().some((edit) => edit.validator_id === id);
  }

  function notify() {
    if (!state.proposal && proposalSection) {
      if (typeof proposalSection.remove === "function") proposalSection.remove();
      proposalSection = null;
    }
    subscribers.forEach((callback) => callback(state));
    renderers.forEach((render) => render(state));
  }

  function applyProposalEdits(edits) {
    for (const edit of Array.isArray(edits) ? edits : []) {
      if (!edit || typeof edit !== "object") continue;
      if (typeof edit.section === "string" && typeof edit.field === "string") {
        state.scalars[`${edit.section}.${edit.field}`] = clone(edit.value ?? null);
        continue;
      }
      if (typeof edit.validator_id === "string") {
        const validator = (state.validators || []).find((row) => row.id === edit.validator_id);
        if (!validator) continue;
        for (const field of ["type", "phase", "severity_cap", "tools", "criteria"]) {
          if (Object.prototype.hasOwnProperty.call(edit, field)) validator[field] = clone(edit[field]);
        }
        continue;
      }
      if (typeof edit.mode_id === "string" && state.data) {
        const mode = (state.data.modes || []).find((row) => (row.id || row.mode_id) === edit.mode_id);
        if (!mode) continue;
        mode.validators = Array.isArray(mode.validators) ? mode.validators : [];
        if (Object.prototype.hasOwnProperty.call(edit, "add_validator")) {
          const id = String(edit.add_validator);
          if (!mode.validators.includes(id)) mode.validators.push(id);
        } else if (Object.prototype.hasOwnProperty.call(edit, "remove_validator")) {
          const id = String(edit.remove_validator);
          mode.validators = mode.validators.filter((item) => item !== id);
        }
      }
    }
  }

  function startProposalReview(proposal) {
    if (!proposal || proposal.stale) return undefined;
    applyProposalEdits(proposal.edits);
    state.proposalTimestamp = typeof proposal.timestamp === "string" ? proposal.timestamp : null;
    state.proposalReviewed = {
      edits: clone(Array.isArray(proposal.edits) ? proposal.edits : []),
      changes: clone(changes()),
    };
    notify();
    const start = window.snodoProtocol && window.snodoProtocol.reviewProposal;
    return typeof start === "function" ? start() : undefined;
  }

  function subscribe(callback) {
    subscribers.add(callback);
    return () => subscribers.delete(callback);
  }

  function registerRenderer(render) {
    renderers.push(render);
    if (state.container) render(state);
  }

  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function errorCard(container, message) {
    const card = el("p", message, "view-message");
    container.replaceChildren(card);
  }

  function formatBackupTime(value) {
    const date = new Date(value);
    if (!value || Number.isNaN(date.getTime())) return "time unknown";
    return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium" }).format(date);
  }

  function formatBackupSize(value) {
    const size = Number(value);
    if (!Number.isFinite(size) || size < 0) return "size unknown";
    if (size < 1024) return `${size} B`;
    if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
    return `${(size / (1024 * 1024)).toFixed(1)} MB`;
  }

  function resetBackups() {
    backupsOpen = false;
    backupsLoaded = false;
    backupsBusy = false;
    backups = [];
    backupsNotice = "";
  }

  function renderBackups(container) {
    if (!state.container || !state.data) return;
    const existing = container.querySelector?.(".backups-section");
    if (!backupsOpen) { if (existing) existing.remove(); return; }
    const section = el("section", undefined, "sec backups-section");
    const head = el("div", undefined, "sec-h");
    const title = el("div");
    title.append(el("div", "Backups", "eyebrow"), el("div", "Saved copies of .snodo/protocol.yml, newest first. Restoring saves the current file as a backup first.", "sub"));
    head.append(title);
    const card = el("div", undefined, "card");
    if (backupsBusy && !backups.length) {
      card.append(el("div", "Reading backups…", "empty"));
    } else if (!backups.length) {
      card.append(el("div", backupsLoaded ? "No backups yet. Saving the protocol makes one." : "No backups to show.", "empty"));
    } else {
      const list = el("ul", undefined, "rules");
      const sorted = [...backups].sort((left, right) => {
        const leftTime = new Date(left.modified).getTime() || 0;
        const rightTime = new Date(right.modified).getTime() || 0;
        return rightTime - leftTime;
      });
      for (const item of sorted) {
        const row = el("li");
        row.append(el("code", item.name));
        row.append(el("span", formatBackupTime(item.modified), "dim"));
        row.append(el("span", formatBackupSize(item.size), "dim"));
        const restore = el("button", "Restore", "btn");
        restore.type = "button";
        restore.disabled = backupsBusy;
        restore.addEventListener("click", () => restoreBackup(item));
        row.append(restore);
        list.append(row);
      }
      card.append(list);
    }
    section.append(head, card);
    if (backupsNotice) section.append(el("p", backupsNotice, "view-message"));
    if (existing) existing.replaceWith(section); else container.append(section);
  }

  async function loadBackups() {
    backupsBusy = true;
    backupsNotice = "";
    render();
    try {
      const query = state.project ? `?project=${encodeURIComponent(state.project)}` : "";
      const response = await fetch(`/api/protocol/backups${query}`);
      const data = await response.json();
      const error = data && data.error;
      if (!response.ok || error) throw new Error(error || "Backups could not be read.");
      backups = Array.isArray(data) ? data : [];
      backupsLoaded = true;
    } catch (error) {
      backups = [];
      backupsLoaded = false;
      backupsNotice = error.message || "Backups could not be read.";
    }
    backupsBusy = false;
    render();
  }

  function toggleBackups() {
    backupsOpen = !backupsOpen;
    backupsNotice = "";
    if (!backupsOpen) { render(); return; }
    backups = [];
    backupsLoaded = false;
    return loadBackups();
  }

  async function restoreBackup(item) {
    const confirmed = window.confirm(`Restore ${item.name}? The current file is saved as a backup first; committing and pushing stay with you.`);
    if (!confirmed) return;
    backupsBusy = true;
    backupsNotice = "";
    render();
    try {
      const response = await fetch("/api/protocol/restore", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ project: state.project, name: item.name, etag: state.data.etag, page_token: state.data.page_token }) });
      const result = await response.json();
      const error = result && result.error;
      if (!response.ok || error) throw new Error(error || "That backup could not be restored.");
      state.data = result;
      state.original = clone(result);
      state.validators = clone(result.validators || []);
      state.scalars = {};
      state.openValidator = null;
      state.loaded = true;
      backupsNotice = result.backup ? `Restored ${item.name}. The previous file was saved as ${result.backup}.` : `Restored ${item.name}. Commit and push when ready.`;
    } catch (error) {
      backupsNotice = error.message || "That backup could not be restored.";
    }
    backupsBusy = false;
    render();
  }

  async function fetchProposal() {
    const project = state.project;
    state.proposal = null;
    try {
      const query = project ? `?project=${encodeURIComponent(project)}` : "";
      const response = await fetch(`/api/protocol/proposal${query}`);
      const data = await response.json();
      if (state.project !== project) return;
      if (!response.ok || !data || typeof data !== "object" || Array.isArray(data) || !("justification" in data)) return;
      state.proposal = data;
    } catch (error) {
      if (state.project === project) state.proposal = null;
    }
  }

  async function fetchProtocol() {
    const project = state.project;
    if (pendingProtocol && pendingProtocolProject === project) return pendingProtocol;
    const query = project ? `?project=${encodeURIComponent(project)}` : "";
    const task = (async () => {
      const response = await fetch(`/api/protocol${query}`);
      const data = await response.json();
      if (!response.ok || data.error) throw new Error(data.error || "Protocol file could not be read.");
      if (state.project !== project) return;
      state.data = data;
      state.original = clone(data);
      state.validators = clone(data.validators || []);
      state.scalars = {};
      state.openValidator = null;
      state.proposalTimestamp = null;
      state.proposalReviewed = null;
      state.loaded = true;
      await fetchProposal();
      if (state.project !== project) return;
      notify();
    })();
    pendingProtocol = task;
    pendingProtocolProject = project;
    const clear = () => {
      if (pendingProtocol === task) {
        pendingProtocol = null;
        pendingProtocolProject = "";
      }
    };
    task.then(clear, clear);
    return task;
  }

  function renderHead(container) {
    const data = state.data;
    const head = el("div", undefined, "head");
    const title = el("div");
    title.append(el("div", `${data.protocol.name} · v${data.protocol.version}`, "eyebrow"), el("div", "Protocol", "eyebrow"));
    const live = el("div", undefined, "live");
    const read = el("span");
    read.append(el("span", undefined, "dot"), document.createTextNode("Reads .snodo/protocol.yml"));
    live.append(read);
    live.append(el("span", "schema valid", "pill pass"));
    const reload = el("button", "Reload from disk", "btn");
    reload.type = "button";
    reload.addEventListener("click", () => { state.loaded = false; renderView(container); });
    live.append(reload);
    const backupsButton = el("button", "Backups", "btn");
    backupsButton.type = "button";
    backupsButton.setAttribute("aria-expanded", String(backupsOpen));
    backupsButton.addEventListener("click", toggleBackups);
    live.append(backupsButton);
    head.append(title, live);
    container.replaceChildren(head);
  }

  function renderProposal(container) {
    const proposal = state.proposal;
    const found = container.querySelector ? container.querySelector(".proposal-section") : null;
    const existing = found && typeof found.className === "string" && found.className.split(" ").includes("proposal-section") ? found : null;
    if (!proposal) {
      if (existing && typeof existing.remove === "function") existing.remove();
      if (proposalSection && proposalSection !== existing && typeof proposalSection.remove === "function") proposalSection.remove();
      proposalSection = null;
      return;
    }
    const section = el("section", undefined, "sec proposal-section");
    const head = el("div", undefined, "sec-h");
    const title = el("div");
    title.append(
      el("div", "Pending proposal", "eyebrow"),
      el("div", "An agent suggested this change to .snodo/protocol.yml. Review the diff before saving; nothing changes until you save.", "sub"),
    );
    head.append(title);
    const card = el("div", undefined, "card proposal-banner");
    const top = el("div", undefined, "grp");
    top.append(
      el("h3", "Suggested protocol change"),
      el("span", proposal.stale ? "stale" : "awaiting review", proposal.stale ? "pill abs" : "pill aut"),
    );
    const body = el("div", undefined, "grp");
    const copy = el("div");
    copy.append(el("div", proposal.justification == null ? "" : String(proposal.justification), "dim justification"));
    const refs = Array.isArray(proposal.evidence_refs) ? proposal.evidence_refs.map((ref) => String(ref)) : [];
    copy.append(el("div", refs.length ? `Evidence: ${refs.join(", ")}` : "Evidence: none", "dim"));
    const proposer = proposal.proposed_by == null ? "unknown" : String(proposal.proposed_by);
    const time = proposal.timestamp == null ? "time unknown" : String(proposal.timestamp);
    copy.append(el("div", `Proposed by ${proposer} · ${time}`, "dim"));
    if (proposal.stale) {
      copy.append(el("div", "This proposal is stale: .snodo/protocol.yml changed since it was proposed. Nothing was applied; ask for a fresh proposal.", "dim"));
    }
    body.append(copy);
    if (!proposal.stale) {
      const review = el("button", "Review", "btn");
      review.type = "button";
      review.addEventListener("click", () => startProposalReview(proposal));
      body.append(review);
    }
    card.append(top, body);
    section.append(head, card);
    if (existing) existing.replaceWith(section); else container.append(section);
    proposalSection = section;
  }

  function render() {
    if (!state.container || !state.data) return;
    renderHead(state.container);
    renderProposal(state.container);
    renderBackups(state.container);
    renderers.forEach((renderer) => renderer(state));
  }

  function projectValue(project, list) {
    const name = typeof project.name === "string" ? project.name : "";
    const path = typeof project.path === "string" ? project.path : "";
    if (!name) return path;
    const duplicate = list.some((other) => other !== project && other && other.name === name);
    return duplicate ? path : name;
  }

  function projectLabel(project, list) {
    if (!project || typeof project !== "object") return "";
    const name = typeof project.name === "string" ? project.name : "";
    const path = typeof project.path === "string" ? project.path : "";
    const duplicate = list.some((other) => other !== project && other && other.name === name);
    if (!duplicate) return name || path;
    const parts = path.split(/[\\/]+/).filter(Boolean);
    const parent = parts.length > 1 ? parts[parts.length - 2] : "";
    const folder = parts.length ? parts[parts.length - 1] : name;
    if (parent) return `${parent}/${folder || name}`;
    return path || name;
  }

  async function loadProjects() {
    if (state.projects.length) return state.projects;
    const choice = projectChoice();
    if (choice && typeof choice.load === "function") {
      try {
        const loaded = await choice.load();
        const list = Array.isArray(loaded) ? loaded : (loaded && Array.isArray(loaded.projects) ? loaded.projects : []);
        if (list.length) {
          state.projects = list;
          return state.projects;
        }
      } catch (_) {
        // Fall back to the projects endpoint when the choice cannot load them.
      }
    }
    const response = await fetch("/api/projects");
    if (!response.ok) {
      state.projects = [];
      return state.projects;
    }
    const data = await response.json();
    state.projects = Array.isArray(data) ? data : (data.projects || []);
    return state.projects;
  }

  function renderAllProjects(container) {
    const list = Array.isArray(state.projects) ? state.projects : [];
    const fragment = document.createDocumentFragment();
    fragment.append(el("p", "Choose a project to see its protocol.", "view-message protocol-choose"));
    const buttons = el("div", undefined, "protocol-projects");
    for (const project of list) {
      if (!project || typeof project !== "object") continue;
      const value = projectValue(project, list);
      if (!value) continue;
      const label = projectLabel(project, list) || value;
      const button = el("button", label, "btn");
      button.type = "button";
      button.addEventListener("click", () => {
        const choice = projectChoice();
        if (!choice || typeof choice.choose !== "function") return;
        try {
          choice.choose(value);
        } catch (_) {
          // Keep the message when the choice cannot change.
        }
      });
      buttons.append(button);
    }
    fragment.append(buttons);
    container.replaceChildren(fragment);
  }

  async function renderView(container, preferredProject) {
    state.container = container;
    bindProjectChoice();
    try {
      if (allProjectsChosen() && !preferredProject) {
        resetProjectState("");
        await loadProjects();
        if (allProjectsChosen()) {
          renderAllProjects(container);
          return;
        }
      }
      const chosen = chosenProject();
      if (!state.projects.length && !chosen && !preferredProject) {
        const projectsResponse = await fetch("/api/projects");
        if (projectsResponse.ok) {
          const projectData = await projectsResponse.json();
          state.projects = Array.isArray(projectData) ? projectData : (projectData.projects || []);
          if (state.projects.length) state.project = state.project || state.projects[0].name;
        }
      }
      const nextProject = preferredProject || chosen || state.project || (state.projects[0] && state.projects[0].name) || "";
      if (nextProject !== state.project) resetProjectState(nextProject);
      if (!state.loaded) await fetchProtocol();
      render();
    } catch (error) {
      errorCard(container, error.message);
    }
  }

  bindProjectChoice();
  window.snodoProtocol = { state, changes, isChanged, subscribe, notify, registerRenderer, renderHead, setScalar, clearScalars, applyProposalEdits };
  window.snodoViews = window.snodoViews || {};
  window.snodoViews.protocol = renderView;
})();
