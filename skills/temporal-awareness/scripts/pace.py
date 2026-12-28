#!/usr/bin/env python3
"""pace.py: a coding agent's own measured pace, from its local sessions.

Knows nothing about any one agent. Each reader (claude_reader, codex_reader) turns session
files into plain events; everything here works on those. Saves numbers, general categories
and model names only. No network.
"""
import argparse, contextlib, hashlib, json, math, os, re, sys, time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_reader, codex_reader

READERS = {"claude": claude_reader, "codex": codex_reader}
HOME = Path(os.environ.get("TEMPORAL_AWARENESS_HOME") or Path.home() / ".temporal-awareness")
VERSION = 4                 # of the cache layout; a new one rebuilds it
DAY = 86400
SCAN_DAYS = 45              # sessions read
KEEP_DAYS = 90              # measurements kept, also after the agent deletes the session
MAX_JOBS = 10_000
MAX_ESTIMATES = 200
STALE = DAY                 # `show` refreshes a table older than this
OPEN = 1800                 # a job with no event for this long is finished
MODEL_STALL, TOOL_STALL = 900, 7200   # longer gaps are sleep, not work
MIN_ROW = 20                # samples a row needs
START_WIDE = 1.25           # agents' ranges run narrow: measured on 70 requests, used until 10 are checked
FAR = 10                    # misses count up to this many times off; after a go-ahead, beyond it is other work
MIN_SCORED = 10             # checked estimates before they correct new ones

SIZES = [(0, "0"), (5, "1-5"), (20, "6-20"), (60, "21-60"), (150, "61-150"), (math.inf, "151+")]
KINDS = {"answer": "only replies, no tool use", "look": "reads files or runs checks, changes nothing",
         "web": "web research, changes nothing", "edit": "changes files, no git commit",
         "commit": "changes files and commits or pushes", "pr": "opens or merges a pull request"}
OUTSIDE = re.compile(r"(?:^|[\s;&|(\"'])sleep\s+(?:\d{2,}|[\d.]+[mh])\b|\b(?:until|while)\b.*\bdo\b.*\bsleep\b"
                     r"|gh run watch|gh pr checks.*--watch|(?:^|[;&|(]\s*|npx\s+)eas build|\b(?:notarytool|altool)\b", re.I | re.M)
GIT = re.compile(r"(?:^|[;&|(]\s*)git(?:\s+-[cC]\s+\S+|\s+--\S+)*\s+(?:commit|push)\b", re.M)
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1.*?\n\s*\2\b", re.S)


# ---- measuring -------------------------------------------------------------------------------

def intervals(events):
    """Busy stretches of one stream. Each event closes the gap since the one before it."""
    out, prev = [], None
    for e in events:
        if prev is not None and e["t"] > prev:
            limit = {"model": MODEL_STALL, "tool": TOOL_STALL}.get(e["gap"], 0)
            if e["t"] - prev <= limit:
                out.append((prev, e["t"]))
        prev = e["t"] if prev is None else max(prev, e["t"])
    return out


def union(spans, start=-math.inf, end=math.inf):
    """Seconds covered, overlaps once."""
    total, reach = 0.0, start
    for a, b in sorted(spans):
        a, b = max(a, reach), min(b, end)
        if b > a:
            total, reach = total + b - a, b
    return total


def outside(command):
    """Does this command wait on something else? Text it writes into files doesn't count."""
    return bool(OUTSIDE.search(HEREDOC.sub("", command)))


def is_estimate(command):
    return "pace.py" in command and re.search(r"\bestimate\b", command)


NUMBERS = re.compile(r"\bestimate\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)")


def kind_of(calls):
    raw = "\n".join(c[1] for c in calls)
    text = "\n".join(HEREDOC.sub("", c[1]) for c in calls)
    if not calls:
        return "answer"
    if re.search(r"gh pr (create|merge)", text):
        return "pr"
    if GIT.search(text):
        return "commit"
    if any(c[0] == "edit" for c in calls) or re.search(r"<<|sed -i", raw):
        return "edit"
    return "web" if any(c[0] == "web" for c in calls) else "look"


def size_of(calls):
    return next(name for top, name in SIZES if calls <= top)


def measure(session, now):
    """One session -> jobs [t, model, kind, calls, minutes, headless], estimate marks, still open?"""
    jobs = []
    for e in session["events"]:
        if e.get("request"):
            if jobs:
                jobs[-1]["end"] = e["t"]
            jobs.append({"t": e["t"], "events": [], "end": math.inf, "bad": False})
        if jobs:
            jobs[-1]["events"].append(e)
            jobs[-1]["bad"] |= bool(e.get("abort"))
    last = max((e["t"] for e in session["events"]), default=0)
    for a, b in session["sub"]:
        last = max(last, b)
    pending = bool(jobs) and jobs[-1]["events"][-1].get("pending")      # a command is still running
    is_open = bool(jobs) and now - last < (TOOL_STALL if pending else OPEN)
    if is_open:
        jobs.pop()
    rows, marks = [], []
    for i, j in enumerate(jobs):
        spans = intervals(j["events"]) + session["sub"]
        calls = [c for e in j["events"] for c in e.get("calls", ())]
        model = next((e["model"] for e in j["events"] if e.get("model")), None)
        j["busy"] = union(spans, j["t"], j["end"])
        if j["bad"] or not model or j["busy"] <= 0:
            continue
        rows.append([round(j["t"], 3), model, kind_of(calls), len(calls), round(j["busy"] / 60, 3), int(session["headless"])])
        for k, e in enumerate(j["events"]):
            ran = [c for c in e.get("ran", ()) if is_estimate(c)]
            if ran:
                said = [[float(x) for x in m] for c in ran for m in NUMBERS.findall(c)]
                after = any(x.get("calls") for x in j["events"][k + 1:])
                marks.append([round(e["t"], 3), i, round(union(spans, e["t"], j["end"]) / 60, 3) if after else 0, said])
        j["worked"] = bool(calls)
    # work that starts with the next request: that job's time, if it finished normally and did something
    done = {i: [round(j["t"], 3), round(j["busy"] / 60, 3)] for i, j in enumerate(jobs) if j.get("worked")}
    return rows, [[t, [done[i][0], here], done.get(i + 1), said] for t, i, here, said in marks if i in done], is_open


# ---- storage ---------------------------------------------------------------------------------

def load(name, empty):
    try:
        return json.loads((HOME / name).read_text())
    except (OSError, ValueError):
        return empty


def save(name, value):
    HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = HOME / f".{name}.{os.getpid()}"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(value, f, separators=(",", ":"))
    os.replace(tmp, HOME / name)


@contextlib.contextmanager
def locked():
    HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(HOME / ".lock", "w") as f:
        try:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
        except ImportError:
            pass
        yield


def update():
    """Read new or changed sessions, score estimates, write the table. Returns counts."""
    now, read = time.time(), 0
    cache = load("cache.json", {})
    old = cache.get("files", {}) if cache.get("v") == VERSION else {}
    files, failed = {}, 0
    for tool, reader in READERS.items():
        for ref in reader.sessions(now - SCAN_DAYS * DAY):
            key = hashlib.sha256(f"{tool}:{ref['id']}".encode()).hexdigest()[:16]
            hit = old.get(key)
            if hit and hit["sig"] == ref["sig"] and not hit["open"]:
                files[key] = hit
                continue
            try:
                rows, marks, is_open = measure(reader.read(ref), now)
            except Exception:                       # one odd session must not stop the rest
                failed += 1
                continue
            files[key] = {"sig": ref["sig"], "tool": tool, "open": is_open, "jobs": rows, "marks": marks}
            read += 1
    for key, f in old.items():                      # the agent deleted the session; keep its numbers
        files.setdefault(key, {**f, "open": False})
    times = sorted((j[0] for f in files.values() for j in f["jobs"]), reverse=True)
    floor = max(now - KEEP_DAYS * DAY, times[MAX_JOBS - 1] if len(times) >= MAX_JOBS else 0)
    for f in files.values():
        f["jobs"] = [j for j in f["jobs"] if j[0] >= floor]
        f["marks"] = [m for m in f["marks"] if m[0] >= floor]
    files = {k: f for k, f in files.items() if f["jobs"] or f["marks"] or now - f["sig"][0] < SCAN_DAYS * DAY}
    save("cache.json", {"v": VERSION, "files": files})
    score([m for f in files.values() for m in f["marks"]], now)
    seen, jobs = set(), []
    for f in files.values():
        for j in f["jobs"]:
            if (*j[:2],) not in seen:               # resumed and forked sessions repeat old jobs
                seen.add((*j[:2],))
                jobs.append([f["tool"], *j])
    save("pace.json", {"v": VERSION, "built": round(now), "tools": build(jobs)})
    return {"read": read, "sessions": len(files), "jobs": len(jobs), "failed": failed}


# ---- the table -------------------------------------------------------------------------------

def quantile(values, p):
    v = sorted(values)
    x = p * (len(v) - 1)
    i = int(x)
    return v[i] + (v[min(i + 1, len(v) - 1)] - v[i]) * (x - i)


def rows_for(jobs):
    groups = {"all": []}
    for _, _, _, kind, calls, minutes, _ in jobs:
        for key in ("all", kind, size_of(calls), f"{kind}/{size_of(calls)}"):
            groups.setdefault(key, []).append(minutes)
    return {k: [len(v), *(round(quantile(v, p), 3) for p in (.1, .5, .8, .9))]
            for k, v in groups.items() if k == "all" or len(v) >= MIN_ROW}


def build(jobs):
    tools = {}
    for tool in READERS:
        mine = [j for j in jobs if j[0] == tool]
        typed = [j for j in mine if not j[6]]       # scripted runs have their own pace
        mine = typed if len(typed) >= MIN_ROW else mine
        if not mine:
            continue
        models = {m: [j for j in mine if j[2] == m] for m in {j[2] for j in mine}}
        tools[tool] = {"any": rows_for(mine),
                       "models": {m: rows_for(v) for m, v in models.items() if len(v) >= 5 * MIN_ROW}}
    return tools


# ---- estimates and learning --------------------------------------------------------------------

def read_estimates():
    try:
        lines = (HOME / "estimates.jsonl").read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        with contextlib.suppress(ValueError):
            out.append(json.loads(line))
    return out


def score(marks, now):
    """Match each estimate to its own command in a session (by time) and fill in the real minutes."""
    est = [e for e in read_estimates() if e["t"] >= now - KEEP_DAYS * DAY][-MAX_ESTIMATES:]
    marks.sort(key=lambda m: m[0])
    jobs = {}
    for e in est:
        # its own command: same numbers, where they can be read, and finished just after
        own = [m for m in marks if abs(m[0] - e["t"]) <= 5 and (not m[3] or [e["low"], e["likely"], e["high"]] in m[3])]
        if e["real"] is None and own:
            near = min(own, key=lambda m: abs(m[0] - e["t"]))
            job = near[2] if e["next"] else near[1]
            if job:
                jobs.setdefault(job[0], []).append((e, job[1]))
    for found in jobs.values():
        whole = max(found, key=lambda x: x[0]["likely"])
        for e, real in found:                           # 0: a part, or clearly some other job; never learned from
            near = min(max(real, e["likely"] / FAR), e["likely"] * FAR)
            other_job = e["next"] and near != real
            e["real"] = near if e is whole[0] and real and not other_job else 0
    if est or (HOME / "estimates.jsonl").exists():
        tmp = HOME / f".estimates.{os.getpid()}"
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.writelines(json.dumps(e) + "\n" for e in est)
        os.replace(tmp, HOME / "estimates.jsonl")


def record(tool, model):
    """Checked estimates for this model, or for the whole tool while the model has too few."""
    done = [e for e in read_estimates() if e["tool"] == tool and e.get("real")]
    own = [e for e in done if e["model"] == model]
    return own if len(own) >= MIN_SCORED else done


def correct(low, likely, high, done):
    """Shift and widen a range by how past ones missed."""
    if len(done) < MIN_SCORED:
        return likely * (low / likely) ** START_WIDE, likely, likely * (high / likely) ** START_WIDE, False
    shift = math.exp(quantile([math.log(e["real"] / e["likely"]) for e in done], .5))
    need = []                                       # how far each real time sat outside, in range widths
    for e in done:
        off = math.log(e["real"] / (e["likely"] * shift))
        side = math.log(e["high"] / e["likely"]) if off > 0 else math.log(e["likely"] / e["low"])
        need.append(abs(off) / max(side, .05))
    wide = min(3, max(.5, quantile(need, .8)))
    mid = likely * shift
    return mid * (low / likely) ** wide, mid, mid * (high / likely) ** wide, True


def human(minutes):
    if minutes < 1.5:
        return f"{max(1, round(minutes * 60))} sec"
    return f"{minutes:.0f} min" if minutes < 90 else f"{minutes / 60:.1f} hours"


# ---- commands ----------------------------------------------------------------------------------

def tool_of(model):
    """The model's name decides; the environment can come from an agent that started this one."""
    if model.startswith("claude"):
        return "claude"
    if model.startswith("gpt"):
        return "codex"
    return "claude" if os.environ.get("CLAUDECODE") else "codex"


def refresh(force=False):
    """Update when missing or a day old. Where nothing can be written, use what is there."""
    if not force and time.time() - load("pace.json", {}).get("built", 0) < STALE:
        return None
    try:
        with locked():
            return update()
    except OSError:
        print(f"Can't write to {HOME}, so the pace table wasn't refreshed. Ask to allow it.", file=sys.stderr)
        return None


def show(a):
    refresh()
    table = load("pace.json", {}).get("tools", {}).get(a.tool)
    n = table["any"]["all"][0] if table else 0
    if n < MIN_ROW:
        print(f"No measured pace yet for {a.tool}: {n} finished requests, {MIN_ROW} needed. "
              "Give no time. Say there's no measured basis yet.")
        return
    rows, who = table["models"].get(a.model), a.model
    if not rows:
        rows, who = table["any"], "all models together" + (f" (too few requests by {a.model})" if a.model else "")
    line = lambda name, r: print(f"{name}: samples {r[0]}, 10% under {r[1]:.2g}, median {r[2]:.2g}, 80% under {r[3]:.2g}, 90% under {r[4]:.2g}")
    print(f"Measured pace from your own past sessions on this computer, {a.tool}, {who}.\n"
          "Busy minutes per request. Waiting for people, approvals, CI and outside services is left out.")
    line("all requests", rows["all"])
    for k, what in KINDS.items():
        if k in rows:
            line(f"{k} ({what})", rows[k])
    for _, s in SIZES:
        if s in rows:
            line(f"{s} tool calls", rows[s])
    for k in sorted(k for k in rows if "/" in k and not k.endswith("/0")):
        line(f"{k} tool calls", rows[k])
    print(f"Rows with under {MIN_ROW} samples are left out; use the wider row.")


def estimate(a):
    if not 0 < a.low <= a.likely <= a.high:
        sys.exit("Give minutes as LOW LIKELY HIGH, smallest first, all above zero.")
    done = record(a.tool, a.model)
    low, mid, high, corrected = correct(a.low, a.likely, a.high, done)
    row = {"t": round(time.time(), 3), "tool": a.tool, "model": a.model, "low": a.low, "likely": a.likely,
           "high": a.high, "next": a.next, "real": None}
    print(f"Agent time: about {human(mid)}, likely {human(low)} to {human(high)}.")
    if corrected:
        print(f"Corrected from your last {len(done)} checked estimates.")
    print("List waiting on people or outside services separately, without adding it in.")
    if a.part:
        return
    try:
        with locked(), open(os.open(HOME / "estimates.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        print(f"Not recorded: can't write to {HOME}.")


def accuracy(a):
    refresh(force=True)
    done = record(a.tool, a.model)
    if not done:
        print("No checked estimates yet.")
        return
    off = math.exp(quantile([abs(math.log(e["real"] / e["likely"])) for e in done], .5))
    inside = sum(e["low"] <= e["real"] <= e["high"] for e in done)
    print(f"{len(done)} checked estimates, before correction: typically off by {off:.1f} times, "
          f"real time inside the range {inside} of {len(done)} times. "
          + ("New estimates are corrected from these." if len(done) >= MIN_SCORED else f"Correction starts at {MIN_SCORED}."))


def hook(a):
    """Session start in Codex. Prints one line for the agent and never scans."""
    if a.state:
        flag = HOME / "hook-off"
        HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
        flag.touch() if a.state == "off" else flag.unlink(missing_ok=True)
        print(f"Session-start line is {a.state}.")
    elif not (HOME / "hook-off").exists():
        try:
            model = "" if sys.stdin.isatty() else json.load(sys.stdin).get("model", "")
        except (ValueError, AttributeError):
            model = ""
        print("Before you say how long any work will take, use the temporal-awareness skill. "
              "It has your measured pace; people's hours, days and weeks don't apply to you."
              + (f" Your model id: {model}" if model else ""))


def main():
    p = argparse.ArgumentParser(prog="pace.py", description="A coding agent's own measured pace.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn, text in (("update", None, "read new sessions and rebuild the table"), ("show", show, "print the table"),
                           ("estimate", estimate, "correct and record an estimate, in minutes"),
                           ("accuracy", accuracy, "how past estimates turned out"), ("hook", hook, "session-start line; on or off")):
        s = sub.add_parser(name, help=text)
        s.set_defaults(fn=fn)
        if name in ("show", "estimate", "accuracy"):
            s.add_argument("--tool", choices=READERS)
            s.add_argument("--model", default="")
        if name == "estimate":
            for x in ("low", "likely", "high"):
                s.add_argument(x, type=float)
            s.add_argument("--next", action="store_true", help="the work starts with the next request, not now")
            s.add_argument("--part", action="store_true", help="a part, or work spread over several requests: don't record it")
        if name == "hook":
            s.add_argument("state", nargs="?", choices=("on", "off"))
    a = p.parse_args()
    if getattr(a, "model", None) is not None:
        if not re.fullmatch(r"[\w.:@\[\]-]{0,80}", a.model):
            sys.exit("--model takes a model id, such as claude-opus-5-6.")
        a.tool = a.tool or tool_of(a.model)
    if a.cmd == "update":
        start, done = time.time(), refresh(force=True)
        if not done:
            sys.exit(1)
        print(f"Pace table updated in {time.time() - start:.0f} sec: read {done['read']} new or changed sessions, "
              f"{done['jobs']} requests measured in {done['sessions']} sessions."
              + (f" Couldn't read {done['failed']} sessions; their format may have changed." if done["failed"] else ""))
    else:
        a.fn(a)


if __name__ == "__main__":
    main()
