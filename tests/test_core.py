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
    assert len(diff_events(ev, {"1"})) == 1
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

def test_events_to_ics_keeps_every_event():
    ics = events_to_ics(classify(SAMPLE))
    assert ics.count("BEGIN:VEVENT") == 2
    assert ics.count("BEGIN:VCALENDAR") == 1
