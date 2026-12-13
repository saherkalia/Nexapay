/* Unified checkout */
(function () {
  const root = document.getElementById("co");
  const $ = (id) => document.getElementById(id);
  const form = $("payForm");
  const linkId = root.dataset.link;
  let method = "upi", txnId = null;

  function showPane() {
    document.querySelectorAll("[data-pane]").forEach((p) => p.classList.toggle("hide", !p.dataset.pane.split(" ").includes(method)));
    document.querySelectorAll(".mtab").forEach((t) => t.classList.toggle("on", t.dataset.m === method));
    $("formErr").classList.add("hide");
  }
  $("tabs").addEventListener("click", (e) => { const b = e.target.closest(".mtab"); if (b) { method = b.dataset.m; showPane(); } });

  /* input formatting */
  form.elements.number.addEventListener("input", (e) => {
    const d = e.target.value.replace(/\D/g, "").slice(0, 19);
    e.target.value = d.replace(/(.{4})/g, "$1 ").trim();
  });
  form.elements.expiry.addEventListener("input", (e) => {
    let d = e.target.value.replace(/\D/g, "").slice(0, 4);
    if (d.length > 2) d = d.slice(0, 2) + "/" + d.slice(2);
    e.target.value = d;
  });
  ["cvv", "wmobile", "bmobile"].forEach((n) => form.elements[n].addEventListener("input", (e) => (e.target.value = e.target.value.replace(/\D/g, ""))));

  /* sandbox fillers */
  const FILL = {
    "card-ok": ["credit_card", { number: "4242 4242 4242 4242" }],
    "card-otp": ["credit_card", { number: "4000 0000 0000 3220" }],
    "card-decline": ["credit_card", { number: "4000 0000 0000 0002" }],
    "upi-ok": ["upi", { vpa: "demo@okbank" }],
    "upi-fail": ["upi", { vpa: "fail.test@okbank" }],
  };
  document.querySelectorAll("[data-fill]").forEach((b) => b.addEventListener("click", () => {
    const [m, vals] = FILL[b.dataset.fill];
    method = m; showPane();
    if (!form.elements.name.value) form.elements.name.value = "Test Customer";
    if (!form.elements.email.value) form.elements.email.value = "test.customer@example.com";
    if (m !== "upi") {
      form.elements.expiry.value = "12/34"; form.elements.cvv.value = "123";
      form.elements.holder.value = form.elements.name.value;
    }
    Object.keys(vals).forEach((k) => (form.elements[k].value = vals[k]));
  }));

  function instrument() {
    const f = form.elements;
    if (method === "upi") return { vpa: f.vpa.value.trim() };
    if (method === "credit_card" || method === "debit_card") return { number: f.number.value, expiry: f.expiry.value, cvv: f.cvv.value, holder: f.holder.value };
    if (method === "netbanking") return { bank: f.bank.value };
    if (method === "wallet") return { wallet: f.wallet.value, mobile: f.wmobile.value };
    return { provider: f.provider.value, mobile: f.bmobile.value };
  }
  function show(id) { ["ovProcessing", "ovOtp", "ovResult"].forEach((o) => $(o).classList.toggle("hide", o !== id)); }
  function fail(msg) { const e = $("formErr"); e.textContent = msg; e.classList.remove("hide"); }

  function runSteps() {
    const steps = ["Encrypting payment details", "AI risk scan", "Smart-routing to best rail", "Awaiting bank authorisation"];
    let i = 0;
    const el = $("steps");
    el.innerHTML = "<b>▸</b> " + steps[0];
    const t = setInterval(() => { i = Math.min(i + 1, steps.length - 1); el.innerHTML = "<b>▸</b> " + steps[i]; }, 650);
    return () => clearInterval(t);
  }

  async function post(url, body) {
    const r = await fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]').content },
      body: JSON.stringify(body),
    });
    let j = {};
    try { j = await r.json(); } catch (e) { /* ignore */ }
    return { ok: r.ok, status: r.status, data: j };
  }

  function result(r) {
    const ok = r.status === "success";
    const blocked = r.status === "blocked";
    $("ovResult").innerHTML =
      "<div class='bigcheck " + (ok ? "" : "bad") + "'>" + (ok ? "✓" : "✕") + "</div>"
      + "<h2 style='font-size:18px;letter-spacing:.16em'>" + (ok ? "PAYMENT SUCCESSFUL" : blocked ? "PAYMENT BLOCKED" : "PAYMENT FAILED") + "</h2>"
      + "<div style='font:900 30px Orbitron'>" + NX.inr(r.amount, true) + "</div>"
      + (ok ? "" : "<p class='rd' style='margin:0;max-width:300px'>" + NX.esc(r.message) + "</p>")
      + "<div class='row' style='justify-content:center;flex-wrap:wrap'>"
      + "<a class='btn sm' href='" + NX.esc(r.receipt_url) + "'>View receipt</a>"
      + (ok ? "" : "<button class='btn sm pri' id='retry' type='button'>Try again</button>") + "</div>";
    show("ovResult");
    const rt = $("retry");
    if (rt) rt.onclick = () => { show(null); $("payBtn").disabled = false; };
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    $("formErr").classList.add("hide");
    const btn = $("payBtn");
    btn.disabled = true;
    show("ovProcessing");
    const stop = runSteps();
    const started = Date.now();
    let res;
    try {
      res = await post("/api/checkout/" + encodeURIComponent(linkId), { method, name: form.elements.name.value, email: form.elements.email.value, instrument: instrument() });
    } catch (err) { res = { ok: false, data: { error: "Network error. Please try again." } }; }
    const wait = Math.max(0, 2300 - (Date.now() - started));   // let the "AI" animation breathe
    await new Promise((r) => setTimeout(r, wait));
    stop();
    if (!res.ok) { show(null); btn.disabled = false; fail(res.data.error || "Something went wrong"); return; }
    if (res.data.status === "requires_otp") { txnId = res.data.txn_id; $("otpIn").value = ""; $("otpErr").classList.add("hide"); show("ovOtp"); $("otpIn").focus(); return; }
    result(res.data);
  });

  async function verify() {
    const btn = $("otpBtn");
    btn.disabled = true;
    const res = await post("/api/checkout/verify", { txn_id: txnId, otp: $("otpIn").value });
    btn.disabled = false;
    if (!res.ok) { const e = $("otpErr"); e.textContent = res.data.error || "Verification failed"; e.classList.remove("hide"); return; }
    result(res.data);
  }
  $("otpBtn").addEventListener("click", verify);
  $("otpIn").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); verify(); } });
  $("otpIn").addEventListener("input", (e) => (e.target.value = e.target.value.replace(/\D/g, "")));
  showPane();
})();
