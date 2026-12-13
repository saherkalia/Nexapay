/* Developer settings */
(function () {
  const $ = (id) => document.getElementById(id);
  const keyEl = $("apiKey");
  let shown = false;
  const mask = "•".repeat(28);

  $("revealBtn").addEventListener("click", (e) => {
    shown = !shown;
    keyEl.textContent = shown ? keyEl.dataset.key : mask;
    e.target.textContent = shown ? "Hide" : "Reveal";
  });
  $("copyKey").addEventListener("click", () => NX.copy(keyEl.dataset.key));
  $("rotateBtn").addEventListener("click", async () => {
    if (!confirm("Rotate the API key? The old key will stop working immediately.")) return;
    try {
      const r = await NX.api("/api/settings/rotate-key", { body: {} });
      keyEl.dataset.key = r.api_key;
      keyEl.textContent = shown ? r.api_key : mask;
      NX.toast("New key generated", "good");
    } catch (e) { NX.toast(e.message, "bad"); }
  });
  $("saveHook").addEventListener("click", async () => {
    try { await NX.api("/api/settings/webhook", { body: { url: $("webhookUrl").value.trim() } }); NX.toast("Webhook endpoint saved", "good"); }
    catch (e) { NX.toast(e.message, "bad"); }
  });
})();
