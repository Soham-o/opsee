# OP.see: Phase 4 Report

Date: 2026-12-31. Status: **built and tested in a real n8n 2.49.9.** No message has gone to a real channel.

## What exists

Eight workflows, generated from one script and stored without credentials: the six planned ones, one that receives and checks events, and one that sends. `automation/n8n/setup.py` sets up an empty n8n from Git.

## Results

A disposable n8n was set up only from Git. Telegram and OP.see's API were replaced by small recorders.

| Check | Result |
|---|---|
| All tests | 16 of 16 |
| Each of the 9 event types becomes one correct message, and OP.see gets a receipt | Pass |
| Wrong key, changed body, changed time, older than 5 minutes, not JSON | Refused, no message |
| Repeated event, also after a restart of n8n | Sent once |
| Broken channel | n8n reports an error, OP.see tries again, the message arrives once |
| Text from outside (`<b>`, `&`) | Shown as text, not as formatting |
| Reminders | Name only requests older than an hour |
| AC-7: the n8n token tries to approve | `403`, and an audit entry |
| A 10-minute pause of n8n | OP.see keeps trying for more than 10 minutes (calculated and tested, not waited for) |

## Fixes: 5

Node 24 needed; workflows must be published after the ones they call; reminders needed a manual start; two test corrections.

## For the owner to know

- **Telegram is a proposal.** It is free and works on a phone. The owner decides and creates the bot. Another channel changes one workflow.
- The comparison of signatures runs in n8n's JavaScript, so equal timing cannot be promised. n8n listens on this computer only.
- n8n is asked not to send usage data. During the test it still tried to reach `api.n8n.io`.
