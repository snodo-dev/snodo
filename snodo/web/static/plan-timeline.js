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
    const times = [...eventTimes];
    ids.forEach((id) => {
      const task = object(inputTasks[id]);
      const runs = array(task.runs).map(object);
      const entries = byTask[id];
      const runStarts = runs.map((run) => time(run.started_at)).filter((t) => t !== null);
      const completions = runs.map((run) => time(run.completed_at)).filter((t) => t !== null);
      times.push(...runStarts, ...completions);
      const start = runStarts.length ? Math.min(...runStarts) : entries.length ? entries[0].t : null;
      const merge = entries.filter(({ event }) => event.type === "task_merged").at(-1);
      const last = entries.length ? entries[entries.length - 1].t : null;
      const candidates = [...completions, ...(last === null ? [] : [last])];
      const end = start === null ? null : Math.max(start, ...candidates);
      raw[id] = { task, entries, start, end, merge };
      if (start !== null) times.push(start);
      if (end !== null) times.push(end);
    });
    // Recorded timestamps are in seconds. Compress each distinct gap before
    // spreading the resulting positions over the available replay duration.
    const points = [...new Set(times)].sort((a, b) => a - b);
    const positions = [0];
    for (let i = 1; i < points.length; i++) {
      positions.push(positions[i - 1] + Math.log1p((points[i] - points[i - 1]) / 30));
    }
    const total = positions[positions.length - 1];
    const scale = (t) => {
      if (t === null) return null;
      if (points.length < 2 || !total) return introEnd;
      if (t <= points[0]) return introEnd;
      if (t >= points[points.length - 1]) return duration;
      let low = 0;
      let high = points.length - 1;
      while (high - low > 1) {
        const mid = Math.floor((low + high) / 2);
        if (points[mid] <= t) low = mid;
        else high = mid;
      }
      const fraction = (t - points[low]) / (points[high] - points[low]);
      const position = positions[low] + fraction * (positions[high] - positions[low]);
      return introEnd + position / total * (duration - introEnd);
    };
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
    const state = !started ? "pending" : unfinished ? "running" : "done";
    const active = [];
    if (state === "running") ids.forEach((id) => {
      const { task, entries, merge } = raw[id];
      if (!["running", "in_progress"].includes(task.status) || merge) return;
      const validations = entries.filter(({ event }) => event.type === "validate");
      if (validations.length) {
        const finished = new Set(validations.flatMap(({ event }) => array(event.validators)));
        Object.keys(object(detail.validators)).forEach((name) => {
          if (!finished.has(name)) active.push({ task: id, role: "validator", name });
        });
      } else {
        const dispatch = entries.find(({ event }) => event.type === "dispatch");
        if (dispatch) active.push({ task: id, role: "coder", name: typeof dispatch.event.coder === "string" ? dispatch.event.coder : null });
      }
    });
    // Keep clock times separate from replay timestamps, which may be filled or clamped.
    const realTasks = Object.create(null);
    const completed = [];
    ids.forEach((id) => {
      const runs = array(object(inputTasks[id]).runs).map(object);
      const starts = runs.map((run) => time(run.started_at)).filter((t) => t !== null);
      const ends = runs.map((run) => time(run.completed_at)).filter((t) => t !== null);
      completed.push(...ends);
      const taskEvents = events.filter((event) => event.task === id)
        .map((event) => time(event.t)).filter((t) => t !== null);
      const start = starts.length ? Math.min(...starts) : taskEvents.length ? taskEvents[0] : null;
      const candidates = [...ends, ...(taskEvents.length ? [taskEvents[taskEvents.length - 1]] : [])];
      const end = start === null ? null : candidates.length ? Math.max(start, ...candidates) : null;
      realTasks[id] = { start, end };
    });
    const taskStarts = Object.values(realTasks).map((task) => task.start).filter((t) => t !== null);
    const planRun = events.find((event) => event.type === "plan_run" && time(event.t) !== null);
    const starts = [...taskStarts, ...(planRun ? [time(planRun.t)] : [])];
    const start = starts.length ? Math.min(...starts) : null;
    const endTimes = [...known.filter((t) => t !== null), ...completed];
    const end = state === "done" && endTimes.length ? Math.max(...endTimes) : null;
    const lastMerge = events.filter((event) => event.type === "task_merged").at(-1);
    const timing = {
      start, end, mergedAt: lastMerge ? time(lastMerge.t) : null,
      seconds: start !== null && end !== null ? end - start : null,
      running: state === "running",
      waves: inputWaves.map((wave) => {
        const members = Array.from(ids).filter((id) => array(wave.tasks).includes(id) || object(inputTasks[id]).wave === wave.id)
          .map((id) => realTasks[id]).filter((task) => task.start !== null);
        const starts = members.map((task) => task.start);
        const ends = members.map((task) => task.end).filter((t) => t !== null);
        const waveStart = starts.length ? Math.min(...starts) : null;
        const waveEnd = ends.length ? Math.max(...ends) : null;
        return { id: wave.id == null ? null : wave.id, start: waveStart, end: waveEnd,
          seconds: waveStart !== null && waveEnd !== null ? waveEnd - waveStart : null };
      }),
    };
    return { duration, introEnd, state, waves, tasks, rail, live: { running: state === "running", active }, timing };
  }

  window.snodoPlan = window.snodoPlan || {};
  window.snodoPlan.timeline = { build };
}());
