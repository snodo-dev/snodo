(() => {
  window.snodoViews = window.snodoViews || {};

  const MODEL_SELECTION_FIELDS = [
    ["selector", "Selector"],
    ["objective", "Objective"],
    ["applied_to", "Applied to"],
    ["scorer", "Scorer"],
  ];
  const CODER_FIELDS = [
    ["max_tool_turns", "Max tool turns"],
    ["timeout_seconds", "Timeout (seconds)"],
    ["silence_timeout_seconds", "Silence timeout (seconds)"],
  ];
  const VALIDATOR_FIELDS = [
    ["max_tool_turns", "Max tool turns"],
  ];

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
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

  function render(data) {
    const fragment = document.createDocumentFragment();
    if (!data || typeof data !== "object" || !data.available) {
      const reason = data && typeof data.reason === "string" && data.reason
        ? data.reason
        : "The configuration is unavailable.";
      fragment.append(element("p", reason, "view-message"));
      return fragment;
    }

    const selectionBlock = section("Model selection");
    const selection = data.model_selection;
    if (selection && typeof selection === "object" && selection.configured) {
      const rows = renderRows(selection, MODEL_SELECTION_FIELDS);
      if (rows) selectionBlock.append(rows);
    } else {
      selectionBlock.append(element("p", "Model selection is not configured.", "config-empty"));
    }
    fragment.append(selectionBlock);

    const llm = data.llm;
    if (llm && typeof llm === "object") {
      for (const [heading, key, fields] of [
        ["Coder limits", "coder", CODER_FIELDS],
        ["Validator limits", "validator", VALIDATOR_FIELDS],
      ]) {
        const values = llm[key];
        if (!values || typeof values !== "object") continue;
        const block = section(heading);
        const rows = renderRows(values, fields);
        if (rows) block.append(rows);
        fragment.append(block);
      }
    }
    return fragment;
  }

  window.snodoViews.config = async function config(container) {
    try {
      const response = await fetch("/api/config");
      if (!response.ok) throw new Error("Request failed");
      const data = await response.json();
      container.replaceChildren(render(data));
    } catch (_) {
      container.replaceChildren(element("p", "The config dashboard could not be reached.", "view-message"));
    }
  };
})();
