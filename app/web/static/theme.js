// Applied before the page paints so the saved theme never flashes.
(function () {
  try {
    var t = localStorage.getItem("suro-theme");
    if (!t) t = window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", t);
  } catch (e) { /* storage blocked: keep light */ }
})();
