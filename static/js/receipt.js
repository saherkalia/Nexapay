/* Receipt page (CSP-safe print handler is bound in the template via onclick-free listener) */
(function () {
  const b = document.getElementById("printBtn");
  if (b) { b.removeAttribute("onclick"); b.addEventListener("click", () => window.print()); }
})();
