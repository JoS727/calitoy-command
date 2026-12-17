# Calitoy Command Center — `7.calitoy.com`

A single, text-based, mobile-first web app that lets the owner (**Joss Calitoy**) send
one prompt/question and fan it out to every part of the Calitoy team at once, while
automatically keeping a **running board** of everything in flight so *nothing is ever lost*.

> "This is supposed to run together as a single team." — the command center is the one
> place that ties the SuperComputer, the OVH VPS (core8), GitHub, the OVH team, CALQ and
> the Mac together.

**Live (native):** https://7calitoy.abacusai.cloud
**Production domain:** https://7.calitoy.com (behind Cloudflare Access — see setup below)

---

## What it does

- **Owner-only.** Two gates, either one grants access:
  1. **Cloudflare Access** — in production the owner is signed in automatically. The app
     trusts the `Cf-Access-Authenticated-User-Email` header and checks it equals
     `OWNER_EMAIL`.
  2. **Access code** — a fallback sign-in for direct native-URL access. The code is stored
     in the Abacus secret store (service `calitoy command`, key `owner_access_code`) and is
     never written to any file or committed to git. The session is an HMAC-signed cookie
     valid for 30 days.
- **One prompt → many targets.** Pick any of the six targets, type a prompt, hit **Send & log**.
- **Auto-updating running board.** Every command is appended to an immutable JSONL ledger
  (`board/ledger.jsonl`), rendered to `board/RUNNING_BOARD.md`, and committed to GitHub so
  the whole team sees the current state.

## The six targets

| Target | Key | How it is reached | Status today |
|---|---|---|---|
| SuperComputer (this agent) | `supercomputer` | Queued to `/home/ubuntu/comms/command_inbox.jsonl` | **Live** |
| core8 (OVH VPS) | `core8` | SSH append to the remote inbox | **Blocked** — SSH key must be authorized on core8 |
| GitHub | `github` | Opens an issue via PAT | **Live** |
| OVH team | `ovh_team` | Email / webhook | **Inert** — set `OVH_TEAM_EMAIL` or `OVH_TEAM_WEBHOOK` |
| CALQ | `calq` | Webhook | **Inert** — set `CALQ_WEBHOOK` (endpoint TBD) |
| This Mac | `mac` | Webhook / relay | **Inert** — set `MAC_WEBHOOK`, or use the AbacusAI desktop app |

`ok` = delivered · `queued` = written to an inbox for pickup · `inert` = channel not yet
configured (no-op, logged) · `error` = attempted and failed (reason logged).

## Configure the inert channels

Edit `config.env` and fill in whichever endpoints exist, then restart:

```bash
OVH_TEAM_EMAIL=team@your-ovh-domain       # or OVH_TEAM_WEBHOOK=https://...
CALQ_WEBHOOK=https://calq-endpoint/intake  # once CALQ exposes an intake URL
MAC_WEBHOOK=https://...                     # a relay the Mac polls, or use the desktop app
sudo systemctl restart calitoy-command
```

No code changes are needed — an endpoint that is present flips the target from `inert` to live.

## Deploy / redeploy

```bash
bash /home/ubuntu/calitoy-command/deploy/install.sh
```

Idempotent: builds the venv if missing, (re)links the systemd service and the two nginx
vhosts, enables the service, reloads nginx. Safe to re-run after an image update (which
wipes `/etc` symlinks and `/opt` packages).

## Cloudflare Access — production front door for `7.calitoy.com`

`7.calitoy.com` is a subdomain of the owned `calitoy.com`. To put it live behind Cloudflare
Access so only the owner can reach it:

1. **Point the subdomain here.** In the Abacus platform → Manage Domains, add `7.calitoy.com`
   with Destination = **Your SuperComputer**. (The `7.calitoy.com.conf` vhost is already in
   place and matches on that host.)
2. **Create an Access application** in Cloudflare Zero Trust → Access → Applications →
   *Self-hosted*, Application domain = `7.calitoy.com`.
3. **Add a policy** — Action *Allow*, Include → *Emails* → `7os2ep7@gmail.com` (the owner).
   Everyone else is blocked at Cloudflare before the request ever reaches the app.
4. **Verify** the identity header. Cloudflare forwards the signed-in email as
   `Cf-Access-Authenticated-User-Email`; the app already checks it equals `OWNER_EMAIL`, so
   the owner is signed in automatically and the access-code screen is only ever the direct
   fallback.

## Files

- `app.py` — Flask app, auth gates, routes (`/`, `/login`, `/logout`, `/api/send`, `/api/board`, `/health`).
- `adapters.py` — dispatch to the six targets.
- `board.py` — append-only ledger, markdown render, GitHub commit.
- `github_prs.py` — Monitor GitHub PR desk: review-only Copilot requests, check/review gates, and founder-confirmed squash merge.
- `config.env` — all configuration (no secrets; the access code lives in the secret store).
- `templates/` — mobile-first dark UI (`login.html`, `index.html`).
- `deploy/` — systemd unit, nginx vhosts, idempotent `install.sh`.


## GitHub PR desk

The Monitor's **GitHub PRs** panel reads open pull requests from the comma-separated
`GITHUB_PR_REPOS` setting (defaults to `GITHUB_BOARD_REPO`). It requests GitHub Copilot
Code Review once per head commit and again when a new commit is pushed. The dedicated
Copilot code-review API is used; Copilot is not assigned as a coding agent.

`.github/workflows/copilot-review.yml` also requests a review on PR open/reopen, each
new push, and when a draft becomes ready. It uses the workflow's `GITHUB_TOKEN` with
`pull-requests: write`.

Merging remains founder-controlled from the Monitor. The server re-fetches the PR,
requires the same head SHA, completed Copilot review, clean mergeability, and passing
GitHub check runs/commit statuses, then uses squash merge. GitHub branch protections
remain authoritative and can still reject a merge.
