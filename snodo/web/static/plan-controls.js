(function () {
  "use strict";

  let autoplay = true;

  function create(host, options) {
    const validTime = (value) => typeof value === "number" && Number.isFinite(value) ? Math.max(0, value) : 0;
    let duration = validTime(options.duration);
    let time = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches ? duration : 0;
    let speed = 1;
    let frame = null;
    let lastFrame = null;
    let playing = false;
    let destroyed = false;
    const bar = document.createElement("div");
    const toggle = document.createElement("button");
    const autoplayLabel = document.createElement("label");
    const autoplayInput = document.createElement("input");
    const restartButton = document.createElement("button");
    const label = document.createElement("label");
    const range = document.createElement("input");
    const speeds = [];

    toggle.type = restartButton.type = "button";
    autoplayLabel.className = "plan-autoplay";
    autoplayLabel.textContent = "Autoplay";
    autoplayInput.type = "checkbox";
    if (options.autoplay === true) autoplay = true;
    autoplayInput.checked = autoplay;
    autoplayLabel.appendChild(autoplayInput);
    restartButton.textContent = "Restart";
    label.textContent = "Replay position";
    range.type = "range";
    range.min = "0";
    range.step = "any";
    label.appendChild(range);
    bar.appendChild(toggle);
    bar.appendChild(autoplayLabel);
    bar.appendChild(restartButton);
    bar.appendChild(label);
    [0.5, 1, 2].forEach((value) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = value + "x";
      button.addEventListener("click", () => {
        speed = value;
        speeds.forEach((item) => item.button.setAttribute("aria-pressed", String(item.value === speed)));
      });
      speeds.push({ button, value });
      button.setAttribute("aria-pressed", String(value === speed));
      bar.appendChild(button);
    });
    host.appendChild(bar);

    function render() {
      range.max = String(duration);
      range.value = String(time);
      toggle.textContent = playing ? "Pause" : time >= duration ? "Replay" : "Play";
    }
    function setTime(ms) {
      const next = Math.min(duration, validTime(ms));
      if (next !== time) {
        time = next;
        render();
        options.onTime(time);
      } else {
        render();
      }
      if (time >= duration && playing) pause();
    }
    function tick(timestamp) {
      frame = null;
      if (!playing || destroyed) return;
      if (lastFrame !== null) setTime(time + Math.max(0, timestamp - lastFrame) * speed);
      lastFrame = timestamp;
      if (playing) frame = requestAnimationFrame(tick);
    }
    function play() {
      if (destroyed || playing || duration === 0) return;
      if (time >= duration) setTime(0);
      playing = true;
      lastFrame = null;
      render();
      frame = requestAnimationFrame(tick);
    }
    function pause() {
      playing = false;
      if (frame !== null) cancelAnimationFrame(frame);
      frame = null;
      lastFrame = null;
      render();
    }
    function restart() {
      lastFrame = null;
      setTime(0);
    }
    function setDuration(ms) {
      duration = validTime(ms);
      setTime(time);
    }
    function destroy() {
      if (destroyed) return;
      pause();
      destroyed = true;
      host.removeChild(bar);
    }
    toggle.addEventListener("click", () => playing ? pause() : play());
    autoplayInput.addEventListener("change", () => { autoplay = autoplayInput.checked; });
    restartButton.addEventListener("click", restart);
    range.addEventListener("input", () => { const value = Number(range.value); pause(); setTime(value); });
    render();
    options.onTime(time);
    if (autoplay && duration > 0 && time < duration) play();
    return { setDuration, setTime, getTime: () => time, play, pause, restart, destroy };
  }

  window.snodoPlan = window.snodoPlan || {};
  window.snodoPlan.controls = { create };
}());
