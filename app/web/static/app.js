// Smart University web app: theme, menu, confirmations, keep-alive and idle sign-out.
(function () {
  "use strict";
  var body = document.body;
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";

  document.addEventListener("click", function (e) {
    var el = e.target.closest("[data-action]");
    if (!el) return;
    var action = el.getAttribute("data-action");
    if (action === "theme") {
      var next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try { localStorage.setItem("suro-theme", next); } catch (err) { /* ignore */ }
    } else if (action === "menu") {
      body.classList.toggle("nav-open");
    } else if (action === "dismiss") {
      var box = el.closest(".flash"); if (box) box.remove();
    } else if (action === "fill") {
      var target = document.querySelector(el.getAttribute("data-target"));
      if (target) { target.value = el.getAttribute("data-value"); target.focus(); if (el.hasAttribute("data-submit")) target.form.submit(); }
    } else if (action === "check-all") {
      var on = el.checked;
      document.querySelectorAll(el.getAttribute("data-target")).forEach(function (c) { c.checked = on; });
      return;
    } else if (action === "copy") {
      var text = el.getAttribute("data-value");
      if (navigator.clipboard) navigator.clipboard.writeText(text);
      el.textContent = el.getAttribute("data-done") || "Copied";
    } else if (action === "print") {
      window.print();
    } else {
      return;
    }
    e.preventDefault();
  });
  document.addEventListener("click", function (e) {
    if (body.classList.contains("nav-open") && !e.target.closest(".sidebar") && !e.target.closest("[data-action=menu]")) {
      body.classList.remove("nav-open");
    }
  });

  // Forms that need a second thought.
  document.addEventListener("submit", function (e) {
    var msg = e.target.getAttribute("data-confirm") || (e.submitter && e.submitter.getAttribute("data-confirm"));
    if (msg && !window.confirm(msg)) e.preventDefault();
  });

  // Auto-submit selects marked data-auto.
  document.querySelectorAll("[data-auto]").forEach(function (el) {
    el.addEventListener("change", function () { el.form.submit(); });
  });

  // Table filter boxes: <input data-filter="#table-id">
  document.querySelectorAll("[data-filter]").forEach(function (input) {
    var rows = document.querySelectorAll(input.getAttribute("data-filter") + " tbody tr");
    input.addEventListener("input", function () {
      var q = input.value.trim().toLowerCase();
      rows.forEach(function (r) { r.style.display = !q || r.textContent.toLowerCase().indexOf(q) >= 0 ? "" : "none"; });
    });
  });

  // ---- keep-alive and idle sign-out (signed-in pages only) ----
  if (!body.hasAttribute("data-signed-in")) return;
  var idleMinutes = parseInt(body.getAttribute("data-idle") || "0", 10);
  var lastActivity = Date.now(), activeSincePing = false, warned = null;
  ["keydown", "mousedown", "touchstart", "scroll", "mousemove"].forEach(function (ev) {
    window.addEventListener(ev, function () {
      lastActivity = Date.now(); activeSincePing = true;
      if (warned) { warned.remove(); warned = null; }
    }, { passive: true });
  });

  function signOut(reason) {
    var f = document.createElement("form");
    f.method = "post"; f.action = body.getAttribute("data-logout");
    [["csrf_token", csrf], ["reason", reason]].forEach(function (kv) {
      var i = document.createElement("input"); i.type = "hidden"; i.name = kv[0]; i.value = kv[1]; f.appendChild(i);
    });
    body.appendChild(f); f.submit();
  }

  function ping() {
    var active = activeSincePing; activeSincePing = false;
    fetch(body.getAttribute("data-ping"), {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify({ active: active })
    }).then(function (r) { return r.json(); }).then(function (data) {
      if (data.signed_out) { window.location.href = data.url; return; }
      idleMinutes = data.idle_minutes;
      var dot = document.querySelector("[data-unread]");
      if (dot) { dot.textContent = data.unread > 99 ? "99+" : data.unread; dot.hidden = !data.unread; }
    }).catch(function () { /* offline: try again next minute */ });
  }
  setInterval(ping, 60000);

  setInterval(function () {
    if (!idleMinutes) return;
    var idle = (Date.now() - lastActivity) / 1000, limit = idleMinutes * 60;
    if (idle >= limit) { signOut("idle"); return; }
    if (idle >= limit - 60 && !warned) {
      warned = document.createElement("div");
      warned.className = "flash warning idle-banner";
      warned.textContent = body.getAttribute("data-idle-text");
      body.appendChild(warned);
    }
  }, 5000);
})();
