import argparse, json, os, sys, time
from .core import fetch_status, classify, diff_events, events_to_ics, post_webhook

def main(argv=None):
    p = argparse.ArgumentParser(prog="codex-reset-watch")
    p.add_argument("--state", default=os.path.expanduser("~/.codex-reset-watch.json"))
    p.add_argument("--webhook", help="POST new events as JSON to this URL")
    p.add_argument("--ics", help="write .ics calendar file for new events")
    p.add_argument("--interval", type=int, default=0, help="poll every N seconds (min 900 recommended)")
    a = p.parse_args(argv)
    while True:
        status = fetch_status()
        events = classify(status)
        seen = set()
        if os.path.exists(a.state):
            seen = set(json.load(open(a.state)).get("seen", []))
        new = diff_events(events, seen)
        print(json.dumps({"stats": status["data"].get("stats"), "events": events,
                          "new": new, "credit": "Data: codex-resets.com"}, ensure_ascii=False))
        for e in new:
            if a.webhook:
                post_webhook(a.webhook, e)
        if a.ics and new:
            with open(a.ics, "w", encoding="utf-8", newline="") as f:
                f.write(events_to_ics(new))
        json.dump({"seen": sorted(seen | {e["id"] for e in events})}, open(a.state, "w"))
        if not a.interval:
            return 0
        time.sleep(max(a.interval, 60))

if __name__ == "__main__":
    sys.exit(main())
