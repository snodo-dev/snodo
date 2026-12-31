(() => {
  window.snodoViews = window.snodoViews || {};

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function age(seconds) {
    if (seconds === null || seconds === undefined || !Number.isFinite(Number(seconds))) return "Unknown";
    const value = Math.max(0, Number(seconds));
    if (value < 60) return `${Math.floor(value)}s ago`;
    if (value < 3600) return `${Math.floor(value / 60)}m ago`;
    if (value < 86400) return `${Math.floor(value / 3600)}h ago`;
    return `${Math.floor(value / 86400)}d ago`;
  }

  function timestamp(value) {
    if (!value) return "Unknown time";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "Unknown time" : date.toLocaleString();
  }

  function timeValue(value) {
    const time = Date.parse(value);
    return Number.isNaN(time) ? 0 : time;
  }

  function participantName(participant) {
    if (typeof participant === "string") return participant;
    return participant && (participant.name || participant.id) || "Unknown";
  }

  function allProjectsChosen() {
    try {
      const project = window.snodoProject;
      if (project && typeof project.isAll === "function") return Boolean(project.isAll());
    } catch (_) {
      // Show the single-project sentence when the project choice is unavailable.
    }
    return false;
  }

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

  function messageText(message) {
    try {
      if (typeof window.snodoMarkdown?.render === "function") {
        const node = element("div", undefined, "mail-text");
        node.append(window.snodoMarkdown.render(message.text));
        return node;
      }
    } catch (_) {
      // Keep messages readable if the markdown renderer fails.
    }
    return element("p", message.text || "", "mail-text");
  }

  function render(data) {
    const fragment = document.createDocumentFragment();
    // Keep chat presentation with the view until the mail stylesheet is updated.
    fragment.append(element("style", `
      .mail-thread .mail-row { display: flex; margin: .5rem 0; }
      .mail-thread .mail-left { justify-content: flex-start; }
      .mail-thread .mail-right { justify-content: flex-end; }
      .mail-thread .mail-bubble { max-width: 92%; min-width: 0; padding: .65rem .8rem; border: 1px solid var(--border); border-radius: .75rem; background: color-mix(in srgb, var(--accent) 7%, var(--surface)); overflow-wrap: anywhere; }
      .mail-thread .mail-right .mail-bubble { background: color-mix(in srgb, var(--accent) 15%, var(--surface)); }
      .mail-thread .mail-sender, .mail-thread .mail-bubble .mail-meta { display: block; }
      .mail-thread .mail-bubble .mail-meta { margin-top: .4rem; }
      .mail-thread .mail-day { margin: .75rem 0; text-align: center; color: var(--muted); font-size: .85rem; }
    `));
    fragment.append(element("p", data.notice || "", "mail-notice"));
    const orchestrators = Array.isArray(data.orchestrators) ? data.orchestrators : [];
    const threads = Array.isArray(data.threads) ? data.threads : [];
    const emptySentence = allProjectsChosen() ? "No mail in any project." : "No mail for this project.";
    if (!orchestrators.length && !threads.length) {
      fragment.append(element("p", emptySentence, "view-message"));
      return fragment;
    }
    if (!orchestrators.length) {
      fragment.append(element("p", "No orchestrator has registered yet.", "view-message"));
    } else {
      const section = element("section", undefined, "mail-section");
      section.append(element("h2", "Orchestrators"));
      const scroll = element("div", undefined, "mail-table-scroll");
      const table = element("table", undefined, "mail-table");
      const head = element("thead");
      const heading = element("tr");
      for (const title of ["Name", "Project", "Last seen"]) heading.append(element("th", title));
      head.append(heading);
      table.append(head);
      const body = element("tbody");
      for (const orchestrator of orchestrators) {
        const row = element("tr");
        row.append(element("td", orchestrator.name || orchestrator.id || "Unknown"),
          element("td", orchestrator.project_name || orchestrator.project || "Unknown"),
          element("td", age(orchestrator.seconds_since_seen)));
        body.append(row);
      }
      table.append(body);
      scroll.append(table);
      section.append(scroll);
      fragment.append(section);
    }

    const section = element("section", undefined, "mail-section");
    section.append(element("h2", "Threads"));
    if (!threads.length) section.append(element("p", emptySentence, "view-message"));
    for (const thread of [...threads].sort((a, b) => timeValue(b.last_message_at) - timeValue(a.last_message_at))) {
      const messages = Array.isArray(thread.messages) ? thread.messages : [];
      const participants = Array.isArray(thread.participants) ? thread.participants.map(participantName).join(", ") : "";
      const card = element("article", undefined, "mail-thread");
      card.append(element("h3", participants || "Unknown participants"));
      card.append(element("p", `${messages.length} messages · ${Number(thread.unread) || 0} unread`, "mail-meta"));
      const senderIndices = new Map();
      let previousDay;
      for (const message of [...messages].sort((a, b) => timeValue(a.sent_at) - timeValue(b.sent_at))) {
        const sender = message.from || {};
        const senderName = sender.name || sender.id || "Unknown";
        const senderProject = sender.project_name || "";
        const senderLabel = senderProject ? `${senderName} · ${senderProject}` : senderName;
        const receiverProject = message.to_project_name || "";
        const meta = receiverProject
          ? `to ${receiverProject} · ${timestamp(message.sent_at)}`
          : timestamp(message.sent_at);
        const senderKey = sender.id || sender.name || "Unknown";
        if (!senderIndices.has(senderKey)) senderIndices.set(senderKey, senderIndices.size);
        const senderIndex = senderIndices.get(senderKey);
        const date = new Date(message.sent_at);
        const day = message.sent_at && !Number.isNaN(date.getTime()) ? date.toDateString() : "Unknown date";
        if (previousDay !== undefined && day !== previousDay) {
          card.append(element("div", day, "mail-day"));
        }
        previousDay = day;
        const row = element("div", undefined, `mail-row ${senderIndex === 0 ? "mail-left" : "mail-right"}`);
        row.dataset.sender = String(senderIndex);
        const bubble = element("div", undefined, "mail-bubble");
        if (typeof message.plan === "string" && message.plan.length) {
          const task = typeof message.task === "string" && message.task.length ? ` · ${message.task}` : "";
          bubble.append(element("span", `${message.plan}${task}`, "mail-chip"));
        }
        bubble.append(element("strong", senderLabel, "mail-sender"),
          messageText(message),
          element("span", meta, "mail-meta"));
        row.append(bubble);
        card.append(row);
      }
      section.append(card);
    }
    fragment.append(section);
    return fragment;
  }

  window.snodoViews.mail = async function mail(container) {
    try {
      const response = await fetch(`/api/mail${projectQuery()}`);
      if (!response.ok) throw new Error("Request failed");
      container.replaceChildren(render(await response.json()));
    } catch (_) {
      if (!container.querySelector("[data-mail-error]")) {
        const error = element("p", "The mail dashboard could not be reached.", "view-message");
        error.dataset.mailError = "true";
        error.setAttribute("role", "status");
        container.append(error);
      }
    }
  };
})();
