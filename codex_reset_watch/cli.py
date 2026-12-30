import argparse, json, os, sys, time
from .core import fetch_status, classify, diff_events, events_to_ics, post_webhook

# Exit codes (one-shot mode): 0 ok, 1 fetch/API failure, 3 delivery or
# state-save failure (event left unseen, retried next poll).
EXIT_OK, EXIT_FETCH, EXIT_DELIVERY = 0, 1, 3

def _load_state_full(path):
    """(seen ids, per-channel delivered ids) from the state file. A missing
    or corrupt file (e.g. truncated by a kill mid-write in older versions)
    yields empty sets instead of crashing every subsequent run; the next
    save repairs it. State files from older versions have no channel_done
    and load as no channel deliveries recorded."""
    empty = {"ics": set(), "webhook": set()}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        seen = data.get("seen", [])
        raw_done = data.get("channel_done")
    except FileNotFoundError:
        return set(), empty
    except (ValueError, AttributeError, OSError) as e:
        print(f"warning: ignoring unreadable state file {path}: {e}", file=sys.stderr)
        return set(), empty
    done = {ch: ({str(s) for s in raw_done[ch]}
                 if isinstance(raw_done, dict)
                 and isinstance(raw_done.get(ch), list) else set())
            for ch in empty}
    return ({str(s) for s in seen} if isinstance(seen, list) else set()), done

def load_state(path):
    """Seen event ids from the state file (see _load_state_full)."""
    return _load_state_full(path)[0]

def save_state(path, seen, channel_done=None):
    """Atomically replace the state file (tmp file in the same directory +
    os.replace), so a crash mid-write can never truncate the seen-set."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    payload = {"seen": sorted(seen)}
    done = {ch: sorted(ids) for ch, ids in (channel_done or {}).items() if ids}
    if done:
        payload["channel_done"] = done
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

def run_once(state_path, webhook=None, ics=None, fetch=fetch_status,
             post=post_webhook, out=None):
    """One poll cycle. Returns an exit code (see EXIT_* above). Events whose
    delivery fails are NOT marked seen, so the next poll retries them;
    events already delivered are marked seen even if a sibling fails, so
    they are not re-alerted. Delivery is tracked per channel: if the ICS
    write fails but the webhook succeeds (or vice versa), only the failed
    channel is retried next poll -- the successful one is not re-sent."""
    try:
        status = fetch()
    except Exception as e:  # network, HTTP, bad JSON: transient, don't die
        print(f"error: fetching status failed: {e}", file=sys.stderr)
        return EXIT_FETCH
    try:
        events = classify(status)
    except ValueError as e:  # API shape changed: same handling as a fetch failure
        print(f"error: unexpected status payload: {e}", file=sys.stderr)
        return EXIT_FETCH
    seen, channel_done = _load_state_full(state_path)
    new = diff_events(events, seen)
    stats = (status.get("data") or {}).get("stats")
    # ensure_ascii (the default) keeps this print encodable on any stdout:
    # stats is raw API data and may carry lone surrogates or non-ASCII
    # text that a C-locale stdout would reject with UnicodeEncodeError.
    print(json.dumps({"stats": stats, "events": events, "new": new,
                      "credit": "Data: codex-resets.com"}),
          file=out or sys.stdout, flush=True)
    failed = set()
    configured = (["ics"] if ics else []) + (["webhook"] if webhook else [])
    if ics and new:
        pending = [e for e in new if e["id"] not in channel_done["ics"]]
        if pending:
            try:
                with open(ics, "w", encoding="utf-8", newline="") as f:
                    # All unseen events, not just pending ones, so the
                    # file stays complete when a new event joins one
                    # whose ICS was already delivered on an earlier poll.
                    f.write(events_to_ics(new))
            except OSError as e:
                print(f"error: writing ICS {ics} failed: {e}", file=sys.stderr)
                failed.update(e["id"] for e in pending)
            else:
                channel_done["ics"].update(e["id"] for e in new)
    if webhook:
        pending = [e for e in new if e["id"] not in channel_done["webhook"]]
        webhook_failed = set()
        for e in pending:
            try:
                post(webhook, e)
            except Exception as exc:
                print(f"error: webhook delivery failed for event {e['id']}: {exc}",
                      file=sys.stderr)
                failed.add(e["id"])
                webhook_failed.add(e["id"])
            else:
                channel_done["webhook"].add(e["id"])
        # Duplicate ids in one payload: a failure must not be masked by a
        # sibling's success, or the failed copy would never be retried.
        channel_done["webhook"] -= webhook_failed
    complete = {e["id"] for e in new if e["id"] not in failed
                and all(e["id"] in channel_done[ch] for ch in configured)}
    for ids in channel_done.values():
        ids -= complete  # seen now: per-channel record no longer needed
    try:
        save_state(state_path, seen | complete, channel_done)
    except OSError as e:
        print(f"error: saving state {state_path} failed: {e}", file=sys.stderr)
        return EXIT_DELIVERY
    return EXIT_DELIVERY if failed else EXIT_OK

def main(argv=None):
    p = argparse.ArgumentParser(prog="codex-reset-watch")
    p.add_argument("--state", default=os.path.expanduser("~/.codex-reset-watch.json"))
    p.add_argument("--webhook", help="POST new events as JSON to this URL (retried on transient failure)")
    p.add_argument("--ics", help="write .ics calendar file for new events")
    p.add_argument("--interval", type=int, default=0, help="poll every N seconds (min 900 recommended)")
    a = p.parse_args(argv)
    while True:
        code = run_once(a.state, webhook=a.webhook, ics=a.ics)
        if not a.interval:
            return code
        # Interval mode survives transient fetch/delivery failures.
        try:
            time.sleep(max(a.interval, 60))
        except KeyboardInterrupt:
            return EXIT_OK

if __name__ == "__main__":
    sys.exit(main())
