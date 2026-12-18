"use strict";
const el = (id) => document.getElementById(id);
const esc = (v) =>
  String(v ?? "—").replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
const date = (v) => (v ? new Date(v).toLocaleString() : "No timestamp");
const usd = (n) =>
  typeof n === "number"
    ? n.toLocaleString("en-US", { style: "currency", currency: "USD" })
    : "Unknown";
const entries = Object.entries;
const item = (s) => '<div class="item">' + s + "</div>";
const panel = (label, s) =>
  '<div class="panel"><div class="label">' + label + "</div>" + s + "</div>";
const evidence = (url) =>
  typeof url === "string" && /^https:\/\/[^\s]+$/.test(url)
    ? '<a target="_blank" rel="noopener noreferrer" href="' +
      esc(url) +
      '">Evidence →</a>'
    : "";
const rows = (xs, fn, empty) =>
  xs?.length ? xs.map((x) => item(fn(x))).join("") : "<p>" + empty + "</p>";
let org = location.hash === "#TAROSYN" ? "TAROSYN" : "CALITOY",
  data,
  selected,
  generation = 0;
async function api(path, opts) {
  const r = await fetch("/api/" + path, { cache: "no-store", ...opts });
  if (!r.ok)
    throw Error(r.status === 401 ? "Sign in again" : "Feed unavailable");
  return r.json();
}
function health(a) {
  return (
    '<span class="' +
    a.color +
    '"><span class="meter" style="--pct:' +
    (a.color === "red" ? 100 : (a.percent ?? 0)) +
    '%"></span>' +
    (a.percent == null ? "—" : a.percent.toFixed(1) + "%") +
    " · " +
    {
      red: "Blocked",
      orange: "Other work active",
      blue: "Update duties",
      green: "Working",
      yellow: "Below 80%",
      pending: "Check assignments",
      unknown: "Unverified",
    }[a.color] +
    "</span>"
  );
}
function task(t) {
  return (
    "<b>" +
    esc(t.title || t.item_id) +
    "</b><p>" +
    esc(t.owner || t.chief) +
    " · " +
    esc(t.profile || "Profile unknown") +
    " · " +
    esc(t.status) +
    "</p>" +
    (t.blocker ? '<div class="red">' + esc(t.blocker) + "</div>" : "") +
    "Next · " +
    esc(t.next || t.next_action || "Update needed") +
    " " +
    evidence(t.evidence) +
    "<br><small>" +
    date(t.asof) +
    "</small>"
  );
}
function tower([role, c]) {
  return (
    '<div class="panel"><button class="chief" data-chief="' +
    role +
    '"><div class="row"><strong>' +
    role +
    "</strong> →</div>" +
    health(c) +
    "<p>" +
    esc(c.focus || "Focus unreported") +
    "</p><small>" +
    c.tasks.length +
    " reported tasks · Terminal</small></button>" +
    entries(c.departments)
      .map(
        ([name, d]) =>
          '<button class="dept" data-chief="' +
          role +
          '" data-dept="' +
          name +
          '">' +
          name +
          " → " +
          (d.hot ? '<b class="warning">Hot · hiring review</b>' : "") +
          "<br><small>" +
          (d.engagement == null
            ? "Coverage missing"
            : d.engagement + "% engaged") +
          "</small>" +
          (d.engagement == null
            ? ""
            : '<progress value="' + d.engagement + '" max="100"></progress>') +
          "</button>",
      )
      .join("") +
    "</div>"
  );
}
function render() {
  const v = data.teams[org],
    other = org === "CALITOY" ? "TAROSYN" : "CALITOY";
  document.body.style.setProperty(
    "--a",
    org === "CALITOY" ? "#78ead1" : "#cfadff",
  );
  const sibling = data.teams[other];
  const cross =
    org === "CALITOY"
      ? '<div class="row"><small>TAROSYN · ' +
        (sibling?.fresh ? "Recent" : "Unverified or stale") +
        " · " +
        (sibling?.tasks.length ?? "—") +
        " reported tasks · " +
        (sibling?.tasks.filter((t) => t.blocker).length ?? "—") +
        " task flags</small></div>"
      : "";
  const banner =
    '<div class="hero"><div class="label">' +
    (org === "CALITOY" ? "Parent company" : "Child company") +
    ' / Core64</div><div class="row"><h1>' +
    org +
    '</h1><div class="lane"></div><button id="branch" data-org="' +
    other +
    '">' +
    other +
    ' →</button></div><div class="row"><b>SOUL · Joseph Calitoy</b><small>Tarosyn reports to Calitoy · separate team memory</small></div>' +
    cross +
    "</div>";
  if (!v) {
    el("scene").innerHTML =
      banner + "<p>Invalid company feed. Check the snapshot.</p>";
    return;
  }
  let attention = [],
    audits = [];
  if (!v.fresh)
    attention.push("Restore team telemetry before relying on current work.");
  for (const [role, c] of entries(v.chiefs)) {
    if (c.blocked || c.duty)
      attention.push(role + " · " + (c.blocked || "Duty update required"));
    for (const [name, d] of entries(c.departments)) {
      for (const a of d.agents)
        if (a.blocked || a.duty)
          attention.push(
            name +
              " / " +
              (a.profile || "Unassigned") +
              " · " +
              (a.blocked || "Duty update required"),
          );
      if (d.hot) attention.push(name + " · review hiring demand");
      audits.push({ name, ...d });
    }
  }
  if (!v.tasks.length)
    attention.push("Check assignment ownership and queue pickup.");
  if (!v.billing) attention.push("Confirm billing status.");
  if (!v.operations)
    attention.push("Check operating status and bridge heartbeat.");
  const ordered = [...v.tasks].sort(
    (a, b) => Number(!!b.blocker) - Number(!!a.blocker),
  );
  const metrics = [
    "Revenue",
    "Operations",
    "New business",
    "Outreach",
    "Leads generated",
    "Contacted",
    "Called",
    "Sold",
  ]
    .map((k) => [k, v.metrics[k]])
    .map(
      ([k, m]) =>
        "<tr><td>" +
        esc(k) +
        "</td><td>" +
        esc(m.quantity) +
        "</td><td>" +
        esc(m.jev) +
        "</td></tr>",
    )
    .join("");
  el("scene").innerHTML =
    banner +
    '<div class="grid three">' +
    panel(
      "Team snapshot",
      '<b class="' +
        (v.fresh ? "green" : "warning") +
        '">' +
        (v.fresh ? "Recent" : v.ts ? "Stale" : "No feed") +
        "</b><p>" +
        date(v.ts) +
        "</p>",
    ) +
    panel("Operations · last reported", esc(v.operations || "Unverified")) +
    panel("Billing · last reported", esc(v.billing || "Unverified")) +
    "</div>" +
    '<div class="grid two"><section><div class="label">01 / Work & next actions</div><div class="scroll">' +
    rows(
      ordered,
      task,
      "No attributed tasks. Check the portfolio report below.",
    ) +
    '</div></section><section><div class="label">02 / Needs attention</div><div class="scroll">' +
    rows(attention, esc, "No flags in received records.") +
    "</div></section></div>" +
    '<h2>Chiefs & departments</h2><p>Open a chief for recent conversations or a department for worker profiles.</p><div class="grid">' +
    ["STAMP", "COO", "MUSE", "SOUL", "CALQ"]
      .map((k) => tower([k, v.chiefs[k]]))
      .join("") +
    "</div>" +
    "<details><summary>Health, engagement and hiring rules</summary><p>Green ≥80% · Yellow 50–79.9% · Blue below 50% requires a duty update. Red means blocked with no other assignment. Orange means blocked with other work in progress. Hours count once. Engagement measures the share with recorded work or an active alternate task. Hiring review requires reported demand and a complete roster entirely yellow or blue. No automatic hiring.</p></details>" +
    '<div class="grid two"><section><div class="label">03 / Results · 24 hours</div><table><thead><tr><th>Measure</th><th>Quantity</th><th>JEV</th></tr></thead><tbody>' +
    metrics +
    '</tbody></table><p>— means unreported</p></section><section><div class="label">04 / Research desk</div><p>Request a brief from any chief’s terminal.</p><div class="scroll">' +
    rows(
      v.research,
      (x) => esc(x.chief) + " · " + esc(x.summary) + " " + evidence(x.url),
      "No briefs received.",
    ) +
    rows(
      [...v.requests].reverse(),
      (x) => esc(x.kind) + " · " + esc(x.body),
      "No local requests.",
    ) +
    "</div></section></div>" +
    "<details><summary>SOUL / Department audits & engagement</summary>" +
    audits
      .sort((a, b) => (b.engagement ?? -1) - (a.engagement ?? -1))
      .map((d) =>
        item(
          esc(d.name) +
            " · " +
            (d.engagement ?? "—") +
            "% · " +
            esc(d.audit.status || "No review") +
            " " +
            evidence(d.audit.url),
        ),
      )
      .join("") +
    '<h3>Automated evidence checks</h3><div class="scroll">' +
    rows(
      [...v.audits].reverse(),
      (x) => date(x.stamp * 1000) + " · " + esc(x.body),
      "No coverage checks received.",
    ) +
    "</div></details>";
  el("report").innerHTML =
    "<p>" +
    date(data.ts) +
    " · Cycle " +
    esc(data.cycle) +
    "</p>" +
    esc(data.summary) +
    rows(data.assignments, task, "No detailed assignments reported.") +
    rows(
      data.blockers,
      (x) => esc(x.desc || x.item_id || x),
      "No blocker detail reported.",
    );
}
function profile(role, dept) {
  const c = data.teams[org].chiefs[role],
    d = c.departments[dept];
  selected = org + "/" + role;
  el("title").textContent = org + " / " + role + (dept ? " / " + dept : "");
  el("body").innerHTML =
    "<p>" +
    esc(c.identity) +
    " · " +
    health(c) +
    "</p>" +
    (d
      ? rows(
          d.agents,
          (a) =>
            "<b>" +
            esc(a.profile) +
            "</b> · " +
            health(a) +
            "<p>" +
            esc(a.task) +
            " " +
            esc(a.blocked || "") +
            "</p>",
          "No assigned worker profiles.",
        ) + evidence(d.audit.url)
      : rows(c.tasks, task, "No attributed work received.")) +
    "<p>" +
    (c.connected
      ? "Chief route configured"
      : "Chief route unavailable · messages saved locally") +
    "</p>";
  el("message").value = "";
  el("kind").value = "chat";
  el("drawer").showModal();
  memory();
}
async function memory(opts) {
  const key = selected,
    id = ++generation;
  el("memory").textContent = opts ? "Sending…" : "Loading history…";
  el("send").querySelector("button").disabled = true;
  try {
    const r = await api("workforce/" + key, opts);
    if (id !== generation) return;
    el("memory").innerHTML = rows(
      r.messages,
      (x) =>
        "<small>" +
        date(x.stamp * 1000) +
        " / " +
        esc(x.kind) +
        "</small><br>" +
        esc(x.body),
      "No messages yet.",
    );
    el("memory").scrollTop = el("memory").scrollHeight;
    if (opts) el("message").value = "";
  } catch (e) {
    if (id === generation)
      el("memory").textContent =
        "Request unconfirmed. Reopen to check history.";
  } finally {
    if (id === generation) el("send").querySelector("button").disabled = false;
  }
}
el("send").onsubmit = (e) => {
  e.preventDefault();
  memory({
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Monitor": "owner" },
    body: JSON.stringify({
      message: el("message").value,
      kind: el("kind").value,
    }),
  });
};
el("close").onclick = () => el("drawer").close();
el("scene").onclick = (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.org) {
    org = b.dataset.org;
    history.replaceState(null, "", "#" + org);
    render();
    window.scrollTo(0, 0);
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches)
      el("scene").animate(
        [
          { transform: "translateZ(-450px) translateX(25%)", opacity: 0.3 },
          { transform: "translateZ(12px)", opacity: 1 },
          { transform: "none" },
        ],
        450,
      );
  } else if (b.dataset.chief) profile(b.dataset.chief, b.dataset.dept);
};
async function refresh() {
  try {
    data = await api("workforce");
    const open = [...el("scene").querySelectorAll("details")].map(
      (d) => d.open,
    );
    render();
    el("scene")
      .querySelectorAll("details")
      .forEach((d, i) => (d.open = !!open[i]));
    el("notice").textContent =
      "Monitor checked " +
      new Date().toLocaleTimeString() +
      " · Portfolio cycle " +
      (data.cycle ?? "unknown") +
      " · " +
      date(data.ts) +
      (data.summary ? " · " + data.summary : "");
  } catch (e) {
    el("notice").textContent =
      "Refresh failed. Any visible records may be stale. " + e.message;
  }
}
async function portfolio() {
  await Promise.all(
    ["costs", "servers"].map(async (key) => {
      const box = el(key === "costs" ? "billing" : "systems");
      try {
        const r = await api(key);
        box.innerHTML =
          key === "costs"
            ? '<div class="label">Portfolio spend · ' +
              (r.spend_is_actual ? "Actual MTD" : "Estimate") +
              "</div><h2>" +
              usd(r.spend_for_budget_usd) +
              "</h2><p>Monthly budget " +
              usd(r.monthly_budget_usd) +
              " · " +
              esc(r.spend_source) +
              "</p>"
            : '<div class="label">Infrastructure · portfolio</div>' +
              rows(
                r.servers,
                (x) =>
                  esc(x.name) +
                  " · " +
                  esc(x.status) +
                  " · " +
                  esc(x.metrics_source) +
                  "<p>" +
                  esc(x.last_seen) +
                  "</p>",
                "No servers reported.",
              );
      } catch (e) {
        box.textContent = key + " unavailable";
      }
    }),
  );
}
el("refresh").onclick = () => {
  refresh();
  portfolio();
};
refresh();
portfolio();
setInterval(() => {
  if (!document.hidden && !el("drawer").open) refresh();
}, 60000);
setInterval(() => {
  if (!document.hidden) portfolio();
}, 300000);
