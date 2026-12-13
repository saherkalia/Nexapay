/* Tiny canvas chart kit: timeline (with forecast band), donut, heatmap */
(function () {
  const C = (window.NXC = {});

  function setup(canvas) {
    const dpr = Math.min(devicePixelRatio || 1, 2);
    const r = canvas.getBoundingClientRect();
    canvas.width = Math.max(1, Math.floor(r.width * dpr));
    canvas.height = Math.max(1, Math.floor(r.height * dpr));
    const x = canvas.getContext("2d");
    x.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { x, w: r.width, h: r.height };
  }
  const fmtDate = (iso) => new Date(iso + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" });

  /* ---------- timeline ---------- */
  C.timeline = function (canvas, o) {
    const hist = o.history || [], fc = o.forecast || [], anomalies = o.anomalies || [];
    const all = hist.map((p) => ({ date: p.date, v: p.value })).concat(fc.map((p) => ({ date: p.date, f: p })));
    const n = all.length;
    let prog = 0, hover = -1, geo = null;
    if (!n) return;

    function draw() {
      const { x, w, h } = setup(canvas);
      const padL = 56, padR = 14, padT = 14, padB = 28;
      let max = 0;
      hist.forEach((p) => (max = Math.max(max, p.value)));
      fc.forEach((p) => (max = Math.max(max, p.hi)));
      max = max * 1.12 || 1;
      const X = (i) => padL + ((w - padL - padR) * i) / (n - 1 || 1);
      const Y = (v) => padT + (h - padT - padB) * (1 - v / max);
      geo = { padL, padR, w, h, X, Y };

      x.font = '11px "Share Tech Mono", monospace';
      x.textAlign = "right";
      x.fillStyle = "#7b8fb6";
      x.strokeStyle = "rgba(0,229,255,.08)";
      x.lineWidth = 1;
      for (let i = 0; i <= 4; i++) {
        const y = Y((max * i) / 4);
        x.beginPath(); x.moveTo(padL, y); x.lineTo(w - padR, y); x.stroke();
        x.fillText(NX.short((max * i) / 4), padL - 8, y + 4);
      }
      x.textAlign = "center";
      const step = Math.max(1, Math.ceil(n / (w < 520 ? 5 : 9)));
      for (let i = 0; i < n; i += step) x.fillText(fmtDate(all[i].date), X(i), h - 8);

      if (fc.length) {
        const dx = (X(hist.length - 1) + X(hist.length)) / 2;
        x.setLineDash([4, 4]); x.strokeStyle = "rgba(255,43,214,.4)";
        x.beginPath(); x.moveTo(dx, padT); x.lineTo(dx, h - padB); x.stroke(); x.setLineDash([]);
        x.fillStyle = "rgba(255,43,214,.8)"; x.textAlign = "left"; x.fillText("FORECAST ▸", dx + 6, padT + 10);
      }

      x.save();
      x.beginPath(); x.rect(0, 0, padL + (w - padL) * prog, h); x.clip();

      const g = x.createLinearGradient(0, padT, 0, h - padB);
      g.addColorStop(0, "rgba(0,229,255,.34)"); g.addColorStop(1, "rgba(0,229,255,0)");
      x.beginPath();
      hist.forEach((p, i) => (i ? x.lineTo(X(i), Y(p.value)) : x.moveTo(X(i), Y(p.value))));
      x.lineTo(X(hist.length - 1), h - padB); x.lineTo(X(0), h - padB); x.closePath();
      x.fillStyle = g; x.fill();

      x.beginPath();
      hist.forEach((p, i) => (i ? x.lineTo(X(i), Y(p.value)) : x.moveTo(X(i), Y(p.value))));
      x.strokeStyle = "#00e5ff"; x.lineWidth = 2; x.shadowColor = "#00e5ff"; x.shadowBlur = 10; x.stroke(); x.shadowBlur = 0;

      if (fc.length) {
        const off = hist.length, last = hist[off - 1].value;
        x.beginPath(); x.moveTo(X(off - 1), Y(last));
        fc.forEach((p, i) => x.lineTo(X(off + i), Y(p.hi)));
        for (let i = fc.length - 1; i >= 0; i--) x.lineTo(X(off + i), Y(fc[i].lo));
        x.closePath(); x.fillStyle = "rgba(255,43,214,.14)"; x.fill();
        x.beginPath(); x.moveTo(X(off - 1), Y(last));
        fc.forEach((p, i) => x.lineTo(X(off + i), Y(p.value)));
        x.setLineDash([6, 5]); x.strokeStyle = "#ff2bd6"; x.lineWidth = 2; x.shadowColor = "#ff2bd6"; x.shadowBlur = 10; x.stroke();
        x.setLineDash([]); x.shadowBlur = 0;
      }
      anomalies.forEach((a) => {
        const i = hist.findIndex((p) => p.date === a.date);
        if (i < 0) return;
        x.beginPath(); x.arc(X(i), Y(hist[i].value), 5, 0, 6.283);
        x.fillStyle = a.direction === "spike" ? "#b6ff3b" : "#ff3d6e";
        x.shadowColor = x.fillStyle; x.shadowBlur = 14; x.fill(); x.shadowBlur = 0;
      });
      x.restore();

      if (hover >= 0 && prog >= 1) {
        const p = all[hover], val = p.f ? p.f.value : p.v;
        x.strokeStyle = "rgba(255,255,255,.35)"; x.lineWidth = 1;
        x.beginPath(); x.moveTo(X(hover), padT); x.lineTo(X(hover), h - padB); x.stroke();
        x.beginPath(); x.arc(X(hover), Y(val), 5, 0, 6.283); x.fillStyle = p.f ? "#ff2bd6" : "#00e5ff"; x.fill();
      }
    }

    function animate(t0) {
      const t = (performance.now() - t0) / 900;
      prog = Math.min(1, t);
      prog = 1 - Math.pow(1 - prog, 3);
      draw();
      if (t < 1) requestAnimationFrame(() => animate(t0));
    }
    requestAnimationFrame(() => animate(performance.now()));

    canvas.onmousemove = (e) => {
      if (!geo) return;
      const r = canvas.getBoundingClientRect();
      const i = Math.round(((e.clientX - r.left - geo.padL) / (geo.w - geo.padL - geo.padR)) * (n - 1));
      if (i < 0 || i >= n) { hover = -1; NX.tip(null); draw(); return; }
      hover = i;
      const p = all[i];
      const html = p.f
        ? "<b>" + fmtDate(p.date) + "</b> · forecast<br>" + NX.short(p.f.value) + " <span style='color:#7b8fb6'>(" + NX.short(p.f.lo) + " – " + NX.short(p.f.hi) + ")</span>"
        : "<b>" + fmtDate(p.date) + "</b><br>" + NX.short(p.v);
      NX.tip(html, e.clientX, e.clientY);
      draw();
    };
    canvas.onmouseleave = () => { hover = -1; NX.tip(null); draw(); };
    let rt;
    addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(() => { prog = 1; draw(); }, 120); });
  };

  /* ---------- donut ---------- */
  C.donut = function (canvas, items, centerTop, centerBottom) {
    const { x, w, h } = setup(canvas);
    const cx = w / 2, cy = h / 2, R = Math.min(w, h) / 2 - 8, r = R * 0.64;
    const total = items.reduce((s, i) => s + i.value, 0) || 1;
    let a = -Math.PI / 2;
    items.forEach((it) => {
      const sweep = (it.value / total) * Math.PI * 2;
      const gap = items.length > 1 ? 0.035 : 0;
      x.beginPath(); x.arc(cx, cy, (R + r) / 2, a + gap, a + sweep - gap);
      x.strokeStyle = it.color; x.lineWidth = R - r; x.shadowColor = it.color; x.shadowBlur = 14; x.stroke();
      a += sweep;
    });
    x.shadowBlur = 0; x.textAlign = "center"; x.fillStyle = "#fff";
    x.font = '700 20px Orbitron, sans-serif'; x.fillText(centerTop, cx, cy + 4);
    x.font = '12px "Share Tech Mono", monospace'; x.fillStyle = "#7b8fb6"; x.fillText(centerBottom, cx, cy + 22);
  };

  /* ---------- heatmap ---------- */
  C.heat = function (canvas, grid) {
    const { x, w, h } = setup(canvas);
    const padL = 36, padT = 6, padB = 20;
    const cw = (w - padL) / 24, ch = (h - padT - padB) / 7;
    let max = 1;
    grid.forEach((r) => r.forEach((v) => (max = Math.max(max, v))));
    const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
    x.font = '11px "Share Tech Mono", monospace';
    const cells = [];
    for (let d = 0; d < 7; d++) {
      x.fillStyle = "#7b8fb6"; x.textAlign = "right"; x.fillText(days[d], padL - 8, padT + d * ch + ch / 2 + 4);
      for (let hr = 0; hr < 24; hr++) {
        const v = grid[d][hr], p = v / max;
        x.fillStyle = v ? "rgba(" + Math.round(0 + 255 * p * p) + "," + Math.round(229 - 186 * p) + "," + Math.round(255 - 41 * p) + "," + (0.12 + 0.88 * p).toFixed(2) + ")" : "rgba(255,255,255,.03)";
        const rx = padL + hr * cw + 1.5, ry = padT + d * ch + 1.5;
        x.beginPath();
        if (x.roundRect) x.roundRect(rx, ry, cw - 3, ch - 3, 4); else x.rect(rx, ry, cw - 3, ch - 3);
        x.fill();
        cells.push({ x: rx, y: ry, w: cw - 3, h: ch - 3, d, hr, v });
      }
    }
    x.fillStyle = "#7b8fb6"; x.textAlign = "center";
    for (let hr = 0; hr < 24; hr += 3) x.fillText(String(hr).padStart(2, "0"), padL + hr * cw + cw / 2, h - 5);
    canvas.onmousemove = (e) => {
      const r = canvas.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
      const c = cells.find((k) => mx >= k.x && mx <= k.x + k.w && my >= k.y && my <= k.y + k.h);
      if (c) NX.tip("<b>" + days[c.d] + " " + String(c.hr).padStart(2, "0") + ":00</b><br>" + c.v + " payments", e.clientX, e.clientY);
      else NX.tip(null);
    };
    canvas.onmouseleave = () => NX.tip(null);
  };
})();
