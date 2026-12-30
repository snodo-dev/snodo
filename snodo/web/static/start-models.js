/* Getting-started panels for the steps Model access and Models.  Server text
   is always put in as text, never as markup.  No request is made except
   through the act function the page gives the panel. */
(() => {
  "use strict";

  window.snodoStart = window.snodoStart || {};
  const parts = window.snodoStart.parts;

  const USE_KEY_PATH = "/api/start/models/use-key";
  const CHECK_PATH = "/api/start/models/check";
  const CHOOSE_PATH = "/api/start/models/choose";

  const OTHER_LABELS = {
    anthropic: "Anthropic",
    deepseek: "DeepSeek",
    google: "Google",
    openai: "OpenAI",
  };

  const state = {
    access: {
      provider: null,
      picked: null,
      pickedKeyMissing: false,
      focus: null,
      lastRoot: null,
    },
    models: {
      autoUseKey: false,
      autoCheck: false,
      useKeyProvider: null,
      openRole: null,
      selected: {},
      focus: null,
      lastRoot: null,
    },
  };

  function isObject(value) {
    return Boolean(value) && typeof value === "object" && !Array.isArray(value);
  }

  function stringOf(value, fallback) {
    if (value === undefined || value === null) return fallback === undefined ? "" : fallback;
    return String(value);
  }

  function displayProvider(name) {
    const raw = stringOf(name).trim();
    if (!raw) return "";
    const key = raw.toLowerCase();
    if (Object.prototype.hasOwnProperty.call(OTHER_LABELS, key)) return OTHER_LABELS[key];
    return raw.slice(0, 1).toUpperCase() + raw.slice(1);
  }

  function displayUrl(url) {
    return stringOf(url)
      .replace(/^https?:\/\//i, "")
      .replace(/\/+$/, "");
  }

  function storedProviders(data) {
    const safeData = isObject(data) ? data : {};
    const access = isObject(safeData.access) ? safeData.access : {};
    if (!Array.isArray(access.stored)) return [];
    return access.stored.map((item) => stringOf(item)).filter(Boolean);
  }

  function goToStep(key, hash, options) {
    if (isObject(options)) {
      if (typeof options.go === "function") {
        options.go(key);
        return;
      }
      if (typeof options.navigate === "function") {
        options.navigate(hash);
        return;
      }
    }
    try {
      if (
        typeof window !== "undefined" &&
        window.snodoStart &&
        typeof window.snodoStart.go === "function"
      ) {
        window.snodoStart.go(key);
        return;
      }
    } catch (_) {
      /* moving to another step is the page's job */
    }
    try {
      if (typeof window !== "undefined" && window.location) {
        window.location.hash = hash;
      }
    } catch (_) {
      /* ignore */
    }
  }

  function childrenOf(node) {
    if (!node) return [];
    if (Array.isArray(node.children)) return node.children;
    if (node.children && typeof node.children.length === "number") {
      return Array.from(node.children);
    }
    return [];
  }

  function allNodes(root) {
    if (!root) return [];
    const result = [];
    const stack = [root];
    while (stack.length) {
      const node = stack.pop();
      if (!node) continue;
      result.push(node);
      const children = childrenOf(node);
      for (let index = children.length - 1; index >= 0; index -= 1) {
        stack.push(children[index]);
      }
    }
    return result;
  }

  function focusKeyOf(node) {
    if (!node || typeof node.getAttribute !== "function") return null;
    const key = node.getAttribute("data-start-focus");
    return key ? String(key) : null;
  }

  function focusedKeyIn(root) {
    let found = null;
    for (const node of allNodes(root)) {
      if (node && node.focused === true) {
        const key = focusKeyOf(node);
        if (key) found = key;
      }
    }
    return found;
  }

  function activeKey() {
    try {
      if (typeof document !== "undefined" && document.activeElement) {
        return focusKeyOf(document.activeElement);
      }
    } catch (_) {
      return null;
    }
    return null;
  }

  function captureFocus(oldRoot, storedKey) {
    return focusedKeyIn(oldRoot) || storedKey || activeKey() || null;
  }

  function restoreFocus(focusables, key) {
    if (!key) return;
    let target = null;
    for (const entry of focusables) {
      if (entry && entry.key === key) target = entry.node;
    }
    if (!target || typeof target.focus !== "function") return;
    try {
      target.focus();
    } catch (_) {
      /* focus is best effort */
    }
    try {
      if (typeof Promise !== "undefined" && typeof Promise.resolve === "function") {
        Promise.resolve().then(() => {
          try {
            target.focus();
          } catch (_) {
            /* focus is best effort */
          }
        });
      }
    } catch (_) {
      /* focus is best effort */
    }
  }

  function errorText(value) {
    if (typeof value === "string") return value.trim() ? value : "";
    if (isObject(value)) {
      if (typeof value.error === "string" && value.error.trim()) return value.error;
    }
    return "";
  }

  function thrownText(error) {
    if (error && typeof error === "object" && typeof error.message === "string") {
      return error.message;
    }
    return stringOf(error);
  }

  function runAct(act, path, body, done) {
    let result;
    try {
      result = act(path, body);
    } catch (error) {
      done(thrownText(error) || "The action could not be completed.");
      return;
    }
    if (result && typeof result.then === "function") {
      result.then(
        (value) => done(errorText(value), value),
        (error) => done(thrownText(error) || "The action could not be completed."),
      );
      return;
    }
    done(errorText(result), result);
  }

  function workLines(linesNode, lines) {
    if (!Array.isArray(lines) || !lines.length) return null;
    const box = parts.el("div", undefined, "start-lines");
    for (const line of lines) {
      box.append(parts.el("p", stringOf(line), "start-line-text"));
    }
    linesNode.push(box);
    return box;
  }

  function triesBlock(linesNode, tries) {
    if (!Array.isArray(tries) || !tries.length) return null;
    const box = parts.el("div", undefined, "start-lines");
    let added = 0;
    for (const entry of tries) {
      if (!isObject(entry)) continue;
      const model = stringOf(entry.model);
      const reason = stringOf(entry.reason);
      const sentence = reason ? `${model}: ${reason}` : `${model} answered`;
      box.append(parts.line(reason ? "no answer" : "fine", sentence));
      added += 1;
    }
    if (!added) return null;
    linesNode.push(box);
    return box;
  }

  function modelAccessPanel(data, work, act) {
    const safeData = isObject(data) ? data : {};
    const access = isObject(safeData.access) ? safeData.access : {};
    const free = Array.isArray(access.free) ? access.free.filter(isObject) : [];
    const other = Array.isArray(access.other)
      ? access.other.map((item) => stringOf(item)).filter(Boolean)
      : [];
    const bucket = state.access;
    const root = parts.el("div", undefined, "start-panel start-panel-model-access");
    const call = typeof act === "function" ? act : function () {};
    const currentWork = isObject(work) ? work : null;
    let localError = "";

    function chosenProvider() {
      const name = bucket.provider;
      if (name === null || name === undefined || String(name) === "") return null;
      const wanted = String(name);
      const entry = free.find((item) => stringOf(item.name) === wanted);
      if (entry) return { kind: "free", name: stringOf(entry.name), entry };
      return { kind: "other", name: wanted, entry: null };
    }

    function commandFor(name) {
      return `snodo config add ${name}`;
    }

    function pickProvider(name) {
      const stored = storedProviders(safeData);
      bucket.provider = name;
      bucket.picked = name;
      bucket.pickedKeyMissing = stored.indexOf(name) === -1;
      state.models.useKeyProvider = null;
    }

    function repaint(forcedKey) {
      const key = forcedKey !== undefined
        ? forcedKey
        : captureFocus(bucket.lastRoot || root, bucket.focus);
      if (key) bucket.focus = key;
      const focusables = [];
      const remember = (node, focusKey) => {
        if (!focusKey) return node;
        node.setAttribute("data-start-focus", focusKey);
        if (typeof node.addEventListener === "function") {
          node.addEventListener("focus", () => {
            bucket.focus = focusKey;
          });
        }
        focusables.push({ key: focusKey, node });
        return node;
      };

      const nodes = [];
      const choice = chosenProvider();

      if (!choice) {
        nodes.push(parts.heading(
          "Get snodo ready",
          "An agent writes the code, and separate checks decide whether it goes in. " +
            "In six short steps you connect your models, a project and the agent you already use.",
        ));

        const notice = parts.el("div", undefined, "start-notice");
        notice.append(parts.el(
          "span",
          "You don't need snodo cloud to use snodo.",
          "start-notice-title",
        ));
        notice.append(document.createTextNode(" It runs on this computer, with your own models."));
        nodes.push(notice);

        const cards = parts.el("div", undefined, "start-cards");
        const freeCard = parts.el("div", undefined, "start-card");
        freeCard.append(parts.el("h3", "Free models", "start-card-title"));
        freeCard.append(parts.el(
          "p",
          "With your own free key from NVIDIA or OpenRouter. An easy way to try snodo.",
          "start-card-text",
        ));
        const freeActions = parts.el("div", undefined, "start-card-actions");
        for (const entry of free) {
          const name = stringOf(entry.name);
          if (!name) continue;
          const label = stringOf(entry.label, name);
          const button = parts.outlinedButton(label, () => {
            pickProvider(name);
            bucket.focus = "check-now";
            repaint("check-now");
          });
          button.className = "start-button start-button-outlined start-button-provider";
          remember(button, `provider:${name}`);
          freeActions.append(button);
        }
        freeCard.append(freeActions);
        cards.append(freeCard);

        const otherCard = parts.el("div", undefined, "start-card");
        otherCard.append(parts.el("h3", "Another provider", "start-card-title"));
        otherCard.append(parts.el(
          "p",
          "OpenAI, Google, DeepSeek and others, with an API key you already have.",
          "start-card-text",
        ));
        const chooseOther = parts.outlinedButton("Choose a provider", () => {
          if (!other.length) return;
          const preferred = other.indexOf("openai") !== -1 ? "openai" : other[0];
          pickProvider(preferred);
          bucket.focus = "other-select";
          repaint("other-select");
        }, { disabled: other.length === 0 });
        chooseOther.className = "start-button start-button-outlined start-button-provider";
        remember(chooseOther, "provider:other");
        otherCard.append(chooseOther);
        cards.append(otherCard);
        nodes.push(cards);

        const note = parts.el("p", undefined, "start-note");
        note.append(document.createTextNode(
          "When a task runs, the files the models need to read are sent to the provider you choose. " +
            "Your team has a config in snodo cloud? Run ",
        ));
        note.append(parts.el("span", "snodo cloud login", "start-inline-code"));
        note.append(document.createTextNode(", then "));
        note.append(parts.el("span", "snodo config pull", "start-inline-code"));
        note.append(document.createTextNode("."));
        nodes.push(note);
      } else {
        const providerName = choice.name;
        const freeEntry = choice.kind === "free" ? choice.entry : null;
        const label = freeEntry
          ? stringOf(freeEntry.label, providerName)
          : displayProvider(providerName);
        const sentence = freeEntry && stringOf(freeEntry.limits).trim()
          ? stringOf(freeEntry.limits)
          : "The key stays on this computer.";
        nodes.push(parts.heading(`Add your ${label} key`, sentence));

        if (choice.kind === "other") {
          const field = parts.el("label", undefined, "start-field");
          field.append(parts.el("span", "Provider", "start-field-label"));
          const select = parts.el("select", undefined, "start-select");
          const names = other.slice();
          if (providerName && names.indexOf(providerName) === -1) names.push(providerName);
          if (!names.length) names.push(providerName);
          for (const name of names) {
            const option = parts.el("option", displayProvider(name));
            option.value = name;
            option.setAttribute("value", name);
            if (name === providerName) option.selected = true;
            select.append(option);
          }
          select.value = providerName;
          select.addEventListener("change", () => {
            pickProvider(stringOf(select.value, providerName));
            bucket.focus = "other-select";
            repaint("other-select");
          });
          remember(select, "other-select");
          field.append(select);
          nodes.push(field);
        }

        const list = parts.el("ol", undefined, "start-numbered");
        const addStep = (index, title, detail, extra) => {
          const item = parts.el("li", undefined, "start-numbered-item");
          const number = parts.el("span", String(index), "start-numbered-index");
          number.setAttribute("aria-hidden", "true");
          const body = parts.el("div", undefined, "start-numbered-body");
          body.append(parts.el("p", title, "start-numbered-title"));
          if (detail) body.append(parts.el("p", detail, "start-numbered-detail"));
          if (extra) body.append(extra);
          item.append(number, body);
          list.append(item);
        };

        if (freeEntry) {
          let linkNode = null;
          const url = stringOf(freeEntry.key_url).trim();
          if (url) {
            const link = parts.el("a", displayUrl(url) || url);
            if (/^https?:\/\//i.test(url)) {
              link.href = url;
              link.setAttribute("href", url);
            }
            remember(link, "key-link");
            linkNode = link;
          }
          addStep(
            1,
            `Get a free key from ${label}`,
            linkNode ? "" : "Look in your account on the provider's website.",
            linkNode,
          );
        } else {
          addStep(
            1,
            "Have your API key ready",
            "Where do I find it? Look in your account on the provider's website.",
            null,
          );
        }
        addStep(
          2,
          "Type this in a terminal",
          "It asks for the key there, so the key never passes through the browser.",
          parts.command(commandFor(providerName)),
        );
        nodes.push(list);

        const useWork = currentWork && currentWork.name === "use-key" ? currentWork : null;
        const result = useWork && isObject(useWork.result) ? useWork.result : null;
        const running = Boolean(useWork && useWork.running);

        if (localError) nodes.push(parts.error(localError));
        if (useWork && useWork.error) nodes.push(parts.error(useWork.error));

        if (useWork && running) {
          workLines(nodes, useWork.lines);
        }
        if (result) {
          if (result.key_refused) {
            const notice = parts.el("div", undefined, "start-notice start-notice-attention");
            notice.append(parts.el(
              "p",
              stringOf(result.sentence, "The provider refused the key; get another key."),
            ));
            notice.append(parts.command(commandFor(providerName)));
            nodes.push(notice);
            triesBlock(nodes, result.tries);
          } else if (result.ok) {
            nodes.push(parts.line(
              "fine",
              stringOf(result.sentence, "The model answered and was saved for every role."),
            ));
            triesBlock(nodes, result.tries);
          } else {
            const notice = parts.el("div", undefined, "start-notice start-notice-attention");
            notice.append(parts.el("p", stringOf(result.sentence, "No model answered.")));
            notice.append(parts.command(commandFor(providerName)));
            nodes.push(notice);
            triesBlock(nodes, result.tries);
          }
        }

        const done = Boolean(result && result.ok && !running);
        if (!done) {
          const status = parts.el("div", undefined, "start-status");
          status.setAttribute("role", "status");
          status.append(parts.el("span", undefined, "start-status-dot"));
          const text = parts.el("span", undefined, "start-status-text");
          text.append(parts.el("span", "Waiting for the key.", "start-status-title"));
          text.append(document.createTextNode(" "));
          text.append(parts.el(
            "span",
            "This page notices it by itself.",
            "start-status-detail",
          ));
          status.append(text);
          const check = parts.outlinedButton("Check now", () => {
            bucket.focus = "check-now";
            localError = "";
            repaint("check-now");
            runAct(call, USE_KEY_PATH, { provider: providerName }, (error, answer) => {
              if (!error && !(isObject(answer) && answer.waiting === true)) {
                state.models.autoUseKey = true;
              }
              if (error) {
                localError = error;
                repaint("check-now");
              }
            });
          }, { disabled: running });
          remember(check, "check-now");
          status.append(check);
          nodes.push(status);
        } else if (result && result.model) {
          nodes.push(parts.line("fine", `Saved model: ${stringOf(result.model)}`));
        }

        const chooseElse = parts.plainButton("Choose something else", () => {
          const first = free.length ? `provider:${stringOf(free[0].name)}` : "provider:other";
          bucket.provider = null;
          bucket.picked = null;
          bucket.pickedKeyMissing = false;
          localError = "";
          bucket.focus = first;
          repaint(first);
        });
        remember(chooseElse, "choose-else");
        nodes.push(chooseElse);
      }

      root.replaceChildren(...nodes);
      bucket.lastRoot = root;
      restoreFocus(focusables, key);
    }

    repaint();
    return root;
  }

  function modelsPanel(data, work, act, options) {
    const safeData = isObject(data) ? data : {};
    const modelsData = isObject(safeData.models) ? safeData.models : {};
    const dataRoles = Array.isArray(modelsData.roles)
      ? modelsData.roles.filter(isObject)
      : [];
    const bucket = state.models;
    const root = parts.el("div", undefined, "start-panel start-panel-models");
    const call = typeof act === "function" ? act : function () {};
    const currentWork = isObject(work) ? work : null;
    const useWork = currentWork && currentWork.name === "use-key" ? currentWork : null;
    const checkWork = currentWork && currentWork.name === "check" ? currentWork : null;
    const useRunning = Boolean(useWork && useWork.running);
    const checkRunning = Boolean(checkWork && checkWork.running);
    const running = useRunning || checkRunning;
    const useResult = useWork && isObject(useWork.result) ? useWork.result : null;
    const checkResult = checkWork && isObject(checkWork.result) ? checkWork.result : null;
    const useFailed = Boolean(useResult && !useResult.ok);
    const resultMatchesModels = checkResultFitsData(checkResult);
    const result = resultMatchesModels ? checkResult : null;
    const resultRoles = result && Array.isArray(result.roles)
      ? result.roles.filter(isObject)
      : [];
    const choices = result && Array.isArray(result.choices)
      ? result.choices.filter(isObject)
      : [];
    let localError = "";

    function checkResultFitsData(res) {
      if (!isObject(res)) return true;
      if (!dataRoles.length) return true;
      const checked = Array.isArray(res.roles) ? res.roles.filter(isObject) : [];
      if (!checked.length) return true;
      const configured = new Map();
      for (const item of dataRoles) {
        configured.set(stringOf(item.role), stringOf(item.model));
      }
      for (const item of checked) {
        const role = stringOf(item.role);
        if (!configured.has(role)) return false;
        if (configured.get(role) !== stringOf(item.model)) return false;
      }
      return true;
    }

    function providerForAutoUseKey() {
      const stored = storedProviders(safeData);
      const accessState = state.access;
      const picked = accessState.provider === null || accessState.provider === undefined
        ? ""
        : stringOf(accessState.provider);
      const pickedHasKey = Boolean(picked) && stored.indexOf(picked) !== -1;
      const appeared = Boolean(
        picked &&
        pickedHasKey &&
        accessState.picked === picked &&
        accessState.pickedKeyMissing === true,
      );
      if (appeared) return picked;
      if (modelsData.chosen === false) {
        if (pickedHasKey) return picked;
        const first = stored.find((name) => name !== "snodo-cloud");
        return first || null;
      }
      return null;
    }

    function commandFor(name) {
      return `snodo config add ${name}`;
    }

    function providerFromResult(res) {
      if (!isObject(res)) return "";
      const candidates = [];
      if (res.model) candidates.push(stringOf(res.model));
      if (Array.isArray(res.tries)) {
        for (const entry of res.tries) {
          if (isObject(entry) && entry.model) candidates.push(stringOf(entry.model));
        }
      }
      for (const value of candidates) {
        const slash = value.indexOf("/");
        if (slash > 0) return value.slice(0, slash);
      }
      return "";
    }

    function providerForFailure() {
      if (bucket.useKeyProvider) return stringOf(bucket.useKeyProvider);
      const stored = storedProviders(safeData);
      const accessState = state.access;
      const picked = accessState.provider === null || accessState.provider === undefined
        ? ""
        : stringOf(accessState.provider);
      if (picked && stored.indexOf(picked) !== -1) return picked;
      const first = stored.find((name) => name !== "snodo-cloud");
      if (first) return first;
      if (picked) return picked;
      return providerFromResult(useResult);
    }

    function roleEntries() {
      return resultRoles.length ? resultRoles : dataRoles;
    }

    function defaultRole() {
      const entries = roleEntries();
      if (!entries.length) return "";
      const validator = entries.find((item) => stringOf(item.role) === "validator");
      return stringOf((validator || entries[0]).role);
    }

    function reasonOf(role) {
      return isObject(role) ? stringOf(role.reason).trim() : "";
    }

    function groupFailedRoles(failedRoles) {
      const groups = [];
      const byModel = new Map();
      for (const role of failedRoles) {
        const model = stringOf(role.model);
        if (byModel.has(model)) {
          byModel.get(model).roles.push(role);
        } else {
          const group = { model, roles: [role] };
          byModel.set(model, group);
          groups.push(group);
        }
      }
      for (const group of groups) {
        const names = group.roles.map((role) => stringOf(role.role));
        group.key = names.length === 1 ? names[0] : names.join(",");
        group.reason = reasonOf(group.roles[0]);
      }
      return groups;
    }

    function groupForRole(role) {
      const roleName = stringOf(role.role);
      return {
        key: roleName,
        model: role.model,
        roles: [role],
        reason: reasonOf(role),
      };
    }

    function labelForGroup(group) {
      const roles = group.roles;
      const names = roles.map((role) => stringOf(role.role));
      const everyRole = ["coder", "validator", "classifier", "recon"];
      if (everyRole.every((name) => names.indexOf(name) !== -1)) {
        return "Model for everything";
      }
      const labels = roles.map((role) =>
        stringOf(role.label, stringOf(role.role, "model")).toLowerCase(),
      );
      if (labels.length <= 1) return `Model that ${labels[0] || "model"}`;
      const last = labels[labels.length - 1];
      return `Model that ${labels.slice(0, -1).join(", ")} and ${last}`;
    }

    function choiceOptions(currentModel) {
      const seen = new Set();
      const all = [];
      for (const item of choices) {
        const value = stringOf(
          item.model !== undefined && item.model !== null && item.model !== ""
            ? item.model
            : (item.id !== undefined && item.id !== null && item.id !== ""
              ? item.id
              : item.name),
        );
        if (!value || seen.has(value)) continue;
        seen.add(value);
        all.push({ value, label: value });
      }
      const current = currentModel !== undefined && currentModel !== null
        ? stringOf(currentModel)
        : "";
      const others = current ? all.filter((item) => item.value !== current) : all;
      const options = others.length ? others : all;
      const answeredModels = new Set();
      for (const row of resultRoles) {
        if (row.answered === true && row.model) answeredModels.add(stringOf(row.model));
      }
      for (const option of options) {
        if (answeredModels.has(option.value)) option.label = `${option.label} (answered)`;
      }
      return options;
    }

    function selectionFor(group, options) {
      const values = options.map((item) => item.value);
      if (!values.length) return "";
      const key = stringOf(group.key);
      const selected = bucket.selected[key];
      if (selected && values.indexOf(selected) !== -1) return selected;
      const fallback = values[0];
      bucket.selected[key] = fallback;
      return fallback;
    }

    function submitChoice(group, model) {
      const roleNames = [];
      for (const role of group.roles) {
        const roleName = stringOf(role.role);
        if (roleName && roleNames.indexOf(roleName) === -1) roleNames.push(roleName);
      }
      const modelName = stringOf(model);
      if (!roleNames.length || !modelName) return;
      const key = stringOf(group.key);
      const previousOpen = bucket.openRole;
      bucket.openRole = null;
      localError = "";
      repaint(`use-model:${key}`);
      runAct(call, CHOOSE_PATH, { model: modelName, roles: roleNames }, (error) => {
        if (error) {
          bucket.openRole = previousOpen;
          localError = error;
          repaint(`model:${key}`);
        }
      });
    }

    function renderPick(group, remember, extraSentence) {
      const key = stringOf(group.key);
      const wrapper = parts.el("div", undefined, "start-pick");
      wrapper.setAttribute("data-role", key);
      const extra = stringOf(extraSentence).trim();
      if (extra) wrapper.append(parts.line("no answer", extra));

      const field = parts.el("label", undefined, "start-field");
      field.append(parts.el(
        "span",
        labelForGroup(group),
        "start-field-label",
      ));
      const select = parts.el("select", undefined, "start-select start-select-mono");
      const options = choiceOptions(group.model);
      const selected = selectionFor(group, options);
      for (const option of options) {
        const node = parts.el("option", option.label);
        node.value = option.value;
        node.setAttribute("value", option.value);
        if (option.value === selected) node.selected = true;
        select.append(node);
      }
      select.value = selected;
      select.addEventListener("change", () => {
        bucket.selected[key] = stringOf(select.value);
        bucket.focus = `model:${key}`;
      });
      remember(select, `model:${key}`);
      field.append(select);
      field.append(parts.el(
        "span",
        group.roles.length > 1
          ? "Your config changes only for these roles."
          : "Your config changes only for this role.",
        "start-field-hint",
      ));
      wrapper.append(field);

      const useButton = parts.primaryButton("Use this model", () => {
        const value = stringOf(select.value) || stringOf(bucket.selected[key]) || selected;
        submitChoice(group, value);
      }, { disabled: options.length === 0 });
      remember(useButton, `use-model:${key}`);
      wrapper.append(useButton);
      if (!options.length) {
        wrapper.append(parts.el("p", "No other models were found.", "start-note"));
      }
      return wrapper;
    }

    function repaint(forcedKey) {
      const key = forcedKey !== undefined
        ? forcedKey
        : captureFocus(bucket.lastRoot || root, bucket.focus);
      if (key) bucket.focus = key;
      const focusables = [];
      const remember = (node, focusKey) => {
        if (!focusKey) return node;
        node.setAttribute("data-start-focus", focusKey);
        if (typeof node.addEventListener === "function") {
          node.addEventListener("focus", () => {
            bucket.focus = focusKey;
          });
        }
        focusables.push({ key: focusKey, node });
        return node;
      };

      const nodes = [];
      const entries = roleEntries();
      const failed = resultRoles.filter((role) => role.answered !== true);
      const failedGroups = groupFailedRoles(failed);
      const allAnswered = resultRoles.length > 0 && failed.length === 0;

      let title = "Checking your models";
      let sentence = "We ask each one a short question before snodo uses it.";
      if (useFailed) {
        title = "Your models";
        sentence = "";
      } else if (result) {
        if (failedGroups.length) {
          title = failedGroups.length === 1
            ? "One model didn't answer"
            : "Some models didn't answer";
          const firstReason = stringOf(failedGroups[0].reason).trim();
          const rolesPhrase = failedGroups[0].roles.length > 1
            ? "for these roles"
            : "for this role";
          const prompt = `Pick another model ${rolesPhrase}, and we ask it again.`;
          sentence = firstReason ? `${firstReason} ${prompt}` : prompt;
        } else if (resultRoles.length) {
          title = "Your models are ready";
          sentence = "We asked each one a short question, and they answered.";
        } else {
          title = "Your models";
          sentence = "No models are configured yet.";
        }
      }
      nodes.push(parts.heading(title, sentence));

      if (localError) nodes.push(parts.error(localError));
      if (checkWork && checkWork.error) nodes.push(parts.error(checkWork.error));
      if (useWork && useWork.error) nodes.push(parts.error(useWork.error));

      if (
        !result &&
        !useFailed &&
        !(checkWork && checkWork.error) &&
        !(useWork && useWork.error)
      ) {
        const status = parts.el("div", undefined, "start-status");
        status.setAttribute("role", "status");
        status.append(parts.el("span", undefined, "start-status-dot"));
        const text = parts.el("span", undefined, "start-status-text");
        text.append(parts.el("span", "Checking your models.", "start-status-title"));
        text.append(document.createTextNode(" "));
        text.append(parts.el(
          "span",
          "This page notices when they answer.",
          "start-status-detail",
        ));
        status.append(text);
        nodes.push(status);
      }

      if (running) {
        const activeWork = useRunning ? useWork : checkWork;
        workLines(nodes, activeWork && activeWork.lines);
      }

      if (useFailed) {
        const providerName = providerForFailure();
        const refused = useResult.key_refused === true;
        const notice = parts.el("div", undefined, "start-notice start-notice-attention");
        notice.append(parts.el(
          "p",
          stringOf(
            useResult.sentence,
            refused
              ? "The provider refused the key; get another key."
              : "No model answered.",
          ),
        ));
        notice.append(parts.command(commandFor(providerName)));
        nodes.push(notice);
        triesBlock(nodes, useResult.tries);

        const actions = parts.el("div", undefined, "start-actions");
        const checkNow = parts.outlinedButton("Check now", () => {
          localError = "";
          bucket.useKeyProvider = providerName;
          repaint("check-now");
          runAct(call, USE_KEY_PATH, { provider: providerName }, (error) => {
            if (error) {
              localError = error;
              repaint("check-now");
            }
          });
        }, { disabled: useRunning });
        remember(checkNow, "check-now");
        actions.append(checkNow);
        const chooseElse = parts.plainButton("Choose something else", () => {
          state.access.provider = null;
          state.access.picked = null;
          state.access.pickedKeyMissing = false;
          state.models.useKeyProvider = null;
          localError = "";
          goToStep("model_access", "#/start/model_access", options);
        });
        remember(chooseElse, "choose-else");
        actions.append(chooseElse);
        nodes.push(actions);
      }

      if (result) {
        if (resultRoles.length) {
          const rows = parts.el("div", undefined, "start-rows");
          for (const role of resultRoles) {
            const row = parts.el("div", undefined, "start-row");
            row.setAttribute("data-role", stringOf(role.role));
            row.append(parts.el(
              "span",
              stringOf(role.label, stringOf(role.role, "Model")),
              "start-row-label",
            ));
            row.append(parts.el(
              "span",
              role.model ? stringOf(role.model) : "No model",
              "start-row-value",
            ));
            let markText = "! not checked";
            let markClass = "start-mark-attention";
            if (role.answered === true) {
              markText = "✓ answered";
              markClass = "start-mark-fine";
            } else if (role.answered === false) {
              markText = "✕ no answer";
              markClass = "start-mark-no-answer";
            }
            row.append(parts.el("span", markText, `start-row-mark ${markClass}`));
            rows.append(row);
          }
          nodes.push(rows);
        } else {
          nodes.push(parts.el("p", "No models are configured yet.", "start-note"));
        }

        if (failedGroups.length) {
          failedGroups.forEach((group, index) => {
            const extra = index > 0 ? stringOf(group.reason).trim() : "";
            nodes.push(renderPick(group, remember, extra));
          });
        }

        let openRole = bucket.openRole;
        if (openRole && !entries.some((item) => stringOf(item.role) === stringOf(openRole))) {
          openRole = null;
          bucket.openRole = null;
        }
        if (openRole) {
          const entriesWithOpen = entries;
          const openEntry = entriesWithOpen.find(
            (item) => stringOf(item.role) === stringOf(openRole),
          );
          if (openEntry) {
            if (entriesWithOpen.length > 1) {
              const field = parts.el("label", undefined, "start-field");
              field.append(parts.el("span", "Role", "start-field-label"));
              const select = parts.el("select", undefined, "start-select");
              for (const item of entriesWithOpen) {
                const roleName = stringOf(item.role);
                const option = parts.el(
                  "option",
                  stringOf(item.label, roleName),
                );
                option.value = roleName;
                option.setAttribute("value", roleName);
                if (roleName === stringOf(openRole)) option.selected = true;
                select.append(option);
              }
              select.value = stringOf(openRole);
              select.addEventListener("change", () => {
                bucket.openRole = stringOf(select.value);
                bucket.focus = "role-select";
                repaint("role-select");
              });
              remember(select, "role-select");
              field.append(select);
              nodes.push(field);
            }
            nodes.push(renderPick(groupForRole(openEntry), remember, ""));
          }
        }

        if (allAnswered) {
          nodes.push(parts.el(
            "p",
            "One model for everything works. A second model for the checks finds more, and you can add one later.",
            "start-note",
          ));
          const actions = parts.el("div", undefined, "start-actions");
          const chooseProject = parts.primaryButton("Choose a project", () => {
            try {
              if (
                typeof window !== "undefined" &&
                window.snodoStart &&
                typeof window.snodoStart.go === "function"
              ) {
                window.snodoStart.go("project");
              }
            } catch (_) {
              /* moving on is the page's job */
            }
          });
          remember(chooseProject, "choose-project");
          actions.append(chooseProject);
          if (!openRole) {
            const useAnother = parts.outlinedButton("Use another model", () => {
              const role = defaultRole();
              bucket.openRole = role;
              bucket.focus = entries.length > 1 ? "role-select" : `model:${role}`;
              repaint(bucket.focus);
            });
            remember(useAnother, "use-another");
            actions.append(useAnother);
          }
          nodes.push(actions);
        }
      }

      root.replaceChildren(...nodes);
      bucket.lastRoot = root;
      restoreFocus(focusables, key);
    }

    const currentRunning = Boolean(currentWork && currentWork.running);
    let shouldUseKey = false;
    let shouldCheck = false;
    let autoProvider = null;

    if (useWork) {
      bucket.autoUseKey = true;
    }
    if (useResult && useResult.ok && !checkWork) {
      shouldCheck = true;
    }
    if (checkWork && !resultMatchesModels && !currentRunning) {
      shouldCheck = true;
    }
    if (!useWork && !currentRunning) {
      const candidate = providerForAutoUseKey();
      if (candidate) {
        if (!bucket.autoUseKey) {
          shouldUseKey = true;
          autoProvider = candidate;
        }
      } else if (!bucket.autoCheck && !checkWork) {
        shouldCheck = true;
      }
    }

    repaint();

    if (shouldUseKey && !bucket.autoUseKey) {
      bucket.autoUseKey = true;
      bucket.useKeyProvider = autoProvider;
      runAct(call, USE_KEY_PATH, { provider: autoProvider }, (error) => {
        if (error) {
          localError = error;
          repaint();
        }
      });
    }
    if (shouldCheck && !bucket.autoCheck) {
      bucket.autoCheck = true;
      runAct(call, CHECK_PATH, {}, (error) => {
        if (error) {
          localError = error;
          repaint();
        }
      });
    }
    return root;
  }

  window.snodoStart.models = {
    model_access: modelAccessPanel,
    modelAccess: modelAccessPanel,
    access: modelAccessPanel,
    models: modelsPanel,
  };
})();
