import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "skills", "usage-report"))
import usage  # noqa: E402

STAMP = "2026-01-01T10:00:00Z"


def assistant(mid, model="claude-sonnet-x", tool=None, stamp=STAMP, read=1000, write=0, out=10):
    content = [{"type": "tool_use", "id": "t-" + mid, "name": tool, "input": {}}] if tool else []
    return {"type": "assistant", "timestamp": stamp, "cwd": "/work/demo",
            "message": {"id": mid, "model": model, "content": content,
                        "usage": {"input_tokens": 0, "cache_read_input_tokens": read,
                                  "cache_creation_input_tokens": write, "output_tokens": out}}}


def user(text, stamp=STAMP):
    return {"type": "user", "timestamp": stamp, "message": {"content": text}}


def result(mid, text):
    return {"type": "user", "timestamp": STAMP,
            "message": {"content": [{"type": "tool_result", "tool_use_id": "t-" + mid, "content": text}]}}


def shape(*names):
    return {"type": "api-request-shape", "shape": {"tools": [{"name": n, "description": "d" * 400} for n in names]}}


class UsageTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def write(self, name, rows):
        path = os.path.join(self.dir.name, "proj", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as handle:
            handle.write("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")

    def test_weights(self):
        inp, out = usage.weigh({"input_tokens": 100, "cache_read_input_tokens": 1000,
                                "cache_creation_input_tokens": 300, "output_tokens": 10,
                                "cache_creation": {"ephemeral_5m_input_tokens": 100}})
        self.assertAlmostEqual(inp, 100 + 100 + 125 + 400)
        self.assertEqual(out, 50)

    def test_repeated_records_count_once(self):
        self.write("s1.jsonl", [user("fix the bug"), assistant("a"), assistant("a")])
        self.write("s2.jsonl", [assistant("a")])
        report = usage.build(self.dir.name)
        self.assertEqual(report.models["claude-sonnet-x"]["calls"], 1)
        self.assertAlmostEqual(report.total(), 150)

    def test_ask_types(self):
        self.assertEqual(usage.classify("yes"), "Short go-ahead or retry")
        self.assertEqual(usage.classify("please commit this"), "Commit, PR, handoff")
        self.assertEqual(usage.classify("why is the sky blue"), "Questions and explanations")

    def test_helper_agent_charged_to_parent_ask(self):
        self.write("s1.jsonl", [user("run the tests"), assistant("a")])
        self.write("s1/subagents/agent.jsonl", [assistant("b", stamp="2026-01-01T10:05:00Z")])
        report = usage.build(self.dir.name)
        self.assertAlmostEqual(report.asks["Testing, evals, review"], 300)
        self.assertAlmostEqual(report.groups["Helper agents"], 150)
        self.assertEqual(len(report.sessions), 1)

    def test_idle_and_used_servers(self):
        self.write("s1.jsonl", [shape("mcp__idle__a", "mcp__busy__b"), user("go"),
                                assistant("a", tool="mcp__busy__b"), result("a", "x" * 300000)])
        report = usage.build(self.dir.name)
        servers = {s["name"]: s for s in report.servers()}
        self.assertEqual(servers["idle"]["calls"], 0)
        self.assertEqual(servers["busy"]["calls"], 1)
        self.assertGreater(servers["idle"]["standing"], 0)
        found = {c["check"]: c for c in usage.checks(report, [])}
        self.assertIn("idle", found["Connectors and MCP servers loaded but never called"]["detail"])
        self.assertTrue(found["Connectors returning a lot of text"]["flag"])
        self.assertEqual(sum(report.big_results.values()), 1)

    def test_cold_resave_and_day_window(self):
        self.write("s1.jsonl", [assistant("a"), assistant("b", stamp="2026-01-01T13:00:00Z", write=50000)])
        self.assertEqual(len(usage.build(self.dir.name).cold), 1)
        late = usage.build(self.dir.name, days=1, now=usage.parse_time("2026-01-02T12:00:00Z"))
        self.assertEqual(late.models["claude-sonnet-x"]["calls"], 1)

    def test_setup_prints_names_only(self):
        home = self.dir.name
        with open(os.path.join(home, ".claude.json"), "w") as handle:
            json.dump({"mcpServers": {"tracker": {"command": "x", "env": {"KEY": "SECRET-VALUE"}}}}, handle)
        found = usage.setup_check(set(), os.path.join(home, ".claude"), home)
        self.assertIn(("MCP server (all projects)", "tracker"), found)
        self.assertNotIn("SECRET-VALUE", str(found))

    def test_report_renders_and_empty_folder(self):
        self.assertIn("No usage", usage.render(usage.build(self.dir.name), [], [], 0, 5))
        self.write("s1.jsonl", [user("plan it"), assistant("a")])
        self.assertIn("## Checks", usage.render(usage.build(self.dir.name), [], [], 0, 5))

    def test_non_latin_titles_survive_a_windows_console(self):
        title = "café → 日本"
        path = os.path.join(self.dir.name, "proj", "s1.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        rows = [{"type": "custom-title", "customTitle": title}, user("plan it"), assistant("a")]
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(chr(10).join(json.dumps(r, ensure_ascii=False) for r in rows))
        script = os.path.join(os.path.dirname(__file__), "..", "skills", "usage-report", "usage.py")
        env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
        done = subprocess.run([sys.executable, script, "--logs", self.dir.name, "--days", "0", "--no-setup"],
                              capture_output=True, env=env)
        self.assertEqual(done.returncode, 0, done.stderr.decode(errors="replace"))
        self.assertEqual(usage.build(self.dir.name).session_info["s1"]["title"], title)

if __name__ == "__main__":
    unittest.main()
