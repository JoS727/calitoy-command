/* =========================================================================
   Project Heat — live, time-decayed activity rail for the Agent Monitor.

   Self-contained (same pattern as presence.js / talk.js): injects its own
   top-bar toggle, its own CSS, a RIGHT-side docked rail, left/right edge
   expand-collapse controls, and self-initializes. Wire with ONE line:
     <script src="/static/heat/heat.js"></script>

   Rail: ranked project cards, HOTTEST on top, color-graded
     RED(hot) -> orange -> amber -> neutral grey -> ICE BLUE -> near-BLACK(dead),
   polling /api/heat every ~12s and smoothly reordering + recoloring live.

   Controls:
     - top-bar toggle "🔥 Project Heat" open/close the rail
     - rail header:  ⤢ widen (compact strip <-> full detail),  ✕ collapse to edge tab
     - rail FOOTER:  🎯 Focus mode  -> pulls up blockers ranked by importance
     - LEFT edge:    ❮ / ❯ collapse / expand the main org-chart view
   State persisted in localStorage. Non-destructive: collapsing only hides.
   ========================================================================= */
(function () {
  "use strict";

  const POLL_MS = 12000;
  const K_OPEN = "heat_rail_open";     // rail expanded vs thin edge tab
  const K_WIDE = "heat_rail_wide";     // compact strip vs full detail
  const K_LEFT = "heat_left_collapsed";// main view collapsed to edge

  let timer = null;
  let cards = new Map();   // id -> card element (keyed, persists for animation)
  let lastItems = [];

  // ---- DOM refs -----------------------------------------------------------
  let elToggle, elRail, elTab, elStack, elWideBtn, elFocusBtn, elUpdated;
  let elLeftBtn, elLeftTab, elFocusOvl;

  // =========================================================================
  //  HEAT -> COLOR  (continuous ladder: red-hot -> amber -> grey -> ice -> black)
  // =========================================================================
  function heatColor(h) {
    h = Math.max(0, Math.min(100, h));
    let hue, sat, light;
    if (h >= 55) {                 // amber -> red (hot)
      const t = (h - 55) / 45;
      hue = 38 - 38 * t; sat = 72 + 20 * t; light = 27 + 19 * t;
    } else if (h >= 35) {          // neutral -> amber
      const t = (h - 35) / 20;
      hue = 40; sat = 18 + 54 * t; light = 22 + 5 * t;
    } else if (h >= 20) {          // ice blue -> neutral
      const t = (h - 20) / 15;
      hue = 208; sat = 30 - 14 * t; light = 20 + 4 * t;
    } else {                       // black (dead) -> ice blue
      const t = h / 20;
      hue = 210; sat = 8 + 22 * t; light = 6 + 14 * t;
    }
    return "hsl(" + hue.toFixed(0) + "," + sat.toFixed(0) + "%," + light.toFixed(0) + "%)";
  }
  function heatEdge(h) {   // slightly brighter border for the hot end
    h = Math.max(0, Math.min(100, h));
    const c = heatColor(h);
    return c.replace(/(\d+)%\)$/, (m, l) => Math.min(70, (+l) + 14) + "%)");
  }

  // =========================================================================
  //  STYLES
  // =========================================================================
  function injectStyles() {
    if (document.getElementById("hr-styles")) return;
    const css = `
.hr-toggle{cursor:pointer;color:#ffd9c2;background:#1a1210;padding:3px 11px;border-radius:999px;
  font-weight:700;font-size:12px;border:1px solid #ff6b3555;white-space:nowrap}
.hr-toggle:hover{border-color:#ff6b35aa}
.hr-toggle.on{background:#231009;border-color:#ff6b35;color:#ffc8ad}

/* ---- right docked rail ---- */
.hr-rail{position:fixed;top:0;right:0;height:100vh;width:300px;z-index:40;
  background:#080b0f;border-left:1px solid #1d2630;display:flex;flex-direction:column;
  transform:translateX(100%);transition:transform .22s ease,width .22s ease;
  box-shadow:-12px 0 40px rgba(0,0,0,.5)}
.hr-rail.open{transform:translateX(0)}
.hr-rail.wide{width:420px}
.hr-top{display:flex;align-items:center;gap:8px;padding:11px 13px;border-bottom:1px solid #1d2630}
.hr-top h3{margin:0;font-size:13px;flex:1;color:#ffd9c2;letter-spacing:.3px}
.hr-ic{cursor:pointer;color:#8795a2;font-size:15px;width:26px;height:26px;border-radius:7px;
  display:flex;align-items:center;justify-content:center;border:1px solid transparent}
.hr-ic:hover{color:#eef3f1;border-color:#2b3744;background:#0d141c}
.hr-sub{font-size:10.5px;color:#64727f;padding:4px 13px 0}
.hr-stack{position:relative;flex:1;overflow:hidden auto;padding:10px 11px 14px}
/* keyed, absolutely-positioned cards so they can glide up/down */
.hr-card{position:absolute;left:11px;right:11px;border-radius:11px;padding:8px 10px;
  border:1px solid #1d2630;color:#f3f7f5;overflow:hidden;
  transition:transform .55s cubic-bezier(.22,.61,.36,1),background .7s ease,
             border-color .7s ease,opacity .35s ease,height .22s ease;
  box-shadow:0 4px 14px rgba(0,0,0,.35)}
.hr-card .hr-nm{font-size:12.5px;font-weight:700;display:flex;align-items:center;gap:6px}
.hr-card .hr-nm .hr-h{margin-left:auto;font-size:12px;font-weight:800;
  background:rgba(0,0,0,.28);padding:1px 7px;border-radius:999px}
.hr-card .hr-mv{font-size:10.5px;margin-top:4px;color:rgba(255,255,255,.82);
  line-height:1.25;max-height:26px;overflow:hidden;text-overflow:ellipsis}
.hr-card .hr-ag{font-size:9.5px;margin-top:4px;color:rgba(255,255,255,.62)}
.hr-card.blk{border-color:#ff3b3b!important;box-shadow:0 0 0 1px #ff3b3b55,0 4px 14px rgba(0,0,0,.4)}
.hr-card .hr-badge{font-size:9px;font-weight:800;color:#fff;background:#ff3b3b;
  padding:0 6px;border-radius:999px}
.hr-card.hot-top{animation:hrGlow 2.2s ease-in-out infinite}
@keyframes hrGlow{0%,100%{box-shadow:0 0 10px 1px rgba(255,80,30,.35),0 4px 14px rgba(0,0,0,.4)}
  50%{box-shadow:0 0 20px 4px rgba(255,80,30,.6),0 4px 14px rgba(0,0,0,.4)}}
/* compact mode hides detail */
.hr-rail:not(.wide) .hr-card .hr-mv{display:none}
.hr-foot{border-top:1px solid #1d2630;padding:10px 12px}
.hr-focus{width:100%;cursor:pointer;border:1px solid #ff6b3555;background:#1a1210;color:#ffd0ba;
  border-radius:10px;padding:10px 12px;font-size:13px;font-weight:800;letter-spacing:.2px}
.hr-focus:hover{border-color:#ff6b35}
.hr-focus small{display:block;font-weight:500;color:#9a8a80;font-size:10.5px;margin-top:2px}

/* thin edge tab when collapsed */
.hr-tab{position:fixed;top:50%;right:0;transform:translateY(-50%);z-index:39;cursor:pointer;
  writing-mode:vertical-rl;text-orientation:mixed;background:#160c08;color:#ffb089;
  border:1px solid #ff6b3555;border-right:none;border-radius:10px 0 0 10px;
  padding:12px 5px;font-size:11px;font-weight:800;letter-spacing:1px;display:none;
  box-shadow:-6px 0 18px rgba(0,0,0,.4)}
.hr-tab.show{display:block}
.hr-tab:hover{color:#ffd0ba;border-color:#ff6b35}

/* ---- left edge collapse/expand control ---- */
.hr-left-btn{position:fixed;top:50%;left:0;transform:translateY(-50%);z-index:39;cursor:pointer;
  background:#0d141c;color:#9fb0bf;border:1px solid #233140;border-left:none;
  border-radius:0 10px 10px 0;width:22px;height:52px;display:flex;align-items:center;
  justify-content:center;font-size:14px;box-shadow:6px 0 18px rgba(0,0,0,.35)}
.hr-left-btn:hover{color:#eef3f1;border-color:#39485a}
/* collapse the main org-chart view (non-destructive: hide + narrow) */
body.hr-left-collapsed #wrap{opacity:0;pointer-events:none;transition:opacity .2s ease}
.hr-left-tab{position:fixed;top:50%;left:0;transform:translateY(-50%);z-index:39;cursor:pointer;
  writing-mode:vertical-rl;text-orientation:mixed;background:#0b1118;color:#9fb0bf;
  border:1px solid #233140;border-left:none;border-radius:0 10px 10px 0;
  padding:12px 5px;font-size:11px;font-weight:800;letter-spacing:1px;display:none}
.hr-left-tab.show{display:block}
.hr-left-tab:hover{color:#eef3f1;border-color:#39485a}

/* ---- focus-mode overlay: blockers by importance ---- */
.hr-ovl{position:fixed;inset:0;z-index:100002;display:none;align-items:flex-start;
  justify-content:center;background:rgba(4,6,9,.74);backdrop-filter:blur(8px)}
.hr-ovl.show{display:flex}
.hr-fcard{margin-top:6vh;width:560px;max-width:94vw;max-height:84vh;overflow:auto;
  background:#0c1118;border:1px solid #1d2630;border-radius:16px;
  box-shadow:0 24px 70px rgba(0,0,0,.6)}
.hr-fh{position:sticky;top:0;background:#0c1118;display:flex;align-items:center;gap:10px;
  padding:15px 17px;border-bottom:1px solid #1d2630}
.hr-fh h2{margin:0;font-size:16px;color:#ff8f6b;flex:1}
.hr-fh .hr-x{cursor:pointer;color:#8795a2;font-size:20px}
.hr-fb{padding:14px 17px}
.hr-frow{display:flex;gap:11px;padding:11px 0;border-bottom:1px solid #141c25}
.hr-rank{flex:0 0 auto;width:26px;height:26px;border-radius:50%;display:flex;align-items:center;
  justify-content:center;font-weight:800;font-size:12px;color:#06080b}
.hr-frow .hr-fi{flex:1}
.hr-frow .hr-ft{font-size:13.5px;font-weight:700;color:#eef3f1}
.hr-frow .hr-fm{font-size:11.5px;color:#aeb9c4;margin-top:2px;line-height:1.35}
.hr-frow .hr-fmeta{font-size:10.5px;color:#7b8893;margin-top:3px}
.hr-pill{display:inline-block;font-size:9.5px;font-weight:800;padding:1px 7px;border-radius:999px;margin-left:6px}
.hr-pill.crit{background:#ff3b3b;color:#fff}
.hr-pill.high{background:#ff8f20;color:#241300}
.hr-pill.med{background:#2f7bff;color:#eaf1ff}
.hr-none{text-align:center;color:#7fd8a6;font-size:14px;padding:30px 10px;line-height:1.5}
.hr-none .big{font-size:30px;display:block;margin-bottom:8px}
`;
    const st = document.createElement("style");
    st.id = "hr-styles"; st.textContent = css; document.head.appendChild(st);
  }

  // =========================================================================
  //  BUILD UI
  // =========================================================================
  function buildToggle() {
    const meta = document.querySelector("header .meta");
    if (!meta) return;
    elToggle = document.createElement("span");
    elToggle.className = "hr-toggle"; elToggle.id = "hrToggle";
    elToggle.textContent = "🔥 Project Heat";
    elToggle.onclick = () => setOpen(!isOpen());
    meta.appendChild(elToggle);
  }

  function buildRail() {
    elRail = document.createElement("div");
    elRail.className = "hr-rail"; elRail.id = "hrRail";
    elRail.innerHTML =
      '<div class="hr-top"><h3>🔥 Project Heat</h3>' +
        '<span class="hr-ic" id="hrWide" title="Expand / compact">⤢</span>' +
        '<span class="hr-ic" id="hrClose" title="Collapse to edge">✕</span></div>' +
      '<div class="hr-sub" id="hrSub">hottest on top · live</div>' +
      '<div class="hr-stack" id="hrStack"></div>' +
      '<div class="hr-foot">' +
        '<button class="hr-focus" id="hrFocus">🎯 Focus mode' +
          '<small>pull up blockers by importance</small></button>' +
      '</div>';
    document.body.appendChild(elRail);
    elStack    = elRail.querySelector("#hrStack");
    elWideBtn  = elRail.querySelector("#hrWide");
    elFocusBtn = elRail.querySelector("#hrFocus");
    elUpdated  = elRail.querySelector("#hrSub");
    elWideBtn.onclick  = () => setWide(!isWide());
    elRail.querySelector("#hrClose").onclick = () => setOpen(false);
    elFocusBtn.onclick = openFocus;

    // thin edge tab (shown when collapsed)
    elTab = document.createElement("div");
    elTab.className = "hr-tab"; elTab.id = "hrTab";
    elTab.textContent = "🔥 HEAT";
    elTab.onclick = () => setOpen(true);
    document.body.appendChild(elTab);
  }

  function buildLeftControl() {
    elLeftBtn = document.createElement("div");
    elLeftBtn.className = "hr-left-btn"; elLeftBtn.id = "hrLeftBtn";
    elLeftBtn.title = "Collapse main view";
    elLeftBtn.textContent = "❮";
    elLeftBtn.onclick = () => setLeftCollapsed(true);
    document.body.appendChild(elLeftBtn);

    elLeftTab = document.createElement("div");
    elLeftTab.className = "hr-left-tab"; elLeftTab.id = "hrLeftTab";
    elLeftTab.textContent = "❯ VIEW";
    elLeftTab.title = "Expand main view";
    elLeftTab.onclick = () => setLeftCollapsed(false);
    document.body.appendChild(elLeftTab);
  }

  function buildFocusOverlay() {
    elFocusOvl = document.createElement("div");
    elFocusOvl.className = "hr-ovl"; elFocusOvl.id = "hrOvl";
    elFocusOvl.innerHTML =
      '<div class="hr-fcard">' +
        '<div class="hr-fh"><h2>🎯 Focus — blockers by importance</h2>' +
          '<span class="hr-x" id="hrFx">✕</span></div>' +
        '<div class="hr-fb" id="hrFb"><div class="hr-none">Loading…</div></div>' +
      '</div>';
    document.body.appendChild(elFocusOvl);
    elFocusOvl.querySelector("#hrFx").onclick = closeFocus;
    elFocusOvl.onclick = (e) => { if (e.target === elFocusOvl) closeFocus(); };
  }

  // =========================================================================
  //  STATE
  // =========================================================================
  function isOpen() { return localStorage.getItem(K_OPEN) === "1"; }
  function isWide() { return localStorage.getItem(K_WIDE) === "1"; }
  function isLeftCollapsed() { return localStorage.getItem(K_LEFT) === "1"; }

  function setOpen(v) {
    localStorage.setItem(K_OPEN, v ? "1" : "0");
    elRail.classList.toggle("open", v);
    elToggle.classList.toggle("on", v);
    elTab.classList.toggle("show", !v);
    if (v) { refresh(); start(); } else { stop(); }
  }
  function setWide(v) {
    localStorage.setItem(K_WIDE, v ? "1" : "0");
    elRail.classList.toggle("wide", v);
    // relayout cards for new height
    layoutCards(lastItems);
  }
  function setLeftCollapsed(v) {
    localStorage.setItem(K_LEFT, v ? "1" : "0");
    document.body.classList.toggle("hr-left-collapsed", v);
    elLeftBtn.style.display = v ? "none" : "flex";
    elLeftTab.classList.toggle("show", v);
  }

  // =========================================================================
  //  RENDER (keyed, animated reorder + recolor)
  // =========================================================================
  function cardHeight() { return isWide() ? 76 : 50; }

  function layoutCards(items) {
    const H = cardHeight(), GAP = 8;
    elStack.style.height = Math.max(0, items.length * (H + GAP)) + "px";
    items.forEach((it, idx) => {
      const el = cards.get(it.id);
      if (el) {
        el.style.height = H + "px";
        el.style.transform = "translateY(" + (idx * (H + GAP)) + "px)";
      }
    });
  }

  function render(items) {
    lastItems = items;
    const seen = new Set();
    const H = cardHeight(), GAP = 8;

    items.forEach((it, idx) => {
      seen.add(it.id);
      let el = cards.get(it.id);
      if (!el) {
        el = document.createElement("div");
        el.className = "hr-card";
        el.style.opacity = "0";
        el.style.transform = "translateY(" + (idx * (H + GAP)) + "px)";
        elStack.appendChild(el);
        cards.set(it.id, el);
        // fade in next frame
        requestAnimationFrame(() => { el.style.opacity = "1"; });
      }
      // content
      const mv = (it.movement || "").trim();
      const age = (it.age_min == null) ? "no recent activity"
        : (it.age_min < 1 ? "active now"
          : "last active " + fmtAge(it.age_min));
      el.innerHTML =
        '<div class="hr-nm">' + esc(it.name) +
          (it.blocked ? ' <span class="hr-badge">⛔ BLOCKED</span>' : '') +
          '<span class="hr-h">' + Math.round(it.heat) + '</span></div>' +
        (mv ? '<div class="hr-mv">' + esc(mv) + '</div>' : '') +
        '<div class="hr-ag">' + esc(age) + '</div>';
      // color grade
      el.style.background = heatColor(it.heat);
      el.style.borderColor = heatEdge(it.heat);
      el.classList.toggle("blk", !!it.blocked);
      el.classList.toggle("hot-top", idx === 0 && it.heat >= 55);
      el.style.height = H + "px";
      el.style.transform = "translateY(" + (idx * (H + GAP)) + "px)";
    });

    // remove stale cards
    for (const [id, el] of cards) {
      if (!seen.has(id)) {
        el.style.opacity = "0";
        setTimeout(() => { el.remove(); }, 360);
        cards.delete(id);
      }
    }
    elStack.style.height = Math.max(0, items.length * (H + GAP)) + "px";

    if (elUpdated) {
      const n = items.length;
      elUpdated.textContent = "hottest on top · " + n + " projects · " +
        new Date().toLocaleTimeString();
    }
  }

  function fmtAge(min) {
    if (min < 60) return Math.round(min) + "m ago";
    const h = min / 60;
    if (h < 24) return h.toFixed(1) + "h ago";
    return (h / 24).toFixed(1) + "d ago";
  }
  function esc(s) {
    return (s == null ? "" : String(s)).replace(/[&<>"]/g,
      c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  // =========================================================================
  //  DATA
  // =========================================================================
  async function refresh() {
    try {
      const r = await fetch("/api/heat", { cache: "no-store" });
      if (!r.ok) throw new Error("heat " + r.status);
      const j = await r.json();
      render(j.projects || []);
    } catch (e) {
      if (elUpdated) elUpdated.textContent = "heat unavailable — " + e;
    }
  }
  function start() { stop(); timer = setInterval(refresh, POLL_MS); }
  function stop() { if (timer) { clearInterval(timer); timer = null; } }

  // =========================================================================
  //  FOCUS MODE — blockers by importance
  //  Importance = hotter blocked project first (heat desc), then staleness.
  //  Enriched with /api/blockers descriptions when fingerprints are available.
  // =========================================================================
  async function openFocus() {
    elFocusOvl.classList.add("show");
    const fb = elFocusOvl.querySelector("#hrFb");
    fb.innerHTML = '<div class="hr-none">Loading…</div>';
    let projects = [], blockers = [];
    try {
      const [hr, br] = await Promise.all([
        fetch("/api/heat", { cache: "no-store" }).then(r => r.json()),
        fetch("/api/blockers", { cache: "no-store" }).then(r => r.json()).catch(() => ({}))
      ]);
      projects = hr.projects || [];
      blockers = (br && br.blockers) || [];
    } catch (e) {
      fb.innerHTML = '<div class="hr-none">Could not load: ' + esc(e) + '</div>';
      return;
    }
    const blocked = projects.filter(p => p.blocked)
      .sort((a, b) => (b.heat - a.heat) ||
        ((a.age_min == null ? 1e9 : a.age_min) - (b.age_min == null ? 1e9 : b.age_min)));

    if (!blocked.length && !blockers.length) {
      fb.innerHTML = '<div class="hr-none"><span class="big">✅</span>' +
        'No active blockers. Every project has a clear path right now.</div>';
      return;
    }

    // rank the blocked projects; attach the best-matching blocker description
    const rows = [];
    const used = new Set();
    blocked.forEach((p, i) => {
      const match = matchBlocker(p, blockers, used);
      rows.push(renderFocusRow(i + 1, p.name, p.heat,
        (match && (match.desc || match.category)) || p.blocker || "Blocked",
        p.age_min, p.heat, match));
    });
    // any blockers that didn't map to a heat project — still show them
    blockers.forEach(b => {
      if (used.has(b.fp)) return;
      rows.push(renderFocusRow(rows.length + 1,
        b.category || "Blocker", 50, b.desc || b.category || "Blocked",
        null, 50, b));
    });
    fb.innerHTML = rows.join("");
  }

  function matchBlocker(project, blockers, used) {
    const want = (project.blocker || project.name || "").toLowerCase();
    for (const b of blockers) {
      if (used.has(b.fp)) continue;
      const hay = ((b.desc || "") + " " + (b.category || "")).toLowerCase();
      if (want && (hay.includes(want.slice(0, 18)) || want.includes((b.category || "").toLowerCase()))) {
        used.add(b.fp); return b;
      }
    }
    return null;
  }

  function sev(heat) {
    if (heat >= 60) return ["crit", "CRITICAL"];
    if (heat >= 40) return ["high", "HIGH"];
    return ["med", "MEDIUM"];
  }
  function renderFocusRow(rank, title, rankHeat, desc, ageMin, heat, blk) {
    const [cls, label] = sev(heat);
    const age = (ageMin == null) ? "" :
      '<span class="hr-fmeta">last active ' + esc(fmtAge(ageMin)) + '</span>';
    const link = (blk && blk.needs_joss && blk.link)
      ? ' · <a href="' + esc(blk.link) + '" target="_blank" rel="noopener" style="color:#ffb020">needs you ↗</a>'
      : "";
    return '<div class="hr-frow">' +
      '<div class="hr-rank" style="background:' + heatColor(heat) + '">' + rank + '</div>' +
      '<div class="hr-fi"><div class="hr-ft">' + esc(title) +
        '<span class="hr-pill ' + cls + '">' + label + '</span></div>' +
        '<div class="hr-fm">' + esc(desc) + link + '</div>' + age +
      '</div></div>';
  }
  function closeFocus() { elFocusOvl.classList.remove("show"); }

  // =========================================================================
  //  INIT
  // =========================================================================
  function init() {
    injectStyles();
    buildToggle();
    buildRail();
    buildLeftControl();
    buildFocusOverlay();
    // restore persisted state
    setWide(isWide());
    setLeftCollapsed(isLeftCollapsed());
    const open = isOpen();
    elRail.classList.toggle("open", open);
    elToggle.classList.toggle("on", open);
    elTab.classList.toggle("show", !open);
    if (open) { refresh(); start(); }
    // pause polling when tab hidden
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) stop();
      else if (isOpen()) { refresh(); start(); }
    });
  }
  if (document.readyState === "loading")
    document.addEventListener("DOMContentLoaded", init);
  else init();
})();
