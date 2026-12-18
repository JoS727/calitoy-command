# Owner operations monitor

The existing owner gate protects /monitor and /api/workforce. The original graph, blocker actions and tools remain at /monitor?view=network. Keep this surface owner-only. A Tarosyn employee login must never receive the portfolio response. A switch of company on this screen changes focus within an owner session. It is not a tenant login.

## Data and routing

Existing report_feed, costs and servers remain portfolio sources. Unattributed assignments stay in the portfolio report. The latest report may be a summary only. A profile directory, assignment, report or heartbeat proves no processing duration. Verify the server clock and source timestamps.

The trusted collector should atomically replace CALITOY.json and TAROSYN.json in WORKFORCE_DIR (default ~/shared/comms/workforce). Restrict this directory to the service user. Keep the SQLite conversation store there on persistent local disk, outside the web root and Git. Use separate scoped collectors. Feed only authorized team data and scrub secrets upstream. Example schema with synthetic values follows.

```json
{
  "team":"TAROSYN",
  "ts":"2026-12-17T12:00:00Z",
  "operations":"Bridge pending",
  "billing":"Invoice status pending",
  "chiefs":{"CALQ":{"focus":"Review build","complete24h":true,"intervals":[]}},
  "tasks":[{"team":"TAROSYN","chief":"CALQ","owner":"reviewer","profile":"reviewer","title":"Check build","status":"blocked","blocker":"Missing receipt","next":"Verify signing","evidence":"https://example.org/receipt"}],
  "departments":{"Engineering":{"rosterComplete":true,"demand":true,
    "agents":[{"profile":"reviewer","task":"Check build","complete24h":true,
    "intervals":[["2026-12-17T08:00:00Z","2026-12-17T10:00:00Z"]],
    "blocked":"Missing receipt","otherAssigned":false,"otherWorking":false}],
    "audit":{"status":"Review due","url":"https://example.org/audit"}}},
  "metrics":{"Sold":{"quantity":0,"jev":null}},
  "research":[{"chief":"CALQ","summary":"Check receipt format","url":"https://example.org/brief"}]
}
```

Use the exact department and metric keys in workforce.py. Supply a complete rolling day of timezone-aware intervals per individual, including verified partial work up to the snapshot. Never project open spans. Snapshots older than 90 minutes suppress health and hiring. Blocked with other work assigned but idle requires clarification. Hiring flags are advisory only. JEV comes directly from the source per metric. Do not substitute the legacy aggregate score.

For each role configure CORE_<TEAM>_<ROLE>_URL and matching _TOKEN in the service environment using an approved internal HTTPS bridge. Use the same Joseph SOUL principal with separate scoped routes and credentials. The gateway must enforce team, read-only chat or research request permissions, budgets and receipt validation. The POST contains team, chief, requester, kind, message, scoped profile, history and research. Return team, chief and reply. Research goes to the company CALQ research desk with the requesting chief identified. No automatic retry or Abacus fallback. Configure credentials only after proving isolation. Without a route, the terminal saves locally and shows delivery unconfirmed.

## Rollout checks

1. Run python -m unittest test_workforce with Python 3.11+ and the app dependencies. Verify existing owner Access and session protection including direct-origin restrictions. Review compatibility with queue PR #25 and any host-only area_detail module.
2. Stage the application and persistent directory. Set EnvironmentFile=-/etc/calitoy/workforce.env in a systemd service override. Keep secrets out of Git. Install the two deploy/workforce-audit units and enable the timer after staging. It checks evidence coverage daily at 06:00 Pacific. SOUL decisions and audit links require real signed-off source records.
3. Verify one independently leased task, separate QA receipt and matching profile per company. Verify a deliberately unavailable feed, isolation of both SOUL histories, actual invoice status, JEV, research and all ten routing contexts. Check the legacy graph and controls. Compare rolling OVH claim share to the Core ledger separately.
4. Deploy through the existing command service only after live wiring is verified. Revert to the prior application revision to roll back and retain the private database. Do not treat the monitor as proof that workers are deployed.
