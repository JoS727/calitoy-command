# Calitoy — Running Board

_The live ledger of everything routed through the command center, newest first. Append-only — nothing is ever lost._

_Last update: 2026-12-05T20:26:23Z · 2 entries_

## 2026-12-05T20:26:23Z — Command center online

> Command center is live and routing. Running board synced to GitHub.

| Target | Status | Detail |
|---|---|---|
| supercomputer | queued | written to agent inbox (command_inbox.jsonl) |
| github | ok | issue #1: https://github.com/JoS727/calitoy-command/issues/1 |

## 2026-12-05T20:26:07Z — Command center online

> Smoke test: confirm the command center routes and logs. Building the Calitoy single-team command center.

| Target | Status | Detail |
|---|---|---|
| supercomputer | queued | written to agent inbox (command_inbox.jsonl) |
| core8 | error | core8 SSH key not authorized yet — authorize ~/.ssh/core8.pub on core8 |
| github | error | HTTP Error 404: Not Found |
| ovh_team | inert | OVH channel not configured (set OVH_TEAM_EMAIL or OVH_TEAM_WEBHOOK) |
| calq | inert | CALQ channel not configured (set CALQ_WEBHOOK) |
| mac | inert | Mac not reachable from the cloud VM — set MAC_WEBHOOK (relay on the Mac / desktop app) to activate |
