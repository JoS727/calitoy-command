/* summary.js — self-contained "📅 Summaries" panel with Hour / Day / Week tabs.
   Each tab shows an LLM (or fallback) headline + compact stat cards.
   Fetches /api/summary?window=... on open / tab switch / refresh. No deps. */
(function () {
  "use strict";
  var open = false, panel = null, toggle = null, win = "day", bodyEl = null, loading = false;

  function css() {
    if (document.getElementById("su-styles")) return;
    var s = document.createElement("style"); s.id = "su-styles";
    s.textContent = `
.su-toggle{cursor:pointer;color:#c7d0ff;background:#0f1020;padding:3px 11px;border-radius:999px;
  font-weight:700;font-size:12px;border:1px solid #6b7cff55;white-space:nowrap;margin-left:6px}
.su-toggle:hover{border-color:#6b7cffaa}.su-toggle.on{background:#161830;border-color:#6b7cff;color:#dfe4ff}
.su-ovl{position:fixed;inset:0;z-index:100003;display:none;align-items:flex-start;justify-content:center;
  background:rgba(4,6,9,.74);backdrop-filter:blur(8px)}
.su-ovl.show{display:flex}
.su-card{margin-top:5vh;width:680px;max-width:95vw;max-height:88vh;overflow:auto;background:#0c1118;
  border:1px solid #1d2630;border-radius:16px;box-shadow:0 24px 70px rgba(0,0,0,.6)}
.su-h{position:sticky;top:0;background:#0c1118;display:flex;align-items:center;gap:10px;padding:15px 17px;
  border-bottom:1px solid #1d2630;z-index:2}
.su-h h2{margin:0;font-size:16px;color:#aeb6ff;flex:1}
.su-h .su-ic{cursor:pointer;color:#8795a2;font-size:17px;padding:0 4px}
.su-h .su-ic:hover{color:#eef3f1}
.su-tabs{display:flex;gap:6px;padding:12px 17px 0}
.su-tab{cursor:pointer;font-size:12.5px;font-weight:700;color:#8795a2;padding:7px 15px;border-radius:9px 9px 0 0;border:1px solid transparent}
.su-tab.on{color:#dfe4ff;background:#11182200;border-color:#1d2630;border-bottom-color:transparent;background:#0a0f16}
.su-tab:hover{color:#cdd8e2}
.su-b{padding:15px 17px}
.su-head{font-size:14px;color:#dbe0ff;line-height:1.5;background:#10132a;border:1px solid #27306a;border-radius:11px;padding:12px 14px;margin-bottom:14px}
.su-head .su-badge{font-size:9px;font-weight:800;color:#8a93d6;display:block;margin-bottom:4px;letter-spacing:.5px}
.su-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:9px}
.su-stat{background:#0a0f16;border:1px solid #1d2630;border-radius:11px;padding:10px 12px}
.su-stat .su-v{font-size:20px;font-weight:800;color:#eef3f1}
.su-stat .su-l{font-size:10.5px;color:#8795a2;margin-top:2px}
.su-stat.warn .su-v{color:#ffb454}.su-stat.bad .su-v{color:#ff6b6b}.su-stat.good .su-v{color:#5fd99a}
.su-sec{font-size:11px;font-weight:800;color:#8fa3b5;letter-spacing:.4px;margin:16px 0 8px;text-transform:uppercase}
.su-list{font-size:11.5px;color:#cdd8e2}
.su-li{padding:6px 0;border-bottom:1px solid #121922;display:flex;gap:8px}
.su-li .su-ok{color:#5fd99a}.su-li .su-pend{color:#ffb454}
.su-err{color:#ff8f6b;padding:16px;text-align:center}
.su-muted{font-size:10px;color:#64727f;margin-top:10px}
`;
    document.head.appendChild(s);
  }
  function esc(s) { var d = document.createElement("div"); d.textContent = s == null ? "" : s; return d.innerHTML; }

  function mkToggle() {
    var meta = document.querySelector("header .meta");
    if (!meta) return;
    toggle = document.createElement("span");
    toggle.className = "su-toggle"; toggle.id = "suToggle";
    toggle.textContent = "📅 Summaries";
    toggle.onclick = function () { setOpen(!open); };
    meta.appendChild(toggle);
  }

  function mkPanel() {
    panel = document.createElement("div");
    panel.className = "su-ovl"; panel.id = "suOvl";
    panel.innerHTML =
      '<div class="su-card">' +
        '<div class="su-h"><h2>📅 Activity Summaries</h2>' +
          '<span class="su-ic" id="suRef" title="Refresh">⟳</span>' +
          '<span class="su-ic" id="suX" title="Close">✕</span></div>' +
        '<div class="su-tabs">' +
          '<div class="su-tab" data-w="hour">Hour</div>' +
          '<div class="su-tab" data-w="day">Day</div>' +
          '<div class="su-tab" data-w="week">Week</div>' +
        '</div>' +
        '<div class="su-b" id="suBody">Loading…</div>' +
      '</div>';
    document.body.appendChild(panel);
    bodyEl = panel.querySelector("#suBody");
    panel.querySelector("#suX").onclick = function () { setOpen(false); };
    panel.querySelector("#suRef").onclick = function () { fetchWin(true); };
    panel.onclick = function (e) { if (e.target === panel) setOpen(false); };
    panel.querySelectorAll(".su-tab").forEach(function (t) {
      t.onclick = function () { win = t.getAttribute("data-w"); markTabs(); fetchWin(); };
    });
    markTabs();
  }
  function markTabs() { panel.querySelectorAll(".su-tab").forEach(function (t) { t.classList.toggle("on", t.getAttribute("data-w") === win); }); }

  function stat(v, l, cls) { return '<div class="su-stat ' + (cls || "") + '"><div class="su-v">' + v + '</div><div class="su-l">' + l + '</div></div>'; }

  function render(d) {
    var m = d.metrics || {};
    var html = "";
    if (d.headline) html += '<div class="su-head"><span class="su-badge">HEADLINE</span>' + esc(d.headline) + '</div>';

    if (d.window === "hour") {
      html += '<div class="su-grid">' +
        stat(m.cycle != null ? "#" + m.cycle : "—", "Cycle " + (m.pst ? "· " + esc(m.pst) : "")) +
        stat(m.assignments || 0, "Assignments") +
        stat(m.reassignments || 0, "Reassignments") +
        stat(m.blockers_open_now != null ? m.blockers_open_now : "—", "Blockers open", (m.blockers_open_now ? "warn" : "good")) +
        stat(m.blockers_new || 0, "New blockers", (m.blockers_new ? "bad" : "")) +
        stat(m.worker_responsive ? "UP" : "DOWN", "Worker", (m.worker_responsive ? "good" : "bad")) +
        stat(m.bridge_ok ? "OK" : "DOWN", "Bridge", (m.bridge_ok ? "good" : "bad")) +
        stat(m.heartbeat_age_min != null ? m.heartbeat_age_min + "m" : "—", "Heartbeat age") +
        stat(m.scanner_signals || 0, "Scanner signals") +
        '</div>';
      if (m.assignment_list && m.assignment_list.length) {
        html += '<div class="su-sec">This cycle\u2019s assignments</div><div class="su-list">';
        m.assignment_list.forEach(function (a) {
          var done = /COMPLET|SUCCESS/i.test(a.status || "");
          html += '<div class="su-li"><span class="' + (done ? "su-ok" : "su-pend") + '">' + (done ? "✓" : "•") + '</span>' +
            '<span>' + esc(a.id) + ' — ' + esc((a.title || "").slice(0, 60)) + ' <span style="color:#64727f">(' + esc(a.owner || "") + ')</span></span></div>';
        });
        html += '</div>';
      }
    } else {
      html += '<div class="su-grid">' +
        stat(m.cycles_run || 0, "Cycles run") +
        stat(m.assignments || 0, "Assignments") +
        stat(m.reassignments || 0, "Reassignments") +
        stat(m.blockers_opened || 0, "Blockers opened", (m.blockers_opened ? "warn" : "")) +
        stat(m.blockers_resolved || 0, "Blockers resolved", "good") +
        stat(m.blockers_open_now != null ? m.blockers_open_now : "—", "Open now", (m.blockers_open_now ? "warn" : "good")) +
        stat(m.avg_heartbeat_age_min != null ? m.avg_heartbeat_age_min + "m" : "—", "Avg heartbeat") +
        stat(m.worker_up_rate_pct != null ? m.worker_up_rate_pct + "%" : "—", "Worker up-rate", (m.worker_up_rate_pct >= 90 ? "good" : "warn")) +
        stat(m.bridge_ok ? "OK" : "DOWN", "Bridge now", (m.bridge_ok ? "good" : "bad")) +
        stat(m.scanner_signals || 0, "Scanner signals") +
        stat(m.scanner_review_queue || 0, "Review queue") +
        stat(m.board_notes || 0, "Board notes") +
        (d.window === "week" && m.period_cost_estimate_usd != null ? stat("$" + m.period_cost_estimate_usd.toLocaleString(), "Est spend (7d)") : "") +
        '</div>';
      if (m.top_offices && m.top_offices.length) {
        html += '<div class="su-sec">Top active owners</div><div class="su-list">';
        m.top_offices.forEach(function (o) { html += '<div class="su-li"><span>' + esc(o.owner) + '</span><span style="margin-left:auto;color:#8795a2">' + o.assignments + ' assignments</span></div>'; });
        html += '</div>';
      }
    }
    html += '<div class="su-muted">Window since ' + esc(d.since || d.cycle_ts || "") + ' · updated ' + new Date().toLocaleTimeString() + (d.window === "week" ? ' · cost figure estimate-based' : '') + '</div>';
    bodyEl.innerHTML = html;
  }

  function fetchWin(force) {
    if (loading && !force) return;
    loading = true;
    bodyEl.innerHTML = '<div style="color:#8795a2;padding:10px">Loading ' + win + ' summary…</div>';
    fetch("/api/summary?window=" + encodeURIComponent(win), { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (d) { loading = false; if (d.error) bodyEl.innerHTML = '<div class="su-err">' + esc(d.error) + '</div>'; else render(d); })
      .catch(function (e) { loading = false; bodyEl.innerHTML = '<div class="su-err">Failed: ' + esc(String(e)) + '</div>'; });
  }

  function setOpen(v) { open = v; panel.classList.toggle("show", v); toggle.classList.toggle("on", v); if (v) fetchWin(); }

  function init() { css(); mkToggle(); mkPanel(); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
