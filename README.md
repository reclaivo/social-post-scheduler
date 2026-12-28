# Social post scheduler

Keeps Buffer's X (@abyanhammad_) and Threads (@abyanhammad_) queues topped up from `posts/posts.json`,
so posts keep going out on schedule even when Grok Bot usage runs out.

Buffer's free plan holds 10 scheduled posts per channel. The GitHub Action **Buffer top-up** runs every
15 minutes, reads Buffer, and schedules the next due posts, earliest first, until each channel holds 10.

The posting schedule is three posts a day per platform, including the owner's own 13:00 UK post.
The scheduler keeps only these slots:
- Threads: 08:30 and 19:00 UK
- X: 09:00 and 18:00 UK

The top-up script never pushes any other slot to Buffer. Queued scheduler posts in a removed slot
are deleted. The 13:00 UK posts are left alone.

## Files

| File | Purpose |
| --- | --- |
| `posts/posts.json` | The planned posts. Add each new week here. |
| `state.json` | Written by the Action. Records what has been scheduled so nothing is posted twice. Do not edit. |
| `config.json` | Buffer organisation and channel ids, queue limit (10), lead time (10 minutes), Threads topic, and `x_cutoff_hour_london` (16). |
| `scripts/topup.py` | The script the Action runs. Python standard library only. |
| `.github/workflows/buffer-topup.yml` | The schedule, plus a manual run (Actions tab, Buffer top-up, Run workflow, optional dry run). |

## Adding a week of posts

Append new entries to the `posts` array in `posts/posts.json` and commit. Leave old entries in place.

```json
{
  "id": "x-20261223-0830",
  "at": "2026-12-23T08:30+00:00",
  "text": "Post text here.\n\nSecond paragraph.",
  "channels": ["x", "threads"]
}
```

Rules:
- `id` must be unique. Use `x-YYYYMMDD-HHMM` in UK time.
- `at` is UK time with an explicit offset: `+00:00` from late October to late March, `+01:00` from late March to late October.
- Use only the scheduler slots: Threads `08:30` and `19:00` UK, X `09:00` and `18:00` UK. Put `"threads"` on the Threads posts and `"x"` on the X posts. Any other slot is skipped and is not sent to Buffer.
- Keep every post on niche: AI automation, AI agents, AI agencies, AI itself, and some general tech. A travel or life example is fine when the post is clearly about that niche. The top-up script skips a future post that is off niche.
- Keep text within 280 characters for X and 500 for Threads. Longer posts are skipped and logged.
- Add posts at least a few hours before their time. A post is never scheduled if its time has passed or is under 10 minutes away.
- Posts already scheduled in Buffer by hand (for example the 1:00 PM main posts) are left alone. If the same text is already in Buffer, it is not added again.

## Duplicate protection

A post is skipped for a channel if `state.json` records it, or if Buffer has any post on that channel
(queued or already sent) with the same text, or at the same minute with the same first line.
Before each create, the entry is saved as `pending`, so if a run is cut off the next run checks Buffer
before trying again. A post deleted by hand in Buffer is not recreated.

## Setup (once)

Add the Buffer API key as a repository secret named `BUFFER_API_KEY`:
Settings, Secrets and variables, Actions, New repository secret.
The workflow also needs write access to commit `state.json`: Settings, Actions, General,
Workflow permissions, Read and write permissions.

## Running by hand

```
python3 scripts/topup.py --dry-run   # needs BUFFER_API_KEY in the environment, creates nothing
```
