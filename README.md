# temporal-awareness

**Temporal awareness for coding agents.** Claude Code and Codex estimate their work from their own measured pace on your computer, not from how long a person would take.

You ask for a small feature and the agent plans three days. Then it finishes in ten minutes. The date you set was wrong by days, and nobody checks the next one either.

This plugin reads the sessions your agent already keeps, measures how long each request really kept it busy, and has the agent look that up before it gives a time.

> **You:** How long will it take you to add a discounts module with tests?
>
> **Claude:** About 48 seconds, likely between 18 seconds and 2 minutes. Any time you spend on permission prompts is extra.

That's a real answer from a small test project. The work then took 19 seconds.

## Does it help?

I tested it on 72 of my own past requests to Claude Code, from 32 sessions that weren't in the table. Opus 5.6 saw the request and the end of its previous reply, not the project, and gave a range. Two of the 72 were only replies, so the numbers cover the other 70.

| | Opus 5.6 alone | With the pace table |
|---|---|---|
| Middle estimate, typically off by | 3.5 times | **1.8 times** |
| Estimate was too high | 90% of requests | 67% |
| Real time was inside its range | 37% of requests | **70%** (the target is 80%) |

What that doesn't show:

- It's one person, one computer and one model. Yours will differ.
- In that test, dividing every plain guess by 3.3 did as well as the table. The gain comes from knowing your real pace. You'd have to measure that number first, and it will be different for you.
- The accuracy test ran on Claude Code only. For Codex I ran the skill in a real session with made-up history. I haven't measured its accuracy, and I haven't seen the installed plugin and its hook run in a signed-in Codex.
- It still leans high.

After that test I widened first ranges by a quarter, then checked on 72 new requests from 30 other sessions of mine, again Opus 5.6. The real time was inside the range for **78%** of them, and the middle estimate was again typically off by 1.8 times. It was too high on 76%.

## Install

Needs Python 3.9 or newer, on macOS or Linux. Nothing else to download.

**Claude Code**

```bash
claude plugin marketplace add albertnahas/temporal-awareness
claude plugin install temporal-awareness@temporal-awareness
```

**Codex**

```bash
codex plugin marketplace add albertnahas/temporal-awareness
codex plugin add temporal-awareness@temporal-awareness
```

Codex asks you to trust the plugin's hook. It adds one line at session start, because Codex didn't reach for the skill without that line in my one test. Claude Code did, in 5 of 5 sessions that asked for a time or a date, so it gets no hook. Codex may also ask before it writes to `~/.temporal-awareness`, since that's outside your project.

Your agent may ask before it runs the script. If you say no, it's told to give no time.

Then ask how long something will take. The first time, it reads your last 45 days of sessions. That took 40 seconds for 1,350 sessions (7.5 GB). Later updates took about 4 seconds.

## How it works

1. **Measure.** Each request counts from when you send it to when the agent stops. Subagents that run at the same time count once. Time spent waiting for approvals, for your answers, on CI, on app builds or on a sleeping laptop is left out.
2. **Look up.** The table groups requests by kind (question, edit, commit, pull request and so on) and by number of tool calls. Each row has the median, a high end and the number of samples. Rows with fewer than 20 samples are left out. With fewer than 20 requests in all, the agent gives no time and says why.
3. **Check.** Each estimate is recorded and compared with what really happened. Until 10 are checked, ranges are widened a little, because the agent's own came out too narrow in my test. After that, new ones are shifted and widened by how your past ones missed.

Claude Code and Codex have separate tables. Each model gets its own rows once it has 100 requests.

Waiting is listed separately, because "20 minutes, plus your review" is a plan and "a day" isn't.

## Commands

Ask the agent in plain words, or run the script yourself: `skills/temporal-awareness/scripts/pace.py`

| Command | What it does |
|---|---|
| `update` | Reads new sessions now. It also happens by itself when the table is a day old and gets used. |
| `show` | Prints the table |
| `accuracy` | How past estimates turned out |
| `hook off` | Switches off the Codex session-start line |

## Privacy

Everything stays in `~/.temporal-awareness` on your computer. The script makes no network calls. The table holds times, counts, model names and the general kinds above. It never holds prompts, code, file names or project names. The agent sees the table when it estimates, like anything else it reads.

To delete it all: `rm -r ~/.temporal-awareness`

## Limits

- Keeps 90 days, at most 10,000 requests and 200 estimates. The oldest go first.
- A request is scored once you send the next one, or after 30 quiet minutes. Agents are told to leave work spread over several requests unrecorded. If your next request is unrelated work, the estimate can be checked against that instead. In that case results more than 10 times off are ignored, and the correction follows the middle of all checks, so one bad match hardly moves it.
- Neither tool promises to keep its session format. If one changes, only that tool's reader file needs fixing.
- A command that mixes real work with a long `sleep` counts as waiting.

## Tokens

About 110 tokens per Claude Code session for the skill's description, whether you use it or not. An estimate adds about 1,800: 600 for the skill and up to 1,200 for a full table. Measured with Opus 5.6.

## Others doing this

[ai-time-estimator](https://github.com/noambrand/ai-time-estimator) and [claude-howlong](https://github.com/vbassov/claude-howlong) came first and shaped this one, mainly in checking every estimate afterwards. No code is shared. They keep the first line of past requests, and this one keeps only numbers. If you want replies that state an unsupported time sent back automatically, use ai-time-estimator.

## Tests

```bash
python3 -m unittest discover -s tests
```

MIT
