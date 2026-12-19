(() => {
  window.snodoViews = window.snodoViews || {};

  const MODEL_SELECTION_FIELDS = [
    ["selector", "Selector"],
    ["objective", "Objective"],
    ["applied_to", "Applied to"],
    ["scorer", "Scorer"],
  ];
  const LIMIT_FIELDS = [
    { heading: "Coder limits", role: "coder", key: "max_tool_turns", label: "Max tool turns", path: "llm.coder.max_tool_turns", min: 1, max: 200 },
    { heading: "Coder limits", role: "coder", key: "timeout_seconds", label: "Timeout (seconds)", path: "llm.coder.timeout_seconds", min: 1 },
    { heading: "Coder limits", role: "coder", key: "silence_timeout_seconds", label: "Silence timeout (seconds)", path: "llm.coder.silence_timeout_seconds", min: 1 },
    { heading: "Validator limits", role: "validator", key: "max_tool_turns", label: "Max tool turns", path: "llm.validator.max_tool_turns", min: 1, max: 200 },
  ];
  const PREVIEW_ERROR = "Config preview failed.";
  const SAVE_ERROR = "Config file could not be saved.";
  const INVALID_MESSAGE = "Enter a whole number in the allowed range.";

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function button(label, className) {
    const node = element("button", label, className);
    node.type = "button";
    return node;
  }

  function textOf(value) {
    if (value === null || value === undefined) return "n/a";
    if (Array.isArray(value)) {
      return value.length ? value.map((item) => String(item)).join(", ") : "n/a";
    }
    return String(value);
  }

  function has(object, key) {
    return Boolean(object) && typeof object === "object" && Object.prototype.hasOwnProperty.call(object, key);
  }

  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function renderRows(values, fields) {
    const list = element("dl", undefined, "config-list");
    let rows = 0;
    for (const [key, label] of fields) {
      if (!has(values, key)) continue;
      list.append(element("dt", label, "config-label"), element("dd", textOf(values[key]), "config-value"));
      rows += 1;
    }
    return rows ? list : null;
  }

  function section(heading) {
    const block = element("section", undefined, "config-section");
    block.append(element("h2", heading));
    return block;
  }

  function fillSelection(block, selection) {
    block.replaceChildren(element("h2", "Model selection"));
    if (selection && typeof selection === "object" && selection.configured) {
      const rows = renderRows(selection, MODEL_SELECTION_FIELDS);
      if (rows) block.append(rows);
    } else {
      block.append(element("p", "Model selection is not configured.", "config-empty"));
    }
  }

  function fieldValue(data, field) {
    const llm = data && data.llm && typeof data.llm === "object" ? data.llm : null;
    const role = llm && llm[field.role];
    return role && typeof role === "object" && has(role, field.key) ? role[field.key] : undefined;
  }

  function currentRaw(state, field) {
    const loaded = String(fieldValue(state.original, field));
    return has(state.drafts, field.path) ? String(state.drafts[field.path]) : loaded;
  }

  function parseWhole(raw) {
    const text = String(raw === null || raw === undefined ? "" : raw).trim();
    if (!/^-?\d+$/.test(text)) return null;
    const value = Number(text);
    return Number.isSafeInteger(value) ? value : null;
  }

  function compute(state) {
    const items = [];
    const edits = [];
    let invalid = false;
    for (const entry of state.inputs) {
      const field = entry.field;
      const loaded = fieldValue(state.original, field);
      const raw = currentRaw(state, field);
      const parsed = parseWhole(raw);
      const valid = parsed !== null && parsed >= field.min && (field.max === undefined || parsed <= field.max);
      if (!valid) invalid = true;
      if (parsed !== null && parsed !== Number(loaded)) {
        edits.push({ path: field.path, value: parsed });
      }
      items.push({ input: entry.input, valid, dirty: raw !== String(loaded) });
    }
    return { items, invalid, edits };
  }

  function paintDiff(pre, diff) {
    pre.replaceChildren();
    const lines = String(diff === null || diff === undefined ? "" : diff).split("\n");
    for (let index = 0; index < lines.length; index += 1) {
      const line = lines[index];
      if (index === lines.length - 1 && line === "") continue;
      let kind = "context c";
      if (line.startsWith("+++") || line.startsWith("---")) kind = "context c";
      else if (line.startsWith("+")) kind = "added a";
      else if (line.startsWith("-")) kind = "removed d";
      pre.append(element("span", line, kind));
    }
  }

  function closeOverlay(state) {
    if (state.overlay) state.overlay.className = "diff";
  }

  function buildOverlay(state) {
    const overlay = element("div", undefined, "diff");
    const box = element("div", undefined, "box");
    const titleRow = element("div");
    const count = element("span", "0 changes", "pill aut");
    titleRow.append(element("h2", "Review changes"), count);
    const copy = element("p", "A diff of config.yml. Saving writes the file; credentials and other settings are never changed.", "dim");
    const pre = element("pre");
    const actions = element("div", undefined, "sp");
    const back = button("Back", "btn");
    const write = button("Write file", "btn pri");
    actions.append(back, write);
    box.append(titleRow, copy, pre, actions);
    overlay.append(box);
    back.addEventListener("click", () => closeOverlay(state));
    write.addEventListener("click", () => save(state));
    state.overlay = overlay;
    state.overlayParts = { pre, count, write };
  }

  function openOverlay(state, result) {
    if (!state.overlay) buildOverlay(state);
    const changes = Array.isArray(result.changes) ? result.changes.length : 0;
    state.overlayParts.count.textContent = `${changes} ${changes === 1 ? "change" : "changes"}`;
    paintDiff(state.overlayParts.pre, result.diff);
    state.overlayParts.write.disabled = result.valid === false;
    if (!state.overlayAttached) {
      state.container.append(state.overlay);
      state.overlayAttached = true;
    }
    state.overlay.className = "diff show";
  }

  function updateBar(state) {
    if (!state.bar) return;
    const result = compute(state);
    for (const item of result.items) {
      item.input.className = item.dirty ? "config-dirty" : "";
    }
    const parts = state.barParts;
    const changes = result.edits.length;
    parts.count.textContent = `${changes} ${changes === 1 ? "change" : "changes"}`;
    const paths = [...new Set(result.edits.map((edit) => edit.path))];
    let message = state.statusMessage;
    if (!message) {
      if (result.invalid) message = INVALID_MESSAGE;
      else if (changes) message = `Unsaved edits in ${paths.join(", ")}.`;
      else message = "No unsaved edits.";
    }
    parts.message.textContent = message;
    const blocked = result.invalid || !changes;
    parts.discard.disabled = blocked;
    parts.review.disabled = blocked;
    parts.save.disabled = blocked;
  }

  function onInput(state, field, input) {
    state.drafts[field.path] = input.value;
    if (String(input.value) === String(fieldValue(state.original, field))) {
      delete state.drafts[field.path];
    }
    state.statusMessage = "";
    updateBar(state);
  }

  function discard(state) {
    state.drafts = {};
    state.statusMessage = "";
    closeOverlay(state);
    for (const entry of state.inputs) {
      const loaded = fieldValue(state.original, entry.field);
      entry.input.value = loaded === undefined ? "" : String(loaded);
    }
    updateBar(state);
  }

  async function review(state) {
    const result = compute(state);
    if (result.invalid || !result.edits.length) return;
    const body = { etag: state.data.etag, edits: result.edits };
    try {
      const response = await fetch("/api/config/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const preview = await response.json();
      if (!response.ok) {
        closeOverlay(state);
        state.statusMessage = typeof preview.error === "string" && preview.error ? preview.error : PREVIEW_ERROR;
        updateBar(state);
        return;
      }
      openOverlay(state, preview || {});
    } catch (error) {
      closeOverlay(state);
      state.statusMessage = error && error.message ? error.message : PREVIEW_ERROR;
      updateBar(state);
    }
  }

  async function save(state) {
    const result = compute(state);
    if (result.invalid || !result.edits.length) return;
    const body = { etag: state.data.etag, edits: result.edits, page_token: state.data.page_token };
    try {
      const response = await fetch("/api/config/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const saved = await response.json();
      if (!response.ok) {
        closeOverlay(state);
        state.statusMessage = typeof saved.error === "string" && saved.error ? saved.error : SAVE_ERROR;
        updateBar(state);
        return;
      }
      closeOverlay(state);
      state.data = saved;
      state.original = clone(saved);
      state.drafts = {};
      fillSelection(state.selectionBlock, state.original.model_selection);
      for (const entry of state.inputs) {
        const value = fieldValue(state.original, entry.field);
        if (value !== undefined) entry.input.value = String(value);
      }
      state.statusMessage = saved.backup
        ? `Written to config.yml. Backup saved as ${saved.backup}.`
        : "Written to config.yml.";
      updateBar(state);
    } catch (error) {
      closeOverlay(state);
      state.statusMessage = error && error.message ? error.message : SAVE_ERROR;
      updateBar(state);
    }
  }

  function buildInput(state, field, loaded) {
    const input = document.createElement("input");
    input.type = "number";
    input.min = String(field.min);
    if (field.max !== undefined) input.max = String(field.max);
    input.name = field.path;
    input.value = String(loaded);
    input.className = "";
    if (typeof input.setAttribute === "function") {
      input.setAttribute("type", "number");
      input.setAttribute("min", String(field.min));
      if (field.max !== undefined) input.setAttribute("max", String(field.max));
      input.setAttribute("aria-label", field.path);
    }
    input.addEventListener("input", () => onInput(state, field, input));
    state.inputs.push({ field, input });
    return input;
  }

  function mount(container, data) {
    const state = {
      container,
      data,
      original: clone(data),
      drafts: {},
      inputs: [],
      statusMessage: "",
      bar: null,
      barParts: null,
      overlay: null,
      overlayParts: null,
      overlayAttached: false,
      selectionBlock: null,
    };
    const nodes = [];

    const selectionBlock = section("Model selection");
    fillSelection(selectionBlock, state.original.model_selection);
    state.selectionBlock = selectionBlock;
    nodes.push(selectionBlock);

    const llm = state.original.llm;
    if (llm && typeof llm === "object") {
      for (const heading of ["Coder limits", "Validator limits"]) {
        const role = heading === "Coder limits" ? "coder" : "validator";
        const values = llm[role];
        if (!values || typeof values !== "object") continue;
        const present = LIMIT_FIELDS.filter((field) => field.heading === heading && has(values, field.key));
        if (!present.length) continue;
        const block = section(heading);
        const list = element("dl", undefined, "config-list");
        for (const field of present) {
          const control = element("dd", undefined, "config-value config-control");
          control.append(buildInput(state, field, values[field.key]));
          list.append(element("dt", field.label, "config-label"), control);
        }
        block.append(list);
        nodes.push(block);
      }
    }

    const bar = element("div", undefined, "bar");
    const wrap = element("div", undefined, "wrap");
    const count = element("span", "0 changes", "pill aut");
    const message = element("span", "No unsaved edits.", "dim");
    const actions = element("div", undefined, "sp");
    const discardButton = button("Discard", "btn");
    const reviewButton = button("Review diff", "btn");
    const saveButton = button("Save to config.yml", "btn pri");
    actions.append(discardButton, reviewButton, saveButton);
    wrap.append(count, message, actions);
    bar.append(wrap);
    discardButton.addEventListener("click", () => discard(state));
    reviewButton.addEventListener("click", () => review(state));
    saveButton.addEventListener("click", () => review(state));
    state.bar = bar;
    state.barParts = { count, message, discard: discardButton, review: reviewButton, save: saveButton };
    nodes.push(bar);
    container.replaceChildren(...nodes);
    updateBar(state);
  }

  function renderUnavailable(container, data) {
    const reason = data && typeof data.reason === "string" && data.reason ? data.reason : "The configuration is unavailable.";
    container.replaceChildren(element("p", reason, "view-message"));
  }

  window.snodoViews.config = async function config(container) {
    try {
      const response = await fetch("/api/config");
      if (!response.ok) throw new Error("Request failed");
      const data = await response.json();
      if (!data || typeof data !== "object" || !data.available) {
        renderUnavailable(container, data);
        return;
      }
      mount(container, data);
    } catch (_) {
      container.replaceChildren(element("p", "The config dashboard could not be reached.", "view-message"));
    }
  };
})();
