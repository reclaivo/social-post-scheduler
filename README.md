# Social post scheduler

Keeps Buffer's X (@abyanhammad_) and Threads (@abyanhammad_) queues topped up from `posts/posts.json`,
so posts keep going out on schedule even when Grok Bot usage runs out.

Buffer's free plan holds 10 scheduled posts per channel. The GitHub Action **Buffer top-up** runs every
2 hours (cron `17 */2 * * *`, UTC), reads Buffer, and schedules the next due posts, earliest first,
until each channel holds 10. Every post is scheduled on Threads. X is scheduled only when the
post's Europe/London time is before `x_cutoff_hour_london` (16:00): the 08:30, 11:30, and 15:30
slots. Posts at or after 16:00 (17:30, 19:30, 21:30) stay in `posts/posts.json` and still go to
Threads; those evening X slots are posted to X Communities separately, so Buffer does not queue them.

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
- Keep both `"x"` and `"threads"` on every post. Threads is scheduled for all six daily slots. X is scheduled only before 16:00 Europe/London (`x_cutoff_hour_london` in `config.json`). Set that value to `24` or `null` to send every slot to X again. Evening posts stay in this file for Threads and the X Community workflow.
- Write every post entirely in lowercase, including the first letter, names, acronyms such as `ai`, and hashtags. The top-up script lowercases text again just before it is sent to Buffer. If a post contains a URL, leave the URL exactly as it is.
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
