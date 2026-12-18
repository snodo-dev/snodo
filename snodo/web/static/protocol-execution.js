(() => {
  const api = window.snodoProtocol;
  const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const hasOwn = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
  const defaults = {
    "execution.max_retries": 3, "execution.branch_ttl_days": 7, "execution.max_recovery_depth": 3,
    "execution.max_total_fix_attempts": 10, "execution.branch_prefix": "task", "queue.parallel_runs": 1,
  };
  api.hasFailingRule = (state = api.state) => (state.data?.rules || []).some((rule) => rule.ok === false);

  const setAttribute = (node, name, value) => {
    if (typeof node.setAttribute === "function") node.setAttribute(name, String(value));
  };

  function fields(state) {
    const execution = state.data.execution || {};
    return [
      { key: "execution.max_retries", label: "max_retries", value: execution.max_retries, type: "number", min: 0, max: 10 },
      { key: "execution.branch_ttl_days", label: "branch_ttl_days", value: execution.branch_ttl_days, type: "number", min: 1, max: 30 },
      { key: "execution.max_recovery_depth", label: "max_recovery_depth", value: execution.max_recovery_depth, type: "number", min: 0, max: 20 },
      { key: "execution.max_total_fix_attempts", label: "max_total_fix_attempts", value: execution.max_total_fix_attempts, type: "number", min: 1, max: 100 },
      { key: "execution.branch_prefix", label: "branch_prefix", value: execution.branch_prefix, type: "text" },
      { key: "execution.base_branch", label: "base_branch", value: execution.base_branch, type: "text", placeholder: "unset" },
      { key: "queue.parallel_runs", label: "queue.parallel_runs", value: execution.parallel_runs ?? state.data.queue?.parallel_runs, type: "number", min: 1 },
      { key: "queue.non_blocking", label: "queue.non_blocking", value: execution.non_blocking ?? state.data.queue?.non_blocking, type: "checkbox" },
    ];
  }

  function sameValue(field, left, right) {
    if (field.type === "checkbox") return Boolean(left) === Boolean(right);
    const normalize = (value) => value == null || (field.type === "text" && value === "") ? null : value;
    const before = normalize(left);
    const after = normalize(right);
    if (before === after) return true;
    if (before == null || after == null) return false;
    return String(before) === String(after);
  }

  function inputCell(field, state) {
    const scalars = state.scalars || {};
    const overridden = hasOwn(scalars, field.key);
    const raw = overridden ? scalars[field.key] : field.value;
    const changed = overridden && !sameValue(field, raw, field.value);
    const input = el("input");
    input.type = field.type;
    setAttribute(input, "type", field.type);
    try {
      if (!input.dataset) input.dataset = {};
      input.dataset.key = field.key;
    } catch (error) {}
    setAttribute(input, "data-key", field.key);
    if (field.type === "checkbox") {
      input.checked = raw == null ? false : Boolean(raw);
      setAttribute(input, "aria-label", field.label);
    } else {
      const fallback = defaults[field.key];
      input.value = raw == null ? (fallback == null ? "" : String(fallback)) : String(raw);
      setAttribute(input, "value", input.value);
      if (field.min !== undefined) {
        input.min = String(field.min);
        setAttribute(input, "min", String(field.min));
      }
      if (field.max !== undefined) {
        input.max = String(field.max);
        setAttribute(input, "max", String(field.max));
      }
      if (field.type === "number") {
        input.step = "1";
        setAttribute(input, "step", "1");
      }
      if (field.placeholder !== undefined) {
        input.placeholder = field.placeholder;
        setAttribute(input, "placeholder", field.placeholder);
      }
      setAttribute(input, "aria-label", field.label);
    }
    if (changed) input.className = "mod";
    input.addEventListener("change", () => {
      api.setScalar(field.key, field.type === "checkbox" ? Boolean(input.checked) : input.value);
    });
    const cell = el("div");
    cell.append(el("b", field.label), input);
    return cell;
  }

  function readOnlyCell(label, value) {
    const cell = el("div");
    cell.append(
      el("b", label),
      el("span", value == null ? "—" : String(value)),
      el("small", "Set in the protocol file and not edited here.", "dim"),
    );
    return cell;
  }

  function render(state) {
    if (!state.container || !state.data) return;
    const execution = state.data.execution || {};
    const section = (eyebrow, sub, extraClass) => {
      const sec = el("section", undefined, `sec ${extraClass}`);
      const head = el("div", undefined, "sec-h");
      const title = el("div");
      title.append(el("div", eyebrow, "eyebrow"), el("div", sub, "sub"));
      head.append(title);
      sec.append(head);
      return sec;
    };
    const executionSection = section("Execution", "Branch isolation, retries and delivery. Delivery and auto_merge cannot both be set.", "execution-section");
    const card = el("div", undefined, "card");
    const kv = el("div", undefined, "kv");
    for (const field of fields(state)) kv.append(inputCell(field, state));
    kv.append(readOnlyCell("delivery", execution.delivery));
    kv.append(readOnlyCell("auto_merge", execution.auto_merge));
    card.append(kv);
    executionSection.append(card);

    const rulesSection = section("Rules checked on save", "Save stays disabled while any of these fail.", "rules-section");
    const rulesCard = el("div", undefined, "card");
    const list = el("ul", undefined, "rules");
    for (const rule of state.data.rules || []) {
      const row = el("li");
      row.append(el("span", rule.ok === false ? "fail" : "ok", rule.ok === false ? "pill abs" : "pill pass"));
      row.append(el("code", rule.id));
      const description = el("span", rule.description || "", "dim");
      row.append(description);
      if (rule.detail) row.append(el("span", rule.detail, "dim"));
      list.append(row);
    }
    rulesCard.append(list);
    rulesSection.append(rulesCard);
    for (const node of [executionSection, rulesSection]) {
      const className = node.className.split(" ").at(-1);
      const existing = state.container.querySelector(`.${className}`);
      if (existing) existing.replaceWith(node); else state.container.append(node);
    }
  }
  api.registerRenderer(render);
  api.registerRenderer(() => {});
})();
