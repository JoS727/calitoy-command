/* Calitoy Monitor — durable founder Queue (calitoy-command #23).
 *
 * Self-contained: injects its own toggle, CSS and panel, following the existing
 * /static/<name>/<name>.js pattern (heat, costs, summary, leads).
 *
 * Authority: the server (queue_store.py, SQLite) is the only source of truth. This file
 * never writes to localStorage and never renders optimistic state it has not confirmed.
 * If the API cannot be reached it shows a visible stale/offline banner instead of
 * silently falling back.
 */
(function () {
  "use strict";

  var LANES = ["backlog", "ready", "in-progress", "blocked", "review", "done"];
  var LANE_LABEL = {
    backlog: "Backlog", ready: "Ready", "in-progress": "In Progress",
    blocked: "Blocked", review: "Review", done: "Done"
  };
  var PRIOS = ["P0", "P1", "P2", "P3", "P4"];
  var state = { company: "calitoy", csrf: "", data: null, stale: false, drag: null };

  function el(tag, cls, txt) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (txt != null) n.textContent = txt;
    return n;
  }
  function rid() {
    return "cc-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 8);
  }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  var CSS = [
    "#qToggle{position:fixed;left:14px;bottom:14px;z-index:60;background:#12181f;color:#dfe7ee;",
    "border:1px solid #26313c;border-radius:10px;padding:9px 13px;font:600 12.5px system-ui;cursor:pointer}",
    "#qToggle:hover{border-color:#3d4b59}",
    "#qPanel{position:fixed;left:0;top:0;bottom:0;width:min(560px,96vw);z-index:61;background:#0b1015;",
    "border-right:1px solid #1e2833;transform:translateX(-102%);transition:transform .22s ease;",
    "display:flex;flex-direction:column;font:12.5px system-ui;color:#dbe4ec}",
    "#qPanel.open{transform:translateX(0)}",
    "#qPanel h2{margin:0;padding:12px 14px;font-size:13.5px;border-bottom:1px solid #1e2833;",
    "display:flex;align-items:center;gap:8px}",
    "#qPanel h2 .x{margin-left:auto;cursor:pointer;color:#8b9aa8}",
    "#qBody{flex:1;overflow:auto;padding:10px 12px}",
    ".qbar{display:flex;gap:6px;flex-wrap:wrap;padding:8px 12px;border-bottom:1px solid #1e2833}",
    ".qbar input,.qbar select{background:#111820;color:#dbe4ec;border:1px solid #26313c;",
    "border-radius:7px;padding:6px 8px;font:12px system-ui}",
    ".qbar input[type=text]{flex:1;min-width:120px}",
    ".qbtn{background:#16202a;color:#cfe0ee;border:1px solid #26313c;border-radius:7px;",
    "padding:6px 10px;font:600 11.5px system-ui;cursor:pointer}",
    ".qbtn:hover{border-color:#3d4b59}.qbtn.danger{border-color:#5a2530;color:#ffb4bd}",
    ".qlane{margin:10px 0 14px}",
    ".qlane h4{margin:0 0 6px;font-size:11.5px;letter-spacing:.06em;text-transform:uppercase;",
    "color:#8b9aa8;display:flex;gap:6px;align-items:center}",
    ".qlane h4 .n{background:#16202a;border:1px solid #26313c;border-radius:20px;padding:1px 7px;",
    "font-size:10.5px;color:#9fb2c2}",
    ".qcard{background:#101820;border:1px solid #1e2833;border-radius:9px;padding:8px 9px;margin:6px 0;",
    "cursor:grab}",
    ".qcard.drag{opacity:.45}",
    ".qcard .r1{display:flex;gap:6px;align-items:center}",
    ".qcard .pos{color:#5f7182;font-size:10.5px;min-width:16px}",
    ".qcard .ttl{flex:1;font-weight:600;color:#e6eef5;overflow:hidden;text-overflow:ellipsis;",
    "white-space:nowrap}",
    ".qcard .meta{display:flex;gap:6px;flex-wrap:wrap;margin-top:5px;color:#8b9aa8;font-size:10.5px}",
    ".qcard .meta .w{color:#ffb4bd}",
    ".pill{border-radius:20px;padding:1px 7px;font-size:10px;font-weight:700;border:1px solid}",
    ".p0{color:#ff9aa6;border-color:#5a2530}.p1{color:#ffc48a;border-color:#5a4025}",
    ".p2{color:#9fd0ff;border-color:#25415a}.p3{color:#9fb2c2;border-color:#26313c}",
    ".p4{color:#6f8090;border-color:#1e2833}",
    ".qcard .acts{display:flex;gap:4px;margin-top:6px;flex-wrap:wrap}",
    ".qcard .acts button{background:#0d141b;border:1px solid #223040;color:#9fb2c2;border-radius:6px;",
    "padding:2px 6px;font:600 10.5px system-ui;cursor:pointer}",
    ".qcard .acts button:hover{color:#dbe4ec;border-color:#3d4b59}",
    "#qStale{display:none;background:#2a1418;border-bottom:1px solid #5a2530;color:#ffb4bd;",
    "padding:7px 12px;font-size:11.5px}",
    "#qStale.show{display:block}",
    ".qempty{color:#5f7182;font-size:11px;padding:4px 2px}"
  ].join("");

  function inject() {
    var s = el("style");
    s.textContent = CSS;
    document.head.appendChild(s);

    var t = el("button", null, "▤ Queue");
    t.id = "qToggle";
    t.onclick = function () { toggle(); };
    document.body.appendChild(t);

    var p = el("div");
    p.id = "qPanel";
    p.innerHTML =
      '<h2>▤ Founder Queue <span id="qCo" style="color:#8b9aa8;font-weight:400"></span>' +
      '<span class="x" id="qClose">✕</span></h2>' +
      '<div id="qStale"></div>' +
      '<div class="qbar">' +
      '<input type="text" id="qTitle" placeholder="New task title (required)">' +
      '<select id="qPrio">' + PRIOS.map(function (p) {
        return '<option value="' + p + '"' + (p === "P3" ? " selected" : "") + ">" + p + "</option>";
      }).join("") + "</select>" +
      '<select id="qLane">' + LANES.slice(0, 2).map(function (l) {
        return '<option value="' + l + '">' + LANE_LABEL[l] + "</option>";
      }).join("") + "</select>" +
      '<button class="qbtn" id="qAdd">Add</button>' +
      "</div>" +
      '<div class="qbar">' +
      '<input type="text" id="qSearch" placeholder="Filter title…">' +
      '<select id="qFilterPrio"><option value="">All priorities</option>' +
      PRIOS.map(function (p) { return '<option value="' + p + '">' + p + "</option>"; }).join("") +
      "</select>" +
      '<button class="qbtn" id="qStop">Stop</button>' +
      "</div>" +
      '<div id="qBody"></div>';
    document.body.appendChild(p);

    document.getElementById("qClose").onclick = function () { toggle(false); };
    document.getElementById("qAdd").onclick = addTask;
    document.getElementById("qTitle").onkeydown = function (e) {
      if (e.key === "Enter") addTask();
    };
    document.getElementById("qSearch").oninput = function () { render(); };
    document.getElementById("qFilterPrio").onchange = function () { render(); };
    document.getElementById("qStop").onclick = toggleStop;
  }

  function toggle(force) {
    var p = document.getElementById("qPanel");
    var open = force == null ? !p.classList.contains("open") : force;
    p.classList.toggle("open", open);
    if (open) refresh();
  }

  function api(path, opts) {
    opts = opts || {};
    opts.headers = opts.headers || {};
    if (opts.method && opts.method !== "GET") opts.headers["X-CC-CSRF"] = state.csrf;
    opts.cache = "no-store";
    return fetch(path, opts).then(function (r) {
      return r.json().then(function (j) {
        if (!r.ok) throw new Error(j.error || ("HTTP " + r.status));
        return j;
      });
    });
  }

  function refresh() {
    return api("/api/queue?company=" + encodeURIComponent(state.company))
      .then(function (d) {
        state.data = d;
        state.csrf = d.csrf || state.csrf;
        state.stale = false;
        var staleBanner = document.getElementById("qStale");
        if (staleBanner) staleBanner.classList.remove("show");
        render();
      })
      .catch(function (e) {
        state.stale = true;
        var b = document.getElementById("qStale");
        b.textContent = "⚠ Queue out of sync — last confirmed data shown. " + e.message;
        b.classList.add("show");
      });
  }

  function post(path, body) {
    body.company = state.company;
    body.request_id = rid();
    return api(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (r) { return refresh().then(function () { return r; }); });
  }

  function addTask() {
    var t = document.getElementById("qTitle");
    var title = (t.value || "").trim();
    if (!title) { t.focus(); return; }
    post("/api/queue/create", {
      title: title,
      priority_class: document.getElementById("qPrio").value,
      status: document.getElementById("qLane").value
    }).then(function () { t.value = ""; }).catch(function (e) { alert("Add failed: " + e.message); });
  }

  function toggleStop() {
    var stopped = !(state.data && state.data.stopped);
    if (stopped && !confirm("Emergency stop: block all new claims for " + state.company + "?")) return;
    post("/api/queue/stop", { stopped: stopped, reason: "monitor toggle" })
      .catch(function (e) { alert("Stop failed: " + e.message); });
  }

  function move(qid, status, version) {
    post("/api/queue/" + qid + "/transition", { status: status, expected_version: version })
      .catch(function (e) { alert("Move failed: " + e.message); });
  }

  function reorder(status, order, laneTasks) {
    var versions = {};
    (laneTasks || []).forEach(function (t) { versions[t.queue_id] = t.version; });
    post("/api/queue/reorder", { status: status, order: order, expected_versions: versions })
      .catch(function (e) { alert("Reorder failed: " + e.message); });
  }

  function archive(qid, on, version) {
    if (on && !confirm("Archive this task? It is hidden, not deleted, and can be restored.")) return;
    post("/api/queue/" + qid + "/archive", { archived: on, expected_version: version })
      .catch(function (e) { alert("Archive failed: " + e.message); });
  }

  function setPriority(qid, pc, version) {
    post("/api/queue/" + qid + "/update", { priority_class: pc, expected_version: version })
      .catch(function (e) { alert("Priority failed: " + e.message); });
  }

  function card(t, lane, idx, laneTasks) {
    var c = el("div", "qcard");
    c.draggable = true;
    c.dataset.qid = t.queue_id;
    c.dataset.lane = lane;

    var r1 = el("div", "r1");
    r1.appendChild(el("span", "pos", String(idx + 1)));
    var pill = el("span", "pill " + t.priority_class.toLowerCase(), t.priority_class);
    pill.title = (t.priority_rationale || []).join("; ") || "no rationale recorded";
    r1.appendChild(pill);
    r1.appendChild(el("span", "ttl", t.title));
    c.appendChild(r1);

    var meta = el("div", "meta");
    meta.appendChild(el("span", null, t.company));
    if (t.owner) meta.appendChild(el("span", null, "· " + t.owner));
    if (t.due_at) meta.appendChild(el("span", null, "· due " + t.due_at));
    if (t.deps && t.deps.length) meta.appendChild(el("span", "w", "· dep " + t.deps.join(",")));
    if (t.blocker) meta.appendChild(el("span", "w", "· " + t.blocker));
    if (t.attempts) meta.appendChild(el("span", null, "· try " + t.attempts));
    meta.appendChild(el("span", null, "· " + (t.updated_at || "")));
    c.appendChild(meta);

    var acts = el("div", "acts");
    var up = el("button", null, "↑");
    up.dataset.focusKey = t.queue_id + ":up";
    up.onclick = function () {
      if (idx === 0) return;
      var o = laneTasks.map(function (x) { return x.queue_id; });
      o.splice(idx - 1, 0, o.splice(idx, 1)[0]);
      reorder(lane, o, laneTasks);
    };
    var dn = el("button", null, "↓");
    dn.dataset.focusKey = t.queue_id + ":down";
    dn.onclick = function () {
      if (idx === laneTasks.length - 1) return;
      var o = laneTasks.map(function (x) { return x.queue_id; });
      o.splice(idx + 1, 0, o.splice(idx, 1)[0]);
      reorder(lane, o, laneTasks);
    };
    acts.appendChild(up);
    acts.appendChild(dn);

    var sel = el("select");
    sel.style.cssText = "background:#0d141b;border:1px solid #223040;color:#9fb2c2;" +
      "border-radius:6px;font:600 10.5px system-ui";
    LANES.forEach(function (l) {
      var o = el("option", null, LANE_LABEL[l]);
      o.value = l;
      if (l === lane) o.selected = true;
      sel.appendChild(o);
    });
    sel.dataset.focusKey = t.queue_id + ":lane";
    sel.onchange = function () { move(t.queue_id, sel.value, t.version); };
    acts.appendChild(sel);

    var ps = el("select");
    ps.style.cssText = sel.style.cssText;
    PRIOS.forEach(function (p) {
      var o = el("option", null, p);
      o.value = p;
      if (p === t.priority_class) o.selected = true;
      ps.appendChild(o);
    });
    ps.dataset.focusKey = t.queue_id + ":priority";
    ps.onchange = function () { setPriority(t.queue_id, ps.value, t.version); };
    acts.appendChild(ps);

    var ar = el("button", null, "archive");
    ar.onclick = function () { archive(t.queue_id, true, t.version); };
    acts.appendChild(ar);
    c.appendChild(acts);

    c.addEventListener("dragstart", function () {
      state.drag = { qid: t.queue_id, lane: lane };
      c.classList.add("drag");
    });
    c.addEventListener("dragend", function () { c.classList.remove("drag"); });
    c.addEventListener("dragover", function (e) { e.preventDefault(); });
    c.addEventListener("drop", function (e) {
      e.preventDefault();
      if (!state.drag || state.drag.lane !== lane || state.drag.qid === t.queue_id) return;
      var o = laneTasks.map(function (x) { return x.queue_id; });
      var from = o.indexOf(state.drag.qid);
      if (from < 0) return;
      o.splice(from, 1);
      o.splice(idx, 0, state.drag.qid);
      state.drag = null;
      reorder(lane, o, laneTasks);
    });
    return c;
  }

  function render() {
    var d = state.data;
    if (!d) return;
    document.getElementById("qCo").textContent = "· " + d.company +
      (d.stopped ? " · STOPPED" : "");
    var stopBtn = document.getElementById("qStop");
    stopBtn.textContent = d.stopped ? "Resume" : "Stop";
    stopBtn.classList.toggle("danger", !d.stopped);

    var q = (document.getElementById("qSearch").value || "").toLowerCase();
    var fp = document.getElementById("qFilterPrio").value;
    var body = document.getElementById("qBody");
    var focused = document.activeElement;
    var focusKey = focused && body.contains(focused) ? focused.getAttribute("data-focus-key") : null;
    body.innerHTML = "";

    LANES.forEach(function (lane) {
      var all = (d.lanes[lane] || []);
      var tasks = all.filter(function (t) {
        if (fp && t.priority_class !== fp) return false;
        if (q && (t.title || "").toLowerCase().indexOf(q) === -1) return false;
        return true;
      });
      var sec = el("div", "qlane");
      var h = el("h4");
      h.appendChild(el("span", null, LANE_LABEL[lane]));
      h.appendChild(el("span", "n", String(all.length)));
      sec.appendChild(h);
      if (!tasks.length) {
        sec.appendChild(el("div", "qempty", "—"));
      } else {
        tasks.forEach(function (t) { sec.appendChild(card(t, lane, all.indexOf(t), all)); });
      }
      body.appendChild(sec);
    });
    if (focusKey) {
      var controls = body.querySelectorAll("[data-focus-key]");
      for (var i = 0; i < controls.length; i++) {
        if (controls[i].getAttribute("data-focus-key") === focusKey) {
          controls[i].focus();
          break;
        }
      }
    }
  }

  function boot() {
    inject();
    setInterval(function () {
      if (document.getElementById("qPanel").classList.contains("open")) refresh();
    }, 5000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
