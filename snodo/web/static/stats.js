(() => {
  window.snodoViews = window.snodoViews || {};
  let selectedDays = 7;
  let currentContainer;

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

  function render(data) {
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
    if (!models.length && !(Number(totals.calls) > 0)) {
      fragment.append(element("p", `No model usage recorded in the last ${days} days.`, "view-message"));
      for (const note of stats.notes || []) fragment.append(element("p", note, "stats-note"));
      return fragment;
    }
    const cards = element("div", undefined, "stats-cards");
    const cachePct = totals.input_tokens ? Number(totals.cache_read_tokens || 0) / Number(totals.input_tokens) * 100 : null;
    const costValues = models.map((model) => model.cost).filter((value) => value !== null && value !== undefined);
    const cost = costValues.length ? costValues.reduce((sum, value) => sum + Number(value), 0) : null;
    for (const [label, value, digits] of [["Calls", totals.calls, 0], ["Input tokens", totals.input_tokens, 0], ["Output tokens", totals.output_tokens, 0], ["Cache hit rate", cachePct, 1], ["Cost", cost, 2]]) {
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
    const headers = ["Model", "Calls", "Input", "Output", "Cache hit", "Tok/s", "Avg call", "First token", "Cost", "Landed", "First try"];
    const head = element("tr"); headers.forEach((title, index) => head.append(element("th", title, index ? "number" : "")));
    const thead = element("thead"); thead.append(head); table.append(thead);
    const tbody = element("tbody");
    for (const model of models) {
      const row = element("tr");
      const values = [model.model || "", number(model.calls), number(model.input_tokens), number(model.output_tokens),
        model.cache_hit_pct == null ? "n/a" : `${number(model.cache_hit_pct, 1)}%`, number(model.output_tokens_per_second, 1),
        model.median_call_seconds == null ? "n/a" : `${number(model.median_call_seconds, 1)}s`,
        model.first_token_seconds === null ? "not recorded" : number(model.first_token_seconds, 1),
        model.cost == null ? "n/a" : number(model.cost, 2), number(model.landed),
        model.first_try_rate == null ? "n/a" : `${number(Number(model.first_try_rate) * 100, 1)}%`];
      values.forEach((value, index) => row.append(element("td", value, index ? "number" : "")));
      tbody.append(row);
    }
    table.append(tbody); scroll.append(table); tableBlock.append(scroll);
    for (const note of stats.notes || []) tableBlock.append(element("p", note, "stats-note"));
    fragment.append(tableBlock);
    return fragment;
  }

  window.snodoViews.stats = async function stats(container) {
    currentContainer = container;
    try {
      const response = await fetch(`/api/stats?days=${selectedDays}`);
      if (!response.ok) throw new Error("Request failed");
      container.replaceChildren(render(await response.json()));
    } catch (_) { container.replaceChildren(element("p", "The stats dashboard could not be reached.", "view-message")); }
  };
})();
