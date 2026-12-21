(function () {
  "use strict";

  const duration = 20000;
  const introEnd = 2500;
  const minWidth = 300;
  const object = (value) => value && typeof value === "object" && !Array.isArray(value) ? value : {};
  const array = (value) => Array.isArray(value) ? value : [];
  const time = (value) => typeof value === "number" && Number.isFinite(value) ? value : null;

  function build(detail) {
    detail = object(detail);
    const inputTasks = object(detail.tasks);
    const inputWaves = array(detail.waves).map(object);
    const events = array(detail.events).map(object);
    const ids = new Set(Object.keys(inputTasks));
    inputWaves.forEach((wave) => array(wave.tasks).forEach((id) => {
      if (typeof id === "string") ids.add(id);
    }));

    // Events arrive in audit order. Clamp regressions and fill missing timestamps
    // from adjacent events so incomplete audit data still has a stable ordering.
    const known = events.map((event) => time(event.t));
    const eventTimes = known.map((value, index) => {
      if (value !== null) return value;
      for (let i = index - 1; i >= 0; i--) if (known[i] !== null) return known[i];
      for (let i = index + 1; i < known.length; i++) if (known[i] !== null) return known[i];
      return index;
    });
    for (let i = 1; i < eventTimes.length; i++) {
      eventTimes[i] = Math.max(eventTimes[i], eventTimes[i - 1]);
    }
    const byTask = Object.create(null);
    ids.forEach((id) => { byTask[id] = []; });
    events.forEach((event, index) => {
      if (typeof event.task === "string" && Object.hasOwn(byTask, event.task)) {
        byTask[event.task].push({ event, t: eventTimes[index] });
      }
    });

    const raw = Object.create(null);
    const starts = [];
    const ends = [];
    ids.forEach((id) => {
      const task = object(inputTasks[id]);
      const runs = array(task.runs).map(object);
      const entries = byTask[id];
      const runStarts = runs.map((run) => time(run.started_at)).filter((t) => t !== null);
      const completions = runs.map((run) => time(run.completed_at)).filter((t) => t !== null);
      const start = runStarts.length ? Math.min(...runStarts) : entries.length ? entries[0].t : null;
      const merge = entries.filter(({ event }) => event.type === "task_merged").at(-1);
      const last = entries.length ? entries[entries.length - 1].t : null;
      const candidates = [...completions, ...(last === null ? [] : [last])];
      const end = start === null ? null : Math.max(start, ...candidates);
      raw[id] = { task, entries, start, end, merge };
      if (start !== null) starts.push(start);
      if (end !== null) ends.push(end);
    });
    events.forEach((event, index) => {
      if (event.type === "task_merged" && starts.length) ends.push(eventTimes[index]);
    });
    const origin = starts.length ? Math.min(...starts) : 0;
    const finish = Math.max(origin, ...ends);
    const scale = (t) => t === null ? null : introEnd + Math.max(0, Math.min(1,
      finish === origin ? 0 : (t - origin) / (finish - origin))) * (duration - introEnd);
    const bar = (start, end) => {
      if (start === null) return { start: null, end: null };
      const s = Math.min(scale(start), duration - minWidth);
      return { start: s, end: Math.min(duration, Math.max(s + minWidth, scale(end))) };
    };
    const tasks = {};
    ids.forEach((id) => {
      const { task, entries, start, end, merge } = raw[id];
      const outcome = task.status || null;
      const agents = [];
      const dispatch = entries.find(({ event }) => event.type === "dispatch");
      if (dispatch) {
        const coder = { role: "coder", ...bar(dispatch.t, entries[entries.length - 1].t), outcome };
        if (typeof dispatch.event.coder === "string") coder.name = dispatch.event.coder;
        agents.push(coder);
      }
      const validators = new Map();
      entries.forEach(({ event, t }) => {
        if (event.type !== "validate") return;
        array(event.validators).forEach((name) => {
          if (typeof name !== "string" || !name) return;
          if (!validators.has(name)) validators.set(name, { start: t, end: t, outcome: event.outcome || null });
          const validator = validators.get(name);
          validator.end = t;
          if (event.outcome != null) validator.outcome = event.outcome;
        });
      });
      validators.forEach((validator, name) => agents.push({
        name, role: "validator", ...bar(validator.start, validator.end), outcome: validator.outcome,
      }));
      Object.defineProperty(tasks, id, { value: {
        ...bar(start, end), mergeAt: merge ? scale(merge.t) : null, outcome, agents,
      }, enumerable: true });
    });
    const waves = inputWaves.map((wave) => {
      const members = Array.from(ids).filter((id) => array(wave.tasks).includes(id) || object(inputTasks[id]).wave === wave.id)
        .map((id) => tasks[id]).filter((task) => task.start !== null);
      return { id: wave.id == null ? null : wave.id,
        start: members.length ? Math.min(...members.map((task) => task.start)) : null,
        end: members.length ? Math.max(...members.map((task) => task.end)) : null };
    });
    let rail = null;
    events.forEach((event, index) => {
      if (event.type === "task_merged") rail = { at: scale(eventTimes[index]), sha: event.merge_sha || null, branch: event.branch || object(detail.integration).branch || null };
    });
    const started = Object.values(tasks).some((task) => task.start !== null);
    const unfinished = Array.from(ids).some((id) => {
      const status = object(inputTasks[id]).status;
      return !status || ["pending", "running", "in_progress"].includes(status);
    });
    return { duration, introEnd, state: !started ? "pending" : unfinished ? "running" : "done", waves, tasks, rail };
  }

  window.snodoPlan = window.snodoPlan || {};
  window.snodoPlan.timeline = { build };
}());
