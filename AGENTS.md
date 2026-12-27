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
