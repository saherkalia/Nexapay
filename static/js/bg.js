/* Sci-fi background: starfield + perspective grid */
(function () {
  const c = document.getElementById("bg");
  if (!c) return;
  const x = c.getContext("2d");
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let w, h, dpr, stars = [], mouse = { x: 0.5, y: 0.5 };

  function size() {
    dpr = Math.min(devicePixelRatio || 1, 2);
    w = c.width = Math.floor(innerWidth * dpr);
    h = c.height = Math.floor(innerHeight * dpr);
    stars = [];
    const n = Math.round((innerWidth * innerHeight) / 13000);
    for (let i = 0; i < n; i++) {
      stars.push({ x: Math.random() * w, y: Math.random() * h * 0.64, r: (Math.random() * 1.2 + 0.3) * dpr, s: Math.random() * 0.4 + 0.05, t: Math.random() * 6.28, c: Math.random() < 0.2 ? "255,43,214" : "160,230,255" });
    }
  }

  function frame(t) {
    x.clearRect(0, 0, w, h);
    for (const s of stars) {
      const a = 0.3 + 0.7 * Math.abs(Math.sin(t / 1500 + s.t));
      x.fillStyle = "rgba(" + s.c + "," + (a * 0.75).toFixed(3) + ")";
      x.beginPath();
      x.arc(s.x + (mouse.x - 0.5) * s.r * 9, s.y + (mouse.y - 0.5) * s.r * 5, s.r, 0, 6.2832);
      x.fill();
      if (!reduce) { s.x += s.s * dpr * 0.12; if (s.x > w) s.x = 0; }
    }
    const hy = h * 0.66;
    const g = x.createLinearGradient(0, hy - 90 * dpr, 0, hy + 10 * dpr);
    g.addColorStop(0, "rgba(138,92,255,0)");
    g.addColorStop(1, "rgba(138,92,255,.14)");
    x.fillStyle = g;
    x.fillRect(0, hy - 90 * dpr, w, 100 * dpr);

    x.lineWidth = dpr;
    const cx = w / 2 + (mouse.x - 0.5) * 90 * dpr;
    for (let i = -22; i <= 22; i++) {
      x.strokeStyle = "rgba(0,229,255," + Math.max(0.015, 0.1 - 0.0034 * Math.abs(i)).toFixed(3) + ")";
      x.beginPath();
      x.moveTo(cx + i * 9 * dpr, hy);
      x.lineTo(cx + i * (w / 11), h);
      x.stroke();
    }
    const phase = reduce ? 0 : (t / 5000) % 1;
    for (let k = 0; k < 14; k++) {
      const p = (k + phase) / 14, y = hy + (h - hy) * p * p;
      x.strokeStyle = "rgba(255,43,214," + (0.03 + 0.17 * p).toFixed(3) + ")";
      x.beginPath(); x.moveTo(0, y); x.lineTo(w, y); x.stroke();
    }
    if (!reduce) requestAnimationFrame(frame);
  }

  addEventListener("resize", () => { size(); if (reduce) frame(0); });
  addEventListener("mousemove", (e) => { mouse.x = e.clientX / innerWidth; mouse.y = e.clientY / innerHeight; }, { passive: true });
  size();
  requestAnimationFrame(frame);
})();
