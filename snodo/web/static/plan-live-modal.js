(() => {
  "use strict";
  window.snodoPlan = window.snodoPlan || {};
  let active;
  let nextId = 0;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function open({ project, plan }) {
    if (active) active.close();
    const previousFocus = document.activeElement;
    const backdrop = element("div", undefined, "plan-live-backdrop");
    const dialog = element("div", undefined, "plan-live-dialog");
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    const header = element("div", undefined, "plan-live-header");
    const heading = element("h2", plan || "Plan");
    heading.id = `plan-live-title-${++nextId}`;
    dialog.setAttribute("aria-labelledby", heading.id);
    const button = element("button", "Close", "plan-live-close");
    button.type = "button";
    header.append(heading, button);
    const body = element("div", undefined, "plan-live-body");
    dialog.append(header, body);
    backdrop.append(dialog);
    document.body.append(backdrop);

    let closed = false;
    let mounted;
    let timer;
    const handle = { close };
    active = handle;

    function close() {
      if (closed) return;
      closed = true;
      if (active === handle) active = null;
      clearInterval(timer);
      document.removeEventListener("keydown", onKeydown);
      if (mounted) mounted.destroy();
      backdrop.remove();
      if (previousFocus && typeof previousFocus.focus === "function") previousFocus.focus();
    }

    function onKeydown(event) {
      if (event.key === "Escape") {
        event.preventDefault();
        close();
      } else if (event.key === "Tab") {
        const items = Array.from(dialog.querySelectorAll(
          'a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])'
        )).filter((node) => !node.disabled && node.getClientRects().length);
        const index = items.indexOf(document.activeElement);
        if (!items.length) {
          event.preventDefault();
          button.focus();
        } else if (event.shiftKey && index <= 0) {
          event.preventDefault();
          items[items.length - 1].focus();
        } else if (!event.shiftKey && (index < 0 || index === items.length - 1)) {
          event.preventDefault();
          items[0].focus();
        }
      }
    }

    button.addEventListener("click", close);
    backdrop.addEventListener("click", (event) => {
      if (event.target === backdrop) close();
    });
    document.addEventListener("keydown", onKeydown);
    button.focus();
    mounted = window.snodoPlan.mount(body, {
      project, plan,
      onSelectPlan: (selected, selectedProject) => {
        close();
        location.hash = `/plan?${new URLSearchParams({ project: selectedProject || project, plan: selected })}`;
      },
    });
    if (closed) {
      mounted.destroy();
      return handle;
    }
    mounted.refresh();
    timer = setInterval(() => {
      if (!document.hidden) mounted.refresh();
    }, 5000);
    return handle;
  }

  window.snodoPlan.liveModal = { open };
})();
