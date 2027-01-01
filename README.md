# Social post scheduler

Keeps Buffer's X (@abyanhammad_) and Threads (@abyanhammad_) queues topped up from `posts/posts.json`,
so posts keep going out on schedule even when Grok Bot usage runs out.

Buffer's free plan holds 10 scheduled posts per channel. The GitHub Action **Buffer top-up** runs every
15 minutes, reads Buffer, and schedules the next due posts, earliest first. It counts every scheduled
post on the channel, from any source, and never adds a post when that total is already 6
(`MAX_TOTAL_SCHEDULED_PER_CHANNEL`). That leaves at least 4 slots free for the owner's 1 PM queue.
If this scheduler holds more than 6 scheduled posts on a channel, it deletes only its own furthest
future posts until the channel total is 6, and marks those posts unqueued in `posts/posts.json` so
they can be added again later in date order.

The posting schedule is three posts a day per platform, including the owner's own 13:00 UK post.
The scheduler keeps only these slots:
- Threads: 08:30 and 19:00 UK
- X: 09:00 and 18:00 UK

The top-up script never pushes any other slot to Buffer. Queued scheduler posts in a removed slot
are deleted. The 13:00 UK posts are left alone. Buffer posts the scheduler did not create are left alone.

GitHub's `*/15` cron is a backup. The **Slot timer** Action sleeps until 1 minute after the next
`ALLOWED_SLOTS` time in Europe/London (sleep capped at 5 h 45 min), dispatches Buffer top-up on
`main`, then dispatches itself again. Duplicate timer runs cannot publish twice: Buffer top-up
stays idempotent through `state.json`, Buffer text matches, and the `buffer-topup` concurrency group.

## Files

| File | Purpose |
| --- | --- |
| `posts/posts.json` | The planned posts. Add each new week here. |
| `state.json` | Written by the Action. Records what has been scheduled so nothing is posted twice. Do not edit. |
| `config.json` | Buffer organisation and channel ids, queue limit, lead time (10 minutes), Threads topic, and `x_cutoff_hour_london` (16). The live cap is `MAX_TOTAL_SCHEDULED_PER_CHANNEL` (6) in `scripts/topup.py`. |
| `scripts/topup.py` | The script the Action runs. Python standard library only. `ALLOWED_SLOTS` is the single source of slot times. |
| `scripts/slot_timer.py` | Plans the next slot wait for the Slot timer Action. |
| `.github/workflows/buffer-topup.yml` | The schedule, plus a manual run (Actions tab, Buffer top-up, Run workflow, optional dry run). |
| `.github/workflows/slot-timer.yml` | Self-chaining timer that wakes 1 minute after each London slot and dispatches Buffer top-up. A `*/30` cron restarts the chain if it stops. |

## Adding a week of posts

Append new entries to the `posts` array in `posts/posts.json` and commit. Leave old entries in place.

```json
{
  "id": "x-20261223-0830",
  "at": "2026-12-23T08:30+00:00",
  "text": "Post text here.\n\nSecond paragraph.",
  "channels": ["threads"],
  "topic": "AI Threads"
}
```

Rules:
- `id` must be unique. Use `x-YYYYMMDD-HHMM` in UK time.
- `at` is UK time with an explicit offset: `+00:00` from late October to late March, `+01:00` from late March to late October.
- Use only the scheduler slots: Threads `08:30` and `19:00` UK, X `09:00` and `18:00` UK. Put `"threads"` on the Threads posts and `"x"` on the X posts. Any other slot is skipped and is not sent to Buffer.
- Keep every post on niche: how AI agents and automation work, general tech such as LLMs, tokens, context windows, data centres, GPUs, caching, APIs, cloud and chips, and using AI to become smarter. Rough mix: about 55% how agents and automation work, about 33% how AI and tech work, about 12% learning, testing yourself, and checking an AI answer against sources, without promoting a tool. Refund, return, form, receptionist, booking, delivery and travel topics are skipped even when AI is mentioned.
- Explain how things work. Do not write posts about saving time, efficiency, productivity, or why someone should automate. Agent posts should cover mechanics such as the agent loop, tool calls, retries, queues, webhooks, memory, step limits, evaluation, and guardrails.
- Make posts save worthy: short checklists and how it works explainers that a reader would regret losing.
- Only about 1 in 3 posts may end with a question. The rest end on a strong statement. No generic closers such as "Which would you start with?".
- Myth versus fact posts state the myth first, for example "Most people think..." or "It is easy to assume...", then the correction. Never claim personal views.
- Rotate formats so the same format does not repeat on consecutive slots on the same platform: checklist, short explainer, myth versus fact, ranking, plain observation. Rankings stay occasional, roughly 1 in 6.
- Never use "Let me explain.", "haha", links, hashtags, or personal views. Tag a company account only when the post explains that company's technology.
- Every closing question must be unique and specific to that post. No first line may share its first four words with another unpublished post. No topic should repeat within 3 days.
- Keep text within 280 characters for X and 500 for Threads. Longer posts are skipped and logged. The top-up script skips a future post that breaks these content rules, including a duplicate closing line or a duplicate first four words.
- Add posts at least a few hours before their time. A post is never scheduled if its time has passed or is under 10 minutes away.
- Posts already scheduled in Buffer by hand (for example the 1:00 PM main posts) are left alone. If the same text is already in Buffer, it is not added again.

## Manual edits in Buffer

If a queued scheduler post is edited in Buffer, the Buffer text wins. The next top-up writes that text back to `posts/posts.json` and does not overwrite the Buffer post.

If `posts/posts.json` is rewritten and Buffer still holds the last text this scheduler wrote, Buffer is updated to the new planned text.

The 13:00 UK posts, and any Buffer post this scheduler did not create, are never edited.

## Duplicate protection

A post is skipped for a channel if `state.json` records it, or if Buffer has any post on that channel
(queued or already sent) with the same text, or at the same minute with the same first line.
Before each create, the entry is saved as `pending`, so if a run is cut off the next run checks Buffer
before trying again. A post deleted by hand in Buffer is not recreated. A post the scheduler itself
deleted when a slot was dropped can be queued again if that slot is restored in `posts/posts.json`.

## Setup (once)

Add the Buffer API key as a repository secret named `BUFFER_API_KEY`:
Settings, Secrets and variables, Actions, New repository secret.
The workflow also needs write access to commit `state.json`: Settings, Actions, General,
Workflow permissions, Read and write permissions.

## Running by hand

```
python3 scripts/topup.py --dry-run   # needs BUFFER_API_KEY in the environment, creates nothing
```
