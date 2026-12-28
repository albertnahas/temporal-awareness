---
name: temporal-awareness
description: Your own measured pace on this computer, for any time estimate. Use before you say how long work will take, in minutes, hours, days or weeks, including in plans, roadmaps and schedules, and when asked how long something takes, for an ETA, or to update, check or switch off temporal awareness.
---

# Temporal awareness

You work at your own pace, not a person's. `scripts/pace.py` in this skill's folder has measured it from your past sessions. Pass your exact model id as `--model`.

## Before you give a time

1. Run `python3 <this folder>/scripts/pace.py show --model <model id>`. The first run reads your recent sessions and can take a minute.
2. Judge what the work involves: its kind and how many tool calls. Pick the rows that match. For work with several requests or stages, estimate each one and add them up. Stages that run at the same time count once.
3. Run `python3 <this folder>/scripts/pace.py estimate LOW LIKELY HIGH --model <model id>`, in minutes, wide enough that the real time falls inside 8 times out of 10. Add `--next` if the work starts only after the user's go-ahead. Add `--part` for one part of the work, or for work spread over several requests or sessions, so it isn't checked against the wrong job. Run each command on its own, not joined with others.
4. Give the user the range it prints, then list any waiting separately: approvals, answers, CI, app builds, store review. Give a waiting time only if you have a source for it.

If the script can't run, or `show` says there's no measured pace, give no time and say there's no measured basis yet. If people will do the work, this table doesn't apply.

## When asked

- Update: `pace.py update`
- How good past estimates were: `pace.py accuracy --model <model id>`
- Switch the session-start line off or on (Codex only): `pace.py hook off`, `pace.py hook on`
