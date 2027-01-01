#!/usr/bin/env python3
"""Plan the self-chaining GitHub Actions slot timer.

Reads ALLOWED_SLOTS from scripts/topup.py (single source of truth), prints the
next Europe/London slot, and writes GitHub Actions outputs for the workflow.
Does not sleep and does not talk to Buffer.
"""
import argparse
import datetime as dt
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import topup  # noqa: E402


def write_outputs(plan):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    slot_london = plan["slot"].astimezone(topup.LONDON)
    wake_london = plan["wake"].astimezone(topup.LONDON)
    lines = [
        f"next_slot_london={slot_london.isoformat()}",
        f"next_slot_utc={plan['slot'].astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        f"wake_at_london={wake_london.isoformat()}",
        f"wake_at_utc={plan['wake'].astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        f"sleep_seconds={plan['sleep_seconds']}",
        f"capped={'true' if plan['capped'] else 'false'}",
        f"reached_slot={'true' if plan['reached_slot'] else 'false'}",
        f"channels={','.join(plan['channels'])}",
    ]
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true", help="print the next slot and write Actions outputs")
    ap.parse_args()
    now = topup.now_utc()
    plan = topup.plan_slot_wait(now)
    slot_london = plan["slot"].astimezone(topup.LONDON)
    wake_london = plan["wake"].astimezone(topup.LONDON)
    channels = ",".join(plan["channels"]) or "(none)"
    print(
        f"now_london={now.astimezone(topup.LONDON).isoformat()} "
        f"next_slot_london={slot_london.isoformat()} "
        f"channels={channels} "
        f"wake_at_london={wake_london.isoformat()} "
        f"sleep_seconds={plan['sleep_seconds']} "
        f"capped={plan['capped']} "
        f"reached_slot={plan['reached_slot']}",
        flush=True,
    )
    if plan["capped"]:
        print(
            f"Sleep capped at {int(topup.MAX_SLOT_SLEEP.total_seconds())}s "
            f"before {slot_london.strftime('%Y-%m-%d %H:%M %Z')} ({channels}). "
            "Will re-dispatch the slot timer only.",
            flush=True,
        )
    else:
        print(
            f"Sleeping until 1 minute after {slot_london.strftime('%Y-%m-%d %H:%M %Z')} "
            f"({channels}), then dispatching Buffer top-up.",
            flush=True,
        )
    write_outputs(plan)
    return 0


if __name__ == "__main__":
    sys.exit(main())
