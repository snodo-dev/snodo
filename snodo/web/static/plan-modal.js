(() => {
  "use strict";
  window.snodoPlan = window.snodoPlan || {};
  let nextId = 0;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function create() {
    let backdrop, heading, body, closeButton, previousFocus;

    function close() {
      if (!backdrop) return;
      document.removeEventListener("keydown", onKeydown);
      backdrop.remove();
      backdrop = null;
      if (previousFocus && typeof previousFocus.focus === "function") previousFocus.focus();
      previousFocus = null;
    }

    function onKeydown(event) {
      if (event.key === "Escape") {
        event.preventDefault();
        close();
      } else if (event.key === "Tab") {
        event.preventDefault();
        closeButton.focus();
      }
    }

    function open(title) {
      if (!backdrop) {
        previousFocus = document.activeElement;
        backdrop = element("div", undefined, "plan-modal-backdrop");
        const dialog = element("div", undefined, "plan-modal");
        dialog.setAttribute("role", "dialog");
        dialog.setAttribute("aria-modal", "true");
        const header = element("div", undefined, "plan-modal-header");
        heading = element("h2");
        heading.id = `plan-modal-title-${++nextId}`;
        dialog.setAttribute("aria-labelledby", heading.id);
        closeButton = element("button", "Close", "plan-modal-close");
        closeButton.type = "button";
        closeButton.addEventListener("click", close);
        header.append(heading, closeButton);
        body = element("div", undefined, "plan-modal-body");
        dialog.append(header, body);
        backdrop.append(dialog);
        backdrop.addEventListener("click", (event) => {
          if (event.target === backdrop) close();
        });
        document.body.append(backdrop);
        document.addEventListener("keydown", onKeydown);
      }
      heading.textContent = title || "Stage";
      body.replaceChildren(element("p", "Loading…"));
      closeButton.focus();
    }

    function show(detail) {
      if (!backdrop) return;
      heading.textContent = detail.title || "Stage";
      body.replaceChildren();
      if (detail.kind) body.append(element("p", `Kind: ${detail.kind}`));
      const list = element("ul", undefined, "plan-modal-events");
      const events = (detail.events || []).slice().sort((a, b) => a.t - b.t);
      for (const event of events) {
        const parts = [];
        if (event.t != null) parts.push(new Date(event.t * 1000).toLocaleString());
        for (const key of ["type", "task", "phase", "outcome", "validators", "branch", "merge_sha"]) {
          const value = event[key];
          if (value != null && value !== "" && (!Array.isArray(value) || value.length)) {
            parts.push(`${key}: ${typeof value === "object" ? JSON.stringify(value) : value}`);
          }
        }
        list.append(element("li", parts.join(" · ")));
      }
      body.append(list);
      if (detail.log) {
        body.append(element("p", `Log source: ${detail.log.source || "Unknown"}`));
        body.append(element("pre", detail.log.text || "", "plan-modal-log"));
        if (detail.log.truncated) body.append(element("p", "Log was cut to its last part"));
      } else if (detail.note) {
        body.append(element("p", detail.note));
      }
    }

    function fail(message) {
      if (backdrop) body.replaceChildren(element("p", message));
    }

    return { open, show, fail, close };
  }

  window.snodoPlan.modal = { create };
})();
