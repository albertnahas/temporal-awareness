"""Claude Code sessions -> plain events. The only file that knows Claude Code's format."""
import datetime, json, os
from pathlib import Path

ASKS = {"AskUserQuestion", "ExitPlanMode", "EnterPlanMode"}
WAITS = {"Monitor", "ScheduleWakeup"}
SUBAGENT = {"Agent", "Task"}
CLASS = {"Edit": "edit", "Write": "edit", "NotebookEdit": "edit", "WebSearch": "web", "WebFetch": "web"}
NOT_A_REQUEST = {"task-notification", "plugin", "auto-continuation", "channel"}
CONTROL = ("<command-name>", "<local-command", "<bash-", "Caveat:")


def root():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"


def seconds(stamp):
    return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def sessions(since):
    for path in root().glob("*/*.jsonl"):
        try:
            st = path.stat()
            if st.st_mtime < since:
                continue
            subs = sorted((path.with_suffix("") / "subagents").rglob("*.jsonl"))
            sig = [round(st.st_mtime, 2), st.st_size, len(subs), sum(s.stat().st_size for s in subs)]
        except OSError:
            continue
        yield {"id": str(path), "path": path, "subs": subs, "sig": sig}


def lines(path):
    try:
        with open(path, errors="replace") as f:
            for line in f:
                if '"type":"user"' not in line and '"type":"assistant"' not in line:
                    continue
                try:
                    o = json.loads(line)
                    if o.get("type") in ("user", "assistant") and isinstance(o.get("message"), dict):
                        yield seconds(o["timestamp"]), o
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    except OSError:
        return


def text_of(content):
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text") or "" for b in content if b.get("type") == "text")


def events(path, main, subs=False):
    from pace import outside
    used, prompt = {}, None
    for t, o in lines(path):
        if main and o.get("isSidechain"):
            continue
        content = o["message"].get("content") or []
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        results = [b for b in blocks if b.get("type") == "tool_result"]
        e = {"t": t, "gap": "model"}
        if o["type"] == "assistant":
            model = o["message"].get("model")
            if model and model != "<synthetic>":
                e["model"] = model
            calls = []
            for b in blocks:
                if b.get("type") == "tool_use":
                    name, arg = b.get("name", ""), str((b.get("input") or {}).get("command", ""))
                    if b.get("id") not in used:
                        calls.append((CLASS.get(name, "other"), arg))
                    used[b.get("id")] = (name, arg)
            if calls:
                e["calls"] = calls
                e["pending"] = True
        elif results:
            e["gap"] = "tool"
            asked = o.get("permissionDecision")
            asked = asked if isinstance(asked, dict) else {}
            if str(asked.get("source", "")).startswith("user") or asked.get("grantScope"):
                e["gap"] = "wait"
            e["ran"] = [used.get(b.get("tool_use_id"), ("", ""))[1] for b in results]
            for b in results:
                name, arg = used.get(b.get("tool_use_id"), ("", ""))
                if name in ASKS | WAITS or outside(arg) or (subs and name in SUBAGENT):    # subagents have their own times
                    e["gap"] = "wait"
        else:
            e["gap"] = "wait"
            text, pid = text_of(content if isinstance(content, str) else blocks), o.get("promptId")
            source = (o.get("origin") or {}).get("kind") if isinstance(o.get("origin"), dict) else None
            if "[Request interrupted" in text:
                e["abort"] = True
            elif (pid is None or pid != prompt) and source not in NOT_A_REQUEST and not o.get("isCompactSummary") \
                    and not (source is None and o.get("isMeta")) and not text.lstrip().startswith(CONTROL):
                e["request"] = True
            prompt = pid or prompt
        e["entry"] = o.get("entrypoint")
        yield e


def read(ref):
    from pace import intervals
    main = list(events(ref["path"], True, bool(ref["subs"])))
    return {"events": main, "sub": [s for p in ref["subs"] for s in intervals(events(p, False))],
            "headless": any(str(e["entry"] or "").startswith("sdk-") for e in main[:20])}
