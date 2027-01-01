import io, json, os, tempfile, urllib.error
from codex_reset_watch.core import classify, diff_events, post_webhook, to_ics
from codex_reset_watch.cli import load_state, save_state, run_once, EXIT_OK, EXIT_FETCH, EXIT_DELIVERY

STATUS = {"data": {"latest_reset": {"id": "1", "announced_at": "2026-12-19T22:21:11.000Z",
    "text": "Back to 100%.", "source": {"url": "https://x.com/thsottiaux/status/1"}},
    "scheduled_reset": None, "active_watch": None, "stats": {"total": 78}}}

def test_idless_and_int_id_events_get_stable_string_ids():
    s = {"data": {"latest_reset": {"text": "quota merged", "source": {}}}}
    first, second = classify(s)[0], classify(s)[0]
    assert isinstance(first["id"], str) and first["id"] == second["id"]
    assert diff_events([second], {first["id"]}) == []  # dedups, no re-alert
    s2 = {"data": {"latest_reset": {"id": 79, "text": "done", "source": {}}}}
    # ints normalized (sorted() can't crash) and namespaced by kind
    assert classify(s2)[0]["id"] == "reset_landed:79"

def test_same_id_scheduled_then_landed_still_alerts():
    # One announcement id moving scheduled -> landed must not be deduped
    # away by the preview already sitting in the seen-set.
    sched = {"data": {"scheduled_reset": {"id": "42",
        "announced_at": "2027-01-01T00:00:00Z", "text": "reset tomorrow",
        "source": {}}}}
    landed = {"data": {"latest_reset": {"id": "42",
        "announced_at": "2027-01-01T01:00:00Z", "text": "reset done",
        "source": {}}}}
    preview = classify(sched)[0]
    landing = classify(landed)[0]
    assert preview["id"] != landing["id"]
    assert diff_events([landing], {preview["id"]}) == [landing]
    # ...while the same landing seen twice still dedups.
    assert diff_events([landing], {landing["id"]}) == []

def test_corrupt_state_recovers_and_save_is_atomic():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "sub", "state.json")
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as f:
            f.write("{truncated")  # kill mid-write in an old version
        assert load_state(path) == set()
        save_state(path, {"1", "quota_merge-abc"})
        assert load_state(path) == {"1", "quota_merge-abc"}
        assert not os.path.exists(path + ".tmp")
        assert load_state(os.path.join(d, "missing.json")) == set()

class _Resp:
    status = 200
    def __enter__(self): return self
    def __exit__(self, *a): return False

def _http_error(code):
    return urllib.error.HTTPError("https://example.com/hook", code, "err", None, None)

def test_webhook_retries_transient_but_not_permanent():
    calls = []
    def flaky(req, timeout=None):
        calls.append(1)
        if len(calls) < 3:
            raise _http_error(503)
        return _Resp()
    assert post_webhook("https://example.com/hook", {"id": "1"},
                        urlopen=flaky, sleep=lambda s: None) == 200
    assert len(calls) == 3
    calls.clear()
    def bad_request(req, timeout=None):
        calls.append(1)
        raise _http_error(400)
    try:
        post_webhook("https://example.com/hook", {"id": "1"},
                     urlopen=bad_request, sleep=lambda s: None)
        assert False, "400 must raise"
    except urllib.error.HTTPError as e:
        assert e.code == 400 and len(calls) == 1  # no retry on permanent 4xx

def test_failed_delivery_stays_unseen_and_retries_next_poll():
    with tempfile.TemporaryDirectory() as d:
        state = os.path.join(d, "state.json")
        delivered = []
        def down(url, event):
            raise urllib.error.URLError("connection refused")
        code = run_once(state, webhook="https://example.com/hook",
                        fetch=lambda: STATUS, post=down, out=io.StringIO())
        assert code == EXIT_DELIVERY
        assert load_state(state) == set()  # not marked seen: will retry
        code = run_once(state, webhook="https://example.com/hook",
                        fetch=lambda: STATUS,
                        post=lambda url, e: delivered.append(e["id"]),
                        out=io.StringIO())
        assert code == EXIT_OK and delivered == ["reset_landed:1"]
        assert load_state(state) == {"reset_landed:1"}
        # Third poll: already seen, no duplicate delivery.
        code = run_once(state, webhook="https://example.com/hook",
                        fetch=lambda: STATUS,
                        post=lambda url, e: delivered.append(e["id"]),
                        out=io.StringIO())
        assert code == EXIT_OK and delivered == ["reset_landed:1"]

def test_partial_channel_failure_retries_only_failed_channel():
    # Both channels configured, ICS write fails (a directory), webhook
    # succeeds: the event stays unseen so the ICS is retried, but the
    # webhook must not re-fire on every poll until the ICS path is fixed
    # (it did: delivery was tracked only as one seen flag per event).
    with tempfile.TemporaryDirectory() as d:
        state = os.path.join(d, "state.json")
        delivered = []
        for _ in range(2):
            code = run_once(state, ics=d, webhook="https://example.com/hook",
                            fetch=lambda: STATUS,
                            post=lambda url, e: delivered.append(e["id"]),
                            out=io.StringIO())
            assert code == EXIT_DELIVERY
        assert delivered == ["reset_landed:1"] and load_state(state) == set()
        # ICS path fixed: only the ICS is delivered now, no second webhook.
        ics_path = os.path.join(d, "reset.ics")
        code = run_once(state, ics=ics_path, webhook="https://example.com/hook",
                        fetch=lambda: STATUS,
                        post=lambda url, e: delivered.append(e["id"]),
                        out=io.StringIO())
        assert code == EXIT_OK and delivered == ["reset_landed:1"]
        assert load_state(state) == {"reset_landed:1"}
        with open(ics_path, encoding="utf-8") as f:
            assert "BEGIN:VEVENT" in f.read()
    # Symmetric: webhook fails, ICS succeeds; the retry poll delivers the
    # webhook only and does not rewrite the already-delivered ICS file.
    with tempfile.TemporaryDirectory() as d:
        state = os.path.join(d, "state.json")
        ics_path = os.path.join(d, "reset.ics")
        def down(url, event):
            raise urllib.error.URLError("connection refused")
        code = run_once(state, ics=ics_path, webhook="https://example.com/hook",
                        fetch=lambda: STATUS, post=down, out=io.StringIO())
        assert code == EXIT_DELIVERY and load_state(state) == set()
        with open(ics_path, "w", encoding="utf-8") as f:
            f.write("sentinel")  # e.g. already imported/edited by the user
        delivered = []
        code = run_once(state, ics=ics_path, webhook="https://example.com/hook",
                        fetch=lambda: STATUS,
                        post=lambda url, e: delivered.append(e["id"]),
                        out=io.StringIO())
        assert code == EXIT_OK and delivered == ["reset_landed:1"]
        assert load_state(state) == {"reset_landed:1"}
        with open(ics_path, encoding="utf-8") as f:
            assert f.read() == "sentinel"

def test_fetch_failure_exit_code_and_state_untouched():
    with tempfile.TemporaryDirectory() as d:
        state = os.path.join(d, "state.json")
        save_state(state, {"reset_landed:1"})
        def boom():
            raise urllib.error.URLError("dns")
        code = run_once(state, fetch=boom, out=io.StringIO())
        assert code == EXIT_FETCH
        assert load_state(state) == {"reset_landed:1"}

def test_malformed_payload_is_fetch_failure_not_crash():
    # A structurally unexpected payload (API shape change) must behave like
    # a fetch failure -- exit 1, state untouched -- not a traceback that
    # also kills --interval polling.
    with tempfile.TemporaryDirectory() as d:
        state = os.path.join(d, "state.json")
        save_state(state, {"reset_landed:1"})
        for payload in (["not", "a", "dict"],
                        {"data": ["not", "a", "dict"]},
                        {"data": {"latest_reset": "oops"}}):
            code = run_once(state, fetch=lambda p=payload: p, out=io.StringIO())
            assert code == EXIT_FETCH
            assert load_state(state) == {"reset_landed:1"}

def test_odd_scalar_fields_are_tolerated():
    # Null text crashed MERGE_RE.search; a string source crashed .get().
    s = {"data": {"latest_reset": {"id": {"nested": 1}, "text": None,
                                   "source": "https://x.com"}}}
    ev = classify(s)[0]
    assert ev["kind"] == "reset_landed" and ev["text"] == "" and ev["url"] is None
    assert isinstance(ev["id"], str) and ev["id"] == classify(s)[0]["id"]
    s2 = {"data": {"latest_reset": {"text": 123, "source": {"url": 42}}}}
    ev2 = classify(s2)[0]
    assert ev2["text"] == "123" and ev2["url"] is None

def test_ics_write_failure_is_delivery_failure():
    with tempfile.TemporaryDirectory() as d:
        state = os.path.join(d, "state.json")
        code = run_once(state, ics=d,  # a directory: open() fails
                        fetch=lambda: STATUS, out=io.StringIO())
        assert code == EXIT_DELIVERY
        assert load_state(state) == set()

def test_lone_surrogates_in_payload_do_not_crash():
    # JSON can carry lone surrogates ("\ud800") and Python's json accepts
    # them, but they are not encodable as UTF-8. They crashed classify()
    # (hashing id-less event text), to_ics() (folding measures UTF-8
    # octets) and run_once's stdout print (ensure_ascii=False) with
    # UnicodeEncodeError -- none of which run_once catches, so one odd
    # announcement killed --interval polling. Sanitize, don't crash.
    s = {"data": {"latest_reset": {"text": "quota merged \ud800",
                                   "announced_at": "2026-12-19T22:21:11Z\ud800",
                                   "source": {"url": "https://example.com/\ud800"}},
                  "stats": {"note": "\ud800"}}}
    ev = classify(s)[0]  # id-less: exercises the hash fallback
    assert ev["kind"] == "quota_merge" and "\ud800" not in ev["text"]
    assert ev["url"] is None  # surrogate URL dropped like other unsafe URLs
    assert "\ud800" not in ev["at"]
    to_ics(ev).encode("utf-8")  # must be writable to the .ics file
    # to_ics() is public API: direct callers get the same protection.
    direct = {"id": "x\ud800", "kind": "reset_landed", "at": None,
              "text": "done \udfff", "url": "https://example.com/\ud800"}
    ics = to_ics(direct)
    ics.encode("utf-8")
    assert "\r\nURL:" not in ics
    with tempfile.TemporaryDirectory() as d:
        state = os.path.join(d, "state.json")
        buf = io.BytesIO()
        out = io.TextIOWrapper(buf, encoding="utf-8")
        code = run_once(state, fetch=lambda: s, out=out)
        out.flush()
        assert code == EXIT_OK
        assert json.loads(buf.getvalue())["new"][0]["id"] == ev["id"]
