This is a Blood package (`package.blood` + `.blood` files).
Run `blood guide` for syntax/laws, `blood guide std` for typed stdlib signatures, and `blood guide list` for all topics.
Run `blood check` and `blood test` after edits (both auto-sync disk).

For the direct-connect milestone, read [NAT_TRAVERSAL.md](NAT_TRAVERSAL.md) first.
Start at the first incomplete step and check the handoff log and current PRs.
Keep repository text in English and the desktop UI in Polish. Record the next
action and actual test results before handing off. Never use a relay to pass
a direct-only test or contact an external STUN service during ordinary CI.

## Continuity across sessions

Start each task by reading ROADMAP.md, the active milestone and the current
main revision. Before implementation write or update a short English plan
in the repo. Include ordered tasks, scope, affected files and acceptance tests.
At each handoff record what shipped, actual commands and results, skipped or
failed checks, remaining decisions and one exact next action for another
developer or model. Link evidence to the tested revision. Never publish
secrets, personal profiles or raw invitations. For browser work read
WEB_SECURITY.md and web/PROTOCOL.md before changing the guest boundary.

## Security rules

These rules bind every person and model working here. Read THREAT_MODEL.md
and SECURITY_ROADMAP.md before changing code. Security comes before the
migration to Blood and before new features.

- Never write your own cryptography, TLS or WebRTC. Use maintained libraries.
- Never add a plaintext or unauthenticated fallback. Fail closed with a message.
- Read the identity key only through keystore.py. Never log, print, export or
  pass a key, password, QR code or invitation on a command line.
- Treat every byte from the network and from a paired device as hostile. Bound
  length, count, time and disk use before allocating or storing.
- Access is denied by default. A new operation needs an explicit permission.
- Do not open ports, add telemetry or contact a new server without consent.
- Pin new dependencies and actions. Explain why each one is needed.
- A change at a trust boundary needs a test in which the attack fails. Update
  THREAT_MODEL.md in the same change. A module without such tests is not done.
- Tests use disposable profiles and never the real key store by default.

## Local-first synchronization

Read source and run checks in the local checkout. Start with `git status -sb`
and a remote main SHA check. Prefer normal authenticated Git fetch and
fast-forward when available. Never disable TLS verification. If the GitHub
connector is needed, local and remote commits may differ in metadata.
Use `git config --local --get-regexp '^peerweft\\.'` for the last verified
remoteHead, localHead and syncedTree if present. Compare the local base tree
and check for uncommitted changes. When the remote has advanced, compare
against remoteHead and fetch only changed blobs at the new SHA. Verify blob
IDs, modes, renames and deletions. Preserve local work and reconcile conflicts
before publishing. Keep generated binaries byte-exact.

Publish only the intended diff on top of the verified remote base. Require
the resulting tree ID to equal the tested local tree. Update main without
force and with the expected old SHA. On a race, resync and rerun affected
checks. Verify the new remote SHA before updating the local checkpoint.
Never put the checkpoint or credentials in a tracked file. Inspect CI by
revision and read only failing steps unless more evidence is needed.
