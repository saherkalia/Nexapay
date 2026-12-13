/* Shell: mobile menu, IST clock, copy buttons */
(function () {
  const side = document.getElementById("side");
  const veil = document.getElementById("veil");
  const btn = document.getElementById("menuBtn");
  if (btn) btn.addEventListener("click", () => { side.classList.toggle("on"); veil.classList.toggle("on"); });
  if (veil) veil.addEventListener("click", () => {
    side.classList.remove("on");
    veil.classList.remove("on");
    document.dispatchEvent(new CustomEvent("veil:close"));
  });

  const clock = document.getElementById("clock");
  function tick() {
    if (clock) clock.textContent = new Date().toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false }) + " IST";
  }
  tick();
  setInterval(tick, 1000);

  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-copy]");
    if (b) NX.copy(b.dataset.copy);
  });
})();
