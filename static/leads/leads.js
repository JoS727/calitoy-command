/* leads.js — self-contained "🔎 Leads" panel for the Twitter scanner.
   Shows SIGNAL leads + the REVIEW queue with one-click Promote→Signal /
   Demote→Noise, calling the existing /api/scanner/* routes. Graceful empty
   state if the scanner hasn't produced anything yet. No deps. */
(function () {
  "use strict";
  var open = false, panel = null, toggle = null, bodyEl = null, timer = null, POLL_MS = 30000;

  function css() {
    if (document.getElementById("ld-styles")) return;
    var s = document.createElement("style"); s.id = "ld-styles";
    s.textContent = `
.ld-toggle{cursor:pointer;color:#bff0d8;background:#0a1a12;padding:3px 11px;border-radius:999px;
  font-weight:700;font-size:12px;border:1px solid #35d07f55;white-space:nowrap;margin-left:6px}
.ld-toggle:hover{border-color:#35d07faa}.ld-toggle.on{background:#0d2419;border-color:#35d07f;color:#d6ffe9}
.ld-toggle .ld-badge{background:#f0b64c;color:#241300;font-size:9px;font-weight:800;border-radius:999px;padding:0 5px;margin-left:5px}
.ld-ovl{position:fixed;inset:0;z-index:100003;display:none;align-items:flex-start;justify-content:center;
  background:rgba(4,6,9,.74);backdrop-filter:blur(8px)}
.ld-ovl.show{display:flex}
.ld-card{margin-top:5vh;width:680px;max-width:95vw;max-height:88vh;overflow:auto;background:#0c1118;
  border:1px solid #1d2630;border-radius:16px;box-shadow:0 24px 70px rgba(0,0,0,.6)}
.ld-h{position:sticky;top:0;background:#0c1118;display:flex;align-items:center;gap:10px;padding:15px 17px;
  border-bottom:1px solid #1d2630;z-index:2}
.ld-h h2{margin:0;font-size:16px;color:#8ff0b8;flex:1}
.ld-h .ld-ic{cursor:pointer;color:#8795a2;font-size:17px;padding:0 4px}.ld-h .ld-ic:hover{color:#eef3f1}
.ld-b{padding:14px 17px}
.ld-sec{font-size:11px;font-weight:800;color:#8fa3b5;letter-spacing:.4px;margin:4px 0 9px;text-transform:uppercase}
.ld-sec.sig{color:#7fd8a6}
.ld-item{border:1px solid #1d2630;border-radius:11px;padding:11px 13px;margin-bottom:9px;background:#0a0f16}
.ld-tx{font-size:12.5px;color:#dbe4ec;line-height:1.4}
.ld-meta{font-size:10.5px;color:#7b8893;margin-top:5px;display:flex;gap:9px;flex-wrap:wrap;align-items:center}
.ld-meta a{color:#6bb8ff;text-decoration:none}.ld-meta a:hover{text-decoration:underline}
.ld-sc{font-weight:800;color:#f0b64c}
.ld-btns{margin-top:9px}
.ld-btn{cursor:pointer;border-radius:8px;padding:5px 12px;font-size:11.5px;font-weight:700;border:1px solid;margin-right:7px}
.ld-btn.sig{background:#10261a;border-color:#2f8f5b;color:#8ff0b8}.ld-btn.sig:hover{border-color:#43c07e}
.ld-btn.noi{background:#241018;border-color:#8f3059;color:#ff9bc0}.ld-btn.noi:hover{border-color:#c0437e}
.ld-empty{text-align:center;color:#7b8893;font-size:12.5px;padding:22px 10px;line-height:1.5}
.ld-empty .big{font-size:26px;display:block;margin-bottom:6px}
.ld-err{color:#ff8f6b;padding:16px;text-align:center}
.ld-muted{font-size:10px;color:#64727f;margin-top:8px}
`;
    document.head.appendChild(s);
  }
  function esc(s) { var d = document.createElement("div"); d.textContent = s == null ? "" : s; return d.innerHTML; }

  function mkToggle() {
    var meta = document.querySelector("header .meta");
    if (!meta) return;
    toggle = document.createElement("span");
    toggle.className = "ld-toggle"; toggle.id = "ldToggle";
    toggle.innerHTML = "🔎 Leads";
    toggle.onclick = function () { setOpen(!open); };
    meta.appendChild(toggle);
    refreshBadge();
  }

  function mkPanel() {
    panel = document.createElement("div");
    panel.className = "ld-ovl"; panel.id = "ldOvl";
    panel.innerHTML =
      '<div class="ld-card">' +
        '<div class="ld-h"><h2>🔎 Twitter Leads</h2>' +
          '<span class="ld-ic" id="ldRef" title="Refresh">⟳</span>' +
          '<span class="ld-ic" id="ldX" title="Close">✕</span></div>' +
        '<div class="ld-b" id="ldBody">Loading…</div>' +
      '</div>';
    document.body.appendChild(panel);
    bodyEl = panel.querySelector("#ldBody");
    panel.querySelector("#ldX").onclick = function () { setOpen(false); };
    panel.querySelector("#ldRef").onclick = function () { fetchAll(); };
    panel.onclick = function (e) { if (e.target === panel) setOpen(false); };
  }

  function refreshBadge() {
    fetch("/api/scanner/review", { cache: "no-store" }).then(function (r) { return r.json(); })
      .then(function (d) {
        var items = (d && (d.items || d.review)) || [], n = items.length, b = toggle.querySelector(".ld-badge");
        if (n > 0) { if (!b) { b = document.createElement("span"); b.className = "ld-badge"; toggle.appendChild(b); } b.textContent = n; }
        else if (b) b.remove();
      }).catch(function () {});
  }

  function itemCard(it, inReview) {
    var url = it.tweet_url || it.url || "";
    var txt = it.text || it.tweet_text || it.content || "(no text)";
    var who = it.author || it.handle || it.username || "";
    var score = it.score != null ? it.score : (it.relevance != null ? it.relevance : null);
    var h = '<div class="ld-item"><div class="ld-tx">' + esc(String(txt).slice(0, 240)) + '</div>';
    h += '<div class="ld-meta">';
    if (who) h += '<span>@' + esc(who) + '</span>';
    if (score != null) h += '<span class="ld-sc">score ' + esc(score) + '</span>';
    if (it.reason) h += '<span>' + esc(String(it.reason).slice(0, 80)) + '</span>';
    if (url) h += '<a href="' + esc(url) + '" target="_blank" rel="noopener">open ↗</a>';
    h += '</div>';
    if (inReview && url) {
      h += '<div class="ld-btns">' +
        '<button class="ld-btn sig" data-u="' + esc(url) + '" data-a="signal">Promote → Signal</button>' +
        '<button class="ld-btn noi" data-u="' + esc(url) + '" data-a="noise">Demote → Noise</button></div>';
    }
    h += '</div>';
    return h;
  }

  function render(review, signals) {
    var html = "";
    html += '<div class="ld-sec">Review queue' + (review.length ? ' (' + review.length + ')' : '') + '</div>';
    if (!review.length) html += '<div class="ld-empty"><span class="big">📭</span>No leads awaiting review. The scanner routes are live; this fills as it finds candidates.</div>';
    else review.forEach(function (it) { html += itemCard(it, true); });

    html += '<div class="ld-sec sig" style="margin-top:16px">Signals' + (signals.length ? ' (' + signals.length + ')' : '') + '</div>';
    if (!signals.length) html += '<div class="ld-empty"><span class="big">✅</span>No promoted signals yet.</div>';
    else signals.slice(0, 20).forEach(function (it) { html += itemCard(it, false); });

    html += '<div class="ld-muted">Updated ' + new Date().toLocaleTimeString() + ' · source: twitter_scanner</div>';
    bodyEl.innerHTML = html;
    bodyEl.querySelectorAll(".ld-btn").forEach(function (b) {
      b.onclick = function () { act(b.getAttribute("data-u"), b.getAttribute("data-a")); };
    });
  }

  function act(url, action) {
    fetch("/api/scanner/action", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tweet_url: url, action: action })
    }).then(function (r) { return r.json(); }).then(function () { fetchAll(); refreshBadge(); })
      .catch(function () {});
  }

  function fetchAll() {
    Promise.all([
      fetch("/api/scanner/review", { cache: "no-store" }).then(function (r) { return r.json(); }).catch(function () { return {}; }),
      fetch("/api/scanner/signals", { cache: "no-store" }).then(function (r) { return r.json(); }).catch(function () { return {}; })
    ]).then(function (res) {
      var review = (res[0] && (res[0].items || res[0].review)) || [];
      var signals = (res[1] && (res[1].items || res[1].signals)) || [];
      render(review, signals);
    }).catch(function (e) { bodyEl.innerHTML = '<div class="ld-err">Failed: ' + esc(String(e)) + '</div>'; });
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
