import re
from codex_reset_watch.core import classify, diff_events, events_to_ics, to_ics
SAMPLE = {"data": {"latest_reset": {"id": "1", "announced_at": "2026-12-19T22:21:11.000Z",
    "text": "Back to 100%.", "source": {"url": "https://x.com/thsottiaux/status/1"}},
    "scheduled_reset": None, "active_watch": {"id": "w1", "text": "soon", "source": {}},
    "stats": {"total": 78}}}
def test_landed_and_watch():
    kinds = [e["kind"] for e in classify(SAMPLE)]
    assert kinds == ["reset_landed", "reset_watch"]
def test_merge_counts_without_counter_move():
    s = {"data": {"latest_reset": {"id": "2", "text": "Chat and Codex quota merged into one pool", "source": {}}}}
    assert classify(s)[0]["kind"] == "quota_merge"
def test_diff_and_ics():
    ev = classify(SAMPLE)
    assert len(diff_events(ev, {"reset_landed:1"})) == 1
    assert "BEGIN:VEVENT" in to_ics(ev[0]) and "20261219T222111Z" in to_ics(ev[0])
def test_ics_converts_offset_to_utc():
    # 22:21 at +09:00 is 13:21 UTC, not 22:21Z
    ev = {"id": "9", "kind": "reset_landed", "at": "2026-12-19T22:21:11+09:00",
          "text": "done", "url": None}
    assert "DTSTART:20261219T132111Z" in to_ics(ev)
def test_ics_escapes_text_and_folds_long_lines():
    ev = {"id": "9", "kind": "quota_merge", "at": "2026-12-19T22:21:11Z",
          "text": "Merged, shared; banked\n" + "x" * 120, "url": ""}
    ics = to_ics(ev)
    assert "Merged\\, shared\\; banked\\n" in ics
    assert "\nURL:" not in ics.replace("\r\n", "\n")  # empty URL omitted
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
def test_ics_missing_timestamp_is_still_valid():
    ev = {"id": None, "kind": "reset_watch", "at": None, "text": "soon", "url": None}
    ics = to_ics(ev)
    assert re.search(r"DTSTART:\d{8}T\d{6}Z", ics)
    assert re.search(r"DTSTAMP:\d{8}T\d{6}Z", ics)
def test_ics_url_cannot_inject_calendar_lines():
    # The source URL comes from the remote API and was written into the
    # .ics verbatim: a CRLF in it injected whole fake VEVENTs into the
    # user's calendar file. Only plain http(s) URLs survive; anything
    # with whitespace/control characters (or a non-web scheme) is dropped.
    evil = "https://example.com/x\r\nBEGIN:VEVENT\r\nSUMMARY:injected"
    ev = {"id": "9", "kind": "reset_landed", "at": "2026-12-19T22:21:11Z",
          "text": "done", "url": evil}
    ics = to_ics(ev)
    assert ics.count("BEGIN:VEVENT") == 1 and "injected" not in ics
    assert "\r\nURL:" not in ics
    for bad in ("javascript:alert(1)", "https://exa mple.com",
                "//example.com/x", "https:///no-host"):
        assert "\r\nURL:" not in to_ics({**ev, "url": bad}), bad
    good = to_ics({**ev, "url": "https://x.com/thsottiaux/status/1"})
    assert "URL:https://x.com/thsottiaux/status/1" in good
    # classify() applies the same rule, so webhook payloads stay clean too.
    s = {"data": {"latest_reset": {"id": "3", "text": "done",
                                   "source": {"url": evil}}}}
    assert classify(s)[0]["url"] is None

def test_ics_extreme_timestamp_does_not_crash_or_corrupt():
    # announced_at is remote API input. A year-9999 timestamp with a
    # negative offset overflows datetime when converted to UTC, and
    # run_once only catches OSError around the ICS write -- so one odd
    # timestamp killed --interval polling with a traceback instead of
    # falling back to the generation stamp like other unusable values.
    # A year below 1000 also formatted via strftime %Y as e.g. "999",
    # producing a malformed 7-digit DTSTART date.
    for at in ("9999-12-31T23:00:00-12:00", "0001-01-01T01:00:00+12:00"):
        ev = {"id": "9", "kind": "reset_landed", "at": at,
              "text": "done", "url": None}
        ics = to_ics(ev)  # must not raise
        assert re.search(r"DTSTART:\d{8}T\d{6}Z", ics), at
    ev = {"id": "9", "kind": "reset_landed", "at": "0999-01-02T03:04:05Z",
          "text": "done", "url": None}
    assert "DTSTART:09990102T030405Z" in to_ics(ev)

def test_events_to_ics_keeps_every_event():
    ics = events_to_ics(classify(SAMPLE))
    assert ics.count("BEGIN:VEVENT") == 2
    assert ics.count("BEGIN:VCALENDAR") == 1


def test_malformed_source_url_is_dropped_not_a_crash():
    # urlsplit raises ValueError on an unterminated IPv6 literal or an
    # NFKC-dangerous netloc, and .port raises on a non-numeric port. The
    # URL is remote API input: it must be dropped like any other unsafe
    # URL, not crash classify() (which run_once treats as a fetch
    # failure, silencing every alert until the API fixes its payload).
    for bad in ("http://[::1", "http://\u2100.example/",
                "https://example.com:notaport/x",
                "https://user:secret@example.com/x"):
        s = {"data": {"latest_reset": {"id": "4", "text": "done",
                                       "source": {"url": bad}}}}
        ev = classify(s)[0]
        assert ev["url"] is None, bad
        assert "\r\nURL:" not in to_ics({**ev, "url": bad}), bad
    good = {"data": {"latest_reset": {"id": "5", "text": "done",
             "source": {"url": "https://example.com:8443/x?y=1"}}}}
    assert classify(good)[0]["url"] == "https://example.com:8443/x?y=1"
