/* AI Lab: copilot chat, risk lab, forecast chart */
(function () {
  const $ = (id) => document.getElementById(id);

  /* ---------- copilot ---------- */
  const msgs = $("msgs"), form = $("chatForm"), input = $("chatIn");
  function add(cls, html) {
    const d = document.createElement("div");
    d.className = "msg " + cls;
    d.innerHTML = html;
    msgs.appendChild(d);
    msgs.scrollTop = msgs.scrollHeight;
    return d;
  }
  async function ask(text) {
    text = text.trim();
    if (!text) return;
    add("u", NX.esc(text));
    input.value = "";
    const t = add("a typing", "<span></span><span></span><span></span>");
    try {
      const r = await NX.api("/api/copilot", { body: { message: text } });
      t.classList.remove("typing");
      t.innerHTML = NX.md(r.text);
    } catch (e) {
      t.classList.remove("typing");
      t.innerHTML = "<span class='rd'>" + NX.esc(e.message) + "</span>";
    }
    msgs.scrollTop = msgs.scrollHeight;
  }
  form.addEventListener("submit", (e) => { e.preventDefault(); ask(input.value); });
  $("sugg").addEventListener("click", (e) => { const b = e.target.closest(".chip"); if (b) ask(b.textContent); });

  /* ---------- risk lab ---------- */
  const lab = $("lab");
  const PRESETS = {
    normal: { method: "upi", amount: 1500, hour: 15, email_10m: 0, ip_10m: 0, ip_emails_1h: 1, fails_1h: 0, prior_success: 3, disposable: false },
    testing: { method: "credit_card", amount: 100, hour: 3, email_10m: 7, ip_10m: 8, ip_emails_1h: 5, fails_1h: 5, prior_success: 0, disposable: true },
    whale: { method: "credit_card", amount: 240000, hour: 3, email_10m: 0, ip_10m: 0, ip_emails_1h: 1, fails_1h: 0, prior_success: 0, disposable: false },
  };
  const outs = () => lab.querySelectorAll(".slider");
  function syncOutputs() {
    outs().forEach((s) => {
      const i = s.querySelector("input"), o = s.querySelector("output");
      o.textContent = i.name === "amount" ? NX.inr(i.value * 100) : i.name === "hour" ? String(i.value).padStart(2, "0") + ":00" : i.value;
    });
  }
  function readLab() {
    const d = {};
    new FormData(lab).forEach((v, k) => (d[k] = v));
    d.disposable = lab.elements.disposable.checked;
    return d;
  }
  let busy = false, again = false;
  async function score() {
    if (busy) { again = true; return; }
    busy = true;
    try {
      const r = await NX.api("/api/risk-lab", { body: readLab() });
      const ring = $("ring");
      ring.className = "ring " + r.level;
      ring.style.setProperty("--p", r.score);
      $("ringNum").textContent = r.score;
      const label = { approve: "APPROVE", challenge: "CHALLENGE (OTP)", block: "BLOCK" }[r.action];
      const dec = $("decision");
      dec.textContent = label;
      dec.className = "b-" + r.level;
      $("decisionSub").textContent = { approve: "Frictionless checkout", challenge: "Step-up verification required", block: "Payment rejected before reaching a bank" }[r.action];
      const max = Math.max(1, ...r.reasons.map((x) => Math.abs(x.impact)));
      $("factors").innerHTML = r.reasons.length
        ? "<h3 class='ph' style='margin-top:18px'>Why this score</h3>" + r.reasons.map((f) =>
          "<div class='factor " + (f.impact < 0 ? "neg" : "") + "'><div class='r'><span>" + NX.esc(f.factor) + "</span><span class='mono " + (f.impact < 0 ? "gn" : "am") + "'>" + (f.impact > 0 ? "+" : "") + f.impact + "</span></div><small>" + NX.esc(f.detail) + "</small><div class='track'><i style='width:" + Math.abs(f.impact) / max * 100 + "%'></i></div></div>").join("")
        : "<div class='mut' style='margin-top:16px'>No risk signals. Clean payment.</div>";
    } catch (e) { NX.toast(e.message, "bad"); }
    busy = false;
    if (again) { again = false; score(); }
  }
  lab.addEventListener("input", () => { syncOutputs(); score(); });
  document.querySelectorAll("[data-p]").forEach((b) => b.addEventListener("click", () => {
    const p = PRESETS[b.dataset.p];
    Object.keys(p).forEach((k) => {
      const el = lab.elements[k];
      if (!el) return;
      if (el.type === "checkbox") el.checked = p[k]; else el.value = p[k];
    });
    syncOutputs(); score();
  }));
  lab.addEventListener("submit", (e) => e.preventDefault());
  syncOutputs(); score();

  /* ---------- forecast ---------- */
  let horizon = 14;
  async function loadForecast() {
    try {
      const r = await NX.api("/api/forecast?h=" + horizon);
      const f = r.forecast;
      if (!f) { $("fcInfo").textContent = "needs 2+ weeks of data"; return; }
      $("fcInfo").textContent = "confidence " + f.confidence + "%";
      NXC.timeline($("fcChart"), { history: f.history.slice(-45), forecast: f.forecast, anomalies: f.anomalies });
      const stat = (l, v, c) => "<div><div class='mut' style='font:600 11px var(--f-d);letter-spacing:.16em'>" + l + "</div><div style='font:700 20px var(--f-d)' class='" + (c || "") + "'>" + v + "</div></div>";
      const ch = f.next7_change_pct;
      $("fcStats").innerHTML =
        stat("NEXT 7 DAYS", NX.short(f.next7_total)) + stat("VS LAST 7D", (ch >= 0 ? "+" : "") + ch + "%", ch >= 0 ? "gn" : "rd")
        + stat("WEEKLY TREND", (f.weekly_growth_pct >= 0 ? "+" : "") + f.weekly_growth_pct + "%", f.weekly_growth_pct >= 0 ? "gn" : "rd")
        + stat("ANOMALIES", f.anomalies.length, f.anomalies.length ? "am" : "");
    } catch (e) { NX.toast(e.message, "bad"); }
  }
  document.querySelectorAll("#hz button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll("#hz button").forEach((x) => x.classList.remove("on"));
    b.classList.add("on"); horizon = +b.dataset.h; loadForecast();
  }));
  let rt; addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(loadForecast, 250); });
  loadForecast();
})();
