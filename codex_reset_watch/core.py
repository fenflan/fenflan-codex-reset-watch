"""Poll codex-resets.com public API; detect reset events.

Differentiation vs existing monitors (Telegram-only PyPI codex-reset-watch,
quota HUDs): quota merge/migration announcements count as events even when
the reset counter does not move, and alerts go out as generic webhook JSON
or an .ics calendar file. Zero dependencies, public read-only API only.
Data: codex-resets.com (https://codex-resets.com/), not affiliated with OpenAI.
"""
import json, re, urllib.request
from datetime import datetime, timezone

STATUS_URL = "https://codex-resets.com/api/v1/status"
UA = "fenflan-codex-reset-watch/0.1 (+https://github.com/fenflan/codex-reset-watch)"
MERGE_RE = re.compile(r"(merge|merged|migration|migrate|shared (quota|limit|pool)|banked|合并|迁移)", re.I)

def fetch_status(url=STATUS_URL, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)

def classify(status):
    """status payload -> list of events [{kind, id, at, text, url}]."""
    data = status.get("data", {})
    events = []
    lr = data.get("latest_reset")
    if lr:
        kind = "quota_merge" if MERGE_RE.search(lr.get("text", "")) else "reset_landed"
        events.append({"kind": kind, "id": lr.get("id"), "at": lr.get("announced_at"),
                       "text": lr.get("text", ""), "url": (lr.get("source") or {}).get("url")})
    for key, kind in (("scheduled_reset", "reset_scheduled"), ("active_watch", "reset_watch")):
        v = data.get(key)
        if v:
            events.append({"kind": kind, "id": v.get("id") or v.get("announced_at"),
                           "at": v.get("announced_at") or v.get("expected_at"),
                           "text": v.get("text", ""), "url": (v.get("source") or {}).get("url")})
    return events

def diff_events(events, seen_ids):
    return [e for e in events if e["id"] not in seen_ids]

def to_ics(event):
    dt = (event.get("at") or "").replace("-", "").replace(":", "").split(".")[0]
    if not dt.endswith("Z"):
        dt += "Z"
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//fenflan//codex-reset-watch//EN\r\n"
            "BEGIN:VEVENT\r\n"
            f"UID:{event['id']}@codex-reset-watch\r\nDTSTAMP:{dt}\r\nDTSTART:{dt}\r\n"
            f"SUMMARY:Codex {event['kind']}\r\nDESCRIPTION:{event['text'][:200]}\r\n"
            f"URL:{event.get('url') or ''}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")

def post_webhook(url, event, timeout=15):
    body = json.dumps({"source": "codex-resets.com", "event": event}).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"User-Agent": UA, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status
