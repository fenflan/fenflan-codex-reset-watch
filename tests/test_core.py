from codex_reset_watch.core import classify, diff_events, to_ics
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
