/* Transactions table, filters, detail drawer and refunds */
(function () {
  const $ = (id) => document.getElementById(id);
  const st = { q: "", status: "", method: "", days: "", page: 1, pages: 1 };
  const drawer = $("drawer"), veil = $("veil");
  let timer;

  const qs = () => {
    const p = new URLSearchParams();
    ["q", "status", "method", "days"].forEach((k) => st[k] && p.set(k, st[k]));
    return p;
  };

  async function load() {
    const p = qs(); p.set("page", st.page);
    const body = $("rows");
    try {
      const r = await NX.api("/api/transactions?" + p);
      st.pages = r.pages;
      $("pinfo").textContent = r.total.toLocaleString("en-IN") + " results · page " + r.page + "/" + r.pages;
      $("prev").disabled = r.page <= 1; $("next").disabled = r.page >= r.pages;
      $("exportBtn").href = "/transactions/export.csv?" + qs();
      body.innerHTML = r.items.length ? r.items.map((t) => {
        const badge = t.refunded >= t.amount ? "<span class='badge b-refund'>refunded</span>"
          : t.refunded > 0 ? "<span class='badge b-refund'>part-refund</span>" : "<span class='badge b-" + t.status + "'>" + t.status + "</span>";
        return "<tr data-id='" + NX.esc(t.id) + "'><td class='mut'>" + NX.istFull(t.created_at) + "</td><td>" + NX.esc(t.customer_name) + "<br><small class='mut'>" + NX.esc(t.customer_email) + "</small></td>"
          + "<td>" + NX.esc(t.method_label) + "<br><small class='mut'>" + NX.esc(t.instrument) + "</small></td><td class='mut'>" + NX.esc(t.provider_name || "—") + "</td>"
          + "<td class='n'>" + NX.inr(t.amount, true) + "</td><td><b class='b-" + t.risk_level + " mono'>" + t.risk_score + "</b></td><td>" + badge + "</td></tr>";
      }).join("") : "<tr><td colspan='7' class='empty'>No transactions match these filters.</td></tr>";
    } catch (e) { body.innerHTML = "<tr><td colspan='7' class='empty'>" + NX.esc(e.message) + "</td></tr>"; }
  }

  function bind() {
    $("q").addEventListener("input", (e) => { clearTimeout(timer); timer = setTimeout(() => { st.q = e.target.value.trim(); st.page = 1; load(); }, 300); });
    $("method").addEventListener("change", (e) => { st.method = e.target.value; st.page = 1; load(); });
    $("days").addEventListener("change", (e) => { st.days = e.target.value; st.page = 1; load(); });
    $("statusChips").addEventListener("click", (e) => {
      const b = e.target.closest(".chip"); if (!b) return;
      document.querySelectorAll("#statusChips .chip").forEach((c) => c.classList.remove("on"));
      b.classList.add("on"); st.status = b.dataset.v; st.page = 1; load();
    });
    $("prev").addEventListener("click", () => { if (st.page > 1) { st.page--; load(); } });
    $("next").addEventListener("click", () => { if (st.page < st.pages) { st.page++; load(); } });
    $("rows").addEventListener("click", (e) => { const tr = e.target.closest("tr[data-id]"); if (tr) openDrawer(tr.dataset.id); });
    veil.addEventListener("click", closeDrawer);
    document.addEventListener("veil:close", closeDrawer);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });
  }

  function closeDrawer() { drawer.classList.remove("on"); veil.classList.remove("on"); drawer.setAttribute("aria-hidden", "true"); }

  async function openDrawer(id) {
    let t;
    try { t = await NX.api("/api/transactions/" + encodeURIComponent(id)); } catch (e) { NX.toast(e.message, "bad"); return; }
    const reasons = t.risk_reasons || [];
    const maxImp = Math.max(1, ...reasons.map((r) => Math.abs(r.impact)));
    const remaining = t.amount - t.refunded;
    drawer.innerHTML =
      "<div class='row'><h2 style='font-size:15px;letter-spacing:.16em' class='cy'>TRANSACTION</h2><span class='sp'></span><button class='btn sm' id='dClose'>✕</button></div>"
      + "<div style='font:900 32px Orbitron;margin:14px 0 4px'>" + NX.inr(t.amount, true) + "</div>"
      + "<span class='badge b-" + t.status + "'>" + t.status + "</span> " + (t.refunded ? "<span class='badge b-refund'>refunded " + NX.inr(t.refunded, true) + "</span>" : "")
      + "<dl class='kv'><dt>ID</dt><dd class='mono'>" + NX.esc(t.id) + "</dd><dt>When</dt><dd>" + NX.istFull(t.created_at) + " IST</dd>"
      + "<dt>Customer</dt><dd>" + NX.esc(t.customer_name) + "<br><span class='mut'>" + NX.esc(t.customer_email) + "</span></dd>"
      + "<dt>Method</dt><dd>" + NX.esc(t.method_label) + " · " + NX.esc(t.instrument) + "</dd>"
      + "<dt>Rail</dt><dd>" + NX.esc(t.provider_name || "—") + (t.latency_ms ? " <span class='mut'>· " + t.latency_ms + "ms</span>" : "") + "</dd>"
      + (t.fee ? "<dt>Fee</dt><dd>" + NX.inr(t.fee, true) + "</dd>" : "")
      + (t.fail_reason ? "<dt>Reason</dt><dd class='rd'>" + NX.esc(t.fail_reason) + "</dd>" : "")
      + (t.route_note ? "<dt>AI routing</dt><dd class='mut'>" + NX.esc(t.route_note) + "</dd>" : "") + "</dl>"
      + "<h3 class='ph' style='margin-top:22px'>AI risk analysis</h3>"
      + "<div class='row' style='gap:18px;align-items:center'><div class='ring " + t.risk_level + "' style='--p:" + t.risk_score + "'><span>" + t.risk_score + "</span></div>"
      + "<div><div style='font:700 16px Orbitron' class='b-" + t.risk_level + "'>" + t.risk_level.toUpperCase() + " RISK</div><div class='mut'>" + (reasons.length ? reasons.length + " signal(s) analysed" : "No risk signals triggered") + "</div></div></div>"
      + reasons.map((r) => "<div class='factor " + (r.impact < 0 ? "neg" : "") + "'><div class='r'><span>" + NX.esc(r.factor) + "</span><span class='mono " + (r.impact < 0 ? "gn" : "am") + "'>" + (r.impact > 0 ? "+" : "") + r.impact + "</span></div><small>" + NX.esc(r.detail) + "</small><div class='track'><i style='width:" + Math.abs(r.impact) / maxImp * 100 + "%'></i></div></div>").join("")
      + (t.refund_list.length ? "<h3 class='ph' style='margin-top:22px'>Refunds</h3>" + t.refund_list.map((r) => "<div class='row' style='padding:6px 0'><span class='mono'>" + NX.inr(r.amount, true) + "</span><span class='mut'>" + NX.esc(r.reason || "") + "</span><span class='sp'></span><small class='mut'>" + NX.istFull(r.created_at) + "</small></div>").join("") : "")
      + (t.status === "success" && remaining > 0
        ? "<div style='margin-top:22px;padding-top:18px;border-top:1px solid var(--line)'><h3 class='ph'>Issue refund</h3><div class='two'><label class='f'><span>Amount (₹)</span><input class='in' id='rfAmt' type='number' step='0.01' min='0.01' max='" + (remaining / 100) + "' value='" + (remaining / 100) + "'></label>"
          + "<label class='f'><span>Reason</span><input class='in' id='rfReason' maxlength='120' placeholder='Optional'></label></div><button class='btn danger block' id='rfBtn'>Refund</button></div>" : "")
      + "<div style='margin-top:18px'><a class='btn sm' href='/receipt/" + encodeURIComponent(t.id) + "' target='_blank' rel='noopener'>View receipt</a></div>";
    drawer.classList.add("on"); veil.classList.add("on"); drawer.setAttribute("aria-hidden", "false");
    $("dClose").onclick = closeDrawer;
    const rb = $("rfBtn");
    if (rb) rb.onclick = async () => {
      rb.disabled = true;
      try {
        await NX.api("/api/transactions/" + encodeURIComponent(t.id) + "/refund", { body: { amount: $("rfAmt").value, reason: $("rfReason").value } });
        NX.toast("Refund issued", "good"); await load(); openDrawer(t.id);
      } catch (e) { NX.toast(e.message, "bad"); rb.disabled = false; }
    };
  }

  bind();
  load().then(() => { const o = new URLSearchParams(location.search).get("open"); if (o) openDrawer(o); });
})();
