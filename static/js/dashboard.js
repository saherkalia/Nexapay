/* Command Deck */
(function () {
  let days = 30, seenTop = null, auto = null, lastStats = null;
  const $ = (id) => document.getElementById(id);

  function delta(el, v, inv, suffix) {
    if (v == null) { el.innerHTML = "&nbsp;"; el.className = "delta mut"; return; }
    const good = inv ? v <= 0 : v >= 0;
    el.className = "delta " + (good ? "up" : "down");
    el.textContent = (v >= 0 ? "▲ " : "▼ ") + Math.abs(v * (suffix ? 100 : 100)).toFixed(1) + (suffix || "%") + " vs prev period";
  }

  async function loadStats() {
    const [s, f] = await Promise.all([NX.api("/api/stats?days=" + days), NX.api("/api/forecast?h=14")]);
    lastStats = s;
    const o = s.overview;
    NX.countUp($("k-gross"), o.gross, (v) => NX.short(v));
    NX.countUp($("k-ok"), o.ok);
    NX.countUp($("k-rate"), o.success_rate * 100, (v) => v.toFixed(1) + "%");
    NX.countUp($("k-ai"), o.uplift + o.blocked_amt, (v) => NX.short(v));
    delta($("d-gross"), o.delta.gross);
    delta($("d-ok"), o.delta.ok);
    const dr = o.delta.success_rate;
    if (dr == null) delta($("d-rate"), null);
    else { $("d-rate").className = "delta " + (dr >= 0 ? "up" : "down"); $("d-rate").textContent = (dr >= 0 ? "▲ " : "▼ ") + Math.abs(dr * 100).toFixed(1) + " pts vs prev period"; }
    $("d-ai").textContent = NX.short(o.uplift) + " routed · " + NX.short(o.blocked_amt) + " blocked";

    const fc = f.forecast;
    const histDays = Math.min(days, 45);
    const hist = s.series.slice(-histDays - 1, -1).map((p) => ({ date: p.date, value: p.revenue }));
    $("fcSub").textContent = fc ? "next 7d: " + NX.short(fc.next7_total) + " (" + (fc.next7_change_pct >= 0 ? "+" : "") + fc.next7_change_pct + "%)" : "";
    NXC.timeline($("revChart"), { history: hist, forecast: fc ? fc.forecast : [], anomalies: fc ? fc.anomalies : [] });

    const mix = s.methods.filter((m) => m.revenue > 0);
    const top = mix.reduce((a, b) => a + b.revenue, 0);
    NXC.donut($("mixChart"), mix.map((m, i) => ({ value: m.revenue, color: NX.COLORS[i % 6] })), NX.short(top), "collected");
    $("mixList").innerHTML = mix.map((m, i) => "<div><i style='background:" + NX.COLORS[i % 6] + "'></i>" + NX.esc(m.label) + "<b>" + (m.revenue / (top || 1) * 100).toFixed(0) + "% · " + NX.pct(m.success_rate, 0) + " ok</b></div>").join("");

    const maxF = Math.max(1, ...s.failures.map((x) => x.count));
    $("fails").innerHTML = s.failures.length
      ? s.failures.map((x) => "<div class='hbar'><div class='r'><span>" + NX.esc(x.reason) + "</span><span>" + x.count + " · " + NX.short(x.lost) + "</span></div><div class='track red'><i style='width:" + (x.count / maxF * 100) + "%'></i></div></div>").join("")
      : "<div class='empty'>No failures. Spotless.</div>";

    NXC.heat($("heat"), s.heat);
  }

  async function loadRails() {
    const r = await NX.api("/api/routing");
    const groups = {};
    r.rails.forEach((p) => (groups[p.method_label] = groups[p.method_label] || []).push(p));
    let html = "<div class='rail hd'><span>Provider</span><span>Traffic share</span><span class='right'>Success</span><span class='right'>Latency</span><span></span></div>";
    Object.keys(groups).forEach((g) => {
      html += "<div class='mgroup'>" + NX.esc(g) + "</div>";
      groups[g].forEach((p) => {
        const dot = p.status === "healthy" ? "" : p.status === "degraded" ? "red" : "dim";
        html += "<div class='rail'><span>" + NX.esc(p.name) + "</span><div class='track " + (p.status === "degraded" ? "red" : "") + "'><i style='width:" + (p.share * 100).toFixed(0) + "%'></i></div>"
          + "<span class='right mono'>" + (p.success_rate == null ? "—" : NX.pct(p.success_rate)) + "</span><span class='right mono mut'>" + p.latency + "ms</span><i class='dot " + dot + "' title='" + p.status + "'></i></div>";
      });
    });
    $("rails").innerHTML = html;
  }

  async function loadInsights() {
    const r = await NX.api("/api/insights");
    const ico = { warning: "!", success: "✓", info: "✦" };
    $("insights").innerHTML = r.insights.length
      ? r.insights.map((i) => "<div class='insight " + i.type + "'><div class='ico'>" + (ico[i.type] || "✦") + "</div><div><b>" + NX.esc(i.title) + "</b><p>" + NX.esc(i.body) + "</p></div></div>").join("")
      : "<div class='empty'>Collecting data… insights appear after a few days of payments.</div>";
  }

  async function loadLive(first) {
    const r = await NX.api("/api/live");
    $("todayLine").textContent = "today " + NX.short(r.today.revenue) + " · " + r.today.count + " paid";
    const top = r.recent[0] ? r.recent[0].id : null;
    const fresh = !first && seenTop && top !== seenTop;
    const ids = new Set();
    if (fresh) { for (const t of r.recent) { if (t.id === seenTop) break; ids.add(t.id); } }
    seenTop = top;
    $("stream").innerHTML = r.recent.map((t) =>
      "<div class='srow " + (ids.has(t.id) ? "new" : "") + "' data-id='" + NX.esc(t.id) + "'><span class='t'>" + NX.istTime(t.created_at) + "</span>"
      + "<span class='who'>" + NX.esc(t.customer_name) + "<small>" + NX.esc(NX.METHODS[t.method] || t.method) + "</small></span>"
      + "<span><span class='mono'>" + NX.short(t.amount) + "</span> <span class='badge b-" + t.status + "'>" + t.status + "</span></span></div>").join("");
  }

  async function refreshAll() {
    try { await Promise.all([loadStats(), loadRails(), loadInsights(), loadLive(true)]); }
    catch (e) { NX.toast(e.message, "bad"); }
  }

  document.querySelectorAll("#range button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll("#range button").forEach((x) => x.classList.remove("on"));
    b.classList.add("on"); days = +b.dataset.d; refreshAll();
  }));

  $("stream").addEventListener("click", (e) => {
    const r = e.target.closest(".srow");
    if (r) location.href = "/transactions?open=" + encodeURIComponent(r.dataset.id);
  });

  async function simulate(n) {
    try { await NX.api("/api/simulate", { body: { count: n } }); await Promise.all([loadLive(false), loadRails()]); }
    catch (e) { NX.toast(e.message, "bad"); }
  }
  $("simBtn").addEventListener("click", async () => { await simulate(8); NX.toast("8 live payments routed by the AI engine", "good"); loadStats(); loadInsights(); });
  $("auto").addEventListener("change", (e) => {
    clearInterval(auto);
    if (e.target.checked) { simulate(3); auto = setInterval(() => simulate(3), 5000); NX.toast("Auto-pilot traffic engaged"); }
  });

  setInterval(() => { if (!document.hidden) loadLive(false).catch(() => {}); }, 8000);
  setInterval(() => { if (!document.hidden) { loadStats().catch(() => {}); loadRails().catch(() => {}); loadInsights().catch(() => {}); } }, 60000);
  let rt; addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(() => lastStats && loadStats().catch(() => {}), 250); });
  refreshAll();
})();
