// Drawing helpers for the results page: line chart, bars, tables. Written by hand instead of using a library, so that the
// page is a handful of small files, works without a network and can be read from top to bottom.
//
// All times are in microseconds. The page includes this file and then uses PingPong.lineChart() and so on. It needs an
// element with the id "tooltip" for the box that shows the exact values.

var PingPong = (function () {
  "use strict";

  var SVGNS = "http://www.w3.org/2000/svg";

  // ---------------------------------------------------------------------------------------
  // Small helpers
  // ---------------------------------------------------------------------------------------

  // A new SVG element with these attributes, added to `parent`.
  function el(tag, attrs, parent) {
    var node = document.createElementNS(SVGNS, tag);
    for (var k in attrs) node.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(node);
    return node;
  }

  // A new HTML element with this text, added to `parent`.
  function h(tag, text, parent) {
    var node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (parent) parent.appendChild(node);
    return node;
  }

  // Values are missing where a run has too few samples for a percentile.
  function known(v) { return typeof v === "number" && isFinite(v); }

  // 0.974 -> "0.97 µs", 18.55 -> "18.6 µs", 1048.2 -> "1,048 µs": three digits say enough. The space between number
  // and unit (\u00a0) does not break at the end of a line.
  function us(v) {
    if (!known(v)) return "–";
    var digits = v >= 100 ? 0 : v >= 10 ? 1 : 2;
    return (v >= 1000 ? Math.round(v).toLocaleString("en-US") : v.toFixed(digits)) + "\u00a0µs";
  }

  function tickLabel(v) {
    if (v >= 1000) return (v / 1000) + " ms";
    return v + " µs";
  }

  // The powers of ten around the values, for a logarithmic axis.
  function decades(values) {
    var logs = values.filter(known).map(function (v) { return Math.log10(v); });
    var ticks = [], low = Math.floor(Math.min.apply(null, logs)), high = Math.ceil(Math.max.apply(null, logs));
    for (var e = low; e <= high; e++) ticks.push(Number((Math.pow(10, e)).toPrecision(1)));
    return ticks;
  }

  // Lets the pointer and the keyboard (Tab, then the arrow keys) choose one of the points of a chart. `positions` has the
  // x of each point in the picture, which is `width` wide. Calls show(number of the point) and hide().
  function choosePoint(svg, area, width, positions, show, hide) {
    var current = -1;
    function choose(i) { current = i; show(i); }
    area.addEventListener("pointermove", function (ev) {
      var box = svg.getBoundingClientRect(), px = (ev.clientX - box.left) / box.width * width, best = 0;
      positions.forEach(function (p, i) { if (Math.abs(p - px) < Math.abs(positions[best] - px)) best = i; });
      choose(best);
    });
    area.addEventListener("pointerleave", hide);
    svg.addEventListener("focus", function () { choose(current < 0 ? 0 : current); });
    svg.addEventListener("blur", hide);
    svg.addEventListener("keydown", function (ev) {
      if (ev.key === "ArrowRight") { choose(Math.min(positions.length - 1, current + 1)); ev.preventDefault(); }
      if (ev.key === "ArrowLeft") { choose(Math.max(0, current - 1)); ev.preventDefault(); }
      if (ev.key === "Escape") hide();
    });
  }

  // Shows the box with the exact values next to the point (px, py) of a picture that is `width` wide in `container`.
  function placeTooltip(tip, container, width, px, py) {
    tip.style.display = "block";
    var box = container.getBoundingClientRect(), scale = box.width / width;
    var left = box.left + window.scrollX + px * scale + 12;
    // To the left of the point if there is not enough room to the right of it.
    if (left + tip.offsetWidth > window.scrollX + document.documentElement.clientWidth - 8) left -= tip.offsetWidth + 24;
    tip.style.left = Math.max(8, left) + "px";
    tip.style.top = (box.top + window.scrollY + py * scale) + "px";
  }

  // ---------------------------------------------------------------------------------------
  // Line chart. The x positions are numbers, the y axis is logarithmic.
  //
  //   xs, xLabels, xTitle   positions of the points, what is written below them, title of the axis
  //   yTicks                values of the horizontal lines; the first and the last one are the limits of the axis
  //   series                [{color, short, tiny, values}]: `short` is the name at the end of the line, `tiny` the one
  //                         for a narrow screen
  //   aria                  what a screen reader says
  // ---------------------------------------------------------------------------------------
  function lineChart(container, cfg) {
    container.textContent = "";
    var tip = document.getElementById("tooltip");

    // 1. Geometry. W and H are the picture, m its margins, iw and ih what is left for the lines.
    // Draw at the container's real width so that text keeps its 11px size on a phone.
    var W = Math.max(300, Math.round(container.clientWidth || 860));
    var narrow = W < 560;
    var H = narrow ? 300 : 380, m = { t: 16, r: narrow ? 104 : 150, b: 44, l: narrow ? 48 : 64 };
    var iw = W - m.l - m.r, ih = H - m.t - m.b;
    var everyOther = iw / cfg.xs.length < 56;  // thin out x labels when they would touch
    var svg = el("svg", { viewBox: "0 0 " + W + " " + H, role: "img", tabindex: "0",
      "aria-label": cfg.aria }, container);

    // x() and y() turn a value into a position in the picture.
    var yMin = cfg.yTicks[0], yMax = cfg.yTicks[cfg.yTicks.length - 1];
    var ly = function (v) { return Math.log10(v); };
    var y = function (v) { return m.t + ih - (ly(v) - ly(yMin)) / (ly(yMax) - ly(yMin)) * ih; };
    var xs = cfg.xs, x0 = xs[0], x1 = xs[xs.length - 1];
    var x = function (v) { return m.l + (v - x0) / (x1 - x0) * iw; };

    // 2. Grid and axis labels.
    var grid = el("g", {}, svg);
    cfg.yTicks.forEach(function (t) {
      el("line", { x1: m.l, x2: m.l + iw, y1: y(t), y2: y(t), stroke: "var(--grid)", "stroke-width": 1 }, grid);
      var g = el("g", { "class": "tick" }, grid);
      var tx = el("text", { x: m.l - 8, y: y(t) + 4, "text-anchor": "end" }, g);
      tx.textContent = tickLabel(t);
    });
    el("line", { x1: m.l, x2: m.l + iw, y1: m.t + ih, y2: m.t + ih, stroke: "var(--axis)", "stroke-width": 1 }, grid);
    xs.forEach(function (v, i) {
      if (everyOther && i % 2 === 1 && i !== xs.length - 1) return;
      var g = el("g", { "class": "tick" }, grid);
      var tx = el("text", { x: x(v), y: m.t + ih + 18, "text-anchor": "middle" }, g);
      tx.textContent = cfg.xLabels[i];
    });
    if (cfg.xTitle) {
      var xt = el("text", { "class": "axis-label", x: m.l + iw / 2, y: H - 6, "text-anchor": "middle" }, svg);
      xt.textContent = cfg.xTitle;
    }

    // The vertical line that follows the pointer. Drawn first, so that the data stays on top of it.
    var cross = el("line", { y1: m.t, y2: m.t + ih, stroke: "var(--axis)", "stroke-width": 1, visibility: "hidden" }, svg);

    // 3. Lines, points and the label at the end of each line. Points without a value are skipped.
    var labelY = [];
    cfg.series.forEach(function (s) {
      var pts = [], lastValue;
      s.values.forEach(function (v, i) { if (known(v)) { pts.push([x(xs[i]), y(v)]); lastValue = v; } });
      if (!pts.length) return;
      el("path", { d: "M" + pts.map(function (p) { return p[0].toFixed(1) + "," + p[1].toFixed(1); }).join("L"),
        fill: "none", stroke: "var(" + s.color + ")", "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, svg);
      pts.forEach(function (p) {
        el("circle", { cx: p[0], cy: p[1], r: 4, fill: "var(" + s.color + ")", stroke: "var(--surface-1)", "stroke-width": 2 }, svg);
      });
      var last = pts[pts.length - 1];
      labelY.push({ y: last[1], s: s, x: last[0], value: lastValue });
    });
    // Labels that would overlap are moved apart, at least 14px, and connected to their line by a thin one.
    labelY.sort(function (a, b) { return a.y - b.y; });
    for (var i = 1; i < labelY.length; i++) {
      if (labelY[i].y - labelY[i - 1].y < 14) labelY[i].ly = (labelY[i - 1].ly || labelY[i - 1].y) + 14;
    }
    labelY.forEach(function (L) {
      var ty = L.ly || L.y;
      if (L.ly) el("line", { x1: L.x + 6, y1: L.y, x2: L.x + 14, y2: ty, stroke: "var(--axis)", "stroke-width": 1 }, svg);
      var t = el("text", { "class": "end-label", x: L.x + 16, y: ty + 4 }, svg);
      t.textContent = (narrow ? L.s.tiny || L.s.short : L.s.short) + " " + us(L.value);
    });

    // 4. The box with the exact values, for the pointer and for the keyboard (Tab, then the arrow keys).
    var hit = el("rect", { x: m.l - 20, y: m.t, width: iw + 40, height: ih, fill: "transparent" }, svg);
    function show(idx) {
      var px = x(xs[idx]);
      cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.setAttribute("visibility", "visible");
      tip.textContent = "";
      h("div", cfg.xLabels[idx], tip).className = "tt-head";
      cfg.series.filter(function (s) { return known(s.values[idx]); }).sort(function (a, b) {
        return b.values[idx] - a.values[idx];
      }).forEach(function (s) {
        var row = h("div", null, tip); row.className = "row";
        var key = h("i", null, row); key.style.background = "var(" + s.color + ")";
        h("b", us(s.values[idx]), row);
        h("span", s.short, row);
      });
      placeTooltip(tip, container, W, px, m.t);
    }
    function hide() { cross.setAttribute("visibility", "hidden"); tip.style.display = "none"; }
    choosePoint(svg, hit, W, xs.map(x), show, hide);
  }

  // ---------------------------------------------------------------------------------------
  // Trend: how one value developed from release to release, compared with the first one, which is 100 %.
  //
  //   color    CSS variable of the line
  //   points   [{label, sub, value, low, high, note, lines}], oldest first. `value` is 0.46 for 46 %, `low` and `high` are
  //            the ends of its confidence interval. `sub` is written below the label where there is room, `note` right at
  //            the dot, `lines` is the text in the box with the exact values
  //   aria     what a screen reader says
  // ---------------------------------------------------------------------------------------
  function trend(container, cfg) {
    container.textContent = "";
    var tip = document.getElementById("tooltip"), points = cfg.points;
    var W = Math.max(200, Math.round(container.clientWidth || 280)), m = { t: 10, r: 26, b: 24, l: 50 };
    var iw = W - m.l - m.r, ih = 114, gap = iw / Math.max(1, points.length - 1);
    var subs = gap >= 72;  // room for a second line of labels
    if (subs) m.b += 14;
    var H = m.t + ih + m.b;
    var svg = el("svg", { viewBox: "0 0 " + W + " " + H, role: "img", tabindex: "0", "aria-label": cfg.aria }, container);

    // The axis starts at zero, so that half the time looks like half. It ends at 100 % or above the slowest release.
    var top = Math.max(1, Math.ceil(10 * Math.max.apply(null, points.map(function (p) { return p.high; }))) / 10);
    if (top <= 1.1) top = 1;
    var y = function (v) { return m.t + ih - v / top * ih; };
    var x = function (i) { return m.l + i * gap; };

    var grid = el("g", { "class": "tick" }, svg);
    [0, 0.5, 1].forEach(function (v) {
      el("line", { x1: m.l - 6, x2: W - m.r + 10, y1: y(v), y2: y(v), stroke: v ? "var(--grid)" : "var(--axis)" }, grid);
      el("text", { x: m.l - 12, y: y(v) + 4, "text-anchor": "end" }, grid).textContent = 100 * v + "\u00a0%";
    });
    // The newest release always has its label. Where the labels would touch, only every second, third, ... one stays.
    var every = Math.ceil(44 / gap), last = points.length - 1;
    points.forEach(function (p, i) {
      if ((last - i) % every) return;
      el("text", { x: x(i), y: y(0) + 18, "text-anchor": "middle" }, grid).textContent = p.label;
      if (p.sub && subs) el("text", { x: x(i), y: y(0) + 32, "text-anchor": "middle" }, grid).textContent = p.sub;
    });

    el("path", { d: "M" + points.map(function (p, i) { return x(i).toFixed(1) + "," + y(p.value).toFixed(1); }).join("L"),
      fill: "none", stroke: "var(" + cfg.color + ")", "stroke-width": 2, "stroke-linejoin": "round" }, svg);
    var dots = points.map(function (p, i) {
      // The interval is often smaller than the dot, and then only the dot is visible.
      el("line", { x1: x(i), x2: x(i), y1: y(p.low), y2: y(p.high), stroke: "var(" + cfg.color + ")", "stroke-width": 2 }, svg);
      return el("circle", { cx: x(i), cy: y(p.value), r: 4, fill: "var(" + cfg.color + ")", stroke: "var(--surface-1)",
        "stroke-width": 2 }, svg);
    });
    el("text", { "class": "end-label", x: x(last), y: y(points[last].low) + 18, "text-anchor": "middle" }, svg)
      .textContent = Math.round(100 * points[last].value) + "\u00a0%";
    // On the side of the dot where the line does not come from. The last point has the label with its value there.
    points.forEach(function (p, i) {
      if (!p.note || !i || i === last) return;
      var below = p.value < points[i - 1].value;
      el("text", { "class": "end-label", x: x(i), y: below ? y(p.low) + 18 : y(p.high) - 10, "text-anchor": "middle" }, svg)
        .textContent = p.note;
    });

    var area = el("rect", { x: 0, y: 0, width: W, height: H, fill: "transparent" }, svg);
    function hide() {
      dots.forEach(function (dot) { dot.setAttribute("r", 4); });
      tip.style.display = "none";
    }
    choosePoint(svg, area, W, points.map(function (p, i) { return x(i); }), function (chosen) {
      hide();
      dots[chosen].setAttribute("r", 6);
      tip.textContent = "";
      h("div", points[chosen].label + (points[chosen].sub ? " in S-CORE " + points[chosen].sub : ""), tip).className = "tt-head";
      points[chosen].lines.forEach(function (line, i) { h(i ? "div" : "b", line, tip); });
      placeTooltip(tip, container, W, x(chosen), y(points[chosen].value));
    }, hide);
  }

  // ---------------------------------------------------------------------------------------
  // Horizontal bars with the value at the end. The longest bar of `rows` is full width.
  //
  //   rows   [{label, value, context, detail}]: `context` draws the bar in grey, for what is only there to compare
  //          with; `detail` is a second line of text in the box with the exact values
  // ---------------------------------------------------------------------------------------
  function bars(container, title, rows) {
    var tip = document.getElementById("tooltip");
    if (title) h("p", title, container).className = "bars-title";
    var list = h("div", null, container);
    list.className = "bars";
    list.setAttribute("role", "list");
    var longest = Math.max.apply(null, rows.map(function (r) { return r.value; }));
    rows.forEach(function (r) {
      var row = h("div", null, list);
      row.className = "bar-row";
      row.tabIndex = 0;
      row.setAttribute("role", "listitem");
      row.setAttribute("aria-label", r.label + ": " + us(r.value) + (r.detail ? ", " + r.detail : ""));
      h("div", r.label, row).className = "bar-label";
      var line = h("div", null, row);
      line.className = "bar-line";
      var bar = h("div", null, line);
      bar.className = r.context ? "bar context" : "bar";
      // 80px stay free for the value to the right of the longest bar.
      bar.style.width = "calc((100% - 80px) * " + (r.value / longest).toFixed(4) + ")";
      h("span", us(r.value), line).className = "bar-value";

      if (!r.detail) return;
      function show() {
        tip.textContent = "";
        h("div", r.label, tip).className = "tt-head";
        h("b", us(r.value), tip);
        h("div", r.detail, tip);
        tip.style.display = "block";
        var box = bar.getBoundingClientRect();
        tip.style.left = Math.max(8, box.left + window.scrollX) + "px";
        tip.style.top = (box.bottom + window.scrollY + 6) + "px";
      }
      function hide() { tip.style.display = "none"; }
      row.addEventListener("pointerenter", show);
      row.addEventListener("pointerleave", hide);
      row.addEventListener("focus", show);
      row.addEventListener("blur", hide);
    });
  }

  // ---------------------------------------------------------------------------------------
  // Legend, table, buttons
  // ---------------------------------------------------------------------------------------

  // items: [{color, name}]
  function legend(node, items) {
    node.textContent = "";
    items.forEach(function (it) {
      var s = h("span", null, node);
      var i = h("i", null, s);
      i.style.background = "var(" + it.color + ")";
      s.appendChild(document.createTextNode(it.name));
    });
  }

  // head: the titles of the columns. rows: arrays, one for each row, with text or {text, href} for a link.
  function table(node, caption, head, rows) {
    var t = h("table", null, node);
    if (caption) h("caption", caption, t);
    var tr = h("tr", null, h("thead", null, t));
    head.forEach(function (c) { h("th", c, tr).setAttribute("scope", "col"); });
    var tb = h("tbody", null, t);
    rows.forEach(function (r) {
      var row = h("tr", null, tb);
      r.forEach(function (c) {
        if (c.href) h("a", c.text, h("td", null, row)).href = c.href;
        else h("td", c, row);
      });
    });
  }

  // One button for each name. Calls `draw` with the number of the chosen one, and once at the start with 0.
  function buttons(node, names, draw) {
    names.forEach(function (name, i) {
      var b = h("button", name, node);
      b.type = "button";
      b.setAttribute("aria-pressed", i === 0 ? "true" : "false");
      b.addEventListener("click", function () {
        node.querySelectorAll("button").forEach(function (o) { o.setAttribute("aria-pressed", o === b ? "true" : "false"); });
        draw(i);
      });
    });
    draw(0);
  }

  // Charts are drawn for the real width of their place, so they are drawn again when that width changes, for example
  // when a phone is turned.
  function redrawOnResize(node, draw) {
    var lastWidth = node.clientWidth, pending = 0;
    window.addEventListener("resize", function () {
      cancelAnimationFrame(pending);
      pending = requestAnimationFrame(function () {
        if (node.clientWidth === lastWidth) return;
        lastWidth = node.clientWidth;
        document.getElementById("tooltip").style.display = "none";
        draw();
      });
    });
  }

  return { h: h, us: us, decades: decades, lineChart: lineChart, trend: trend, bars: bars, legend: legend, table: table,
    buttons: buttons, redrawOnResize: redrawOnResize };
})();
