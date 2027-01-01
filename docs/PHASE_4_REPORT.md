# OP.see: Phase 4 Report

Date: 2026-12-31. Status: **built and tested in a real n8n 2.49.9, and set up from Docker Compose.** The bot works, but no message has gone from n8n to Telegram yet.

## What exists

Eight workflows, generated from one script and stored without credentials: the six planned ones, one that receives and checks events, and one that sends. `make messages` sets up an empty n8n from Git.

## Results

A disposable n8n was set up only from Git. Telegram and OP.see's API were replaced by small recorders.

| Check | Result |
|---|---|
| All tests, with the new import | 16 of 16 |
| Each of the 9 event types becomes one correct message, and OP.see gets a receipt | Pass |
| Wrong key, changed body, changed time, older than 5 minutes, not JSON | Refused, no message |
| Repeated event, also after a restart of n8n | Sent once. Limit: n8n saves what it has sent just after its answer, so a repeat within the same moment is sent twice. OP.see waits at least ten seconds before it repeats |
| Broken channel | n8n reports an error, OP.see tries again, the message arrives once |
| Text from outside (`<b>`, `&`) | Shown as text, not as formatting |
| Reminders | Name only requests older than an hour |
| AC-7: the n8n token tries to approve | `403`, and an audit entry |
| A 10-minute pause of n8n | OP.see keeps trying for more than 10 minutes (calculated and tested, not waited for) |

## The import from Docker Compose

The first import script needed Python, which the n8n image does not have. It is now a Node program that runs as a one-time Compose service, without network and without privileges.

| Check | Where | Result |
|---|---|---|
| The pinned n8n image has Node 26 and no Python, runs as user 1000, and imports and publishes a workflow without network and with 768 MB | GitHub Actions, the real image | Pass |
| The real Compose services: import, second import, start | Here, with n8n 2.49.9 from npm in place of the image | Pass |
| A missing value | Here | Stops and names the file |
| Event with a wrong key; event with the right key | Here | `401`; reaches the Telegram step and stops there, because Telegram cannot be reached |
| The bot's token in n8n's data | Here | Encrypted; not found as text |

The only link not run in one piece is the real image together with our own workflows, because they are not published yet.

## Fixes: 8

Node 24 needed; workflows must be published after the ones they call; reminders needed a manual start; two test corrections; the import without Python; n8n did not start where Docker has no IPv6; a renewed token could not reuse its name.

## For the owner to know

- **Telegram** was chosen by the owner. It is free and works on a phone. The owner's bot delivered a direct test message on 2026-12-31. Sending through n8n is still open: the laptop did not have the memory for both. Another channel changes one workflow.
- The comparison of signatures runs in n8n's JavaScript, so equal timing cannot be promised. n8n listens on this computer only.
- n8n is asked not to send usage data. During the test it still tried to reach `api.n8n.io`.
