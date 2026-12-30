/* Panels for the last two getting-started steps: Your agent and Watch it
   work. Text from the server is always inserted as text so it can never
   become markup. Writes go only through the act(path, body) function. */
(() => {
  "use strict";

  window.snodoStart = window.snodoStart || {};
  const parts = window.snodoStart.parts;

  const AGENTS_CONNECT_PATH = "/api/start/agents/connect";
  const CLOUD_CONNECT_PATH = "/api/start/cloud/connect";
  const CLOUD_DECLINE_PATH = "/api/start/cloud/decline";
  const CLOUD_URL = "https://app.snodo.dev/";

  const STAGE_STYLES = {
    done: { mark: "✓", label: "Done" },
    now: { mark: "›", label: "Now" },
    later: { mark: "·", label: "Later" },
    failed: { mark: "✕", label: "Failed" },
  };

  const state = {
    ticked: {},
    goOn: false,
    focusKey: null,
    agentStatus: {},
    agentsError: null,
    cloudDeclined: false,
    cloudBusy: false,
    cloudError: null,
  };

  let projectKey = null;

  function textNode(value) {
    return document.createTextNode(String(value));
  }

  function setStyle(node, name, value) {
    if (node && node.style && typeof node.style === "object") {
      node.style[name] = value;
    }
  }

  function ensureProject(data) {
    const project = data && data.project;
    const key = project && project.path ? String(project.path) : "";
    if (projectKey !== null && key !== projectKey) {
      state.ticked = {};
      state.goOn = false;
      state.agentStatus = {};
      state.agentsError = null;
      state.cloudDeclined = false;
      state.cloudBusy = false;
      state.cloudError = null;
    }
    projectKey = key;
  }

  function captureActiveFocus() {
    try {
      if (typeof document === "undefined" || !document) return;
      const active = document.activeElement;
      if (!active || typeof active.getAttribute !== "function") return;
      const key = active.getAttribute("data-focus-key");
      if (key) state.focusKey = key;
    } catch (_) {
      /* ignore */
    }
  }

  function makeFocusable(node, key) {
    if (!node || !key) return node;
    node.setAttribute("data-focus-key", key);
    const original = node.focus;
    node.focus = function (...args) {
      state.focusKey = key;
      if (typeof original === "function") return original.apply(this, args);
      this.focused = true;
      return undefined;
    };
    if (typeof node.addEventListener === "function") {
      node.addEventListener("focus", () => {
        state.focusKey = key;
      });
    }
    return node;
  }

  function findFocusKey(root, key) {
    const stack = [root];
    while (stack.length) {
      const node = stack.shift();
      if (!node) continue;
      if (
        typeof node.getAttribute === "function" &&
        node.getAttribute("data-focus-key") === key
      ) {
        return node;
      }
      const children = node.children || [];
      for (let index = 0; index < children.length; index += 1) {
        stack.push(children[index]);
      }
    }
    return null;
  }

  function restoreFocus(root) {
    if (!state.focusKey) return;
    const target = findFocusKey(root, state.focusKey);
    if (!target || target.disabled || typeof target.focus !== "function") return;
    try {
      target.focus();
    } catch (_) {
      /* ignore */
    }
  }

  function paint(root, nodes) {
    const list = (Array.isArray(nodes) ? nodes : [nodes]).filter(Boolean);
    if (typeof root.replaceChildren === "function") {
      root.replaceChildren(...list);
    } else {
      root.children = [];
      root.append(...list);
    }
    restoreFocus(root);
    return root;
  }

  function normalizeArgs(data, work, act) {
    const payload = data && typeof data === "object" ? data : {};
    let currentWork = work;
    let action = act;
    if (typeof currentWork === "function" && typeof action !== "function") {
      action = currentWork;
      currentWork = payload.work;
    }
    if (currentWork === undefined || currentWork === null) {
      currentWork = payload.work !== undefined ? payload.work : null;
    }
    if (typeof action !== "function") action = null;
    return { data: payload, work: currentWork || null, act: action };
  }

  function callAct(act, path, body, onSuccess, onError) {
    if (typeof act !== "function") {
      onError(new Error("This action is not available."));
      return;
    }
    let result;
    try {
      result = act(path, body);
    } catch (error) {
      onError(error);
      return;
    }
    if (result && typeof result.then === "function") {
      result.then(
        (value) => {
          try {
            onSuccess(value);
          } catch (error) {
            onError(error);
          }
        },
        (error) => onError(error),
      );
      return;
    }
    onSuccess(result);
  }

  function errorSentence(error, fallback) {
    if (error && typeof error === "object") {
      if (typeof error.error === "string" && error.error) return error.error;
      if (typeof error.message === "string" && error.message) return error.message;
    }
    if (typeof error === "string" && error) return error;
    return fallback;
  }

  function errorResult(value) {
    return Boolean(
      value &&
        typeof value === "object" &&
        typeof value.error === "string" &&
        value.error,
    );
  }

  function stepDone(data, id) {
    const steps = data && Array.isArray(data.steps) ? data.steps : [];
    for (let index = 0; index < steps.length; index += 1) {
      const step = steps[index];
      if (step && String(step.id || "") === id) return Boolean(step.done);
    }
    return false;
  }

  function agentsOf(data) {
    return data && Array.isArray(data.agents) ? data.agents : [];
  }

  function agentName(agent) {
    return String((agent && agent.name) || "");
  }

  function agentState(agent) {
    const name = agentName(agent);
    const override = state.agentStatus[name];
    if (override === "connected" || override === "connected_before") {
      return "connected";
    }
    if (override === "left_alone") return "unreadable";
    return String((agent && agent.state) || "");
  }

  function isTicked(name) {
    if (state.ticked[name] === undefined) return true;
    return Boolean(state.ticked[name]);
  }

  function displayFolder(data) {
    const project = data && data.project;
    const raw = project && project.path ? String(project.path) : "";
    const home = data && data.home ? String(data.home) : "";
    if (!raw) return "";
    if (home) {
      const cleanHome = home.replace(/\/+$/, "");
      if (cleanHome && raw === cleanHome) return "~";
      if (cleanHome && raw.indexOf(cleanHome + "/") === 0) {
        return "~" + raw.slice(cleanHome.length);
      }
    }
    return raw;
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

  function selectText(node) {
    try {
      let selection = null;
      if (typeof window !== "undefined" && typeof window.getSelection === "function") {
        selection = window.getSelection();
      } else if (typeof document !== "undefined" && document && typeof document.getSelection === "function") {
        selection = document.getSelection();
      }
      if (!selection || typeof document.createRange !== "function") return false;
      const range = document.createRange();
      if (typeof range.selectNodeContents === "function") {
        range.selectNodeContents(node);
      } else if (typeof range.selectNode === "function") {
        range.selectNode(node);
      } else {
        return false;
      }
      if (typeof selection.removeAllRanges === "function") selection.removeAllRanges();
      if (typeof selection.addRange === "function") selection.addRange(range);
      if (typeof node.focus === "function") node.focus();
      return true;
    } catch (_) {
      return false;
    }
  }

  function copyButton(value, source, label, focusKey) {
    const text = value === undefined || value === null ? "" : String(value);
    const button = parts.outlinedButton(label, () => {}, { ariaLabel: label });
    makeFocusable(button, focusKey);
    let resetTimer = null;

    const restore = () => {
      resetTimer = null;
      button.textContent = label;
    };

    const copied = () => {
      button.textContent = "Copied";
      cancel(resetTimer);
      resetTimer = schedule(restore, parts.COPY_RESET_MS || 1600);
    };

    button.addEventListener("click", () => {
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
        selectText(source);
        return;
      }
      let result;
      try {
        result = clipboard.writeText(text);
      } catch (_) {
        selectText(source);
        return;
      }
      if (result && typeof result.then === "function") {
        result.then(copied, () => {
          selectText(source);
        });
      } else {
        copied();
      }
    });

    return button;
  }

  function externalLink(href, label) {
    const link = parts.el("a", label);
    link.setAttribute("href", href);
    link.setAttribute("target", "_blank");
    link.setAttribute("rel", "noopener noreferrer");
    return link;
  }

  function linkCard(title, sentence, href) {
    const link = parts.el("a", undefined, "start-link-card");
    link.setAttribute("href", href);
    link.append(parts.el("span", title, "start-link-title"));
    link.append(parts.el("span", sentence, "start-link-text"));
    return link;
  }

  function go(key, hash, options) {
    if (options && typeof options === "object") {
      if (typeof options.go === "function") {
        options.go(key);
        return;
      }
      if (typeof options.navigate === "function") {
        options.navigate(hash);
        return;
      }
      if (typeof options.onNavigate === "function") {
        options.onNavigate(key);
        return;
      }
    }
    const ns = typeof window !== "undefined" ? window.snodoStart : null;
    if (ns && typeof ns.go === "function") {
      ns.go(key);
      return;
    }
    try {
      if (typeof window !== "undefined" && window.location) {
        window.location.hash = hash;
      }
    } catch (_) {
      /* ignore */
    }
    try {
      if (
        typeof window !== "undefined" &&
        typeof window.dispatchEvent === "function" &&
        typeof CustomEvent === "function"
      ) {
        window.dispatchEvent(
          new CustomEvent("snodo-start-go", { detail: { step: key, hash } }),
        );
      }
    } catch (_) {
      /* ignore */
    }
  }

  function agentRow(agent, syncConnect) {
    const name = agentName(agent);
    const kind = agentState(agent);
    const row = parts.el("div", undefined, "start-agent-row");
    const text = parts.el("span", undefined, "start-agent-text");
    text.append(parts.el("span", name, "start-agent-title"));

    if (kind === "new") {
      row.className = "start-agent-row start-agent-row-new";
      const label = parts.el("label", undefined, "start-agent-row");
      const input = parts.el("input", undefined, "start-agent-check");
      input.type = "checkbox";
      input.checked = isTicked(name);
      input.setAttribute("aria-label", "Connect " + name);
      makeFocusable(input, "agent:" + name);
      input.addEventListener("change", () => {
        state.ticked[name] = Boolean(input.checked);
        if (typeof syncConnect === "function") syncConnect();
      });
      text.append(parts.el("span", "No entry for this project yet", "start-agent-note"));
      label.append(input, text);
      return label;
    }

    if (kind === "connected") {
      const mark = parts.el("span", "✓", "start-agent-mark start-mark-fine");
      mark.setAttribute("aria-label", "Connected");
      text.append(parts.el("span", "Connected already", "start-agent-note"));
      row.append(mark, text);
      return row;
    }

    const mark = parts.el("span", "!", "start-agent-mark start-mark-attention");
    mark.setAttribute("aria-label", "Left alone");
    text.append(
      parts.el(
        "span",
        "Its config could not be read, so it stays as it is",
        "start-agent-note",
      ),
    );
    row.append(mark, text);
    return row;
  }

  function renderYourAgent(root, data, work, act, options) {
    const agents = agentsOf(data);
    const connected = agents.filter((agent) => agentState(agent) === "connected");
    const showAfterwards = state.goOn || stepDone(data, "your_agent");

    if (showAfterwards) {
      const nodes = [];
      const connectedNames = connected.map(agentName).filter(Boolean);
      const folder = displayFolder(data);
      let sentence;
      if (connectedNames.length === 1) {
        sentence = `${connectedNames[0]} is connected. Start it again in the project folder:`;
      } else if (connectedNames.length > 1) {
        sentence = `${connectedNames.join(", ")} are connected. Start them again in the project folder:`;
      } else {
        sentence = "Start your agent again in the project folder:";
      }
      if (!folder) sentence = "Choose a project first.";
      nodes.push(parts.heading("Now ask your agent", sentence));

      if (folder) {
        let targets = connected;
        if (!targets.length) {
          targets = agents.filter(
            (agent) => agentState(agent) === "new" && isTicked(agentName(agent)),
          );
        }
        if (!targets.length) targets = agents;
        const withCommand = targets.filter(
          (agent) => agent && agent.start_command,
        );
        const commands = withCommand.length
          ? withCommand.map((agent) => `cd ${folder} && ${agent.start_command}`)
          : [`cd ${folder}`];
        commands.forEach((command, index) => {
          const wrap = parts.el("div");
          setStyle(wrap, "marginBottom", "26px");
          const box = parts.command(command);
          const children = box.children || [];
          for (let position = 0; position < children.length; position += 1) {
            const child = children[position];
            if (child && child.tagName === "button") {
              makeFocusable(child, "copy-command:" + index);
              break;
            }
          }
          wrap.append(box);
          nodes.push(wrap);
        });
      }

      const texts = data.texts && typeof data.texts === "object" ? data.texts : null;
      if (texts) {
        const cards = [
          {
            title: "Say this to it",
            note: "Change the words if you want something else.",
            value: texts.first,
            key: "copy-text:first",
          },
          {
            title: "Then try this one",
            note: "It goes against a written decision of the project, so a check should say no.",
            value: texts.second,
            key: "copy-text:second",
          },
        ];
        cards.forEach((card) => {
          if (card.value === undefined || card.value === null) return;
          const node = parts.el("div", undefined, "start-text-card");
          node.append(parts.el("h3", card.title, "start-text-title"));
          node.append(parts.el("p", card.note, "start-text-note"));
          const quote = parts.el("div", undefined, "start-quote");
          const paragraph = parts.el("p", card.value);
          setStyle(paragraph, "whiteSpace", "pre-wrap");
          quote.append(paragraph);
          node.append(quote);
          node.append(
            copyButton(card.value, quote, "Copy the text", card.key),
          );
          nodes.push(node);
        });
      }

      const actions = parts.el("div", undefined, "start-button-row");
      const watchButton = parts.primaryButton("Watch it work", () => {
        go("watch", "#/start/watch", options);
      });
      makeFocusable(watchButton, "agent-watch");
      actions.append(watchButton);
      nodes.push(actions);

      paint(root, nodes);
      return;
    }

    const nodes = [parts.heading(
      "Connect the agent you use",
      "Your own agent talks to you and hands the work to snodo. We found these on this computer.",
    )];

    if (!agents.length) {
      const note = parts.el("p", undefined, "start-note");
      note.append(textNode("No agent was found on this computer. "));
      note.append(parts.el("span", "snodo install", "start-inline-code"));
      note.append(textNode(" connects one later."));
      nodes.push(note);
      if (state.agentsError) nodes.push(parts.error(state.agentsError));
      const actions = parts.el("div", undefined, "start-button-row");
      const skip = parts.outlinedButton("I'll do it myself", () => {
        state.goOn = true;
        state.agentsError = null;
        renderYourAgent(root, data, work, act, options);
      });
      makeFocusable(skip, "agent-skip");
      actions.append(skip);
      nodes.push(actions);
      paint(root, nodes);
      return;
    }

    const list = parts.el("div", undefined, "start-agent-list");
    const newAgents = [];
    agents.forEach((agent) => {
      if (agentState(agent) === "new") newAgents.push(agent);
    });

    const connectButton = parts.primaryButton("Connect", () => {}, {});
    makeFocusable(connectButton, "agent-connect");

    const tickedNames = () =>
      newAgents
        .map(agentName)
        .filter((name) => name && isTicked(name));

    const syncConnect = () => {
      const names = tickedNames();
      if (names.length === 1) {
        connectButton.textContent = "Connect " + names[0];
      } else if (names.length > 1) {
        connectButton.textContent = "Connect " + names.length + " agents";
      } else {
        connectButton.textContent = "Connect";
      }
      connectButton.disabled = names.length === 0;
    };

    agents.forEach((agent) => {
      list.append(agentRow(agent, syncConnect));
    });
    nodes.push(list);
    nodes.push(
      parts.el(
        "p",
        "snodo adds one entry to the agent's own config. Everything else in it stays the same.",
        "start-note",
      ),
    );
    if (state.agentsError) nodes.push(parts.error(state.agentsError));

    const actions = parts.el("div", undefined, "start-button-row");

    const connect = () => {
      const names = tickedNames();
      if (!names.length) return;
      state.agentsError = null;
      const finish = (result) => {
        if (errorResult(result)) {
          state.agentsError = result.error;
          renderYourAgent(root, data, work, act, options);
          return;
        }
        if (result && typeof result === "object" && Array.isArray(result.agents)) {
          result.agents.forEach((item) => {
            const name = String((item && item.name) || "");
            if (!name) return;
            state.agentStatus[name] = String((item && item.status) || "");
          });
        }
        state.goOn = true;
        renderYourAgent(root, data, work, act, options);
      };
      const fail = (error) => {
        state.agentsError = errorSentence(
          error,
          "The agents could not be connected.",
        );
        renderYourAgent(root, data, work, act, options);
      };
      callAct(
        act,
        AGENTS_CONNECT_PATH,
        { names },
        finish,
        fail,
      );
    };

    connectButton.addEventListener("click", connect);
    syncConnect();

    const skip = parts.outlinedButton("I'll do it myself", () => {
      state.goOn = true;
      state.agentsError = null;
      renderYourAgent(root, data, work, act, options);
    });
    makeFocusable(skip, "agent-skip");
    actions.append(connectButton, skip);
    nodes.push(actions);
    paint(root, nodes);
  }

  function yourAgent(data, work, act, options) {
    const args = normalizeArgs(data, work, act);
    ensureProject(args.data);
    captureActiveFocus();
    const root = parts.el("div", undefined, "start-panel start-agent-panel");
    renderYourAgent(root, args.data, args.work, args.act, options);
    return root;
  }

  function buildCloud(data, work, act, repaint) {
    const cloud = data.cloud && typeof data.cloud === "object" ? data.cloud : {};
    if (cloud.on === true) {
      const sentence = parts.el("p", undefined, "start-cloud-note");
      sentence.append(textNode("snodo cloud is on: new runs appear at "));
      sentence.append(externalLink(CLOUD_URL, CLOUD_URL));
      sentence.append(textNode("."));
      return [sentence];
    }
    if (cloud.declined === true || state.cloudDeclined) return [];

    const card = parts.el("div", undefined, "start-cloud");
    const title = parts.el("h3", "Follow your runs from anywhere", "start-cloud-title");
    title.append(parts.el("span", "optional", "start-optional"));
    card.append(title);

    const text = parts.el("p", undefined, "start-cloud-text");
    text.append(textNode("Create a free account and follow your runs from "));
    text.append(externalLink(CLOUD_URL, "snodo cloud"));
    text.append(textNode(", and much more."));
    card.append(text);
    card.append(
      parts.el(
        "p",
        "When connected, records of your tasks and checks are sent. Your code stays here, except where an answer quotes it.",
        "start-cloud-note",
      ),
    );

    if (work && work.name === "cloud") {
      if (work.running) {
        card.append(
          parts.el(
            "p",
            "Waiting for the sign-in in the terminal.",
            "start-cloud-note",
          ),
        );
        const lines = Array.isArray(work.lines) ? work.lines : [];
        lines.forEach((line) => {
          card.append(parts.el("p", line, "start-cloud-note"));
        });
      } else {
        if (work.error) card.append(parts.error(work.error));
        const result = work.result;
        if (result && (result.ok || result.signed_in)) {
          card.append(parts.el("p", "Signed in to snodo cloud.", "start-cloud-note"));
        } else if (result && result.message) {
          card.append(parts.el("p", result.message, "start-cloud-note"));
        }
      }
    }

    if (state.cloudError) card.append(parts.error(state.cloudError));

    const actions = parts.el("div", undefined, "start-button-row");
    const busy = Boolean(state.cloudBusy) || Boolean(work && work.name === "cloud" && work.running);
    const connect = parts.outlinedButton(
      "Connect this computer",
      () => {
        if (state.cloudBusy) return;
        state.cloudBusy = true;
        state.cloudError = null;
        repaint();
        const finish = (result) => {
          state.cloudBusy = false;
          if (errorResult(result)) state.cloudError = result.error;
          repaint();
        };
        const fail = (error) => {
          state.cloudBusy = false;
          state.cloudError = errorSentence(
            error,
            "The sign-in could not be started.",
          );
          repaint();
        };
        callAct(act, CLOUD_CONNECT_PATH, {}, finish, fail);
      },
      { disabled: busy },
    );
    makeFocusable(connect, "cloud-connect");

    const decline = parts.plainButton(
      "No, thanks",
      () => {
        state.cloudDeclined = true;
        state.cloudError = null;
        repaint();
        const finish = (result) => {
          if (errorResult(result)) {
            state.cloudDeclined = false;
            state.cloudError = result.error;
          }
          repaint();
        };
        const fail = (error) => {
          state.cloudDeclined = false;
          state.cloudError = errorSentence(
            error,
            "The answer could not be remembered.",
          );
          repaint();
        };
        callAct(act, CLOUD_DECLINE_PATH, {}, finish, fail);
      },
    );
    makeFocusable(decline, "cloud-decline");

    actions.append(connect, decline);
    card.append(actions);
    return [card];
  }

  function renderWatch(root, data, work, act, options) {
    const nodes = [];
    const arrived = data && data.arrived;

    if (arrived && typeof arrived === "object" && !Array.isArray(arrived)) {
      nodes.push(
        parts.heading(
          "Your first task is running",
          "You're all set. The dashboard shows every check and what it says.",
        ),
      );
      const box = parts.el("div", undefined, "start-stages");
      box.setAttribute("role", "status");
      box.append(parts.el("p", arrived.text, "start-task-text"));
      const stages = Array.isArray(arrived.stages) ? arrived.stages : [];
      stages.forEach((stage) => {
        const rawState = String((stage && stage.state) || "later")
          .trim()
          .toLowerCase();
        const kind = STAGE_STYLES[rawState] ? rawState : "later";
        const info = STAGE_STYLES[kind];
        const row = parts.el(
          "div",
          undefined,
          "start-stage start-stage-" + kind,
        );
        const mark = parts.el("span", info.mark, "start-stage-mark");
        mark.setAttribute("aria-label", info.label);
        row.append(mark);
        row.append(
          parts.el("span", String((stage && stage.name) || ""), "start-stage-name"),
        );
        row.append(
          parts.el("span", String((stage && stage.note) || ""), "start-stage-note"),
        );
        if (kind === "failed") {
          row.append(parts.el("span", "Failed", "start-sr"));
        }
        box.append(row);
      });
      nodes.push(box);

      const actions = parts.el("div", undefined, "start-actions");
      const open = parts.primaryButton("Open it in the dashboard", () => {
        go("now", "#/now", options);
      });
      makeFocusable(open, "open-now");
      actions.append(open);
      nodes.push(actions);
    } else {
      nodes.push(
        parts.heading(
          "Watch it work",
          "Everything is ready. As soon as your agent sends a task, it shows up here.",
        ),
      );
      const status = parts.el("div", undefined, "start-status");
      status.setAttribute("role", "status");
      status.append(parts.el("span", undefined, "start-status-dot"));
      const statusText = parts.el("div", undefined, "start-status-text");
      statusText.append(
        parts.el("div", "Waiting for the first task", "start-status-title"),
      );
      const connectedNames = agentsOf(data)
        .filter((agent) => agentState(agent) === "connected")
        .map(agentName)
        .filter(Boolean);
      const detail = connectedNames.length
        ? `Nothing has arrived from ${connectedNames.join(", ")} yet.`
        : "Nothing has arrived yet.";
      statusText.append(parts.el("div", detail, "start-status-detail"));
      status.append(statusText);
      nodes.push(status);

      const links = parts.el("div", undefined, "start-links");
      links.append(
        linkCard("Now", "The work, as it happens", "#/now"),
      );
      links.append(
        linkCard(
          "House rules",
          "Each check, and what it does to a task",
          "#/protocol",
        ),
      );
      nodes.push(links);
    }

    const repaint = () => {
      renderWatch(root, data, work, act, options);
    };
    buildCloud(data, work, act, repaint).forEach((node) => nodes.push(node));
    paint(root, nodes);
  }

  function watchItWork(data, work, act, options) {
    const args = normalizeArgs(data, work, act);
    ensureProject(args.data);
    captureActiveFocus();
    const root = parts.el("div", undefined, "start-panel start-agent-panel");
    renderWatch(root, args.data, args.work, args.act, options);
    return root;
  }

  const agent = {
    yourAgent,
    your_agent: yourAgent,
    watchItWork,
    watch: watchItWork,
    watch_it_work: watchItWork,
  };

  window.snodoStart.agent = agent;
})();
