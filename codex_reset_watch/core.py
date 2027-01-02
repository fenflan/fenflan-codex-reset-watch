"""Poll codex-resets.com public API; detect reset events.

Differentiation vs existing monitors (Telegram-only PyPI codex-reset-watch,
quota HUDs): quota merge/migration announcements count as events even when
the reset counter does not move, and alerts go out as generic webhook JSON
or an .ics calendar file. Zero dependencies, public read-only API only.
Data: codex-resets.com (https://codex-resets.com/), not affiliated with OpenAI.
"""
import hashlib, json, re, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone

STATUS_URL = "https://codex-resets.com/api/v1/status"
UA = "fenflan-codex-reset-watch/0.1.8 (+https://github.com/fenflan/fenflan-codex-reset-watch)"
MERGE_RE = re.compile(r"(merge|merged|migration|migrate|shared (quota|limit|pool)|banked|合并|迁移)", re.I)

def fetch_status(url=STATUS_URL, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)

def _clean(value):
    """Replace lone surrogates with U+FFFD. JSON can carry them ("\\ud800")
    and Python's json accepts them, but they cannot be encoded as UTF-8:
    left in, they crash the id hash, ICS folding, and stdout printing
    with UnicodeEncodeError, killing --interval polling over one odd
    announcement. Non-strings pass through unchanged."""
    if not isinstance(value, str):
        return value
    return "".join("\ufffd" if 0xD800 <= ord(ch) <= 0xDFFF else ch
                   for ch in value)

def _event_id(kind, raw_id, at, text):
    """Stable string id for dedup/state. The API may omit ids (or send ints);
    a None/int id mixed into the seen-set crashes sorted() when the state
    file is written, and id-less events would re-alert every poll. Fall back
    to a hash of kind+timestamp+text so the same announcement dedups.

    Raw ids are namespaced by kind: the same announcement id can move from
    scheduled_reset to latest_reset when the reset lands, and an unscoped
    id would already be in the seen-set from the preview, silently
    swallowing the landing alert -- the one event that matters most."""
    if isinstance(raw_id, (str, int, float)) and raw_id != "":
        return f"{kind}:{_clean(str(raw_id))}"
    digest = hashlib.sha1(_clean(f"{kind}|{at or ''}|{text or ''}").encode()).hexdigest()[:12]
    return f"{kind}-{digest}"

def _text(value):
    """Announcement text as a string: the API may send null (or a number),
    and MERGE_RE.search(None) would crash the whole poll."""
    if value is None:
        return ""
    return _clean(value if isinstance(value, str) else str(value))

def _safe_url(url):
    """A plain http(s) URL, or None. The URL comes from the remote API and
    is written into the .ics file and webhook payloads: a CRLF in it would
    inject whole fake VEVENT lines into the user's calendar, and a
    javascript:/data: scheme has no business in either output. Anything
    with whitespace or control characters is dropped, not escaped --
    a real announcement URL never contains them."""
    if not isinstance(url, str) or not url:
        return None
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7f
           or 0xD800 <= ord(ch) <= 0xDFFF for ch in url):
        return None
    try:
        parts = urllib.parse.urlsplit(url)
        # .port/.hostname raise ValueError on a malformed port or bracketed
        # host, and urlsplit itself raises on an unterminated IPv6 literal
        # or NFKC-dangerous netloc characters. The URL is remote input: a
        # malformed one must be dropped, not crash classify() and turn
        # every poll into a fetch failure (no alerts at all).
        host = parts.hostname
        parts.port  # access only: raises ValueError on a bad port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host:
        return None
    if parts.username or parts.password:
        return None  # credentials have no business in an ICS/webhook URL
    return url

def _source_url(section):
    source = section.get("source")
    url = source.get("url") if isinstance(source, dict) else None
    return _safe_url(url)

def _section(data, key):
    value = data.get(key)
    if value is not None and not isinstance(value, dict):
        raise ValueError(f"status payload: {key} is {type(value).__name__}, expected object")
    return value

def classify(status):
    """status payload -> list of events [{kind, id, at, text, url}].

    Raises ValueError on a structurally unexpected payload (top level or a
    section is not an object) so the caller can treat it as a fetch failure
    and retry next poll, instead of crashing --interval mode with a
    traceback. Merely odd scalar fields (null text, string source) are
    tolerated."""
    if not isinstance(status, dict):
        raise ValueError(f"status payload is {type(status).__name__}, expected object")
    data = status.get("data")
    if data is None:
        data = {}
    elif not isinstance(data, dict):
        raise ValueError(f"status payload: data is {type(data).__name__}, expected object")
    events = []
    lr = _section(data, "latest_reset")
    if lr:
        text = _text(lr.get("text"))
        kind = "quota_merge" if MERGE_RE.search(text) else "reset_landed"
        events.append({"kind": kind,
                       "id": _event_id(kind, lr.get("id"), lr.get("announced_at"), text),
                       "at": _clean(lr.get("announced_at")),
                       "text": text, "url": _source_url(lr)})
    for key, kind in (("scheduled_reset", "reset_scheduled"), ("active_watch", "reset_watch")):
        v = _section(data, key)
        if v:
            at = _clean(v.get("announced_at") or v.get("expected_at"))
            text = _text(v.get("text"))
            events.append({"kind": kind,
                           "id": _event_id(kind, v.get("id") or v.get("announced_at"), at, text),
                           "at": at,
                           "text": text, "url": _source_url(v)})
    return events

def diff_events(events, seen_ids):
    return [e for e in events if e["id"] not in seen_ids]

def _ics_escape(text):
    """RFC 5545 §3.3.11 TEXT escaping (announcement text routinely has
    commas/semicolons/newlines, which otherwise corrupt the property)."""
    return (_clean(str(text)).replace("\\", "\\\\").replace(";", "\\;")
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
    try:
        dt = dt.astimezone(timezone.utc)
    except OverflowError:
        # Year 9999 with a negative offset (or year 1 with a positive
        # one) overflows datetime on conversion. The timestamp is
        # remote input: treat it as unusable (caller falls back to the
        # generation stamp), not a crash that kills --interval polling.
        return None
    # Manual fields, not strftime %Y: years below 1000 must stay
    # zero-padded to four digits or DTSTART is malformed.
    return (f"{dt.year:04d}{dt.month:02d}{dt.day:02d}"
            f"T{dt.hour:02d}{dt.minute:02d}{dt.second:02d}Z")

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
    url = _safe_url(event.get("url"))  # re-check: to_ics() is public API
    if url:
        lines.append(f"URL:{url}")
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

def post_webhook(url, event, timeout=15, attempts=3, backoff=1.0,
                 sleep=time.sleep, urlopen=None):
    """POST one event, retrying transient failures (network errors, 429, 5xx)
    with exponential backoff. Other 4xx are permanent and raise immediately.
    Raises the last error when attempts are exhausted, so the caller can leave
    the event unseen and retry it on the next poll instead of losing it."""
    body = json.dumps({"source": "codex-resets.com", "event": event}).encode()
    open_url = urlopen or urllib.request.urlopen
    last_exc = None
    for attempt in range(max(attempts, 1)):
        req = urllib.request.Request(url, data=body, method="POST",
                                     headers={"User-Agent": UA, "Content-Type": "application/json"})
        try:
            with open_url(req, timeout=timeout) as r:
                return r.status
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                raise
            last_exc = e
        except (urllib.error.URLError, OSError) as e:
            last_exc = e
        if attempt + 1 < attempts:
            sleep(min(backoff * 2 ** attempt, 30))
    raise last_exc
