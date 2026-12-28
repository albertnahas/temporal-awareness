"""Runs the real command against made-up sessions in a temporary folder."""
import json, os, subprocess, sys, tempfile, time, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "skills/temporal-awareness/scripts/pace.py"
SECRET = "SECRET-acme-launch"
BASE = time.time() - 5 * 86400


def iso(t, hours=0):
    s = datetime.fromtimestamp(t, timezone.utc)
    return s.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z" if not hours else s.astimezone(timezone(timedelta(hours=hours))).isoformat()


class Case(unittest.TestCase):
    stdin = ""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.home = self.dir / "store"
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.dir), "CLAUDECODE": "1",
                    "CLAUDE_CONFIG_DIR": str(self.dir / "claude"), "CODEX_HOME": str(self.dir / "codex"),
                    "TEMPORAL_AWARENESS_HOME": str(self.home)}

    def run_pace(self, *args, ok=True, **env):
        r = subprocess.run([sys.executable, SCRIPT, *map(str, args)], text=True, capture_output=True, input=self.stdin, env={**self.env, **env})
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout + r.stderr

    def jobs(self):
        self.run_pace("update")
        cache = json.loads((self.home / "cache.json").read_text())
        return sorted(j for f in cache["files"].values() for j in f["jobs"])

    def claude(self, records, name="s1", sub=None):
        d = self.dir / "claude/projects" / f"-Users-{SECRET}"
        path = d / name / "subagents" / f"agent-{sub}.jsonl" if sub else d / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join((r if isinstance(r, str) else json.dumps(r, separators=(",", ":"))) + "\n" for r in records))
        return path

    def codex(self, records, name="rollout-1", source="vscode", **meta):
        path = self.dir / "codex/sessions/2026/12/01" / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        first = {"timestamp": iso(BASE), "type": "session_meta", "payload": {"id": name, "source": source, "cwd": SECRET, **meta}}
        path.write_text("".join(json.dumps(r) + "\n" for r in [first, *records]))


def ask(t, pid, text=SECRET, **k):
    return {"type": "user", "timestamp": iso(t), "promptId": pid, "entrypoint": "cli", "origin": {"kind": "human"},
            "message": {"role": "user", "content": text}, **k}


def say(t, tool=None, arg="", id="t", model="claude-opus-5-6", **k):
    block = {"type": "tool_use", "id": id, "name": tool, "input": {"command": arg, "file_path": SECRET}} if tool else {"type": "text", "text": SECRET}
    return {"type": "assistant", "timestamp": iso(t), "entrypoint": "cli", "message": {"model": model, "content": [block]}, **k}


def result(t, id="t", **k):
    return {"type": "user", "timestamp": iso(t), "message": {"content": [{"type": "tool_result", "tool_use_id": id, "content": SECRET}]}, **k}


def cx(t, top, kind, **p):
    return {"timestamp": iso(t), "type": top, "payload": {"type": kind, **p}}


class Measure(Case):
    def minutes(self):
        return [j[4] for j in self.jobs()]

    def test_empty_history_gives_no_time(self):
        self.assertIn("Give no time", self.run_pace("show"))

    def test_few_samples_give_no_time(self):
        self.claude([ask(BASE, "p"), say(BASE + 60)])
        self.assertIn("1 finished requests, 20 needed", self.run_pace("show"))

    def test_plain_job(self):
        self.claude([ask(BASE, "p"), say(BASE + 60, "Bash", "ls"), result(BASE + 90), say(BASE + 120)])
        _, model, kind, calls, minutes, headless = self.jobs()[0]
        self.assertEqual((model, kind, calls, minutes, headless), ("claude-opus-5-6", "look", 1, 2.0, 0))

    def test_broken_lines(self):
        self.claude(["{oops", '{"type":"user"}', '{"type":"user","message":3,"timestamp":"x"}', ask(BASE, "p"),
                     '{"type":"assistant","timestamp":', say(BASE + 60), "\x00"])
        self.assertEqual(self.minutes(), [1.0])

    def test_time_between_requests_is_not_work(self):
        self.claude([ask(BASE, "p"), say(BASE + 60), ask(BASE + 9000, "q"), say(BASE + 9120)])
        self.assertEqual(self.minutes(), [1.0, 2.0])

    def test_sleeping_computer(self):
        self.claude([ask(BASE, "p"), say(BASE + 60, "Bash", "ls"), result(BASE + 61), say(BASE + 40000), say(BASE + 40060)])
        self.assertAlmostEqual(self.minutes()[0], 2.0, 1)

    def test_waits_are_left_out(self):
        self.claude([ask(BASE, "p"),
                     say(BASE + 60, "AskUserQuestion", id="a"), result(BASE + 600, "a"),
                     say(BASE + 660, "Bash", "gh run watch 1", id="b"), result(BASE + 1200, "b"),
                     say(BASE + 1260, "Bash", "make", id="c"),
                     result(BASE + 1800, "c", permissionDecision={"decision": "accept", "source": "user_temporary"}), say(BASE + 1860)])
        self.assertEqual(self.minutes(), [4.0])

    def test_sleep_written_into_a_file_is_work(self):
        self.claude([ask(BASE, "p"), say(BASE + 60, "Bash", "cat > a.sh <<'E'\nsleep 30\nE\nsh -n a.sh"), result(BASE + 120), say(BASE + 180)])
        self.assertEqual(self.minutes(), [3.0])

    def test_long_command_is_work(self):
        self.claude([ask(BASE, "p"), say(BASE + 60, "Bash", "npm test"), result(BASE + 1860), say(BASE + 1920)])
        self.assertEqual(self.minutes(), [32.0])

    def test_overlapping_subagents_count_once(self):
        self.claude([ask(BASE, "p"), say(BASE + 60, "Agent"), result(BASE + 61),
                     ask(BASE + 600, "n", origin={"kind": "task-notification"}), say(BASE + 660)])
        for name in "xy":
            self.claude([ask(BASE + 60, "p", isSidechain=True), say(BASE + 300, isSidechain=True), say(BASE + 600, isSidechain=True)], sub=name)
        self.assertEqual([(j[3], j[4]) for j in self.jobs()], [(1, 11.0)])

    def test_compaction_stays_in_the_same_job(self):
        self.claude([ask(BASE, "p"), say(BASE + 60), ask(BASE + 61, "c", isCompactSummary=True), say(BASE + 120)])
        self.assertEqual(len(self.jobs()), 1)

    def test_request_from_another_session_is_a_job(self):
        self.claude([ask(BASE, "p"), say(BASE + 60), ask(BASE + 100, "q", origin={"kind": "peer"}, isMeta=True), say(BASE + 160)])
        self.assertEqual(self.minutes(), [1.0, 1.0])

    def test_resumed_copy_counts_once(self):
        job = [ask(BASE, "p"), say(BASE + 60)]
        self.claude(job)
        self.claude([*job, ask(BASE + 500, "q"), say(BASE + 560)], name="s2")
        self.assertIn("2 requests measured", self.run_pace("update"))

    def test_interrupted_job_is_dropped(self):
        self.claude([ask(BASE, "p"), say(BASE + 60), ask(BASE + 70, "p", "[Request interrupted by user]"), ask(BASE + 99, "q"), say(BASE + 159)])
        self.assertEqual(self.minutes(), [1.0])

    def test_time_zones(self):
        self.claude([ask(BASE, "p", timestamp=iso(BASE, 2)), say(BASE + 60, timestamp=iso(BASE + 60, -8))])
        for tz in ("UTC", "Pacific/Auckland"):
            self.env["TZ"] = tz
            self.assertEqual(self.minutes(), [1.0])

    def test_unfinished_job_is_read_again(self):
        now = time.time()
        path = self.claude([ask(now - 120, "p"), say(now - 60)])
        self.assertEqual(self.jobs(), [])
        path.write_text(path.read_text() + json.dumps(ask(now, "q"), separators=(",", ":")) + "\n")
        self.assertEqual(self.minutes(), [1.0])

    def test_rerun_reads_nothing_new_and_survives_deletion(self):
        path = self.claude([ask(BASE, "p"), say(BASE + 60)])
        self.run_pace("update")
        self.assertIn("read 0 new", self.run_pace("update"))
        path.unlink()
        self.assertEqual(self.minutes(), [1.0])


    def test_running_command_keeps_the_job_open(self):
        now = time.time()
        self.claude([ask(now - 3000, "p"), say(now - 2940, "Bash", "make all")])
        self.assertEqual(self.jobs(), [])

    def test_approval_inside_a_subagent_is_left_out(self):
        self.claude([ask(BASE, "p"), say(BASE + 60, "Agent"), result(BASE + 3720), say(BASE + 3780)])
        self.claude([ask(BASE + 60, "p", isSidechain=True), say(BASE + 90, "Bash", "make", isSidechain=True),
                     result(BASE + 3690, permissionDecision={"source": "user_temporary"}), say(BASE + 3720)], sub="x")
        self.assertEqual(self.minutes(), [3.0])

    def test_custom_command_is_a_request(self):
        self.claude([ask(BASE, "p"), say(BASE + 60), ask(BASE + 100, "c", "<command-name>/compact</command-name>"),
                     ask(BASE + 200, "q", "<command-message>ship</command-message>"), say(BASE + 320)])
        self.assertEqual(self.minutes(), [1.0, 2.0])

    def test_odd_session_does_not_stop_the_rest(self):
        self.claude([ask(BASE, "p"), say(BASE + 60)])
        odd = say(BASE + 60, "Bash")
        odd["message"]["content"][0]["input"] = "text"
        self.claude([ask(BASE + 5, "p"), odd], "s2")
        self.assertIn("1 requests measured in 1 sessions. Couldn't read 1", self.run_pace("update"))

    def test_waiting_and_kinds(self):
        sys.path.insert(0, str(SCRIPT.parent))
        from pace import kind_of, outside
        for c in ("sleep 30", "sleep 5m", "until curl x; do sleep 5; done", "gh run watch 3", "cd a && eas build -p ios", "xcrun altool --x"):
            self.assertTrue(outside(c), c)
        for c in ("cd portaltools && npm test", "git log --grep 'eas build'", "sleep 2", "npm test"):
            self.assertFalse(outside(c), c)
        for c, kind in (("git -c user.name=x commit -m y", "commit"), ("cd a && git -C b push", "commit"),
                        ("grep -r 'git push' docs", "look"), ("gh pr create", "pr"), ("cat > a <<E\nx\nE", "edit")):
            self.assertEqual(kind_of([("other", c)]), kind, c)


class Codex(Case):
    def test_turns_waits_and_kinds(self):
        self.codex([{"timestamp": iso(BASE), "type": "turn_context", "payload": {"model": "gpt-6.3-astra"}},
                    cx(BASE, "event_msg", "task_started"),
                    cx(BASE + 60, "event_msg", "item_completed", item={"type": "CommandExecution", "command": ["bash", "-lc", "git commit -m x"]}),
                    cx(BASE + 61, "response_item", "function_call", name="request_user_input", call_id="u"),
                    cx(BASE + 900, "response_item", "function_call_output", call_id="u"),
                    cx(BASE + 959, "event_msg", "task_complete"),
                    cx(BASE + 5000, "event_msg", "task_started"), cx(BASE + 5060, "event_msg", "turn_aborted")])
        rows = self.jobs()
        self.assertEqual([(r[1], r[2], r[3], r[4]) for r in rows], [("gpt-6.3-astra", "commit", 1, 2.0)])

    def test_subagent_joins_parent_and_guardian_does_not(self):
        ctx = {"timestamp": iso(BASE), "type": "turn_context", "payload": {"model": "gpt-6.3-astra"}}
        self.codex([ctx, cx(BASE, "event_msg", "task_started"), cx(BASE + 60, "event_msg", "task_complete")])
        work = lambda a, b: [ctx, cx(a, "event_msg", "task_started"), cx(b, "event_msg", "task_complete")]
        self.codex(work(BASE + 30, BASE + 120), "child", {"subagent": {"thread_spawn": {"parent_thread_id": "rollout-1"}}})
        self.codex(work(BASE + 200, BASE + 800), "guard", {"subagent": {"other": "guardian"}}, parent_thread_id="rollout-1")
        self.assertEqual([r[4] for r in self.jobs()], [2.0])


class Table(Case):
    def history(self, n=25, model="claude-opus-5-6", name="s1", minutes=2, start=BASE):
        rec = []
        for i in range(n):
            t = start + i * 1000
            rec += [ask(t, f"{name}{i}"), say(t + minutes * 60, model=model)]
        self.claude(rec, name)

    def test_tools_and_models_stay_apart(self):
        self.history(100)
        self.history(25, "claude-haiku-5-5", "s2", 1)
        self.codex([{"timestamp": iso(BASE), "type": "turn_context", "payload": {"model": "gpt-6.3-astra"}}] +
                   [cx(BASE + i * 1000 + d, "event_msg", k) for i in range(20) for d, k in ((0, "task_started"), (300, "task_complete"))])
        self.assertIn("samples 100, 10% under 2, median 2", self.run_pace("show", "--model", "claude-opus-5-6"))
        out = self.run_pace("show", "--model", "claude-haiku-5-5")
        self.assertIn("too few requests by claude-haiku-5-5", out)
        self.assertIn("samples 125", out)
        self.assertIn("samples 20, 10% under 5", self.run_pace("show", "--tool", "codex"))
        self.assertIn("samples 20, 10% under 5", self.run_pace("show", "--model", "gpt-6.3-astra"))

    def test_only_numbers_are_stored(self):
        self.history()
        self.run_pace("estimate", 1, 2, 3)
        self.run_pace("update")
        for f in self.home.iterdir():
            self.assertNotIn(SECRET, f.read_text(), f.name)
            self.assertNotIn("Users", f.read_text(), f.name)

    def test_old_jobs_age_out(self):
        self.history(25)
        self.run_pace("update")
        cache = json.loads((self.home / "cache.json").read_text())
        for f in cache["files"].values():
            for j in f["jobs"]:
                j[0] -= 100 * 86400
        (self.home / "cache.json").write_text(json.dumps(cache))
        self.assertIn(" 0 requests", self.run_pace("update"))


class Learning(Case):
    def seed(self, n, likely=10, real_minutes=2, next_job=False):
        rec, est = [], []
        for i in range(n):
            t = BASE + i * 5000
            rec += [ask(t, f"a{i}"), say(t + 10, "Bash", 'python3 "/x/pace.py" estimate 5 10 20', id=f"e{i}"), result(t + 11, f"e{i}")]
            if next_job:
                rec += [say(t + 12), ask(t + 500, f"b{i}"), say(t + 510, "Bash", "ls", id=f"n{i}"), say(t + 500 + real_minutes * 60)]
            else:
                rec += [say(t + 12, "Bash", "ls", id=f"w{i}"), say(t + 11 + real_minutes * 60)]
            est.append({"t": t + 10.9, "tool": "claude", "model": "m", "low": 5, "likely": likely, "high": 20, "next": next_job, "real": None})
        self.claude(rec)
        self.home.mkdir(exist_ok=True)
        (self.home / "estimates.jsonl").write_text("".join(json.dumps(e) + "\n" for e in est))
        self.run_pace("update")
        return [json.loads(l) for l in (self.home / "estimates.jsonl").read_text().splitlines()]

    def test_real_time_is_matched(self):
        self.assertEqual({e["real"] for e in self.seed(3)}, {2.0})
        self.assertIn("Correction starts at 10", self.run_pace("accuracy", "--model", "m"))

    def test_work_after_go_ahead(self):
        self.assertEqual({e["real"] for e in self.seed(3, next_job=True)}, {2.0})

    def test_parts_of_one_job_are_not_learned(self):
        self.seed(1)
        path = self.home / "estimates.jsonl"
        whole = json.loads(path.read_text())
        part = {**whole, "low": 3, "likely": 6, "high": 9, "real": None}
        session = next((self.dir / "claude/projects").rglob("s1.jsonl"))
        session.write_text(session.read_text().replace("estimate 5 10 20", "estimate 5 10 20; python3 pace.py estimate 3 6 9"))
        path.write_text(json.dumps(part) + "\n" + json.dumps({**whole, "real": None}) + "\n")
        for _ in range(2):
            self.run_pace("update")
            self.assertEqual([json.loads(l)["real"] for l in path.read_text().splitlines()], [0, 2.0])

    def test_unrelated_follow_ups_are_not_learned(self):
        t = BASE
        cmd = 'P=/x/pace.py\npython3 $P estimate 60 90 200 --next'
        rec = []
        for i, work in enumerate(([say(t + 520)], [say(t + 5520, "Bash", "ls", id="q"), say(t + 5530)])):
            b = t + i * 5000                            # a chat reply, then ten seconds of other work
            rec += [ask(b, f"a{i}"), say(b + 10, "Bash", cmd, id=f"e{i}"), result(b + 11, f"e{i}"), say(b + 12), ask(b + 500, f"b{i}"), *work]
        self.claude(rec)
        self.home.mkdir()
        path = self.home / "estimates.jsonl"
        path.write_text("".join(json.dumps({"t": t + i * 5000 + 10.9, "tool": "claude", "model": "m", "low": 60, "likely": 90,
                                            "high": 200, "next": True, "real": None}) + "\n" for i in range(2)))
        self.run_pace("update")
        self.assertEqual([json.loads(l)["real"] for l in path.read_text().splitlines()], [None, 0])

    def test_estimate_only_turn_is_not_learned(self):
        self.seed(1)
        t = BASE + 9000
        path = self.home / "estimates.jsonl"
        self.claude([ask(t, "x"), say(t + 10, "Bash", "python3 pace.py estimate 1 2 3", id="z"), result(t + 11, "z"), say(t + 100)], "s2")
        path.write_text(json.dumps({"t": t + 10.9, "tool": "claude", "model": "m", "low": 1, "likely": 2, "high": 3, "next": False, "real": None}) + "\n")
        self.run_pace("update")
        self.assertEqual(json.loads(path.read_text())["real"], 0)

    def test_far_too_high_guesses_are_learned(self):
        self.seed(12, likely=10, real_minutes=.5)
        self.assertIn("about 60 sec", self.run_pace("estimate", 5, 10, 20, "--model", "m"))

    def test_parallel_sessions_keep_their_own(self):
        rows = []
        for name, numbers, off, minutes in (("s1", (5, 10, 20), 0, 8), ("s2", (1, 2, 4), 3, 3)):
            t = BASE + off
            self.claude([ask(t, name), say(t + 10, "Bash", "python3 pace.py estimate %d %d %d" % numbers, id="e"), result(t + 11, "e"),
                         say(t + 12, "Bash", "ls", id="w"), say(t + 11 + minutes * 60)], name)
            rows.append(dict(zip(("low", "likely", "high"), numbers), t=t + 10.9, tool="claude", model="m", next=False, real=None))
        self.home.mkdir()
        path = self.home / "estimates.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.run_pace("update")
        self.assertEqual([json.loads(l)["real"] for l in path.read_text().splitlines()], [8.0, 3.0])

    def test_model_takes_only_an_id(self):
        self.assertIn("takes a model id", self.run_pace("estimate", 1, 2, 3, "--model", SECRET + " /Users/x", ok=False))

    def test_part_is_not_recorded(self):
        self.run_pace("estimate", 1, 2, 3, "--part")
        self.assertFalse((self.home / "estimates.jsonl").exists())

    def test_first_ranges_are_widened(self):
        self.assertIn("about 10 min, likely 4 min to 24 min", self.run_pace("estimate", 5, 10, 20))

    def test_correction_starts_at_ten(self):
        self.seed(9)
        self.assertIn("about 10 min", self.run_pace("estimate", 5, 10, 20, "--model", "m"))

    def test_correction_shifts_later_estimates(self):
        self.seed(12, real_minutes=4)
        out = self.run_pace("estimate", 5, 10, 20, "--model", "m")
        self.assertIn("about 4 min", out)
        self.assertIn("last 12 checked", out)

    def test_estimates_are_capped(self):
        self.assertEqual(len(self.seed(230)), 200)

    def test_bad_range(self):
        self.assertIn("smallest first", self.run_pace("estimate", 9, 3, 1, ok=False))


class Hook(Case):
    def test_on_off(self):
        on = self.run_pace("hook")
        self.assertLess(len(on), 220)
        self.run_pace("hook", "off")
        self.assertEqual(self.run_pace("hook"), "")
        self.run_pace("hook", "on")
        self.assertEqual(self.run_pace("hook"), on)

    def test_names_the_model(self):
        self.stdin = '{"model": "gpt-6.3-astra"}'
        self.assertIn("Your model id: gpt-6.3-astra", self.run_pace("hook"))

    def test_read_only_home(self):
        out = self.run_pace("estimate", 1, 2, 3, TEMPORAL_AWARENESS_HOME="/dev/null/x", ok=False)
        self.assertIn("Not recorded", out)


if __name__ == "__main__":
    unittest.main()
