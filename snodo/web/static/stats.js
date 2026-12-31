(() => {
  window.snodoViews = window.snodoViews || {};
  let selectedDays = 7;
  let currentContainer;

  function allProjects() {
    const choice = window.snodoProject;
    if (!choice || typeof choice.isAll !== "function") return false;
    try {
      return Boolean(choice.isAll());
    } catch (_) {
      return false;
    }
  }

  function queryFor(values) {
    const choice = window.snodoProject;
    if (choice && typeof choice.query === "function") {
      try {
        const query = choice.query(values);
        if (typeof query === "string") return query;
      } catch (_) {
        /* fall back to a request without the project */
      }
    }
    const pairs = [];
    for (const key of Object.keys(values)) {
      const value = values[key];
      if (value === undefined || value === null) continue;
      pairs.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`);
    }
    return pairs.join("&");
  }

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function number(value, digits = 0) {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return "n/a";
    return Number(value).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }

  function render(data, showAll) {
    const fragment = document.createDocumentFragment();
    const stats = data.totals || {};
    const totals = stats.totals || {};
    const models = Array.isArray(stats.models) ? stats.models : [];
    const days = data.window_days || selectedDays;
    const controls = element("div", undefined, "stats-windows");
    for (const option of [7, 30, 90]) {
      const button = element("button", `${option}d`);
      button.type = "button";
      button.setAttribute("aria-pressed", String(option === days));
      button.addEventListener("click", () => { selectedDays = option; window.snodoViews.stats(currentContainer); });
      controls.append(button);
    }
    fragment.append(controls);
    const projectRows = Array.isArray(data.projects) ? data.projects : [];
    if (showAll && projectRows.length) {
      fragment.append(element("p", `Totals across ${projectRows.length} ${projectRows.length === 1 ? "project" : "projects"}.`, "stats-note"));
    }
    if (!models.length && !(Number(totals.calls) > 0)) {
      fragment.append(element("p", `No model usage recorded in the last ${days} days.`, "view-message"));
      for (const note of stats.notes || []) fragment.append(element("p", note, "stats-note"));
      return fragment;
    }
    const cards = element("div", undefined, "stats-cards");
    for (const [label, value, digits] of [["Calls", totals.calls, 0], ["Input tokens", totals.input_tokens, 0], ["Output tokens", totals.output_tokens, 0], ["Cache hit rate", totals.cache_hit_pct, 1], ["Est. cost", totals.cost, 2]]) {
      const card = element("section", undefined, "stats-card");
      card.append(element("span", label, "stats-card-label"));
      card.append(element("strong", value === null || value === undefined ? "n/a" : `${number(value, digits)}${label === "Cache hit rate" ? "%" : ""}`));
      cards.append(card);
    }
    fragment.append(cards);

    const chartBlock = element("section", undefined, "stats-block");
    chartBlock.append(element("h2", "Daily tokens"));
    const chart = element("div", undefined, "stats-chart");
    const byDay = Array.isArray(stats.by_day) ? stats.by_day : [];
    chart.style.setProperty("--stats-day-count", String(Math.max(1, byDay.length)));
    const max = Math.max(1, ...byDay.map((day) => Number(day.input_tokens || 0) + Number(day.output_tokens || 0)));
    for (const day of byDay) {
      const column = element("div", undefined, "stats-day");
      const input = Number(day.input_tokens) || 0;
      const output = Number(day.output_tokens) || 0;
      const bar = element("div", undefined, "stats-bar");
      bar.setAttribute("role", "img");
      bar.setAttribute("aria-label", `${day.date}: ${number(input)} input, ${number(output)} output tokens`);
      bar.title = `${day.date}: ${number(input)} input, ${number(output)} output`;
      const inputBar = element("span"); inputBar.className = "stats-input-bar"; inputBar.style.height = `${input / max * 100}%`;
      const outputBar = element("span"); outputBar.className = "stats-output-bar"; outputBar.style.height = `${output / max * 100}%`;
      bar.append(inputBar, outputBar);
      column.append(element("span", input + output ? number(input + output) : "", "stats-day-total"), bar,
        element("span", typeof day.date === "string" ? day.date.slice(5) : "", "stats-day-label"));
      chart.append(column);
    }
    chartBlock.append(chart); fragment.append(chartBlock);

    const tableBlock = element("section", undefined, "stats-block");
    tableBlock.append(element("h2", "By model"));
    const scroll = element("div", undefined, "stats-table-scroll");
    const table = element("table", undefined, "stats-table");
    const hasLanded = models.some((model) => Number(model.landed) > 0);
    const columns = [
      { title: "Model", value: (model) => model.model || "", always: true },
      { title: "Calls", value: (model) => number(model.calls), always: true },
      { title: "Input", value: (model) => number(model.input_tokens), always: true },
      { title: "Output", value: (model) => number(model.output_tokens), always: true },
      { title: "Cache hit", value: (model) => model.cache_hit_pct == null ? "n/a" : `${number(model.cache_hit_pct, 1)}%`, present: (model) => model.cache_hit_pct != null },
      { title: "Tok/s", value: (model) => number(model.output_tokens_per_second, 1), present: (model) => model.output_tokens_per_second != null },
      { title: "Avg call", value: (model) => model.median_call_seconds == null ? "n/a" : `${number(model.median_call_seconds, 1)}s`, present: (model) => model.median_call_seconds != null },
      { title: "Est. cost", value: (model) => model.cost == null ? "n/a" : number(model.cost, 2), present: (model) => model.cost != null },
      { title: "Landed", value: (model) => number(model.landed), present: () => hasLanded },
      { title: "First try", value: (model) => model.first_try_rate == null ? "n/a" : `${number(Number(model.first_try_rate) * 100, 1)}%`, present: () => hasLanded },
    ].filter((column) => column.always || models.some(column.present));
    const head = element("tr"); columns.forEach((column, index) => head.append(element("th", column.title, index ? "number" : "")));
    const thead = element("thead"); thead.append(head); table.append(thead);
    const tbody = element("tbody");
    for (const model of models) {
      const row = element("tr");
      columns.forEach((column, index) => row.append(element("td", column.value(model), index ? "number" : "")));
      tbody.append(row);
    }
    table.append(tbody); scroll.append(table); tableBlock.append(scroll);
    if (Number(totals.estimated_cost_calls) > 0) {
      tableBlock.append(element("p", `Estimated cost keeps the recorded cost of calls that have one and prices ${number(totals.estimated_cost_calls)} other calls from models.dev rates.`, "stats-note"));
    }
    for (const note of stats.notes || []) tableBlock.append(element("p", note, "stats-note"));
    fragment.append(tableBlock);
    return fragment;
  }

  window.snodoViews.stats = async function stats(container) {
    currentContainer = container;
    try {
      const showAll = allProjects();
      const query = queryFor({ days: selectedDays });
      const response = await fetch("/api/stats" + (query ? `?${query}` : ""));
      if (!response.ok) throw new Error("Request failed");
      container.replaceChildren(render(await response.json(), showAll));
    } catch (_) { container.replaceChildren(element("p", "The stats dashboard could not be reached.", "view-message")); }
  };
})();
