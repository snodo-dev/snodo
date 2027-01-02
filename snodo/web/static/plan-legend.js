/* Accessible key for the plan graph's kinds and outcomes. */
(function () {
  "use strict";

  const entries = [
    ["intent", "intent", "box"],
    ["plan", "plan", "box"],
    ["wave", "wave", "box"],
    ["task", "task", "box"],
    ["coder agent", "coder", "circle"],
    ["validator: security", "validator-security", "circle"],
    ["validator: architecture", "validator-architecture", "circle"],
    ["validator: quality", "validator-quality", "circle"],
    ["validator: acceptance", "validator-acceptance", "circle"],
    ["validator: review", "validator-acceptance", "circle"],
    ["merge point", "merge", "diamond"],
    ["integration branch", "integration", "box"],
    ["recon (inferred from timing)", "merge", "box"],
    ["linked message", "link-message", "box", "#476e61"],
    ["linked plan (other project)", "link-plan", "box", "#795b46"],
    ["main", "main", "line"],
    ["agent working (pie fills)", "coder", "pie"],
    ["agent finished (solid)", "coder", "solid"],
    ["pass", "pass", "solid"],
    ["warn", "warn", "solid"],
    ["fail", "fail", "solid"]
  ];

  function create(host) {
    const legend = document.createElement("div");
    legend.className = "plan-legend";
    legend.setAttribute("role", "group");
    legend.setAttribute("aria-label", "Plan graph legend");
    entries.forEach(([label, color, shape, fallback]) => {
      const item = document.createElement("span");
      const swatch = document.createElement("span");
      const text = document.createElement("span");
      item.className = "plan-legend-item";
      swatch.className = "plan-legend-swatch plan-legend-" + shape;
      swatch.style.setProperty("--swatch", "var(--plan-" + color + (fallback ? ", " + fallback : "") + ")");
      swatch.setAttribute("aria-hidden", "true");
      text.textContent = label;
      item.appendChild(swatch);
      item.appendChild(text);
      legend.appendChild(item);
    });
    const hint = document.createElement("span");
    hint.style.flexBasis = "100%";
    hint.textContent = "Click a plan, wave, task or agent to see what happened";
    legend.appendChild(hint);
    host.appendChild(legend);
    return { destroy: () => { legend.remove(); } };
  }

  window.snodoPlan = window.snodoPlan || {};
  window.snodoPlan.legend = { create };
}());
