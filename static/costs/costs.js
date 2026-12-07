/* costs.js — self-contained "💰 Cost Control" panel.
   Budget-vs-spend meter, estimate-based per-idea costs (sortable), overspend
   alerts, and a loose accounting review queue (approve/hold). All ESTIMATE-based.
   Polls /api/costs + /api/costs/alerts while open. No deps. */
(function () {
  "use strict";
  var POLL_MS = 20000, open = false, timer = null, panel = null, toggle = null,
      sortKey = "est_cost_usd", sortDir = -1, lastCosts = null;

  function css() {
    if (document.getElementById("co-styles")) return;
    var s = document.createElement("style"); s.id = "co-styles";
    s.textContent = `
.co-toggle{cursor:pointer;color:#ffe6a8;background:#1a1507;padding:3px 11px;border-radius:999px;
  font-weight:700;font-size:12px;border:1px solid #f0b64c55;white-space:nowrap;margin-left:6px}
.co-toggle:hover{border-color:#f0b64caa}.co-toggle.on{background:#241c08;border-color:#f0b64c;color:#ffecc0}
.co-toggle .co-badge{background:#ff4747;color:#fff;font-size:9px;font-weight:800;border-radius:999px;padding:0 5px;margin-left:5px}
.co-ovl{position:fixed;inset:0;z-index:100003;display:none;align-items:flex-start;justify-content:center;
  background:rgba(4,6,9,.74);backdrop-filter:blur(8px)}
.co-ovl.show{display:flex}
.co-card{margin-top:4vh;width:760px;max-width:96vw;max-height:90vh;overflow:auto;background:#0c1118;
  border:1px solid #1d2630;border-radius:16px;box-shadow:0 24px 70px rgba(0,0,0,.6)}
.co-h{position:sticky;top:0;background:#0c1118;display:flex;align-items:center;gap:10px;padding:15px 17px;
  border-bottom:1px solid #1d2630;z-index:2}
.co-h h2{margin:0;font-size:16px;color:#ffd27a;flex:1}
.co-h .co-x{cursor:pointer;color:#8795a2;font-size:20px}
.co-b{padding:14px 17px}
.co-est{font-size:10px;color:#9a8a5a;background:#1a1507;border:1px solid #3a2f12;border-radius:6px;padding:4px 8px;margin-bottom:12px;display:inline-block}
.co-merc{border:1px solid #1d3a2a;background:#07140d;border-radius:11px;padding:11px 14px;margin-bottom:12px}
.co-merc .co-mt{font-size:11px;font-weight:800;color:#6fe0a8;letter-spacing:.3px;margin-bottom:7px}
.co-merc .co-mg{display:flex;gap:9px;flex-wrap:wrap}
.co-merc .co-mc{background:#0a1f14;border:1px solid #16402b;border-radius:9px;padding:6px 11px}
.co-merc .co-mc .co-mv{font-size:16px;font-weight:800;color:#d8ffec}
.co-merc .co-mc .co-ml{font-size:9.5px;color:#6e8f7d;margin-top:1px}
.co-merc .co-mn{font-size:9.5px;color:#5c7a68;margin-top:7px}
.co-merc.off{border-color:#2a2408;background:#140f03}
.co-merc.off .co-mt{color:#c99a4a}
.co-merc.off .co-mn{color:#8a6f3a}
.co-bud{border:1px solid #1d2630;border-radius:12px;padding:12px 14px;margin-bottom:14px;background:#0a0f16}
.co-bl{display:flex;justify-content:space-between;font-size:12px;color:#cdd8e2;margin-bottom:6px}
.co-bl b{color:#fff}
.co-bar{height:12px;border-radius:999px;background:#131c26;overflow:hidden}
.co-fill{height:100%;border-radius:999px;transition:width .5s ease}
.co-stats{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.co-chip{font-size:10.5px;color:#9fb0bf;background:#0f1620;border:1px solid #1d2630;border-radius:8px;padding:4px 9px}
.co-chip b{color:#eef3f1}
.co-sec{font-size:12px;font-weight:800;color:#8fa3b5;letter-spacing:.4px;margin:16px 0 8px;text-transform:uppercase}
.co-alert{border-radius:10px;padding:9px 12px;margin-bottom:8px;font-size:12px;border:1px solid}
.co-alert.CRITICAL{background:#2a0d0d;border-color:#ff4747;color:#ffc9c9}
.co-alert.HIGH{background:#2a1f08;border-color:#f0b64c;color:#ffe3ad}
.co-alert b{display:block;margin-bottom:2px}
.co-ok{color:#7fd8a6;font-size:12.5px;padding:8px 2px}
table.co-t{width:100%;border-collapse:collapse;font-size:11.5px}
.co-t th{text-align:left;color:#7b8893;font-weight:700;padding:5px 7px;border-bottom:1px solid #1d2630;cursor:pointer;white-space:nowrap}
.co-t th:hover{color:#cdd8e2}
.co-t td{padding:5px 7px;border-bottom:1px solid #121922;color:#cdd8e2}
.co-t tr:hover td{background:#0f1620}
.co-rev{color:#35d07f;font-weight:700}
.co-as{font-size:9px;font-weight:800;padding:1px 6px;border-radius:999px}
.co-as.auto_ok{background:#14301f;color:#7fd8a6}.co-as.watch{background:#2a2408;color:#ffe3ad}
.co-as.needs_review{background:#2a0d0d;color:#ff9b9b}.co-as.approved{background:#102a1a;color:#8ff0b8}.co-as.held{background:#241018;color:#ff9bc0}
.co-rq{border:1px solid #1d2630;border-radius:10px;padding:10px 12px;margin-bottom:8px;background:#0a0f16}
.co-rq .co-rt{font-size:12.5px;font-weight:700;color:#eef3f1}
.co-rq .co-rm{font-size:11px;color:#9fb0bf;margin:3px 0 7px}
.co-btn{cursor:pointer;border-radius:8px;padding:5px 12px;font-size:11.5px;font-weight:700;border:1px solid;margin-right:7px}
.co-btn.ap{background:#10261a;border-color:#2f8f5b;color:#8ff0b8}.co-btn.ap:hover{border-color:#43c07e}
.co-btn.hd{background:#241018;border-color:#8f3059;color:#ff9bc0}.co-btn.hd:hover{border-color:#c0437e}
.co-dec{font-size:10.5px;color:#7b8893;margin-top:5px}
.co-err{color:#ff8f6b;padding:16px;text-align:center}
`;
    document.head.appendChild(s);
  }

  function esc(s) { var d = document.createElement("div"); d.textContent = s == null ? "" : s; return d.innerHTML; }

  function mkToggle() {
    var meta = document.querySelector("header .meta");
    if (!meta) return;
    toggle = document.createElement("span");
    toggle.className = "co-toggle"; toggle.id = "coToggle";
    toggle.innerHTML = "💰 Cost Control";
    toggle.onclick = function () { setOpen(!open); };
    meta.appendChild(toggle);
    // passively check alerts for the badge even while closed
    refreshBadge();
  }

  function mkPanel() {
    panel = document.createElement("div");
    panel.className = "co-ovl"; panel.id = "coOvl";
    panel.innerHTML =
      '<div class="co-card">' +
        '<div class="co-h"><h2>💰 Cost Control</h2><span class="co-x" id="coX">✕</span></div>' +
        '<div class="co-b" id="coBody">Loading…</div>' +
      '</div>';
    document.body.appendChild(panel);
    panel.querySelector("#coX").onclick = function () { setOpen(false); };
    panel.onclick = function (e) { if (e.target === panel) setOpen(false); };
  }

  function refreshBadge() {
    fetch("/api/costs/alerts", { cache: "no-store" }).then(function (r) { return r.json(); })
      .then(function (d) {
        var n = (d && d.count) || 0, b = toggle.querySelector(".co-badge");
        if (n > 0) { if (!b) { b = document.createElement("span"); b.className = "co-badge"; toggle.appendChild(b); } b.textContent = n; }
        else if (b) b.remove();
      }).catch(function () {});
  }

  function budgetColor(pct) { if (pct >= 100) return "#ff4747"; if (pct >= 80) return "#f0b64c"; return "#35d07f"; }

  function render(costs, alerts, queue) {
    lastCosts = costs;
    var budget = costs.monthly_budget_usd || 0, spend = costs.spend_for_budget_usd || 0;
    var pct = budget > 0 ? (spend / budget * 100) : 0;
    var lbl = costs.spend_is_actual ? "actual" : "estimate";
    var html = "";

    // live finances strip — Mercury (read-only)
    var mc = costs.mercury || { ok: false };
    if (mc.ok) {
      var asOf = mc.as_of ? new Date(mc.as_of).toLocaleTimeString() : "";
      html += '<div class="co-merc"><div class="co-mt">LIVE FINANCES — MERCURY (READ-ONLY)</div>' +
        '<div class="co-mg">' +
          '<div class="co-mc"><div class="co-mv">$' + (mc.total_balance_usd != null ? mc.total_balance_usd.toLocaleString() : "—") + '</div><div class="co-ml">Bank balance</div></div>' +
          '<div class="co-mc"><div class="co-mv">$' + (mc.mtd_spend_usd != null ? mc.mtd_spend_usd.toLocaleString() : "—") + '</div><div class="co-ml">Spend (month-to-date)</div></div>' +
          '<div class="co-mc"><div class="co-mv">$' + (mc.mtd_inflow_usd != null ? mc.mtd_inflow_usd.toLocaleString() : "—") + '</div><div class="co-ml">Inflow (MTD)</div></div>' +
        '</div>' +
        '<div class="co-mn">as of ' + esc(asOf) + (mc.cached ? ' (cached)' : '') + ' · ' + (mc.accounts ? mc.accounts.length + ' accounts · ' : '') + 'read-only' +
          (mc.partial ? ' · ' + esc(mc.partial) : '') + '</div></div>';
    } else {
      html += '<div class="co-merc off"><div class="co-mt">LIVE FINANCES — MERCURY</div>' +
        '<div class="co-mn">Mercury not connected / unavailable — showing estimates.</div></div>';
    }

    html += '<div class="co-est">' + (costs.spend_source === "mercury"
      ? '✓ Budget tracked against REAL Mercury spend. Idea costs below remain estimates.'
      : '⚠ Estimate-based (no live billing feed). Set budget.actual_month_usd in cost_config.json or connect Mercury for real figures.') + '</div>';

    // budget meter
    html += '<div class="co-bud"><div class="co-bl"><span>Monthly spend (' + lbl + ')</span>' +
      '<b>$' + spend.toLocaleString() + (budget ? ' / $' + budget.toLocaleString() : '') + (budget ? ' · ' + pct.toFixed(0) + '%' : '') + '</b></div>' +
      '<div class="co-bar"><div class="co-fill" style="width:' + Math.max(2, Math.min(100, pct)) + '%;background:' + budgetColor(pct) + '"></div></div>' +
      '<div class="co-stats">' +
        '<span class="co-chip">Total est spend <b>$' + (costs.total_est_spend_usd || 0).toLocaleString() + '</b></span>' +
        '<span class="co-chip">~<b>' + (costs.total_est_credits || 0).toLocaleString() + '</b> credits</span>' +
        '<span class="co-chip">Revenue ideas <b>$' + (costs.revenue_spend_usd || 0).toLocaleString() + '</b></span>' +
        '<span class="co-chip">Non-revenue <b>$' + (costs.nonrevenue_spend_usd || 0).toLocaleString() + '</b></span>' +
        '<span class="co-chip"><b>' + (costs.count || 0) + '</b> ideas</span>' +
      '</div></div>';

    // alerts
    html += '<div class="co-sec">Overspend alerts</div>';
    if (!alerts || !alerts.length) html += '<div class="co-ok">✅ No overspend alerts. Spend within budget and all ideas under the per-item review cap.</div>';
    else alerts.forEach(function (a) {
      html += '<div class="co-alert ' + a.severity + '"><b>' + esc(a.title) + (a.estimate_based ? ' · estimate' : '') + '</b>' + esc(a.detail) + '</div>';
    });

    // review queue
    html += '<div class="co-sec">Accounting review queue (off_books · loose)</div>';
    if (!queue || !queue.length) html += '<div class="co-ok">No ideas need review. Accounting auto-approves small items; only big ones get flagged.</div>';
    else queue.forEach(function (q) {
      html += '<div class="co-rq"><div class="co-rt">' + esc(q.id) + ' — ' + esc(q.title || "") + '</div>' +
        '<div class="co-rm">est <b>$' + (q.est_cost_usd || 0).toLocaleString() + '</b> · ' + esc(q.accounting_status) + (q.revenue ? ' · revenue' : '') + '</div>';
      if (q.decision) html += '<div class="co-dec">Decision: <b>' + esc(q.decision) + '</b>' + (q.decision_note ? ' — ' + esc(q.decision_note) : '') + '</div>';
      html += '<button class="co-btn ap" data-id="' + esc(q.id) + '" data-act="approve">Approve</button>' +
              '<button class="co-btn hd" data-id="' + esc(q.id) + '" data-act="hold">Hold</button></div>';
    });

    // sortable idea table
    html += '<div class="co-sec">All ideas — estimated cost</div>';
    html += '<table class="co-t"><thead><tr>' +
      th("id", "ID") + th("title", "Idea") + th("est_cost_usd", "Est $") + th("est_credits", "Credits") +
      th("est_hours", "Hrs") + th("status", "Status") + th("accounting_status", "Acct") + '</tr></thead><tbody>';
    var rows = (costs.ideas || []).slice().sort(function (a, b) {
      var x = a[sortKey], y = b[sortKey];
      if (typeof x === "string") { x = x || ""; y = y || ""; return x < y ? -sortDir : x > y ? sortDir : 0; }
      return ((x || 0) - (y || 0)) * sortDir;
    });
    rows.forEach(function (r) {
      html += '<tr><td>' + esc(r.id) + (r.revenue ? ' <span class="co-rev">$</span>' : '') + '</td>' +
        '<td>' + esc((r.title || "").slice(0, 46)) + '</td>' +
        '<td>$' + (r.est_cost_usd || 0).toLocaleString() + '</td>' +
        '<td>' + (r.est_credits || 0).toLocaleString() + '</td>' +
        '<td>' + (r.est_hours != null ? r.est_hours : "") + '</td>' +
        '<td>' + esc(r.status) + '</td>' +
        '<td><span class="co-as ' + esc(r.accounting_status) + '">' + esc(r.accounting_status) + '</span></td></tr>';
    });
    html += '</tbody></table>';
    html += '<div style="font-size:10px;color:#64727f;margin-top:8px">Updated ' + new Date().toLocaleTimeString() + ' · estimate-based</div>';

    var bodyEl = document.getElementById("coBody");
    bodyEl.innerHTML = html;
    // wire sort headers
    bodyEl.querySelectorAll("th[data-k]").forEach(function (h) {
      h.onclick = function () { var k = h.getAttribute("data-k"); if (sortKey === k) sortDir = -sortDir; else { sortKey = k; sortDir = -1; } render(lastCosts, alerts, queue); };
    });
    // wire approve/hold
    bodyEl.querySelectorAll(".co-btn").forEach(function (btn) {
      btn.onclick = function () { decide(btn.getAttribute("data-id"), btn.getAttribute("data-act")); };
    });
  }

  function th(key, label) {
    var arrow = sortKey === key ? (sortDir < 0 ? " ▼" : " ▲") : "";
    return '<th data-k="' + key + '">' + label + arrow + '</th>';
  }

  function decide(id, act) {
    fetch("/api/costs/review", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ idea_id: id, action: act, note: "via monitor" })
    }).then(function (r) { return r.json(); }).then(function () { fetchAll(); refreshBadge(); })
      .catch(function () {});
  }

  function fetchAll() {
    Promise.all([
      fetch("/api/costs", { cache: "no-store" }).then(function (r) { return r.json(); }),
      fetch("/api/costs/alerts", { cache: "no-store" }).then(function (r) { return r.json(); }),
      fetch("/api/costs/review", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "queue" }) }).then(function (r) { return r.json(); })
    ]).then(function (res) {
      var costs = res[0], alerts = (res[1] && res[1].alerts) || [], queue = (res[2] && res[2].queue) || [];
      if (costs.error) { document.getElementById("coBody").innerHTML = '<div class="co-err">' + esc(costs.error) + '</div>'; return; }
      render(costs, alerts, queue);
    }).catch(function (e) { document.getElementById("coBody").innerHTML = '<div class="co-err">Failed: ' + esc(String(e)) + '</div>'; });
  }

  function setOpen(v) {
    open = v; panel.classList.toggle("show", v); toggle.classList.toggle("on", v);
    if (v) { fetchAll(); timer = setInterval(fetchAll, POLL_MS); }
    else if (timer) { clearInterval(timer); timer = null; }
  }

  function init() { css(); mkToggle(); mkPanel(); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
