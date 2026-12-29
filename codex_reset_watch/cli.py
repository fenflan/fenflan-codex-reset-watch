import argparse, json, os, sys, time
from .core import fetch_status, classify, diff_events, events_to_ics, post_webhook

# Exit codes (one-shot mode): 0 ok, 1 fetch/API failure, 3 delivery or
# state-save failure (event left unseen, retried next poll).
EXIT_OK, EXIT_FETCH, EXIT_DELIVERY = 0, 1, 3

def load_state(path):
    """Seen event ids from the state file. A missing or corrupt file (e.g.
    truncated by a kill mid-write in older versions) yields an empty set
    instead of crashing every subsequent run; the next save repairs it."""
    try:
        with open(path, encoding="utf-8") as f:
            seen = json.load(f).get("seen", [])
    except FileNotFoundError:
        return set()
    except (ValueError, AttributeError, OSError) as e:
        print(f"warning: ignoring unreadable state file {path}: {e}", file=sys.stderr)
        return set()
    return {str(s) for s in seen} if isinstance(seen, list) else set()

def save_state(path, seen):
    """Atomically replace the state file (tmp file in the same directory +
    os.replace), so a crash mid-write can never truncate the seen-set."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"seen": sorted(seen)}, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

def run_once(state_path, webhook=None, ics=None, fetch=fetch_status,
             post=post_webhook, out=None):
    """One poll cycle. Returns an exit code (see EXIT_* above). Events whose
    delivery fails are NOT marked seen, so the next poll retries them;
    events already delivered are marked seen even if a sibling fails, so
    they are not re-alerted."""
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
    seen = load_state(state_path)
    new = diff_events(events, seen)
    stats = (status.get("data") or {}).get("stats")
    # ensure_ascii (the default) keeps this print encodable on any stdout:
    # stats is raw API data and may carry lone surrogates or non-ASCII
    # text that a C-locale stdout would reject with UnicodeEncodeError.
    print(json.dumps({"stats": stats, "events": events, "new": new,
                      "credit": "Data: codex-resets.com"}),
          file=out or sys.stdout, flush=True)
    failed = set()
    if ics and new:
        try:
            with open(ics, "w", encoding="utf-8", newline="") as f:
                f.write(events_to_ics(new))
        except OSError as e:
            print(f"error: writing ICS {ics} failed: {e}", file=sys.stderr)
            failed.update(e["id"] for e in new)
    if webhook:
        for e in new:
            try:
                post(webhook, e)
            except Exception as exc:
                print(f"error: webhook delivery failed for event {e['id']}: {exc}",
                      file=sys.stderr)
                failed.add(e["id"])
    try:
        save_state(state_path, seen | ({e["id"] for e in events} - failed))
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
