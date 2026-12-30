/* Shared building blocks for the getting-started page. Text is always
   inserted as text so server data can never become markup. */
(() => {
  "use strict";

  window.snodoStart = window.snodoStart || {};

  const DEFAULT_STEPS = [
    { id: "model_access", title: "Model access" },
    { id: "models", title: "Models" },
    { id: "project", title: "Project" },
    { id: "house_rules", title: "House rules" },
    { id: "your_agent", title: "Your agent" },
    { id: "watch_it_work", title: "Watch it work" },
  ];

  const COPY_RESET_MS = 1600;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }

  function button(label, kind, onClick, options) {
    if (label === "primary" || label === "outlined" || label === "plain") {
      if (typeof kind === "string") {
        const swap = label;
        label = kind;
        kind = swap;
      }
    }
    if (typeof kind === "function") {
      options = onClick && typeof onClick === "object" ? onClick : undefined;
      onClick = kind;
      kind = "outlined";
    } else if (kind && typeof kind === "object") {
      options = kind;
      onClick = typeof options.onClick === "function"
        ? options.onClick
        : (typeof onClick === "function" ? onClick : undefined);
      kind = options.kind || "outlined";
    }
    const variant = kind === "primary" || kind === "plain" ? kind : "outlined";
    const opts = options && typeof options === "object" ? options : {};
    const node = element("button", label, `start-button start-button-${variant}`);
    node.type = "button";
    if (opts.disabled || opts.enabled === false) node.disabled = true;
    if (opts.ariaLabel) node.setAttribute("aria-label", String(opts.ariaLabel));
    if (typeof onClick === "function") node.addEventListener("click", onClick);
    return node;
  }

  function primaryButton(label, onClick, options) {
    return button(label, "primary", onClick, options);
  }

  function outlinedButton(label, onClick, options) {
    return button(label, "outlined", onClick, options);
  }

  function plainButton(label, onClick, options) {
    return button(label, "plain", onClick, options);
  }

  function heading(title, sentence) {
    const wrap = element("div", undefined, "start-heading");
    const titleText = title && typeof title === "object" ? title.title : title;
    const sentenceText = title && typeof title === "object" ? title.sentence : sentence;
    wrap.append(element("h2", titleText, "start-heading-title"));
    if (sentenceText !== undefined && sentenceText !== null && sentenceText !== "") {
      wrap.append(element("p", sentenceText, "start-sentence"));
    }
    return wrap;
  }

  function steps(items, current, onOpen) {
    if (current && typeof current === "object" && !Array.isArray(current)) {
      onOpen = current.onOpen || current.open;
      current = current.current !== undefined ? current.current : current.id;
    }
    const entries = Array.isArray(items) && items.length ? items : DEFAULT_STEPS;
    const nav = element("nav", undefined, "start-steps-side");
    nav.setAttribute("aria-label", "Getting started steps");
    nav.append(element("h1", "Getting started", "start-steps-title"));
    const list = element("div", undefined, "start-steps-list");
    entries.forEach((entry, index) => {
      const step = entry && typeof entry === "object" ? entry : { title: entry };
      const id = step.id !== undefined && step.id !== null ? String(step.id) : String(index + 1);
      const title = step.title !== undefined && step.title !== null
        ? String(step.title)
        : (step.label !== undefined && step.label !== null ? String(step.label) : "");
      const done = Boolean(step.done);
      const isCurrent = current !== undefined && current !== null && String(current) === id;
      const isLater = !done && !isCurrent;
      const item = element(
        "button",
        undefined,
        "start-step" + (done ? " start-step-done" : "") +
          (isCurrent ? " start-step-current" : "") +
          (isLater ? " start-step-later" : ""),
      );
      item.type = "button";
      item.setAttribute("aria-current", isCurrent ? "step" : "false");
      if (isLater) {
        item.disabled = true;
        item.setAttribute("aria-disabled", "true");
      }
      const number = element("span", done ? "✓" : String(index + 1), "start-step-number");
      item.append(number);
      if (done) item.append(element("span", "Done", "start-sr"));
      item.append(element("span", title, "start-step-label"));
      if (typeof onOpen === "function") {
        item.addEventListener("click", () => {
          if (isLater) return;
          onOpen(id, step);
        });
      }
      list.append(item);
    });
    nav.append(list);
    const hint = element("p", undefined, "start-terminal-hint");
    hint.append(document.createTextNode("Prefer the terminal? Pick up from the same step with "));
    hint.append(element("span", "snodo start", "start-inline-code"));
    nav.append(hint);
    return nav;
  }

  function selectText(node) {
    try {
      let selection = null;
      if (typeof window.getSelection === "function") selection = window.getSelection();
      else if (document && typeof document.getSelection === "function") selection = document.getSelection();
      if (!selection || typeof document.createRange !== "function") return false;
      const range = document.createRange();
      if (typeof range.selectNodeContents === "function") range.selectNodeContents(node);
      else if (typeof range.selectNode === "function") range.selectNode(node);
      else return false;
      if (typeof selection.removeAllRanges === "function") selection.removeAllRanges();
      if (typeof selection.addRange === "function") selection.addRange(range);
      if (typeof node.focus === "function") node.focus();
      return true;
    } catch (_) {
      return false;
    }
  }

  function schedule(callback, delay) {
    const host = typeof window !== "undefined" ? window : globalThis;
    const set = host && typeof host.setTimeout === "function"
      ? host.setTimeout.bind(host)
      : (typeof setTimeout === "function" ? setTimeout : null);
    return set ? set(callback, delay) : null;
  }

  function cancel(timer) {
    if (timer === null || timer === undefined) return;
    const host = typeof window !== "undefined" ? window : globalThis;
    const clear = host && typeof host.clearTimeout === "function"
      ? host.clearTimeout.bind(host)
      : (typeof clearTimeout === "function" ? clearTimeout : null);
    if (clear) clear(timer);
  }

  function command(value, options) {
    const text = value === undefined || value === null ? "" : String(value);
    const opts = options && typeof options === "object" ? options : {};
    const box = element("div", undefined, "start-command");
    const code = element("code", text, "start-command-code");
    const copy = element("button", opts.copyLabel ? String(opts.copyLabel) : "Copy", "start-command-copy");
    copy.type = "button";
    copy.setAttribute(
      "aria-label",
      opts.ariaLabel ? String(opts.ariaLabel) : "Copy the command",
    );
    let resetTimer = null;

    const restore = () => {
      resetTimer = null;
      copy.textContent = opts.copyLabel ? String(opts.copyLabel) : "Copy";
    };

    const copied = () => {
      copy.textContent = "Copied";
      cancel(resetTimer);
      resetTimer = schedule(restore, COPY_RESET_MS);
    };

    copy.addEventListener("click", () => {
      let clipboard = null;
      try {
        if (typeof navigator !== "undefined" && navigator && navigator.clipboard) {
          clipboard = navigator.clipboard;
        } else if (typeof window !== "undefined" && window && window.navigator) {
          clipboard = window.navigator.clipboard;
        }
      } catch (_) {
        clipboard = null;
      }
      if (!clipboard || typeof clipboard.writeText !== "function") {
        selectText(code);
        return;
      }
      let result;
      try {
        result = clipboard.writeText(text);
      } catch (_) {
        selectText(code);
        return;
      }
      if (result && typeof result.then === "function") {
        result.then(copied, () => { selectText(code); });
      } else {
        copied();
      }
    });

    box.append(code, copy);
    return box;
  }

  const MARK_STYLES = {
    fine: { symbol: "✓", label: "Fine", className: "start-mark-fine" },
    attention: { symbol: "!", label: "Attention", className: "start-mark-attention" },
    no_answer: { symbol: "✕", label: "No answer", className: "start-mark-no-answer" },
  };

  function markInfo(mark) {
    const key = String(mark === undefined || mark === null ? "attention" : mark)
      .trim().toLowerCase().replace(/[\s-]+/g, "_");
    if (key === "fine" || key === "ok" || key === "good" || key === "done") {
      return MARK_STYLES.fine;
    }
    if (key === "no_answer" || key === "no" || key === "none" ||
        key === "failed" || key === "error") {
      return MARK_STYLES.no_answer;
    }
    return MARK_STYLES.attention;
  }

  function line(mark, sentence) {
    if (mark && typeof mark === "object") {
      sentence = mark.sentence !== undefined ? mark.sentence : mark.text;
      mark = mark.mark !== undefined ? mark.mark : (mark.kind || mark.state);
    }
    const info = markInfo(mark);
    const row = element("div", undefined, "start-line");
    const badge = element("span", info.symbol, `start-mark ${info.className}`);
    badge.setAttribute("aria-label", info.label);
    row.append(badge);
    row.append(element("span", sentence, "start-line-text"));
    return row;
  }

  function waiting(text) {
    const node = element("p", text, "start-waiting start-sr");
    node.setAttribute("role", "status");
    node.setAttribute("aria-live", "polite");
    node.setAttribute("aria-atomic", "true");
    return node;
  }

  function error(text) {
    const message = text && typeof text === "object" && "message" in text ? text.message : text;
    const node = element("p", message, "start-error");
    node.setAttribute("role", "alert");
    return node;
  }

  const parts = {
    el: element,
    element,
    heading,
    steps,
    stepList: steps,
    stepsList: steps,
    button,
    primary: primaryButton,
    outlined: outlinedButton,
    plain: plainButton,
    primaryButton,
    outlinedButton,
    plainButton,
    command,
    commandBox: command,
    line,
    markLine: line,
    waiting,
    waitingLine: waiting,
    error,
    errorLine: error,
    errorSentence: error,
    COPY_RESET_MS,
  };

  window.snodoStart.parts = parts;
})();
