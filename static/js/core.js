/* NexaPay core helpers */
(function () {
  const NX = (window.NX = {});
  const meta = document.querySelector('meta[name="csrf-token"]');
  const csrf = meta ? meta.content : "";

  NX.METHODS = { upi: "UPI", credit_card: "Credit Card", debit_card: "Debit Card", netbanking: "Net Banking", wallet: "Wallet", bnpl: "Pay Later" };
  NX.COLORS = ["#00e5ff", "#ff2bd6", "#8a5cff", "#b6ff3b", "#ffb800", "#ff6a3d"];

  NX.esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  NX.inr = function (paise, dec) {
    const neg = paise < 0;
    paise = Math.abs(Math.round(paise || 0));
    const r = Math.floor(paise / 100), ps = paise % 100;
    let s = String(r);
    if (s.length > 3) {
      let head = s.slice(0, -3), tail = s.slice(-3), parts = [];
      while (head.length > 2) { parts.unshift(head.slice(-2)); head = head.slice(0, -2); }
      if (head) parts.unshift(head);
      s = parts.concat([tail]).join(",");
    }
    return (neg ? "-" : "") + "₹" + s + (dec ? "." + String(ps).padStart(2, "0") : "");
  };

  NX.short = function (paise) {
    const r = Math.abs(paise) / 100;
    let v;
    if (r >= 1e7) v = (r / 1e7).toFixed(2) + "Cr";
    else if (r >= 1e5) v = (r / 1e5).toFixed(2) + "L";
    else if (r >= 1e3) v = (r / 1e3).toFixed(1) + "K";
    else v = Math.round(r);
    return "₹" + v;
  };

  NX.pct = (x, d = 1) => (x * 100).toFixed(d) + "%";

  NX.utc = (ts) => new Date(String(ts).replace(" ", "T") + "Z");
  NX.istTime = (ts) => NX.utc(ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });
  NX.istFull = (ts) => NX.utc(ts).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: true });

  NX.api = async function (url, opt = {}) {
    const o = { method: opt.method || "GET", headers: { Accept: "application/json" }, credentials: "same-origin" };
    if (opt.body !== undefined) {
      o.method = opt.method || "POST";
      o.headers["Content-Type"] = "application/json";
      o.body = JSON.stringify(opt.body);
    }
    if (o.method !== "GET") o.headers["X-CSRF-Token"] = csrf;
    const r = await fetch(url, o);
    let j = {};
    try { j = await r.json(); } catch (e) { /* non-JSON */ }
    if (r.status === 401) { location.href = "/login"; throw new Error("Session expired"); }
    if (!r.ok) { const err = new Error(j.error || "Request failed (" + r.status + ")"); err.status = r.status; throw err; }
    return j;
  };

  NX.toast = function (msg, type) {
    const box = document.getElementById("toasts");
    if (!box) return;
    const t = document.createElement("div");
    t.className = "toast " + (type || "");
    t.textContent = msg;
    box.appendChild(t);
    setTimeout(() => { t.style.opacity = "0"; t.style.transition = "opacity .4s"; setTimeout(() => t.remove(), 400); }, 3200);
  };

  NX.countUp = function (el, to, fmt, ms) {
    fmt = fmt || ((v) => Math.round(v).toLocaleString("en-IN"));
    ms = ms || 900;
    const t0 = performance.now();
    (function step(t) {
      const p = Math.min(1, (t - t0) / ms), e = 1 - Math.pow(1 - p, 3);
      el.textContent = fmt(to * e);
      if (p < 1) requestAnimationFrame(step);
    })(t0);
  };

  NX.copy = function (text) {
    const done = () => NX.toast("Copied to clipboard", "good");
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done, () => NX.toast("Copy failed", "bad"));
    } else {
      const ta = document.createElement("textarea");
      ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      try { document.execCommand("copy"); done(); } catch (e) { NX.toast("Copy failed", "bad"); }
      ta.remove();
    }
  };

  NX.md = function (text) {
    const lines = NX.esc(text).split("\n");
    let html = "", inList = false;
    for (const ln of lines) {
      const li = ln.match(/^\s*-\s+(.*)$/);
      if (li) { if (!inList) { html += "<ul>"; inList = true; } html += "<li>" + li[1] + "</li>"; continue; }
      if (inList) { html += "</ul>"; inList = false; }
      html += ln.trim() ? "<div>" + ln + "</div>" : "<div style='height:6px'></div>";
    }
    if (inList) html += "</ul>";
    return html.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>");
  };

  // tooltip helper
  NX.tip = function (html, x, y) {
    const t = document.getElementById("tip");
    if (!t) return;
    if (html == null) { t.style.opacity = 0; return; }
    t.innerHTML = html;
    t.style.opacity = 1;
    const w = t.offsetWidth;
    t.style.left = Math.min(innerWidth - w - 10, x + 14) + "px";
    t.style.top = y + 14 + "px";
  };

  // generic count-up for [data-count]
  document.querySelectorAll("[data-count]").forEach((el) => NX.countUp(el, parseFloat(el.dataset.count), (v) => Math.round(v).toString(), 1200));
})();
