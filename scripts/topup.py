#!/usr/bin/env python3
"""Keep Buffer's X and Threads queues topped up from posts/posts.json.

Runs on a GitHub Actions schedule. Each run:
  1. reads every post Buffer knows about on the X and Threads channels (one read query),
  2. works out which planned posts are already queued or already sent (in Buffer, or in state.json),
  3. schedules the next due planned posts, earliest first, until each channel holds
     max_queue_per_channel posts (Buffer Free allows 10 scheduled posts per channel),
  4. records what it scheduled in state.json so nothing is ever posted twice.

Duplicate safety:
  * a planned post/channel is matched first by the Buffer id saved in state.json,
    then by the same text, or at the same minute with the same first line,
  * if that queued Buffer post's text differs from posts.json, the text is edited
    in place; 13:00 posts and posts not defined in posts.json are never edited,
  * the state entry is written as "pending" BEFORE the create call, so if a run dies
    mid-way the next run checks Buffer rather than blindly creating again,
  * posts whose time has passed, or is less than min_lead_minutes away, are never scheduled,
  * if a posts.json post from 24 Dec 2026 onward is due within 20 minutes, or became
    due in the last 20 minutes, was never sent, and is not queued because the channel
    has no free slot, it is published immediately with shareNow,
  * the x channel is skipped when the post's Europe/London time is at or after
    x_cutoff_hour_london (default 16:00). Threads still gets every slot. Evening
    posts stay in posts.json for Threads and the X Community workflow,
  * a future post is skipped if it is off niche. The niche is AI automation,
    AI agents, AI agencies, AI itself and some general tech. A travel or life
    example is allowed when the post is clearly about that niche,
  * only four scheduler slots are ever pushed to Buffer: Threads 08:30 and 19:00
    UK, X 09:00 and 18:00 UK. The owner's 13:00 UK posts are left alone. Queued
    scheduler posts in any other slot are deleted.

Usage:
  python3 scripts/topup.py            # real run (needs BUFFER_API_KEY)
  python3 scripts/topup.py --dry-run  # reads Buffer, prints the plan, creates and writes nothing
Never prints the API key. Standard library only.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POSTS_FILE = os.path.join(ROOT, "posts", "posts.json")
STATE_FILE = os.path.join(ROOT, "state.json")
CONFIG_FILE = os.path.join(ROOT, "config.json")
API_URL = "https://api.buffer.com"
QUEUED_STATUSES = ("scheduled", "sending", "needs_approval")
SENT_STATUSES = ("sent", "sending")
FALLBACK_WINDOW = dt.timedelta(minutes=20)
# Do not publish-now anything due before 19:30 UK on 23 Dec 2026.
FALLBACK_FROM = dt.datetime(2026, 12, 23, 19, 30, tzinfo=ZoneInfo("Europe/London"))
DEFAULT_CHANNELS = ["x", "threads"]
DEFAULT_THREADS_TOPIC = "AI Threads"
THREADS_TOPIC_MAX = 50
LONDON = ZoneInfo("Europe/London")
# First London clock hour that is NOT sent to the x channel. 16 keeps 15:30 and skips 16:00.
DEFAULT_X_CUTOFF_HOUR_LONDON = 16
# Niche: AI automation, AI agents, AI agencies, AI itself, and some general tech.
NICHE_RE = re.compile(
    r"\b(ai|agents?|automation|automations|n8n|zapier|pipedream|activepieces|"
    r"chatbots?|workflows?|llms?|models?|crm)\b",
    re.IGNORECASE,
)
MAKE_RE = re.compile(r"\bMake\b")
# Primary off-niche frames. A passing travel or life example is still allowed
# when the post is clearly about AI automation or agents.
OFF_NICHE_RE = re.compile(
    r"\b(travel planning|travel planner|ai travel|itinerary|last train|"
    r"evening trip|replans a trip|food shop|meal plan|weekly food|"
    r"hotel check in|near the airport)\b",
    re.IGNORECASE,
)
# Scheduler slots only. The owner posts separately at 13:00 UK.
ALLOWED_SLOTS = {
    "threads": {(8, 30), (19, 0)},
    "x": {(9, 0), (18, 0)},
}

POSTS_Q = """
query($org: OrganizationId!, $ch: [ChannelId!], $after: String) {
  posts(first: 100, after: $after, input: {organizationId: $org, filter: {channelIds: $ch}}) {
    edges { node { id status dueAt channelId text } }
    pageInfo { hasNextPage endCursor }
  }
}"""

CREATE_M = """
mutation($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess { post { id status dueAt channelId } }
    ... on MutationError { message }
  }
}"""

EDIT_M = """
mutation($input: EditPostInput!) {
  editPost(input: $input) {
    __typename
    ... on PostActionSuccess { post { id status dueAt channelId text } }
    ... on MutationError { message }
  }
}"""

DELETE_M = """
mutation($input: DeletePostInput!) {
  deletePost(input: $input) {
    __typename
    ... on DeletePostSuccess { id }
    ... on MutationError { message }
  }
}"""


def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def log(msg):
    print(f"{now_utc().strftime('%Y-%m-%d %H:%M:%S')}Z {msg}", flush=True)


def load_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def gql(key, query, variables=None):
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    req = urllib.request.Request(API_URL, data=body, method="POST", headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:400]}")
    if data.get("errors"):
        raise RuntimeError("GraphQL errors: " + json.dumps(data["errors"])[:400])
    return data["data"]


def parse_time(s):
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError(f"time {s!r} has no UTC offset")
    return t.astimezone(dt.timezone.utc)


def minute(t):
    return t.replace(second=0, microsecond=0)


def norm(text):
    return " ".join((text or "").split())


def first_line(text):
    for ln in (text or "").strip().splitlines():
        if ln.strip():
            return " ".join(ln.split())
    return ""


def niche_ok(text):
    """True when the post stays inside the AI automation / agents / tech niche."""
    raw = text or ""
    if not (NICHE_RE.search(raw) or MAKE_RE.search(raw)):
        return False
    if OFF_NICHE_RE.search(raw):
        return False
    return True


def threads_topic(post_topic, default):
    """One Threads topic label, at most 50 characters. A per-post topic overrides the default."""
    chosen = post_topic if isinstance(post_topic, str) and post_topic.strip() else default
    if not isinstance(chosen, str) or not chosen.strip():
        chosen = DEFAULT_THREADS_TOPIC
    return chosen.strip()[:THREADS_TOPIC_MAX]


def x_cutoff_hour(raw):
    """London clock hour at which the x channel stops, or None to schedule every X post.

    16 means a post at 15:30 Europe/London is scheduled on X and a post at 16:00 is not.
    None, or 24, turns the cutoff off. The comparison uses Europe/London, so GMT and BST
    both follow the London clock rather than the UTC offset stored on the post.
    """
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"x_cutoff_hour_london must be an integer 0..24, got {raw!r}")
    if raw < 0 or raw > 24:
        raise ValueError(f"x_cutoff_hour_london must be an integer 0..24, got {raw}")
    if raw == 24:
        return None
    return raw


def allowed_slot(channel, due):
    """True when this channel may receive a scheduler post at this London clock time."""
    allowed = ALLOWED_SLOTS.get(channel)
    if not allowed:
        return False
    local = due.astimezone(LONDON)
    return (local.hour, local.minute) in allowed


def schedules_on_x(due, cutoff_hour):
    """True when `due` is strictly before cutoff_hour:00 in Europe/London."""
    if cutoff_hour is None:
        return True
    local = due.astimezone(LONDON)
    return local.timetz().replace(tzinfo=None) < dt.time(cutoff_hour, 0)


def select_channels(requested, due, known_channels, x_cutoff):
    """Channels to schedule for one planned post.

    Returns (selected, unknown, x_skipped). x_skipped is 1 when this post listed x
    and the London time is at or after the cutoff, otherwise 0.
    """
    selected, unknown = [], []
    x_skipped = 0
    for ch in requested or DEFAULT_CHANNELS:
        if ch not in known_channels:
            unknown.append(ch)
            continue
        if ch == "x" and not schedules_on_x(due, x_cutoff):
            x_skipped += 1
            continue
        selected.append(ch)
    return selected, unknown, x_skipped


def fetch_buffer_posts(key, org, channel_ids):
    out, after, calls = [], None, 0
    while True:
        d = gql(key, POSTS_Q, {"org": org, "ch": channel_ids, "after": after})["posts"]
        calls += 1
        out += [e["node"] for e in d["edges"]]
        if not d["pageInfo"]["hasNextPage"]:
            return out, calls
        after = d["pageInfo"]["endCursor"]


class ChannelIndex:
    """What Buffer already holds on one channel, for duplicate checks."""

    def __init__(self, posts):
        self.posts = posts
        self.by_id = {p["id"]: p for p in posts}
        self.texts = {}
        self.slots = {}
        for p in posts:
            self.add(p)

    def add(self, p):
        self.texts.setdefault(norm(p["text"]), p)
        if p.get("dueAt"):
            self.slots.setdefault((minute(parse_time(p["dueAt"])), first_line(p["text"])), p)

    def find(self, text, due):
        return self.texts.get(norm(text)) or self.slots.get((minute(due), first_line(text)))

    def find_recorded(self, ent, text, due):
        """Match a recorded post by its saved Buffer id first, then by text."""
        bid = (ent or {}).get("buffer_post_id")
        if bid and bid in self.by_id:
            return self.by_id[bid]
        return self.find(text, due)

    def queued(self):
        return sum(1 for p in self.posts if p["status"] in QUEUED_STATUSES)

    def sent_match(self, text, buffer_id=None):
        if buffer_id and buffer_id in self.by_id and self.by_id[buffer_id]["status"] in SENT_STATUSES:
            return self.by_id[buffer_id]
        for p in self.posts:
            if p["status"] in SENT_STATUSES and norm(p["text"]) == norm(text):
                return p
        return None


def london_clock(due_or_stamp):
    if isinstance(due_or_stamp, str):
        due_or_stamp = parse_time(due_or_stamp)
    return due_or_stamp.astimezone(LONDON)


def is_thirteen_hundred(post):
    if not post or not post.get("dueAt"):
        return False
    local = london_clock(post["dueAt"])
    return local.hour == 13 and local.minute == 0


def fallback_eligible(due, now):
    if london_clock(due) < FALLBACK_FROM:
        return False
    return (due - FALLBACK_WINDOW) <= now <= (due + FALLBACK_WINDOW)


def sync_queued_text(key, found, text, skey, dry, errors):
    """If a queued posts.json post has different Buffer text, edit it in place."""
    if found is None or norm(found.get("text")) == norm(text):
        return
    if is_thirteen_hundred(found):
        log(f"NOTE {skey}: repo text differs from Buffer id={found['id']}, but that post is a 13:00 post. Not editing.")
        return
    if found.get("status") not in QUEUED_STATUSES:
        log(f"NOTE {skey}: repo text differs from Buffer id={found['id']} status={found.get('status')}. Not editing a post that is not queued.")
        return
    if dry:
        log(f"DRY-RUN EDIT {skey}: would update Buffer id={found['id']} text in place")
        return
    try:
        res = gql(key, EDIT_M, {"input": {"id": found["id"], "text": text}})["editPost"]
    except Exception as e:
        log(f"NOTE {skey}: repo text differs from Buffer id={found['id']}; edit failed: {e}")
        errors.append(f"{skey}: edit failed: {e}")
        return
    if res.get("__typename") == "PostActionSuccess":
        found["text"] = text
        log(f"EDIT {skey}: updated Buffer id={found['id']} text in place")
        return
    log(f"NOTE {skey}: repo text differs from Buffer id={found['id']}; edit refused: "
        f"{res.get('__typename')} {res.get('message')}")
    errors.append(f"{skey}: edit refused: {res.get('__typename')} {res.get('message')}")


def delete_queued_off_slot(key, index, entries, planned_ids, dry, errors):
    """Delete queued scheduler posts that are no longer in an allowed slot.

    Only posts recorded in state.json are touched. 13:00 posts and any Buffer
    post this scheduler did not create are left alone.
    """
    deleted = 0
    state_changed = False
    by_id = {}
    for idx in index.values():
        by_id.update(idx.by_id)
    for skey, ent in list(entries.items()):
        if "|" not in skey:
            continue
        pid, ch = skey.split("|", 1)
        bid = (ent or {}).get("buffer_post_id")
        if not bid or bid not in by_id:
            continue
        found = by_id[bid]
        if is_thirteen_hundred(found):
            log(f"NOTE {skey}: Buffer id={bid} is a 13:00 post. Not deleting.")
            continue
        if found.get("status") not in QUEUED_STATUSES:
            continue
        due = None
        if found.get("dueAt"):
            due = parse_time(found["dueAt"])
        elif ent.get("due_at"):
            due = parse_time(ent["due_at"])
        off_slot = due is None or not allowed_slot(ch, due)
        removed = pid not in planned_ids
        if not off_slot and not removed:
            continue
        if dry:
            log(f"DRY-RUN DELETE {skey}: would delete Buffer id={bid}")
            deleted += 1
            continue
        try:
            res = gql(key, DELETE_M, {"input": {"id": bid}})["deletePost"]
        except Exception as e:
            log(f"NOTE {skey}: delete failed for Buffer id={bid}: {e}")
            errors.append(f"{skey}: delete failed: {e}")
            continue
        if res.get("__typename") == "DeletePostSuccess":
            found["status"] = "deleted"
            ent["status"] = "deleted"
            ent["state"] = "deleted"
            state_changed = True
            deleted += 1
            log(f"DELETE {skey}: deleted Buffer id={bid}")
            continue
        log(f"NOTE {skey}: delete refused for Buffer id={bid}: "
            f"{res.get('__typename')} {res.get('message')}")
        errors.append(f"{skey}: delete refused: {res.get('__typename')} {res.get('message')}")
    return deleted, state_changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="plan only, create and write nothing")
    args = ap.parse_args()
    dry = args.dry_run or os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")

    key = os.environ.get("BUFFER_API_KEY", "").strip()
    if not key:
        log("ERROR: BUFFER_API_KEY is not set. Add it as a repository secret named BUFFER_API_KEY.")
        return 2

    cfg = load_json(CONFIG_FILE)
    org = cfg["organization_id"]
    channels = cfg["channels"]
    max_queue = int(cfg.get("max_queue_per_channel", 10))
    lead = dt.timedelta(minutes=int(cfg.get("min_lead_minutes", 10)))
    limits = cfg.get("char_limits", {})
    default_topic = threads_topic(None, cfg.get("threads_topic", DEFAULT_THREADS_TOPIC))
    config_problem = None
    try:
        x_cutoff = x_cutoff_hour(cfg.get("x_cutoff_hour_london", DEFAULT_X_CUTOFF_HOUR_LONDON))
    except ValueError as e:
        config_problem = f"{e}; using {DEFAULT_X_CUTOFF_HOUR_LONDON}"
        x_cutoff = DEFAULT_X_CUTOFF_HOUR_LONDON

    data = load_json(POSTS_FILE)
    planned = data["posts"] if isinstance(data, dict) else data
    state = load_json(STATE_FILE, {"version": 1, "entries": {}})
    entries = state.setdefault("entries", {})

    problems = []
    if config_problem:
        problems.append(config_problem)
    items = []  # (due, post_id, channel, text)
    topic_overrides = {}
    seen_ids = set()
    x_skipped = 0
    for p in planned:
        pid = p.get("id") or ""
        try:
            due = parse_time(p["at"])
        except Exception as e:
            problems.append(f"{pid or p.get('at')}: bad time ({e})")
            continue
        if not pid:
            pid = "p-" + due.strftime("%Y%m%d-%H%M")
        if pid in seen_ids:
            problems.append(f"{pid}: duplicate id in posts file, skipped")
            continue
        seen_ids.add(pid)
        if isinstance(p.get("topic"), str) and p["topic"].strip():
            topic_overrides[pid] = threads_topic(p["topic"], default_topic)
        selected, unknown, skipped_here = select_channels(p.get("channels"), due, channels, x_cutoff)
        x_skipped += skipped_here
        for ch in unknown:
            problems.append(f"{pid}: unknown channel {ch!r}, skipped")
        if due > now_utc() and not niche_ok(p.get("text")):
            problems.append(f"{pid}: off niche, skipped")
            continue
        for ch in selected:
            if due > now_utc() and not allowed_slot(ch, due):
                problems.append(f"{pid}: {ch} slot {london_clock(due).strftime('%H:%M')} UK is not an allowed scheduler slot, skipped")
                continue
            lim = limits.get(ch)
            if lim and len(p["text"]) > lim:
                problems.append(f"{pid}: {len(p['text'])} chars is over the {ch} limit of {lim}, skipped")
                continue
            items.append((due, pid, ch, p["text"]))
    items.sort(key=lambda x: (x[0], x[1], x[2]))

    buffer_posts, reads = fetch_buffer_posts(key, org, list(channels.values()))
    index = {name: ChannelIndex([b for b in buffer_posts if b["channelId"] == cid])
             for name, cid in channels.items()}
    now = now_utc()
    planned_ids = {p.get("id") for p in planned if p.get("id")}
    errors = []
    deleted, deleted_state = delete_queued_off_slot(key, index, entries, planned_ids, dry, errors)
    state_changed = deleted_state
    if deleted and not dry:
        buffer_posts, extra_reads = fetch_buffer_posts(key, org, list(channels.values()))
        reads += extra_reads
        index = {name: ChannelIndex([b for b in buffer_posts if b["channelId"] == cid])
                 for name, cid in channels.items()}

    todo = {name: [] for name in channels}
    fallback = {name: [] for name in channels}
    stats = {name: {"already": 0, "past": 0, "attention": 0} for name in channels}
    for due, pid, ch, text in items:
        skey = f"{pid}|{ch}"
        idx = index[ch]
        ent = entries.get(skey)
        found = idx.find_recorded(ent, text, due)
        sent = idx.sent_match(text, (ent or {}).get("buffer_post_id"))
        if sent is not None or (ent is not None and ent.get("status") == "sent"):
            stats[ch]["already"] += 1
            if ent is not None and sent is not None and not dry:
                if ent.get("buffer_post_id") != sent["id"] or ent.get("status") != "sent":
                    ent["buffer_post_id"] = sent["id"]
                    ent["status"] = "sent"
                    state_changed = True
            continue
        if found is not None:
            sync_queued_text(key, found, text, skey, dry, errors)
        if ent is not None:
            # Recorded earlier. Match by saved Buffer id first so a text edit is not treated as a deletion.
            if found is not None and ent.get("buffer_post_id") != found["id"]:
                ent["buffer_post_id"] = found["id"]
                state_changed = True
            if found is not None and ent.get("status") != found["status"]:
                ent["status"] = found["status"]
                state_changed = True
            if found is not None and ent.get("state") == "pending":
                ent["state"] = "created"
                state_changed = True
            if found is None and ent.get("state") == "pending":
                # A previous run marked it pending but Buffer does not have it: the create failed.
                if due > now + lead:
                    todo[ch].append((due, pid, ch, text))
                elif fallback_eligible(due, now):
                    fallback[ch].append((due, pid, ch, text))
                else:
                    stats[ch]["past"] += 1
                continue
            if found is None and ent.get("state") == "created" and due > now:
                stats[ch]["attention"] += 1
                log(f"NOTE {skey}: recorded as scheduled but not found in Buffer (deleted there?). Not recreating.")
            if found is None and fallback_eligible(due, now):
                fallback[ch].append((due, pid, ch, text))
                continue
            stats[ch]["already"] += 1
            continue
        if found is not None:
            stats[ch]["already"] += 1
            if not dry:
                entries[skey] = {"state": "created", "buffer_post_id": found["id"], "status": found["status"],
                                 "due_at": due.isoformat(), "source": "found_in_buffer",
                                 "recorded_at": now.isoformat(timespec="seconds")}
                state_changed = True
            continue
        if due <= now + lead:
            if fallback_eligible(due, now):
                fallback[ch].append((due, pid, ch, text))
            else:
                stats[ch]["past"] += 1
            continue
        todo[ch].append((due, pid, ch, text))

    creates = 0
    summary = []
    for ch, cid in channels.items():
        idx = index[ch]
        queued_before = idx.queued()
        slots = max(0, max_queue - queued_before)
        scheduled = []
        for due, pid, _, text in todo[ch][:slots]:
            due_s = due.strftime("%Y-%m-%dT%H:%M:%S.000Z")
            label = due.strftime("%Y-%m-%d %H:%M UTC")
            if dry:
                scheduled.append(label + " (dry-run)")
                continue
            skey = f"{pid}|{ch}"
            entries[skey] = {"state": "pending", "due_at": due.isoformat(),
                             "recorded_at": now_utc().isoformat(timespec="seconds")}
            save_json(STATE_FILE, state)
            state_changed = True
            inp = {"channelId": cid, "text": text, "assets": [], "mode": "customScheduled",
                   "schedulingType": "automatic", "needsApproval": False, "dueAt": due_s}
            if ch == "threads":
                inp["metadata"] = {"threads": {"type": "post", "topic": topic_overrides.get(pid, default_topic)}}
            creates += 1
            try:
                res = gql(key, CREATE_M, {"input": inp})["createPost"]
            except Exception as e:
                # Unknown outcome. Leave it pending: the next run looks in Buffer before retrying.
                errors.append(f"{ch} {label}: {e}")
                break
            if res.get("__typename") == "PostActionSuccess" and res["post"]["channelId"] == cid:
                post = res["post"]
                entries[skey] = {"state": "created", "buffer_post_id": post["id"], "status": post["status"],
                                 "due_at": due.isoformat(), "recorded_at": now_utc().isoformat(timespec="seconds")}
                save_json(STATE_FILE, state)
                idx.add({"id": post["id"], "status": post["status"], "dueAt": post["dueAt"],
                         "channelId": cid, "text": text})
                scheduled.append(f"{label} id={post['id']}")
            else:
                # Buffer refused it, so nothing was created. Drop the pending mark so it can be retried.
                entries.pop(skey, None)
                save_json(STATE_FILE, state)
                errors.append(f"{ch} {label}: {res.get('__typename')} {res.get('message')}")
                break
        # Publish immediately when the queue is full, and also when a post is already
        # due, was never sent, and is not queued. A free slot cannot schedule a post
        # whose time has passed or is inside the lead window.
        waiting_items = todo[ch][slots:]
        publish_now = []
        seen_fallback = set()
        candidates = list(fallback[ch])
        if slots == 0:
            candidates += [item for item in waiting_items if fallback_eligible(item[0], now)]
        for due, pid, _, text in candidates:
            if slots > 0 and due > now:
                continue
            skey = f"{pid}|{ch}"
            if skey in seen_fallback:
                continue
            seen_fallback.add(skey)
            publish_now.append((due, pid, ch, text))
        published = []
        for due, pid, _, text in publish_now:
            skey = f"{pid}|{ch}"
            label = due.strftime("%Y-%m-%d %H:%M UTC")
            if entries.get(skey, {}).get("status") == "sent" or idx.sent_match(text, entries.get(skey, {}).get("buffer_post_id")):
                log(f"NOTE {skey}: already sent. Not publishing again.")
                continue
            if idx.find(text, due) is not None:
                log(f"NOTE {skey}: already queued in Buffer. Not publishing now.")
                continue
            if dry:
                log(f"DRY-RUN PUBLISH-NOW {skey}: due {label}, no free slot, would shareNow")
                published.append(label + " shareNow (dry-run)")
                continue
            entries[skey] = {"state": "pending", "due_at": due.isoformat(),
                             "recorded_at": now_utc().isoformat(timespec="seconds")}
            save_json(STATE_FILE, state)
            state_changed = True
            inp = {"channelId": cid, "text": text, "assets": [], "mode": "shareNow",
                   "schedulingType": "automatic", "needsApproval": False}
            if ch == "threads":
                inp["metadata"] = {"threads": {"type": "post", "topic": topic_overrides.get(pid, default_topic)}}
            creates += 1
            try:
                res = gql(key, CREATE_M, {"input": inp})["createPost"]
            except Exception as e:
                errors.append(f"{ch} {label} shareNow: {e}")
                break
            if res.get("__typename") == "PostActionSuccess" and res["post"]["channelId"] == cid:
                post = res["post"]
                entries[skey] = {"state": "created", "buffer_post_id": post["id"], "status": "sent",
                                 "due_at": due.isoformat(), "source": "publish_now",
                                 "recorded_at": now_utc().isoformat(timespec="seconds")}
                save_json(STATE_FILE, state)
                idx.add({"id": post["id"], "status": post.get("status") or "sent", "dueAt": post.get("dueAt"),
                         "channelId": cid, "text": text})
                published.append(f"{label} shareNow id={post['id']}")
                log(f"PUBLISH-NOW {skey}: shareNow id={post['id']}")
            else:
                entries.pop(skey, None)
                save_json(STATE_FILE, state)
                errors.append(f"{ch} {label} shareNow: {res.get('__typename')} {res.get('message')}")
                break
        waiting = max(0, len(todo[ch]) - len(scheduled))
        s = stats[ch]
        cutoff_note = ""
        if ch == "x" and x_cutoff is not None:
            cutoff_note = f" skipped_at_or_after_{x_cutoff:02d}00_london={x_skipped}"
        summary.append(f"{ch}: queued_before={queued_before} slots={slots} scheduled_now={len(scheduled)} "
                       f"already_in_buffer_or_state={s['already']} missed_or_too_close={s['past']} "
                       f"waiting_for_slot={waiting}{cutoff_note}"
                       + (" | " + "; ".join(scheduled) if scheduled else "")
                       + (" | publish_now " + "; ".join(published) if published else ""))

    if state_changed and not dry:
        save_json(STATE_FILE, state)

    cutoff_note = "x_cutoff=off" if x_cutoff is None else f"x_cutoff={x_cutoff:02d}:00 Europe/London"
    log(("DRY-RUN " if dry else "") + f"reads={reads} creates={creates} deleted={deleted} {cutoff_note}")
    for line in summary:
        log(line)
    for p in problems:
        log("PROBLEM " + p)
    for e in errors:
        log("ERROR " + e)
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"state_changed={'true' if state_changed and not dry else 'false'}\n")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
