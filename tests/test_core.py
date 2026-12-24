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
def test_events_to_ics_keeps_every_event():
    ics = events_to_ics(classify(SAMPLE))
    assert ics.count("BEGIN:VEVENT") == 2
    assert ics.count("BEGIN:VCALENDAR") == 1
