#!/usr/bin/env python3
"""Keep Buffer's X and Threads queues topped up from posts/posts.json.

Runs on a GitHub Actions schedule. Each run:
  1. reads every post Buffer knows about on the X and Threads channels (one read query),
  2. works out which planned posts are already queued or already sent (in Buffer, or in state.json),
  3. schedules the next due planned posts, earliest first, but never adds a post
     when a channel already holds MAX_TOTAL_SCHEDULED_PER_CHANNEL scheduled posts
     from any source (Buffer Free allows 10; the owner's 1 PM queue needs the rest),
  4. records what it scheduled in state.json so nothing is ever posted twice.

Duplicate safety:
  * a planned post/channel is matched first by the Buffer id saved in state.json,
    then by the same text, or at the same minute with the same first line,
  * if a queued Buffer post was edited outside the scheduler, the Buffer text wins
    and is written back to posts.json; 13:00 posts and posts not defined in
    posts.json are never edited,
  * if posts.json was rewritten by the scheduler and Buffer still holds the last
    text this scheduler wrote, Buffer is updated to the new posts.json text,
  * the state entry is written as "pending" BEFORE the create call, so if a run dies
    mid-way the next run checks Buffer rather than blindly creating again,
  * posts whose time has passed, or is less than min_lead_minutes away, are never scheduled,
  * if a posts.json post from 24 Dec 2026 onward is due within 20 minutes, or became
    due in the last 20 minutes, was never sent, and is not queued because the channel
    has no free slot, it is published immediately with shareNow,
  * the x channel is skipped when the post's Europe/London time is at or after
    x_cutoff_hour_london (default 16:00). Threads still gets every slot. Evening
    posts stay in posts.json for Threads and the X Community workflow,
  * a future post is skipped if it is off niche. The niche is how AI agents
    and automation work, general tech such as LLMs, tokens, context windows,
    data centres, GPUs, caching, APIs, cloud and chips, and using AI to
    become smarter: learning faster, studying, testing yourself, thinking
    more clearly, and checking an AI answer against sources. About 55% of
    posts explain agent and automation mechanics, about 33% explain how AI
    and tech work, and about 12% sit in the become smarter share.
    Refund, return, form, receptionist, booking, delivery and travel topics
    are blocked even when AI is mentioned. Posts about saving time,
    efficiency, productivity, or why to automate are also skipped,
  * a future post is also skipped if it breaks the content rules: save worthy
    checklists or how it works explainers, about 1 in 3 posts ending on a
    question, myth versus fact used sometimes, formats rotated so the same
    format does not repeat on consecutive slots on one platform, rankings
    only occasionally, no Let me explain, no haha, no links, no personal views,
  * unpublished posts are also skipped when two of them share the same closing
    line, or the same first four words of the first line,
  * only four scheduler slots are ever pushed to Buffer: Threads 08:30 and 19:00
    UK, X 09:00 and 18:00 UK. The owner's 13:00 UK posts are left alone. Queued
    scheduler posts in any other slot are deleted,
  * each channel is counted in full, including posts this scheduler did not
    create. A post is never added when that total is already 6. If this
    scheduler holds more than 6 scheduled posts on a channel, its furthest
    future posts are deleted until the total is 6 and those posts are marked
    unqueued in posts.json. 13:00 posts, LinkedIn posts, and posts this
    scheduler did not create are never deleted.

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
# Niche: how AI agents and automation work, general tech,
# and using AI to become smarter (learning, studying, testing yourself).
NICHE_RE = re.compile(
    r"\b(ai|agents?|automation|automations|n8n|zapier|pipedream|activepieces|"
    r"chatbots?|workflows?|llms?|models?|crm|tokens?|prompts?|"
    r"gpus?|cpus?|chips?|caches?|caching|cached|apis?|cloud|"
    r"data centres?|data centers?|servers?|context windows?|"
    r"neural|inference|datasets?|embeddings?|latency|"
    r"webhooks?|queues?|retries|retry|idempoten(?:t|cy)|guardrails?|"
    r"learn(?:ing)?|study(?:ing)?|revise|revision|quiz|"
    r"sources?|thinking)\b",
    re.IGNORECASE,
)
MAKE_RE = re.compile(r"\bMake\b")
# Off-niche topics stay blocked even when the post also mentions AI.
OFF_NICHE_RE = re.compile(
    r"\b(refunds?|returns policy|product returns?|gift returns?|"
    r"return a |returning a |returns form|forms?|receptionists?|"
    r"bookings?|booked|deliver(?:y|ies)|"
    r"travel planning|travel planner|ai travel|business travel|"
    r"holiday travel|itinerary|last train|evening trip|replans a trip|"
    r"food shop|meal plan|weekly food|hotel check in|near the airport|"
    r"restaurants?|household admin)\b",
    re.IGNORECASE,
)
# Scheduler slots only. The owner posts separately at 13:00 UK.
ALLOWED_SLOTS = {
    "threads": {(8, 30), (19, 0)},
    "x": {(9, 0), (18, 0)},
}
# Buffer Free holds 10 scheduled posts per channel. The owner's separate 1 PM
# queue (reclaivo/reclaivo tools/post_queue.py) only posts when a channel has
# fewer than 7 scheduled posts. Count every scheduled post on the channel, from
# any source, and never add when the total is already 6, so at least 4 of the
# 10 slots stay free for that 1 PM queue.
MAX_TOTAL_SCHEDULED_PER_CHANNEL = 6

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


CONTENT_BLOCK_RE = re.compile(
    r"(let me explain|\bhaha+\b|https?://|www\.|"
    r"\b(my view|i think|i would|i prefer|i like)\b|"
    r"which would you start with\?|"
    r"\b(save time|saves time|saving time|saved time|"
    r"efficiency|efficient|productivity|productive|"
    r"why you should automate|why automate)\b)",
    re.IGNORECASE,
)


def last_line(text):
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def ends_with_question(text):
    return last_line(text).endswith("?")


def detect_format(text):
    """Rough format label used to keep consecutive slots from repeating."""
    raw = text or ""
    low = raw.lower()
    first = first_line(raw).lower()
    if (
        "most people think" in low
        or "it is easy to assume" in low
        or "a common myth" in low
        or "many people expect" in low
        or "the usual story" in low
        or "a common myth" in low
        or "widely taken as" in low
        or "widely treated as" in low
    ):
        return "myth"
    if "ranked" in first or first.endswith("ranked") or "ranking" in first:
        return "ranking"
    if re.search(r"(?m)^1\. ", raw):
        return "checklist"
    if "how it works" in low or first.startswith("how ") or "explainer" in first:
        return "explainer"
    return "observation"


def content_ok(text):
    """True when a future post follows the published content rules."""
    raw = text or ""
    if CONTENT_BLOCK_RE.search(raw):
        return False
    if ";" in raw or "!" in raw or "#" in raw:
        return False
    stripped = re.sub(r"@\w+", "", raw)
    stripped = re.sub(r"https?://\S+", "", stripped)
    if "-" in stripped or "—" in raw or "–" in raw:
        return False
    return True


def first_four_words(text):
    words = first_line(text).split()
    return " ".join(words[:4]).lower()


def closing_line(text):
    return last_line(text).lower()


def uniqueness_failures(posts, now):
    """Return ids of unpublished posts that share a closing line or first four words."""
    future = []
    for post in posts:
        try:
            due = parse_time(post["at"])
        except Exception:
            continue
        if due > now:
            future.append(post)
    openers = {}
    closers = {}
    bad = set()
    for post in future:
        pid = post.get("id") or ""
        opener = first_four_words(post.get("text"))
        closer = closing_line(post.get("text"))
        if opener:
            openers.setdefault(opener, []).append(pid)
        if closer:
            closers.setdefault(closer, []).append(pid)
    for group in list(openers.values()) + list(closers.values()):
        if len(group) > 1:
            bad.update(group)
    return bad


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


# Slot timer wakes this long after the London slot so Buffer has a moment to send.
SLOT_WAKE_AFTER = dt.timedelta(minutes=1)
# Stay under the GitHub Actions 6 hour job limit.
MAX_SLOT_SLEEP = dt.timedelta(hours=5, minutes=45)


def allowed_slot_clocks():
    """Unique (hour, minute) pairs from ALLOWED_SLOTS, the single source of slot times."""
    clocks = set()
    for slots in ALLOWED_SLOTS.values():
        clocks.update(slots)
    return clocks


def london_slot_datetime(day, hour, minute):
    """Aware Europe/London datetime for a civil clock time on `day`."""
    return dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=LONDON)


def next_slot_london(now=None):
    """Next ALLOWED_SLOTS instant whose wake time (slot + 1 minute) is still ahead.

    Uses Europe/London so GMT and BST both follow the London clock. A slot stays
    current until one minute after it, which is when the slot timer wakes.
    """
    if now is None:
        now = now_utc()
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now_abs = now.astimezone(dt.timezone.utc)
    london_now = now.astimezone(LONDON)
    clocks = sorted(allowed_slot_clocks())
    if not clocks:
        raise RuntimeError("ALLOWED_SLOTS is empty")
    for day_offset in range(0, 8):
        day = (london_now + dt.timedelta(days=day_offset)).date()
        for hour, minute in clocks:
            slot = london_slot_datetime(day, hour, minute)
            if slot.astimezone(dt.timezone.utc) + SLOT_WAKE_AFTER > now_abs:
                return slot
    raise RuntimeError("no upcoming scheduler slot in the next week")


def slot_channels(slot):
    """Channels that publish at this London slot, from ALLOWED_SLOTS."""
    local = slot.astimezone(LONDON)
    clock = (local.hour, local.minute)
    return sorted(ch for ch, slots in ALLOWED_SLOTS.items() if clock in slots)


def plan_slot_wait(now=None, max_sleep=None):
    """How long the slot timer should sleep, and whether that sleep reaches the slot."""
    if now is None:
        now = now_utc()
    if max_sleep is None:
        max_sleep = MAX_SLOT_SLEEP
    slot = next_slot_london(now)
    wake = slot + SLOT_WAKE_AFTER
    delay = (wake.astimezone(dt.timezone.utc) - now.astimezone(dt.timezone.utc)).total_seconds()
    if delay < 0:
        delay = 0.0
    max_seconds = max_sleep.total_seconds()
    capped = delay > max_seconds
    if capped:
        sleep_seconds = int(max_seconds)
    else:
        sleep_seconds = int(delay)
        if sleep_seconds < delay:
            sleep_seconds += 1
    return {
        "slot": slot,
        "wake": wake,
        "sleep_seconds": sleep_seconds,
        "capped": capped,
        "reached_slot": not capped,
        "channels": slot_channels(slot),
    }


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


def recorded_scheduler_text(ent):
    """Last text this scheduler wrote to Buffer, if it was stored."""
    raw = (ent or {}).get("text")
    return raw if isinstance(raw, str) else None


def buffer_edit_is_manual(found, planned_text, ent):
    """True when Buffer text differs from posts.json and from the last scheduler write."""
    if found is None:
        return False
    buffer_text = found.get("text") or ""
    if norm(buffer_text) == norm(planned_text):
        return False
    recorded = recorded_scheduler_text(ent)
    if recorded is None:
        # No stored scheduler text yet. A mismatch is treated as a scheduler rewrite
        # unless Buffer still holds text that posts.json no longer has AND the
        # post was never created by this scheduler. Callers pass the state entry.
        return False
    return norm(buffer_text) != norm(recorded)


def apply_buffer_text_to_posts(planned, pid, buffer_text):
    """Copy Buffer text into the matching posts.json entry. Returns True if changed."""
    for post in planned:
        if post.get("id") == pid:
            if post.get("text") != buffer_text:
                post["text"] = buffer_text
                return True
            return False
    return False


def set_post_queued(planned, pid, queued):
    """Mark a posts.json entry queued or unqueued. Never changes post text."""
    for post in planned:
        if post.get("id") == pid:
            if post.get("queued") is queued:
                return False
            post["queued"] = queued
            return True
    return False


def scheduler_owned_ids(entries, channel):
    """Buffer ids this scheduler created on one channel."""
    owned = set()
    suffix = "|" + channel
    for skey, ent in (entries or {}).items():
        if not skey.endswith(suffix):
            continue
        if (ent or {}).get("state") == "deleted":
            continue
        if (ent or {}).get("source") == "found_in_buffer":
            continue
        bid = (ent or {}).get("buffer_post_id")
        if bid:
            owned.add(bid)
    return owned


def posts_to_trim(queued_posts, owned_ids, cap=MAX_TOTAL_SCHEDULED_PER_CHANNEL):
    """Furthest-future scheduler posts to delete so the channel total can fall to cap.

    Only posts this scheduler created are eligible. 13:00 posts stay. If this
    scheduler holds cap or fewer scheduled posts, nothing is deleted even when
    other sources have filled the channel.
    """
    owned = []
    for post in queued_posts:
        if post.get("id") not in owned_ids:
            continue
        if is_thirteen_hundred(post):
            continue
        owned.append(post)
    if len(owned) <= cap:
        return []
    total = len(queued_posts)
    owned.sort(key=lambda p: p.get("dueAt") or "", reverse=True)
    chosen = []
    for post in owned:
        if total <= cap:
            break
        chosen.append(post)
        total -= 1
    return chosen


def sync_queued_text(key, found, text, skey, dry, errors, ent=None, planned=None, pid=None):
    """Keep Buffer and posts.json aligned without overwriting a manual Buffer edit.

    If Buffer still has the last text this scheduler wrote, a posts.json rewrite
    is pushed to Buffer. If Buffer was edited outside the scheduler, Buffer wins
    and posts.json is updated. 13:00 posts are never edited.
    Returns (posts_changed, state_changed, planned_text_after_sync).
    """
    posts_changed = False
    state_changed = False
    if found is None:
        return posts_changed, state_changed, text
    buffer_text = found.get("text") or ""
    if norm(buffer_text) == norm(text):
        if ent is not None and recorded_scheduler_text(ent) != buffer_text and not dry:
            ent["text"] = buffer_text
            state_changed = True
        return posts_changed, state_changed, text
    if is_thirteen_hundred(found):
        log(f"NOTE {skey}: repo text differs from Buffer id={found['id']}, but that post is a 13:00 post. Not editing.")
        return posts_changed, state_changed, text
    if found.get("status") not in QUEUED_STATUSES:
        log(f"NOTE {skey}: repo text differs from Buffer id={found['id']} status={found.get('status')}. Not editing a post that is not queued.")
        return posts_changed, state_changed, text

    if buffer_edit_is_manual(found, text, ent):
        log(f"KEEP {skey}: Buffer id={found['id']} was edited outside the scheduler. Buffer text wins.")
        if dry:
            log(f"DRY-RUN KEEP {skey}: would write Buffer text back to posts.json")
            return posts_changed, state_changed, buffer_text
        if planned is not None and pid and apply_buffer_text_to_posts(planned, pid, buffer_text):
            posts_changed = True
        if ent is not None:
            ent["text"] = buffer_text
            state_changed = True
        found["text"] = buffer_text
        return posts_changed, state_changed, buffer_text

    if dry:
        log(f"DRY-RUN EDIT {skey}: would update Buffer id={found['id']} text in place")
        return posts_changed, state_changed, text
    try:
        res = gql(key, EDIT_M, {"input": {"id": found["id"], "text": text}})["editPost"]
    except Exception as e:
        log(f"NOTE {skey}: repo text differs from Buffer id={found['id']}; edit failed: {e}")
        errors.append(f"{skey}: edit failed: {e}")
        return posts_changed, state_changed, text
    if res.get("__typename") == "PostActionSuccess":
        found["text"] = text
        if ent is not None:
            ent["text"] = text
            state_changed = True
        log(f"EDIT {skey}: updated Buffer id={found['id']} text in place")
        return posts_changed, state_changed, text
    log(f"NOTE {skey}: repo text differs from Buffer id={found['id']}; edit refused: "
        f"{res.get('__typename')} {res.get('message')}")
    errors.append(f"{skey}: edit refused: {res.get('__typename')} {res.get('message')}")
    return posts_changed, state_changed, text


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


def trim_over_cap(key, index, entries, planned, dry, errors):
    """Drop this scheduler's furthest posts when it holds more than the cap.

    Counts every scheduled post on the channel. Deletes only posts recorded in
    state.json as created here. Never deletes 13:00 posts, LinkedIn posts, or
    anything this scheduler did not create. Trimmed posts are marked unqueued
    in posts.json so they can be added again later in date order.
    """
    deleted = 0
    state_changed = False
    posts_changed = False
    id_to_skey = {}
    for skey, ent in entries.items():
        bid = (ent or {}).get("buffer_post_id")
        if bid:
            id_to_skey[bid] = skey
    for ch, idx in index.items():
        if ch == "linkedin":
            continue
        queued_posts = [p for p in idx.posts if p.get("status") in QUEUED_STATUSES]
        owned_ids = scheduler_owned_ids(entries, ch)
        victims = posts_to_trim(queued_posts, owned_ids)
        for found in victims:
            bid = found["id"]
            skey = id_to_skey.get(bid, f"?|{ch}")
            pid = skey.split("|", 1)[0] if "|" in skey else ""
            due_label = ""
            if found.get("dueAt"):
                due_label = london_clock(found["dueAt"]).strftime("%Y-%m-%d %H:%M UK")
            if dry:
                log(f"DRY-RUN TRIM {skey}: would delete Buffer id={bid} {due_label}")
                deleted += 1
                continue
            try:
                res = gql(key, DELETE_M, {"input": {"id": bid}})["deletePost"]
            except Exception as e:
                log(f"NOTE {skey}: trim delete failed for Buffer id={bid}: {e}")
                errors.append(f"{skey}: trim delete failed: {e}")
                continue
            if res.get("__typename") == "DeletePostSuccess":
                found["status"] = "deleted"
                ent = entries.get(skey)
                if ent is not None:
                    ent["status"] = "deleted"
                    ent["state"] = "deleted"
                    state_changed = True
                if pid and set_post_queued(planned, pid, False):
                    posts_changed = True
                deleted += 1
                log(f"TRIM {skey}: deleted Buffer id={bid} {due_label}")
                continue
            log(f"NOTE {skey}: trim delete refused for Buffer id={bid}: "
                f"{res.get('__typename')} {res.get('message')}")
            errors.append(f"{skey}: trim delete refused: {res.get('__typename')} {res.get('message')}")
    return deleted, state_changed, posts_changed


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
    max_queue = MAX_TOTAL_SCHEDULED_PER_CHANNEL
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
    duplicate_ids = uniqueness_failures(planned, now_utc())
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
        if due > now_utc() and not content_ok(p.get("text")):
            problems.append(f"{pid}: content rules failed, skipped")
            continue
        if due > now_utc() and pid in duplicate_ids:
            problems.append(f"{pid}: duplicate closing line or first four words, skipped")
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
    posts_changed = False
    deleted, deleted_state = delete_queued_off_slot(key, index, entries, planned_ids, dry, errors)
    state_changed = deleted_state
    if deleted and not dry:
        buffer_posts, extra_reads = fetch_buffer_posts(key, org, list(channels.values()))
        reads += extra_reads
        index = {name: ChannelIndex([b for b in buffer_posts if b["channelId"] == cid])
                 for name, cid in channels.items()}
    trimmed, trimmed_state, trimmed_posts = trim_over_cap(
        key, index, entries, planned, dry, errors)
    deleted += trimmed
    state_changed = state_changed or trimmed_state
    posts_changed = posts_changed or trimmed_posts
    if trimmed and not dry:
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
            kept_posts, kept_state, text = sync_queued_text(
                key, found, text, skey, dry, errors, ent=ent, planned=planned, pid=pid)
            posts_changed = posts_changed or kept_posts
            state_changed = state_changed or kept_state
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
            if found is None and ent.get("state") == "deleted" and due > now + lead:
                # The scheduler itself removed this post when the slot was dropped.
                # If the slot is planned again, queue it. A hand deletion stays
                # unrecreated because that path leaves state as "created".
                todo[ch].append((due, pid, ch, text))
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
                                 "text": found.get("text") or text,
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
        # Count every scheduled post on the channel, from any source. Never add
        # when that total is already MAX_TOTAL_SCHEDULED_PER_CHANNEL.
        slots = 0 if queued_before >= max_queue else max(0, max_queue - queued_before)
        scheduled = []
        for due, pid, _, text in todo[ch][:slots]:
            due_s = due.strftime("%Y-%m-%dT%H:%M:%S.000Z")
            label = due.strftime("%Y-%m-%d %H:%M UTC")
            if dry:
                scheduled.append(label + " (dry-run)")
                continue
            skey = f"{pid}|{ch}"
            entries[skey] = {"state": "pending", "due_at": due.isoformat(),
                             "text": text,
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
                                 "due_at": due.isoformat(), "text": text,
                                 "recorded_at": now_utc().isoformat(timespec="seconds")}
                save_json(STATE_FILE, state)
                idx.add({"id": post["id"], "status": post["status"], "dueAt": post["dueAt"],
                         "channelId": cid, "text": text})
                if set_post_queued(planned, pid, True):
                    posts_changed = True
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
        # The box publisher (networking/box_publisher.py) publishes at slot time.
        # When config.json sets box_publisher_exclusive=true, Actions never shareNow,
        # so the two cannot both publish the same post.
        if cfg.get("box_publisher_exclusive") is True:
            candidates = []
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
                             "text": text,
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
                                 "text": text,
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

    if posts_changed and not dry:
        save_json(POSTS_FILE, data)
    if state_changed and not dry:
        save_json(STATE_FILE, state)

    horizon = now + dt.timedelta(days=3)
    for ch, idx in index.items():
        for buffered in idx.posts:
            if buffered.get("status") not in QUEUED_STATUSES or not buffered.get("dueAt"):
                continue
            due = parse_time(buffered["dueAt"])
            if due > horizon:
                continue
            match = None
            for planned_post in planned:
                try:
                    planned_due = parse_time(planned_post["at"])
                except Exception:
                    continue
                channels_for_post = planned_post.get("channels") or DEFAULT_CHANNELS
                if ch in channels_for_post and minute(planned_due) == minute(due):
                    match = planned_post
                    break
            if match is None:
                log(f"QUEUE {ch} {london_clock(due).strftime('%Y-%m-%d %H:%M')} UK "
                    f"id={buffered['id']} not in posts.json (left alone)")
                continue
            same = norm(buffered.get("text")) == norm(match.get("text"))
            log(f"QUEUE {ch} {london_clock(due).strftime('%Y-%m-%d %H:%M')} UK "
                f"{match.get('id')} match={'yes' if same else 'no'}")

    cutoff_note = "x_cutoff=off" if x_cutoff is None else f"x_cutoff={x_cutoff:02d}:00 Europe/London"
    log(("DRY-RUN " if dry else "") + f"reads={reads} creates={creates} deleted={deleted} {cutoff_note}")
    for line in summary:
        log(line)
    for ch, idx in index.items():
        log(f"FINAL {ch} scheduled={idx.queued()} cap={MAX_TOTAL_SCHEDULED_PER_CHANNEL}")
    for p in problems:
        log("PROBLEM " + p)
    for e in errors:
        log("ERROR " + e)
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"state_changed={'true' if (state_changed or posts_changed) and not dry else 'false'}\n")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
