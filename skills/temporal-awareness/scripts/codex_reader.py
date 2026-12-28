"""Codex sessions -> plain events. The only file that knows Codex's format."""
import json, os
from pathlib import Path

from claude_reader import seconds

CLASS = {"FileChange": "edit", "CommandExecution": "other", "McpToolCall": "other", "ImageView": "other"}


def root():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def meta(path):
    """The session's first record: (own id, parent id, source)."""
    try:
        with open(path, errors="replace") as f:
            p = json.loads(f.readline()).get("payload") or {}
        source = p.get("source")
        spawn = source.get("subagent") if isinstance(source, dict) else None
        nested = spawn.get("thread_spawn") if isinstance(spawn, dict) else None
        parent = p.get("parent_thread_id") or (nested or {}).get("parent_thread_id")
        return p.get("id"), parent if spawn else None, source
    except (OSError, ValueError, AttributeError):
        return None, None, None


def sessions(since):
    found, children = [], {}
    for folder in ("sessions", "archived_sessions"):
        for path in (root() / folder).rglob("*.jsonl"):
            try:
                st = path.stat()
            except OSError:
                continue
            if st.st_mtime < since:
                continue
            own, parent, source = meta(path)
            sub = isinstance(source, dict) and "subagent" in source
            if sub and "guardian" not in json.dumps(source):      # guardians only review approvals
                children.setdefault(parent, []).append((path, st))
            elif not sub:
                found.append((own, path, st, source))
    for own, path, st, source in found:
        subs = children.get(own, []) if own else []
        yield {"id": path.name, "path": path, "subs": [p for p, _ in subs], "source": source,
               "sig": [round(st.st_mtime, 2), st.st_size, len(subs), sum(s.st_size for _, s in subs)]}


def events(path, subs=False):
    from pace import outside
    model, asked = None, set()
    try:
        f = open(path, errors="replace")
    except OSError:
        return
    with f:
        for line in f:
            try:
                o = json.loads(line)
                t, p, top = seconds(o["timestamp"]), o.get("payload") or {}, o.get("type")
                kind = p.get("type")
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if top == "turn_context":
                model = p.get("model") or model
                continue
            if top not in ("event_msg", "response_item"):
                continue
            e = {"t": t, "gap": "model", "model": model}
            if kind == "task_started":
                e.update(gap="wait", request=True)
            elif kind == "turn_aborted":
                e.update(gap="wait", abort=True)
            elif kind in ("function_call", "custom_tool_call"):
                e["pending"] = True
                name = str(p.get("name"))
                if "request_user_input" in name or (subs and name.startswith("wait")):  # subagents have their own times
                    asked.add(p.get("call_id"))
            elif kind in ("function_call_output", "custom_tool_call_output"):
                e["gap"] = "wait" if p.get("call_id") in asked else "tool"
            elif kind == "item_completed" and isinstance(p.get("item"), dict):
                item = p["item"]
                name, what = item.get("type"), CLASS.get(item.get("type"))
                if name == "Extension" and str(item.get("kind", "")).startswith("web"):
                    what = "web"
                if what:
                    command = item.get("command") or ""
                    if isinstance(command, list):           # ["bash", "-lc", "the command"]
                        command = command[-1:] if len(command) == 3 and command[1] in ("-c", "-lc") else command
                        command = " ".join(map(str, command))
                    e["calls"], e["ran"] = [(what, command)], [command]
                    e["gap"] = "wait" if outside(command) else "tool"
            yield e


def read(ref):
    from pace import intervals
    return {"events": list(events(ref["path"], bool(ref["subs"]))), "sub": [s for p in ref["subs"] for s in intervals(events(p))],
            "headless": ref["source"] == "exec"}
