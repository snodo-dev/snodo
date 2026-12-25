/* Real-time summary beneath the plan graph. */
(function () {
  "use strict";

  function draw(svg, layout, timing) {
    if (!layout || !layout.strip || !timing || !Number.isFinite(timing.start)) return null;
    const { x1, x2, y } = layout.strip;
    const { format, clock } = window.snodoPlan.duration;
    const waves = Array.isArray(timing.waves) ? timing.waves : [];
    const knownEnds = waves.map((wave) => wave.end).concat([timing.mergedAt])
      .filter(Number.isFinite);
    const end = Number.isFinite(timing.end) ? timing.end : Math.max(timing.start, ...knownEnds);
    const position = (t) => end > timing.start
      ? x1 + Math.max(0, Math.min(1, (t - timing.start) / (end - timing.start))) * (x2 - x1)
      : x1;
    const group = svg.append("g").attr("class", "plan-strip");
    group.append("line").attr("class", "plan-strip-axis")
      .attr("x1", x1).attr("x2", x2).attr("y1", y).attr("y2", y);

    let markerRight = -Infinity;
    function mark(x, label, time) {
      const text = label + " " + clock(time);
      const halfWidth = text.length * 3.3;
      const start = x === x1 ? x : x - halfWidth;
      const rowY = start < markerRight + 8 ? y - 24 : y - 10;
      markerRight = x === x1 ? x + 2 * halfWidth : x + halfWidth;
      group.append("line").attr("class", "plan-strip-mark")
        .attr("x1", x).attr("x2", x).attr("y1", y - 5).attr("y2", y + 5);
      group.append("text").attr("class", "plan-strip-marker-label")
        .attr("x", x).attr("y", rowY).attr("text-anchor", x === x1 ? "start" : "middle")
        .text(text);
    }
    mark(x1, "Worktree created", timing.start);
    if (Number.isFinite(timing.mergedAt)) mark(position(timing.mergedAt), "Merged to main", timing.mergedAt);

    // Estimate label width without a DOM measurement so this also works in hidden SVGs.
    const rows = [-Infinity, -Infinity];
    waves.filter((wave) => Number.isFinite(wave.start) && Number.isFinite(wave.end))
      .slice().sort((a, b) => a.start - b.start).forEach((wave) => {
        const left = position(wave.start);
        const right = position(wave.end);
        group.append("rect").attr("class", "plan-strip-wave")
          .attr("x", Math.min(left, x2 - 4)).attr("y", y - 3)
          .attr("width", Math.max(4, right - left)).attr("height", 6);
        const label = "Wave " + wave.id + " " + format(wave.seconds);
        const center = (left + right) / 2;
        const halfWidth = label.length * 3.3;
        const row = center - halfWidth >= rows[0] ? 0 : center - halfWidth >= rows[1] ? 1 :
          (rows[0] <= rows[1] ? 0 : 1);
        rows[row] = center + halfWidth + 8;
        group.append("text").attr("class", "plan-strip-wave-label")
          .attr("x", center).attr("y", y + 18 + row * 14).attr("text-anchor", "middle").text(label);
      });
    const seconds = Number.isFinite(timing.seconds) ? timing.seconds : end - timing.start;
    group.append("text").attr("class", "plan-strip-total")
      .attr("x", x2).attr("y", y + 46).attr("text-anchor", "end")
      .text(timing.running ? format(seconds) + " so far" : "Total " + format(seconds));
    return group;
  }

  window.snodoPlan = window.snodoPlan || {};
  window.snodoPlan.strip = { draw };
}());
