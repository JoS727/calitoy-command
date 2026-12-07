# OVH / core8 Corporate Workforce — Blocker & Smallest Next Step

_Generated 2026-12-06 (live-checked). Non-destructive report. No production services, secrets, keys, or Mac data touched._

## Verdict
OVH `core8` (40.160.137.11) is **provisioned and network-reachable, but THIS SuperComputer VM cannot authenticate to it.** Corporate-workforce setup on OVH therefore **cannot proceed until the owner authorizes this VM's key.**

## Exact blocker (evidence)
- TCP `40.160.137.11:22` — OPEN.
- Auth probe: `ssh -i ~/.ssh/core8 -o BatchMode=yes root@40.160.137.11` → `Permission denied (publickey,password)`.
- This VM holds key **`abacus-pod@core8`** — `SHA256:qOAodgZcxwsPIbrAVcgYqfizkUFx2dpdzBqa6QdGbm0`.
- The VPS's authorized key is **`josephcalitoy@core8` / `calitoy_vps_key`** — `SHA256:TjQIh27N0rtkIBkZK6C9UFkKWX6u+ro3/8EXWokgMOw`. **Different key.**
- `calitoy_vps_key` is **absent system-wide** on this VM (searched `/`).
- VPS password auth is disabled (sshd config). No Tailscale path either: core8 is **not** a Tailscale peer of this VM.

## Smallest next step (owner action — pick ONE)

### Option A — authorize this VM's key (recommended; no private-key movement)
From any machine that already has the working `calitoy_vps_key` (e.g. the Mac), run:
```
ssh -i /path/to/calitoy_vps_key root@40.160.137.11 \
  "install -d -m700 ~/.ssh && \
   echo 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIN4h3YQfE/DBh8Hg4VNmqt5D0eRfFqU6iEl6Sh+tox6A abacus-pod@core8' \
   >> ~/.ssh/authorized_keys"
```
Then reply "core8 authorized" and I will verify from here and proceed with safe workforce bootstrap.

### Option B — put the working key on this VM
Transfer the `calitoy_vps_key` **private** key securely (use the secret-config form, not chat), save as `~/.ssh/calitoy_vps_key` (`chmod 600`), and I'll point `CORE8_KEY` at it. Option A is cleaner.

## What is ready to run once unblocked (staged, nothing executed on OVH)
- Per-company CORE bootstrap: separate Calitoy and Tarosyn CORE environments, each with its own CALQ / COO / MUSE / Hermes workforce.
- STAMP registered as a Calitoy-owned product/client of shared economical CORE (not a subsidiary).
- Tarosyn one-year asymmetric shared-learning boundary (Calitoy may learn from authorized Tarosyn activity; Tarosyn cannot see Calitoy) — enforced as a one-way export, no reverse path.
- Memory/identity preserved via the existing CALQ registry + ExtendedAgentMemory pointer; nothing migrated off the Mac.
