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

def _ics_escape(text):
    """RFC 5545 §3.3.11 TEXT escaping (announcement text routinely has
    commas/semicolons/newlines, which otherwise corrupt the property)."""
    return (str(text).replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")
            .replace("\r", "\\n"))

def _ics_dt(value):
    """ISO-8601 timestamp -> UTC 'YYYYMMDDTHHMMSSZ', or None if unusable.
    Offsets are converted, not just stripped: '...+09:00' is not UTC."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

def _ics_fold(line):
    """RFC 5545 §3.1: fold content lines longer than 75 octets."""
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 75:
            out.append(cur)
            cur, size = " " + ch, 1 + n
        else:
            cur, size = cur + ch, size + n
    out.append(cur)
    return "\r\n".join(out)

def _vevent(event, stamp):
    start = _ics_dt(event.get("at")) or stamp
    uid = event.get("id") or f"{event.get('kind', 'event')}-{start}"
    lines = ["BEGIN:VEVENT",
             f"UID:{_ics_escape(uid)}@codex-reset-watch",
             f"DTSTAMP:{stamp}", f"DTSTART:{start}",
             f"SUMMARY:Codex {_ics_escape(event.get('kind', 'event'))}",
             f"DESCRIPTION:{_ics_escape((event.get('text') or '')[:200])}"]
    if event.get("url"):
        lines.append(f"URL:{event['url']}")
    lines.append("END:VEVENT")
    return lines

def events_to_ics(events):
    """One VCALENDAR holding every event (writing one file per event
    would leave only the last one on disk)."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//fenflan//codex-reset-watch//EN"]
    for event in events:
        lines += _vevent(event, stamp)
    lines.append("END:VCALENDAR")
    return "\r\n".join(_ics_fold(line) for line in lines) + "\r\n"

def to_ics(event):
    return events_to_ics([event])

def post_webhook(url, event, timeout=15):
    body = json.dumps({"source": "codex-resets.com", "event": event}).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"User-Agent": UA, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status
