/* BUDVE SmartFlow - shared front-end behaviour (progressive enhancement only).
   No business rule is decided here; the server is always the source of truth. */
(function () {
  "use strict";

  /* ---- mobile navigation ------------------------------------------- */
  var toggle = document.getElementById("navToggle");
  if (toggle) {
    toggle.addEventListener("click", function () {
      document.body.classList.toggle("nav-open");
    });
  }

  /* ---- password visibility ------------------------------------------ */
  document.querySelectorAll("[data-toggle-password]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var input = document.getElementById(btn.getAttribute("data-toggle-password"));
      if (!input) return;
      input.type = input.type === "password" ? "text" : "password";
      btn.setAttribute("aria-pressed", input.type === "text");
    });
  });

  /* ---- production counter reconciliation ----------------------------
     Mirrors the server rule Input = Good + Rework + Reject + Pending so the
     operator gets instant feedback; the server re-validates on submit.      */
  function wireCounter(root) {
    var f = function (name) { return root.querySelector('[data-count="' + name + '"]'); };
    var input = f("input"), good = f("good"), rework = f("rework"),
        reject = f("reject"), pending = f("pending");
    var banner = root.querySelector("[data-reconcile]");
    var submit = root.querySelector("[data-count-submit]");
    if (!input || !good) return;

    function num(el) { return el ? (parseInt(el.value, 10) || 0) : 0; }

    function setValue(el, value) {
      if (!el) return;
      el.value = Math.max(0, value);
    }

    // Good is the balancing figure: whatever is left after rework, reject and
    // pending are taken out of the input. The operator can still nudge Good with
    // the +/- buttons, and the surplus moves to Pending so the row always
    // reconciles - the same rule the server enforces on submit.
    function rebalance() {
      var remainder = num(input) - num(rework) - num(reject) - num(pending);
      setValue(good, remainder);
      sync();
    }

    function sync() {
      var total = num(good) + num(rework) + num(reject) + num(pending);
      var inp = num(input);
      var ok = inp === total;
      root.querySelectorAll("[data-mirror]").forEach(function (el) {
        var key = el.getAttribute("data-mirror");
        var src = f(key);
        if (src) el.textContent = num(src);
      });
      if (banner) {
        banner.className = "reconcile " + (ok ? "ok" : "bad");
        banner.textContent = ok
          ? "Reconciled: " + inp + " = " + num(good) + " + " + num(rework) + " + " + num(reject) + " + " + num(pending)
          : "Not reconciled: Input " + inp + " ≠ " + total + " (Good + Rework + Reject + Pending)";
      }
      if (submit) submit.disabled = !ok;
    }

    [input, rework, reject, pending].forEach(function (el) {
      if (el) el.addEventListener("input", rebalance);
    });
    if (good) good.addEventListener("input", sync);

    root.querySelectorAll("[data-step]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var delta = parseInt(btn.getAttribute("data-step"), 10) || 0;
        var nextGood = Math.min(Math.max(num(good) + delta, 0), num(input));
        setValue(good, nextGood);
        // Anything not accounted for stays Pending, so the row still reconciles.
        setValue(pending, num(input) - nextGood - num(rework) - num(reject));
        sync();
      });
    });

    rebalance();
  }
  document.querySelectorAll("[data-counter]").forEach(wireCounter);

  /* ---- checksheet live PASS/FAIL preview ----------------------------- */
  document.querySelectorAll("[data-checksheet] [data-actual]").forEach(function (input) {
    input.addEventListener("input", function () {
      var row = input.closest("tr");
      if (!row) return;
      var cell = row.querySelector("[data-result]");
      if (!cell) return;
      var lo = parseFloat(row.getAttribute("data-lower"));
      var hi = parseFloat(row.getAttribute("data-upper"));
      var v = parseFloat(input.value);
      var pass;
      if (isNaN(v)) {
        pass = !/^(not ok|ng|fail|reject|nok)$/i.test(input.value.trim());
      } else {
        pass = !((!isNaN(lo) && v < lo) || (!isNaN(hi) && v > hi));
      }
      if (input.value === "") { cell.innerHTML = '<span class="t-muted t-xs">&mdash;</span>'; return; }
      cell.innerHTML = '<span class="badge ' + (pass ? "badge-green" : "badge-red") + '">'
        + (pass ? "Pass" : "Fail") + "</span>";
    });
  });

  /* ---- charts --------------------------------------------------------
     Every dataset is rendered from a JSON payload the server computed from
     the database - nothing is hardcoded here.                              */
  function palette() {
    return {
      blue: "#2563EB", blueSoft: "#93C5FD", navy: "#0B2239",
      green: "#16A34A", greenSoft: "#86EFAC", amber: "#F59E0B",
      red: "#EF4444", slate: "#CBD5E1", teal: "#0E9F8E",
    };
  }

  function readData(el) {
    try { return JSON.parse(el.getAttribute("data-chart")); }
    catch (e) { return null; }
  }

  function renderCharts() {
    if (typeof Chart === "undefined") { return; }
    Chart.defaults.font.family = '"Segoe UI", Inter, Arial, sans-serif';
    Chart.defaults.font.size = 11;
    Chart.defaults.color = "#64748B";
    var c = palette();

    document.querySelectorAll("canvas[data-chart]").forEach(function (canvas) {
      if (canvas.dataset.rendered) return;
      var cfg = readData(canvas);
      if (!cfg) return;
      canvas.dataset.rendered = "1";
      var kind = canvas.getAttribute("data-kind") || "bar";

      if (kind === "trend") {
        new Chart(canvas, {
          type: "bar",
          data: {
            labels: cfg.labels,
            datasets: [
              { label: "Target", data: cfg.target, backgroundColor: c.blueSoft, borderRadius: 3, barPercentage: .72, categoryPercentage: .62 },
              { label: "Actual", data: cfg.actual, backgroundColor: c.navy, borderRadius: 3, barPercentage: .72, categoryPercentage: .62 },
            ],
          },
          options: {
            responsive: true, maintainAspectRatio: false,
            plugins: { legend: { position: "top", align: "start", labels: { boxWidth: 9, boxHeight: 9, usePointStyle: true, pointStyle: "rect" } } },
            scales: {
              x: { grid: { display: false } },
              y: { beginAtZero: true, grid: { color: "#EFF3F8" }, border: { display: false } },
            },
          },
        });
      } else if (kind === "line") {
        new Chart(canvas, {
          type: "line",
          data: {
            labels: cfg.labels,
            datasets: (cfg.series || []).map(function (s, i) {
              var colors = [c.blue, c.green, c.amber, c.red];
              return {
                label: s.label, data: s.data, borderColor: colors[i % 4],
                backgroundColor: "transparent", tension: .35, pointRadius: 3, borderWidth: 2,
              };
            }),
          },
          options: {
            responsive: true, maintainAspectRatio: false,
            plugins: { legend: { position: "top", align: "start", labels: { boxWidth: 9, usePointStyle: true } } },
            scales: { x: { grid: { display: false } }, y: { beginAtZero: true, grid: { color: "#EFF3F8" }, border: { display: false } } },
          },
        });
      } else if (kind === "donut") {
        new Chart(canvas, {
          type: "doughnut",
          data: {
            labels: cfg.labels,
            datasets: [{
              data: cfg.values,
              backgroundColor: cfg.colors || [c.green, c.amber, c.red, c.blue, c.slate],
              borderWidth: 0, hoverOffset: 4,
            }],
          },
          options: {
            responsive: true, maintainAspectRatio: false, cutout: "72%",
            plugins: { legend: { display: false }, tooltip: { enabled: true } },
          },
        });
      } else {
        new Chart(canvas, {
          type: kind,
          data: { labels: cfg.labels, datasets: cfg.datasets || [{ data: cfg.values, backgroundColor: c.blue }] },
          options: { responsive: true, maintainAspectRatio: false },
        });
      }
    });
  }
  if (document.readyState === "complete") { renderCharts(); }
  window.addEventListener("load", renderCharts);
  document.body.addEventListener("htmx:afterSwap", renderCharts);

  /* ---- QR / barcode scanning (device camera) ------------------------- */
  window.budveStartScan = function (targetId) {
    var target = document.getElementById(targetId);
    var box = document.getElementById("scanner-box");
    if (!target || !box) return;
    box.style.display = "block";
    if (typeof Html5Qrcode === "undefined") {
      box.innerHTML = '<div class="hint-box">Camera scanning is unavailable on this device. '
        + 'Type the Production ID instead.</div>';
      return;
    }
    var reader = new Html5Qrcode("scanner-box");
    reader.start({ facingMode: "environment" }, { fps: 10, qrbox: 220 }, function (text) {
      var value = text;
      var m = /(PROD-\d{4}-\d+)/i.exec(text);
      if (m) value = m[1].toUpperCase();
      target.value = value;
      reader.stop().then(function () { box.style.display = "none"; });
      if (target.form) target.form.submit();
    }).catch(function () {
      box.innerHTML = '<div class="hint-box">Could not open the camera. Type the Production ID instead.</div>';
    });
  };

  /* ---- confirm-on-click --------------------------------------------- */
  document.querySelectorAll("[data-confirm]").forEach(function (el) {
    el.addEventListener("click", function (e) {
      if (!window.confirm(el.getAttribute("data-confirm"))) e.preventDefault();
    });
  });
})();
