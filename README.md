# codex-reset-watch

Watch Codex usage-limit reset announcements and get alerted — including the
quiet ones. When OpenAI merged Chat and Codex quotas (Dec 2026), accounts
refilled without the official reset counter moving, and counter-only
monitors missed it. This tool treats **quota merge / migration / banked-reset
announcements as first-class events**.

Data: [codex-resets.com](https://codex-resets.com/) public read-only API
(`/api/v1/status`). Not affiliated with OpenAI or codex-resets.com.
Zero dependencies, Python ≥3.9.

## Usage

```bash
pip install fenflan-codex-reset-watch
codex-reset-watch                      # one check, JSON out
codex-reset-watch --interval 21600     # poll every 6h (be polite: ≥15min)
codex-reset-watch --webhook https://example.com/hook   # POST new events
codex-reset-watch --ics reset.ics      # calendar file for new events
```

Events: `reset_landed`, `reset_scheduled`, `reset_watch` (forecast),
`quota_merge`. State (seen event ids) lives in `~/.codex-reset-watch.json`
(written atomically; a corrupt file is ignored and repaired on next save);
only new events trigger webhook/ICS. Webhook delivery retries transient
failures (network errors, HTTP 429/5xx) with backoff; an event whose
delivery still fails is not marked seen and is retried on the next poll,
so alerts are neither lost nor duplicated. Delivery is tracked per
channel: if the ICS write fails but the webhook succeeds (or vice versa),
only the failed channel is retried — the successful one is not re-sent.
One-shot exit codes: `0` ok,
`1` fetch/API failure (including a structurally unexpected payload, which
leaves state untouched), `3` delivery or state-save failure. In `--interval`
mode transient failures are logged and polling continues.

## Why not the existing tools?

- PyPI `codex-reset-watch` (unrelated project): Telegram notifications only.
- Quota HUDs/trackers: show your own usage; reset news is a side panel.
- This: headless, scriptable JSON + generic webhook + ICS, merge-aware.

MIT licensed.
