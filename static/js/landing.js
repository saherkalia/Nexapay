/* Landing page: reveal-on-scroll for sections */
(function () {
  const io = "IntersectionObserver" in window ? new IntersectionObserver((es) => {
    es.forEach((e) => { if (e.isIntersecting) { e.target.style.opacity = 1; e.target.style.transform = "none"; io.unobserve(e.target); } });
  }, { threshold: 0.12 }) : null;
  if (!io) return;
  document.querySelectorAll(".section .panel").forEach((el, i) => {
    el.style.opacity = 0;
    el.style.transform = "translateY(22px)";
    el.style.transition = "opacity .6s " + (i % 3) * 0.08 + "s, transform .6s " + (i % 3) * 0.08 + "s";
    io.observe(el);
  });
})();
