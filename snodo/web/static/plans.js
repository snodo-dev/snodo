(() => {
  window.snodoViews = window.snodoViews || {};

  function projectQuery() {
    try {
      const project = window.snodoProject;
      if (project && typeof project.query === "function") {
        const query = project.query();
        if (query) return `?${query}`;
      }
    } catch (_) {
      // Ask without a project when the project choice is unavailable.
    }
    return "";
  }

  function chosenProject(fallback) {
    try {
      const project = window.snodoProject;
      if (project && typeof project.chosen === "function") {
        const value = project.chosen();
        if (typeof value === "string" && value) return value;
      }
    } catch (_) {
      // Keep the folder name when the project choice is unavailable.
    }
    return typeof fallback === "string" ? fallback : "";
  }

  function allProjects() {
    const choice = window.snodoProject;
    if (!choice || typeof choice.isAll !== "function") return false;
    try {
      return Boolean(choice.isAll());
    } catch (_) {
      return false;
    }
  }

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function updatedDate(value) {
    if (!value) return "n/a";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "n/a";
    return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" }).format(date);
  }

  function render(plans, showProjects) {
    const fragment = document.createDocumentFragment();

    if (plans.length === 0) {
      fragment.append(element("p", showProjects ? "No plans." : "No plans for this project.", "plans-empty"));
      return fragment;
    }

    const table = element("table", undefined, "plans-table");
    const thead = element("thead");
    const heading = element("tr");
    const headings = showProjects
      ? ["Plan", "Project", "Tasks", "Progress", "Delivery", "Updated"]
      : ["Plan", "Tasks", "Progress", "Delivery", "Updated"];
    for (const title of headings) {
      heading.append(element("th", title));
    }
    thead.append(heading);
    table.append(thead);

    const tbody = element("tbody");
    for (const plan of plans) {
      const row = element("tr");
      const name = element(plan.name ? "a" : "span", plan.name || "", "plans-name");
      if (plan.name) {
        name.href = `#/plan?project=${encodeURIComponent(chosenProject(plan.project || ""))}&plan=${encodeURIComponent(plan.name)}`;
      }
      if (plan.intent) name.title = plan.intent;
      const nameCell = element("td");
      nameCell.append(name);
      row.append(nameCell);
      if (showProjects) row.append(element("td", plan.project || "", "plans-project"));
      const total = Math.max(0, Number(plan.tasks_total) || 0);
      const completed = Math.max(0, Number(plan.tasks_completed) || 0);
      row.append(element("td", `${completed} / ${total}`, "plans-tasks"));
      const progressCell = element("td");
      const progress = element("progress");
      progress.max = total || 1;
      progress.value = Math.min(completed, total);
      progress.setAttribute("aria-label", `${completed} of ${total} tasks completed`);
      progressCell.append(progress);
      row.append(progressCell);

      const deliveryCell = element("td");
      let delivery;
      let deliveryClass;
      if (plan.running) {
        delivery = "running";
        deliveryClass = "plans-tag-running";
      } else if (plan.delivery === "in_main") {
        delivery = "in main";
        deliveryClass = "plans-tag-main";
      } else if (plan.delivery === "not_in_main") {
        delivery = "not in main";
        deliveryClass = "plans-tag-not-main";
      } else {
        delivery = "no branch on record";
        deliveryClass = "plans-tag-no-branch";
      }
      deliveryCell.append(element("span", delivery, `plans-tag ${deliveryClass}`));
      row.append(deliveryCell);
      row.append(element("td", updatedDate(plan.updated_at), "plans-updated"));
      tbody.append(row);
    }
    table.append(tbody);
    const tableWrap = element("div", undefined, "plans-table-wrap");
    tableWrap.append(table);
    fragment.append(tableWrap);
    return fragment;
  }

  window.snodoViews.plans = async function plans(container) {
    try {
      const showProjects = allProjects();
      const response = await fetch(`/api/plans${projectQuery()}`);
      if (!response.ok) throw new Error("Request failed");
      const data = await response.json();
      const content = render(Array.isArray(data) ? data : [], showProjects);
      const notice = container.querySelector("[data-plans-error]");
      container.replaceChildren(content);
      if (notice) notice.remove();
    } catch (_) {
      let notice = container.querySelector("[data-plans-error]");
      if (!notice) {
        notice = element("p", "The plans dashboard could not be reached.", "view-message");
        notice.dataset.plansError = "true";
        container.append(notice);
      }
    }
  };
})();
