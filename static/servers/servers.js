/* servers.js — self-contained "🖥️ Servers" panel for the Agent Monitor.
   Toggle in the header; modal panel with per-server workload/RAM/cost meters and
   a fleet total. Polls /api/servers (~15s) while open. No deps. */
(function () {
  "use strict";
  var POLL_MS = 15000, open = false, timer = null, panel = null, body = null,
      sub = null, toggle = null;

  function css() {
    if (document.getElementById("sv-styles")) return;
    var s = document.createElement("style"); s.id = "sv-styles";
    s.textContent = `
.sv-toggle{cursor:pointer;color:#bfe3ff;background:#0e1620;padding:3px 11px;border-radius:999px;
  font-weight:700;font-size:12px;border:1px solid #3b82f655;white-space:nowrap;margin-left:6px}
.sv-toggle:hover{border-color:#3b82f6aa}.sv-toggle.on{background:#10202f;border-color:#3b82f6;color:#dcefff}
.sv-ovl{position:fixed;inset:0;z-index:100003;display:none;align-items:flex-start;justify-content:center;
  background:rgba(4,6,9,.74);backdrop-filter:blur(8px)}
.sv-ovl.show{display:flex}
.sv-card{margin-top:5vh;width:640px;max-width:95vw;max-height:88vh;overflow:auto;background:#0c1118;
  border:1px solid #1d2630;border-radius:16px;box-shadow:0 24px 70px rgba(0,0,0,.6)}
.sv-h{position:sticky;top:0;background:#0c1118;display:flex;align-items:center;gap:10px;padding:15px 17px;
  border-bottom:1px solid #1d2630;z-index:1}
.sv-h h2{margin:0;font-size:16px;color:#8fc6ff;flex:1}
.sv-h .sv-x{cursor:pointer;color:#8795a2;font-size:20px}
.sv-total{font-size:12px;color:#cfe6ff;background:#10202f;border:1px solid #27425f;border-radius:999px;padding:3px 11px;font-weight:700}
.sv-b{padding:13px 17px}
.sv-srv{border:1px solid #1d2630;border-radius:12px;padding:11px 13px;margin-bottom:11px;background:#0a0f16}
.sv-top{display:flex;align-items:center;gap:8px}
.sv-dot{width:9px;height:9px;border-radius:50%;flex:0 0 auto}
.sv-dot.up{background:#35d07f;box-shadow:0 0 7px #35d07f}.sv-dot.down{background:#ff4747;box-shadow:0 0 7px #ff4747}
.sv-dot.unknown{background:#8795a2}
.sv-nm{font-size:13.5px;font-weight:700;color:#eef3f1}
.sv-src{font-size:9px;font-weight:800;letter-spacing:.5px;color:#06080b;padding:1px 6px;border-radius:999px;background:#5b6b7a;margin-left:auto}
.sv-src.local{background:#35d07f}.sv-src.heartbeat{background:#f0b64c}.sv-src.runpod{background:#a06bff;color:#fff}.sv-src.config{background:#5b6b7a}
.sv-role{font-size:11px;color:#8795a2;margin:3px 0 9px}
.sv-m{margin:7px 0}
.sv-ml{display:flex;justify-content:space-between;font-size:10.5px;color:#9fb0bf;margin-bottom:3px}
.sv-ml b{color:#dfe9f2;font-weight:700}
.sv-bar{height:8px;border-radius:999px;background:#131c26;overflow:hidden}
.sv-fill{height:100%;border-radius:999px;transition:width .4s ease}
.sv-na{font-size:10.5px;color:#64727f;font-style:italic}
.sv-note{font-size:10px;color:#6d7b88;margin-top:7px;line-height:1.35;border-top:1px solid #141c25;padding-top:6px}
.sv-err{color:#ff8f6b;padding:16px;text-align:center}
`;
    document.head.appendChild(s);
  }

  function mkToggle() {
    var meta = document.querySelector("header .meta");
    if (!meta) return;
    toggle = document.createElement("span");
    toggle.className = "sv-toggle"; toggle.id = "svToggle";
    toggle.textContent = "🖥️ Servers";
    toggle.onclick = function () { setOpen(!open); };
    meta.appendChild(toggle);
  }

  function mkPanel() {
    panel = document.createElement("div");
    panel.className = "sv-ovl"; panel.id = "svOvl";
    panel.innerHTML =
      '<div class="sv-card">' +
        '<div class="sv-h"><h2>🖥️ Server Workload</h2>' +
          '<span class="sv-total" id="svTotal">—</span>' +
          '<span class="sv-x" id="svX" title="Close">✕</span></div>' +
        '<div class="sv-b"><div id="svBody">Loading…</div>' +
          '<div style="font-size:10px;color:#64727f;margin-top:4px" id="svSub"></div>' +
        '</div>' +
      '</div>';
    document.body.appendChild(panel);
    body = panel.querySelector("#svBody");
    sub = panel.querySelector("#svSub");
    panel.querySelector("#svX").onclick = function () { setOpen(false); };
    panel.onclick = function (e) { if (e.target === panel) setOpen(false); };
  }

  function workloadColor(p) {
    if (p == null) return "#5b6b7a";
    if (p >= 85) return "#ff4747";
    if (p >= 60) return "#f0b64c";
    return "#35d07f";
  }
  function ramColor(p) {
    if (p == null) return "#5b6b7a";
    if (p >= 90) return "#ff4747";
    if (p >= 70) return "#f0b64c";
    return "#5aa9ff";
  }
  function esc(s) { var d = document.createElement("div"); d.textContent = s == null ? "" : s; return d.innerHTML; }

  function meter(label, valTxt, pct, color) {
    var w = pct == null ? 0 : Math.max(2, Math.min(100, pct));
    return '<div class="sv-m"><div class="sv-ml"><span>' + label + '</span><b>' + valTxt + '</b></div>' +
      '<div class="sv-bar"><div class="sv-fill" style="width:' + w + '%;background:' + color + '"></div></div></div>';
  }

  function render(data) {
    var servers = data.servers || [], total = data.total_cost_usd_month || 0;
    document.getElementById("svTotal").textContent = "Fleet: $" + total.toLocaleString() + "/mo";
    if (!servers.length) { body.innerHTML = '<div class="sv-err">No servers configured. Edit servers_config.json.</div>'; return; }
    var html = "";
    servers.forEach(function (s) {
      var st = s.status || "unknown";
      html += '<div class="sv-srv">';
      html += '<div class="sv-top"><span class="sv-dot ' + st + '"></span>' +
        '<span class="sv-nm">' + esc(s.name) + '</span>' +
        '<span class="sv-src ' + (s.metrics_source || "config") + '">' + esc((s.metrics_source || "config").toUpperCase()) + '</span></div>';
      html += '<div class="sv-role">' + esc(s.role || "") + (s.provider ? ' · ' + esc(s.provider) : '') +
        (s.last_seen ? ' · seen ' + (s.age_min != null ? s.age_min + 'm ago' : '') : '') + '</div>';
      // workload
      if (s.workload_pct != null)
        html += meter("WORKLOAD" + (s.vcpu ? " (" + s.vcpu + " vCPU)" : ""), s.workload_pct + "%", s.workload_pct, workloadColor(s.workload_pct));
      else
        html += '<div class="sv-m"><div class="sv-ml"><span>WORKLOAD</span><span class="sv-na">— not reported</span></div></div>';
      // ram
      if (s.ram_pct != null)
        html += meter("RAM", (s.ram_used_gb != null ? s.ram_used_gb : "?") + " / " + (s.ram_total_gb != null ? s.ram_total_gb : "?") + " GB · " + s.ram_pct + "%", s.ram_pct, ramColor(s.ram_pct));
      else
        html += '<div class="sv-m"><div class="sv-ml"><span>RAM</span><span class="sv-na">— not reported</span></div></div>';
      // cost
      var cost = s.cost_usd_month || 0;
      var costPct = total > 0 ? (cost / total * 100) : 0;
      var costTag = s.cost_source === "configured" ? "configured" : "unset";
      html += meter("COST (" + costTag + ")", cost > 0 ? "$" + cost.toLocaleString() + "/mo" : "not set", cost > 0 ? costPct : null, cost > 0 ? "#c58bff" : "#5b6b7a");
      if (s.note) html += '<div class="sv-note">' + esc(s.note) + '</div>';
      html += '</div>';
    });
    body.innerHTML = html;
    sub.textContent = "Updated " + new Date().toLocaleTimeString() + " · LIVE where source=LOCAL; others declared/heartbeat.";
  }

  function fetchData() {
    fetch("/api/servers", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (d) { if (d.error) body.innerHTML = '<div class="sv-err">' + esc(d.error) + '</div>'; else render(d); })
      .catch(function (e) { body.innerHTML = '<div class="sv-err">Failed to load: ' + esc(String(e)) + '</div>'; });
  }

  function setOpen(v) {
    open = v;
    panel.classList.toggle("show", v);
    toggle.classList.toggle("on", v);
    if (v) { fetchData(); timer = setInterval(fetchData, POLL_MS); }
    else if (timer) { clearInterval(timer); timer = null; }
  }

  function init() { css(); mkToggle(); mkPanel(); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
