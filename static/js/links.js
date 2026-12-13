/* Payment links */
(function () {
  const form = document.getElementById("linkForm");
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = form.querySelector("button[type=submit]");
    btn.disabled = true;
    const d = Object.fromEntries(new FormData(form));
    try {
      const r = await NX.api("/api/links", { body: d });
      NX.copy(r.url);
      NX.toast("Link created and copied", "good");
      setTimeout(() => location.reload(), 700);
    } catch (err) { NX.toast(err.message, "bad"); btn.disabled = false; }
  });
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-toggle]");
    if (!b) return;
    b.disabled = true;
    try {
      const r = await NX.api("/api/links/" + encodeURIComponent(b.dataset.toggle) + "/toggle", { body: {} });
      const row = b.closest("tr"), badge = row.querySelector("[data-status]");
      badge.textContent = r.active ? "live" : "paused";
      badge.className = "badge " + (r.active ? "b-success" : "b-pending");
      b.textContent = r.active ? "Pause" : "Resume";
    } catch (err) { NX.toast(err.message, "bad"); }
    b.disabled = false;
  });
})();
