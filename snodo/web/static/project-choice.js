/* The one place the dashboard pages ask which project is chosen.  The choice
   is kept in the address, this tab, or this browser when storage is usable;
   pages call load() once and then build their requests with query(). */
(() => {
  "use strict";

  const PROJECTS_PATH = "/api/projects";
  const TAB_KEY = "snodo-project";
  const BROWSER_KEY = "snodo-project-last";

  let projects = null;
  let selected = null;
  let loading = null;
  const listeners = [];

  function isObject(value) {
    return Boolean(value) && typeof value === "object" && !Array.isArray(value);
  }

  function stringOf(value) {
    if (value === undefined || value === null) return "";
    return String(value);
  }

  function hashProject() {
    try {
      const location =
        (typeof window !== "undefined" && window.location) ||
        (typeof globalThis !== "undefined" && globalThis.location);
      const hash = location && typeof location.hash === "string" ? location.hash : "";
      const question = hash.indexOf("?");
      if (question === -1) return "";
      const value = new URLSearchParams(hash.slice(question + 1)).get("project");
      return value === null ? "" : value;
    } catch (_) {
      return "";
    }
  }

  function storeFor(name) {
    try {
      if (typeof window !== "undefined" && window[name]) return window[name];
    } catch (_) {
      /* storage may be refused */
    }
    return null;
  }

  function readStored(name, key) {
    try {
      const store = storeFor(name);
      if (!store || typeof store.getItem !== "function") return "";
      const value = store.getItem(key);
      return typeof value === "string" ? value : "";
    } catch (_) {
      return "";
    }
  }

  function writeStored(name, key, value) {
    try {
      const store = storeFor(name);
      if (!store || typeof store.setItem !== "function") return;
      store.setItem(key, value);
    } catch (_) {
      /* the page works without storage */
    }
  }

  function list() {
    return Array.isArray(projects) ? projects : [];
  }

  function projectName(project) {
    return stringOf(project && project.name);
  }

  function projectPath(project) {
    return stringOf(project && project.path);
  }

  function projectValue(project) {
    if (!isObject(project)) return "";
    const name = projectName(project);
    const path = projectPath(project);
    if (!name) return path;
    let duplicate = false;
    for (const other of list()) {
      if (other !== project && projectName(other) === name) {
        duplicate = true;
        break;
      }
    }
    return duplicate ? path : name;
  }

  function findProject(value) {
    if (typeof value !== "string" || value === "") return null;
    for (const project of list()) {
      if (projectValue(project) === value) return project;
    }
    for (const project of list()) {
      if (isObject(project) && projectPath(project) === value) return project;
    }
    return null;
  }

  function currentProject() {
    for (const project of list()) {
      if (isObject(project) && project.current === true) return project;
    }
    return null;
  }

  function firstProject() {
    for (const project of list()) {
      if (isObject(project)) return project;
    }
    return null;
  }

  function initialProject() {
    return (
      findProject(hashProject()) ||
      findProject(readStored("sessionStorage", TAB_KEY)) ||
      currentProject() ||
      findProject(readStored("localStorage", BROWSER_KEY)) ||
      firstProject()
    );
  }

  function requestProjects() {
    if (typeof window !== "undefined" && typeof window.fetch === "function") {
      return window.fetch(PROJECTS_PATH);
    }
    if (typeof fetch === "function") return fetch(PROJECTS_PATH);
    return Promise.reject(new Error("fetch is unavailable"));
  }

  function load() {
    if (loading) return loading;
    loading = Promise.resolve()
      .then(() => requestProjects())
      .then((response) => {
        if (!response || response.ok === false) {
          throw new Error("Could not load projects");
        }
        return response.json();
      })
      .then((data) => {
        if (!Array.isArray(data)) throw new Error("Projects response was not a list");
        projects = data;
        selected = initialProject();
        return projects;
      })
      .catch((error) => {
        loading = null;
        throw error;
      });
    return loading;
  }

  function chosen() {
    return selected && isObject(selected) ? projectValue(selected) : "";
  }

  function choose(value) {
    const project = findProject(value);
    if (!project) return;
    if (selected === project) return;
    selected = project;
    const next = projectValue(project);
    writeStored("sessionStorage", TAB_KEY, next);
    writeStored("localStorage", BROWSER_KEY, next);
    for (const callback of listeners.slice()) {
      try {
        callback(next);
      } catch (_) {
        /* one listener must not stop the page from updating */
      }
    }
  }

  function query(values) {
    const params = new URLSearchParams();
    params.set("project", chosen());
    if (isObject(values)) {
      for (const key of Object.keys(values)) {
        if (key === "project") continue;
        const value = values[key];
        if (value === undefined || value === null) continue;
        params.set(key, String(value));
      }
    }
    return params.toString();
  }

  function onChange(callback) {
    if (typeof callback === "function") listeners.push(callback);
  }

  window.snodoProject = { load, chosen, choose, query, onChange };
})();
