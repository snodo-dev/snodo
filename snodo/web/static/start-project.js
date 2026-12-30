/* Getting-started panels for the steps Project and House rules.  Server
   text is always put in as text, never as markup.  No request is made
   except through the act function the page gives the panel. */
(() => {
  "use strict";

  window.snodoStart = window.snodoStart || {};
  const parts = window.snodoStart.parts;

  const CHECK_PATH = "/api/start/project/check";
  const CHOOSE_PATH = "/api/start/project/choose";
  const SET_UP_PATH = "/api/start/rules/set-up";

  const OWN_CHOICE = "__mine__";
  const OWN_TITLE = "A project of mine";
  const OWN_SUMMARY = "Any git repository on this computer. You describe the task.";
  const DEFAULT_TRUST_WARNING =
    "snodo runs AI agents that execute code in it, including its test and build commands.";

  const state = {
    project: {
      seeded: false,
      choice: null,
      folder: "",
      folderEdited: false,
      touched: false,
      checks: null,
      projectPath: "",
      error: "",
      focus: null,
      lastRoot: null,
    },
    rules: {
      seeded: false,
      testCommand: "",
      testEdited: false,
      error: "",
      sentence: "",
      sentenceOk: false,
      trusted: false,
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

  function pickAct(second, third) {
    if (typeof second === "function") return second;
    if (typeof third === "function") return third;
    return function () {};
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
    const focused = [];
    for (const node of allNodes(oldRoot)) {
      if (node && node.focused === true) {
        const key = focusKeyOf(node);
        if (key) focused.push(key);
      }
    }
    if (focused.length) return focused[focused.length - 1];
    return storedKey || activeKey() || null;
  }

  function createInput(type, className) {
    const input = document.createElement("input");
    input.type = type;
    input.setAttribute("type", type);
    if (className) input.className = className;
    return input;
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

  function answerError(value) {
    if (typeof value === "string") return value.trim() ? value : "";
    if (isObject(value)) {
      if (typeof value.error === "string" && value.error.trim()) return value.error;
    }
    if (value instanceof Error) return String(value.message || value);
    return "";
  }

  function thrownText(error) {
    if (typeof error === "string") return error;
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
      done(null, thrownText(error) || "The action could not be completed.");
      return;
    }
    if (result && typeof result.then === "function") {
      result.then(
        (value) => done(value, answerError(value)),
        (error) => done(null, thrownText(error) || "The action could not be completed."),
      );
      return;
    }
    done(result, answerError(result));
  }

  function normalizeChecks(value) {
    if (!Array.isArray(value)) return [];
    return value.filter(isObject).map((check) => ({
      sentence: stringOf(check.sentence),
      ok: check.ok === true,
      commands: Array.isArray(check.commands)
        ? check.commands.map((item) => stringOf(item)).filter(Boolean)
        : [],
    }));
  }

  function starterRows(value) {
    if (!Array.isArray(value)) return [];
    return value
      .filter(isObject)
      .map((item) => ({
        id: stringOf(item.id),
        summary: stringOf(item.summary),
        folder: stringOf(item.folder),
      }))
      .filter((item) => item.id);
  }

  function starterFor(starters, choice) {
    for (const starter of starters) {
      if (starter.id === choice) return starter;
    }
    return null;
  }

  function initialChoice(data, starters) {
    const project = isObject(data.project) ? data.project : null;
    if (project) {
      const starter = stringOf(project.starter);
      if (starter) {
        if (!starters.length || starterFor(starters, starter)) return starter;
      }
      return OWN_CHOICE;
    }
    if (starters.length) return starters[0].id;
    return OWN_CHOICE;
  }

  function initialFolder(data, starters, choice) {
    const project = isObject(data.project) ? data.project : null;
    if (project && stringOf(project.path)) return stringOf(project.path);
    if (choice !== OWN_CHOICE) {
      const starter = starterFor(starters, choice);
      if (starter && starter.folder) return starter.folder;
    }
    return "";
  }

  function projectPanel(data, actOrWork, maybeAct) {
    const safeData = isObject(data) ? data : {};
    const act = pickAct(actOrWork, maybeAct);
    const starters = starterRows(safeData.starters);
    const bucket = state.project;
    const root = parts.el("div", undefined, "start-panel start-panel-project");
    const incomingProject = isObject(safeData.project) ? safeData.project : null;

    if (!bucket.seeded) {
      bucket.seeded = true;
      bucket.choice = initialChoice(safeData, starters);
      bucket.folder = initialFolder(safeData, starters, bucket.choice);
      bucket.checks = incomingProject ? normalizeChecks(incomingProject.checks) : [];
      bucket.projectPath = incomingProject ? stringOf(incomingProject.path) : "";
    } else if (incomingProject) {
      if (!bucket.folderEdited && !bucket.touched && stringOf(incomingProject.path)) {
        bucket.folder = stringOf(incomingProject.path);
      }
      if (Array.isArray(incomingProject.checks)) {
        bucket.checks = normalizeChecks(incomingProject.checks);
      }
      if (stringOf(incomingProject.path)) {
        bucket.projectPath = stringOf(incomingProject.path);
      }
    }

    if (bucket.choice === null || bucket.choice === undefined) {
      bucket.choice = initialChoice(safeData, starters);
    }
    if (bucket.checks === null) bucket.checks = [];

    function currentFolder() {
      return stringOf(bucket.folder);
    }

    function choiceNow() {
      const starter = starterFor(starters, bucket.choice);
      return starter ? starter.id : OWN_CHOICE;
    }

    function chooseCurrent() {
      const choice = choiceNow();
      const starterId = choice === OWN_CHOICE ? null : choice;
      bucket.error = "";
      runAct(act, CHOOSE_PATH, { folder: currentFolder(), starter: starterId }, (answer, error) => {
        if (error) {
          bucket.error = error;
          repaint();
          return;
        }
        if (isObject(answer) && isObject(answer.project)) {
          const project = answer.project;
          if (stringOf(project.path)) {
            bucket.folder = stringOf(project.path);
            bucket.folderEdited = true;
          }
          if (Array.isArray(project.checks)) {
            bucket.checks = normalizeChecks(project.checks);
          }
          if (project.starter === null || project.starter === undefined) {
            bucket.choice = OWN_CHOICE;
          } else if (stringOf(project.starter)) {
            const starter = stringOf(project.starter);
            bucket.choice = starterFor(starters, starter) ? starter : OWN_CHOICE;
          }
          bucket.projectPath = stringOf(project.path, bucket.projectPath);
          bucket.touched = true;
        } else if (isObject(answer) && Array.isArray(answer.checks)) {
          bucket.checks = normalizeChecks(answer.checks);
        }
        repaint();
      });
    }

    function checkCurrent() {
      bucket.error = "";
      runAct(act, CHECK_PATH, { folder: currentFolder() }, (answer, error) => {
        if (error) {
          bucket.error = error;
          repaint();
          return;
        }
        if (isObject(answer)) {
          if (Array.isArray(answer.checks)) {
            bucket.checks = normalizeChecks(answer.checks);
          } else if (isObject(answer.project) && Array.isArray(answer.project.checks)) {
            bucket.checks = normalizeChecks(answer.project.checks);
          }
        }
        repaint();
      });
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
      const currentStarter = starterFor(starters, bucket.choice);
      const currentChoice = currentStarter ? currentStarter.id : OWN_CHOICE;
      const checks = Array.isArray(bucket.checks) ? bucket.checks : [];
      const hasMissing = checks.some((check) => check.ok !== true);
      nodes.push(parts.heading(
        "Pick a project",
        "Two small open source tools to start with, yours to keep and improve. Or bring your own code.",
      ));
      if (bucket.error) nodes.push(parts.error(bucket.error));

      const grid = parts.el("div", undefined, "start-choice-grid");
      for (const starter of starters) {
        const id = starter.id;
        const selected = currentChoice === id;
        const choice = parts.el(
          "button",
          undefined,
          "start-choice" + (selected ? " start-choice-selected" : ""),
        );
        choice.type = "button";
        choice.setAttribute("aria-pressed", selected ? "true" : "false");
        choice.append(parts.el("span", id, "start-choice-title"));
        choice.append(parts.el("span", starter.summary, "start-choice-text"));
        choice.addEventListener("click", () => {
          bucket.choice = id;
          bucket.folder = starter.folder;
          bucket.folderEdited = true;
          bucket.touched = true;
          bucket.error = "";
          bucket.focus = `choice:${id}`;
          repaint(`choice:${id}`);
        });
        remember(choice, `choice:${id}`);
        grid.append(choice);
      }

      const ownSelected = currentChoice === OWN_CHOICE;
      const own = parts.el(
        "button",
        undefined,
        "start-choice" + (ownSelected ? " start-choice-selected" : ""),
      );
      own.type = "button";
      own.setAttribute("aria-pressed", ownSelected ? "true" : "false");
      own.append(parts.el("span", OWN_TITLE, "start-choice-title"));
      own.append(parts.el("span", OWN_SUMMARY, "start-choice-text"));
      own.addEventListener("click", () => {
        bucket.choice = OWN_CHOICE;
        if (!bucket.touched) {
          bucket.folder = bucket.projectPath || "";
        }
        bucket.touched = true;
        bucket.error = "";
        bucket.focus = "choice:own";
        repaint("choice:own");
      });
      remember(own, "choice:own");
      grid.append(own);
      nodes.push(grid);

      const folderField = parts.el("label", undefined, "start-field");
      folderField.append(parts.el("span", "Folder", "start-field-label"));
      const folderInput = createInput("text", "start-input start-input-mono");
      folderInput.value = currentFolder();
      const onFolderEdit = () => {
        bucket.folder = stringOf(folderInput.value);
        bucket.folderEdited = true;
        bucket.touched = true;
        bucket.focus = "folder";
      };
      folderInput.addEventListener("input", onFolderEdit);
      folderInput.addEventListener("change", onFolderEdit);
      remember(folderInput, "folder");
      folderField.append(folderInput);
      nodes.push(folderField);

      if (checks.length) {
        const checksBox = parts.el("div", undefined, "start-checks");
        checks.forEach((check, index) => {
          if (check.ok) {
            const row = parts.el("div", undefined, "start-check");
            row.append(parts.line("fine", check.sentence));
            checksBox.append(row);
            return;
          }
          const notice = parts.el("div", undefined, "start-notice start-notice-attention");
          notice.append(parts.line("attention", check.sentence));
          for (const command of check.commands) {
            notice.append(parts.command(command));
          }
          const again = parts.outlinedButton("Check again", () => {
            checkCurrent();
          });
          remember(again, `check-again:${index}`);
          notice.append(again);
          checksBox.append(notice);
        });
        nodes.push(checksBox);
      }

      if (!hasMissing) {
        let label = "Use this project";
        if (currentChoice !== OWN_CHOICE) label = `Create ${currentChoice}`;
        const useProject = parts.primaryButton(label, () => {
          chooseCurrent();
        });
        remember(useProject, "use-project");
        const actions = parts.el("div", undefined, "start-actions start-actions-start");
        actions.append(useProject);
        nodes.push(actions);
      }

      root.replaceChildren(...nodes);
      bucket.lastRoot = root;
      restoreFocus(focusables, key);
    }

    repaint();
    return root;
  }

  function houseRulesPanel(data, actOrWork, maybeAct) {
    const safeData = isObject(data) ? data : {};
    const act = pickAct(actOrWork, maybeAct);
    const rules = isObject(safeData.rules) ? safeData.rules : {};
    const bucket = state.rules;
    const root = parts.el("div", undefined, "start-panel start-panel-house-rules");

    if (!bucket.seeded) {
      bucket.seeded = true;
      const initial = rules.test_command;
      bucket.testCommand = initial === undefined || initial === null
        ? ""
        : String(initial);
    } else if (!bucket.testEdited) {
      const incoming = rules.test_command;
      bucket.testCommand = incoming === undefined || incoming === null
        ? ""
        : String(incoming);
    }

    const editable = rules.test_command_editable === true;
    const warning = stringOf(rules.trust_warning).trim() || DEFAULT_TRUST_WARNING;

    function testHintText() {
      return stringOf(bucket.testCommand).trim()
        ? "This command runs after each task."
        : "No tests will run until you set a test command.";
    }

    function submitRules() {
      if (bucket.trusted !== true) return;
      const typed = stringOf(bucket.testCommand).trim();
      const testCommand = editable ? (typed || null) : null;
      bucket.error = "";
      bucket.sentence = "";
      bucket.sentenceOk = false;
      runAct(
        act,
        SET_UP_PATH,
        { trusted: true, test_command: testCommand },
        (answer, error) => {
          if (error) {
            bucket.error = error;
            repaint();
            return;
          }
          if (isObject(answer)) {
            if (typeof answer.sentence === "string" && answer.sentence.trim()) {
              bucket.sentence = answer.sentence;
              bucket.sentenceOk = answer.set_up === true;
            }
          }
          repaint();
        },
      );
    }

    function repaint(forcedKey) {
      const key = forcedKey !== undefined
        ? forcedKey
        : captureFocus(bucket.lastRoot || root, bucket.focus);
      if (key) bucket.focus = key;
      bucket.trusted = false;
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
      nodes.push(parts.heading(
        "These are the house rules",
        "They live in one file in the project, so you can change them whenever you like.",
      ));
      if (bucket.error) nodes.push(parts.error(bucket.error));

      const rows = parts.el("div", undefined, "start-rows");

      const beforeRow = parts.el("div", undefined, "start-row");
      beforeRow.append(parts.el("span", "Before any code", "start-row-label"));
      beforeRow.append(parts.el(
        "span",
        "Is the task clear, safe, and in line with how the project is built?",
        "start-row-value",
      ));
      rows.append(beforeRow);

      const afterRow = parts.el("div", undefined, "start-row");
      afterRow.append(parts.el("span", "After the code", "start-row-label"));
      const afterValue = parts.el("div", undefined, "start-row-value");
      afterValue.append(parts.el("span", "Do the tests pass, and does it do what the task asked?"));
      const testCommand = stringOf(bucket.testCommand);
      let hintNode = null;
      if (editable) {
        const testField = parts.el("label", undefined, "start-field");
        testField.append(parts.el("span", "Test command", "start-field-label"));
        const testInput = createInput("text", "start-input start-input-mono");
        testInput.value = testCommand;
        const onTestEdit = () => {
          bucket.testCommand = stringOf(testInput.value);
          bucket.testEdited = true;
          bucket.focus = "test-command";
          if (hintNode) hintNode.textContent = testHintText();
        };
        testInput.addEventListener("input", onTestEdit);
        testInput.addEventListener("change", onTestEdit);
        remember(testInput, "test-command");
        testField.append(testInput);
        hintNode = parts.el("span", testHintText(), "start-field-hint");
        testField.append(hintNode);
        afterValue.append(testField);
      } else if (testCommand.trim()) {
        afterValue.append(parts.el("code", testCommand, "start-inline-code"));
      } else if (rules && Object.keys(rules).length) {
        afterValue.append(parts.el(
          "span",
          "No tests will run until you set a test command.",
          "start-field-hint",
        ));
      }
      afterRow.append(afterValue);
      rows.append(afterRow);

      const agreeRow = parts.el("div", undefined, "start-row");
      agreeRow.append(parts.el("span", "When all agree", "start-row-label"));
      const agreeValue = parts.el("span", undefined, "start-row-value");
      agreeValue.append(document.createTextNode("The work is merged into "));
      agreeValue.append(parts.el("code", "main", "start-inline-code"));
      agreeValue.append(document.createTextNode(" on this computer. Nothing is pushed."));
      agreeRow.append(agreeValue);
      rows.append(agreeRow);
      nodes.push(rows);

      const trustLabel = parts.el("label", undefined, "start-trust");
      const checkbox = createInput("checkbox", "start-trust-input");
      checkbox.checked = false;
      const trustText = parts.el("span", undefined, "start-trust-text");
      trustText.append(parts.el("span", "I trust this project.", "start-trust-title"));
      trustText.append(document.createTextNode(" "));
      trustText.append(parts.el("span", warning, "start-trust-warning"));
      trustLabel.append(checkbox, trustText);
      remember(checkbox, "trust");
      nodes.push(trustLabel);

      const actions = parts.el("div", undefined, "start-actions start-actions-start");
      const setButton = parts.primaryButton("Set up the project", () => {
        if (bucket.trusted !== true) return;
        submitRules();
      }, { disabled: true });
      remember(setButton, "set-up");
      const updateTrust = () => {
        bucket.trusted = checkbox.checked === true;
        setButton.disabled = !bucket.trusted;
      };
      checkbox.addEventListener("change", updateTrust);
      checkbox.addEventListener("input", updateTrust);
      checkbox.addEventListener("click", updateTrust);
      actions.append(setButton);
      nodes.push(actions);

      if (bucket.sentence) {
        nodes.push(parts.line(bucket.sentenceOk ? "fine" : "attention", bucket.sentence));
      }

      root.replaceChildren(...nodes);
      bucket.lastRoot = root;
      restoreFocus(focusables, key);
    }

    repaint();
    return root;
  }

  window.snodoStart.project = {
    project: projectPanel,
    projectStep: projectPanel,
    projectPanel: projectPanel,
    house_rules: houseRulesPanel,
    houseRules: houseRulesPanel,
    rules: houseRulesPanel,
    houseRulesPanel: houseRulesPanel,
  };
})();
