#!/usr/bin/env python3
"""Report where Claude Code tokens went, from the session logs on this computer.

Reads local files only. Prints names from config files, never their values.
"""
import argparse
import collections as C
import datetime as dt
import glob
import json
import os
import re
import sys

CHARS_PER_TOKEN = 4          # rough estimate for tool text
BIG_RESULT = 10_000          # tokens
LONG_CONTEXT = 150_000       # tokens
COLD_GAP = 3600              # seconds
COLD_WRITE = 20_000          # tokens
BIG_INSTRUCTIONS = 3_000     # tokens

ASK_PATTERNS = [
    ("Commit, PR, handoff", r"\b(commit|push|pull request|pr\b|merge|handoff|hand off|branch)"),
    ("Testing, evals, review", r"\b(test|eval|score|review|audit|verify|check|run )"),
    ("Research and analysis", r"\b(research|analy|investigat|compare|report|find out|look into|search)"),
    ("Planning and design", r"\b(plan|intent|spec\b|design|ticket|backlog|roadmap|scope)"),
    ("Building and editing", r"\b(build|create|add|write|fix|implement|update|change|make|remove|trim)"),
    ("Questions and explanations", r"\?|^(how|what|why|can|is|are|do|does|explain|should)\b"),
]
GO_AHEAD = r"(yes|ok|okay|go|continue|proceed|approved|do it|sure|try again|next|merge|please do|sounds good|great)\b"
AUTO = "Automatic follow-ups"


def classify(text):
    s = text.lower().strip()
    if len(s) < 60 and re.match(GO_AHEAD, s):
        return "Short go-ahead or retry"
    for name, pattern in ASK_PATTERNS:
        if re.search(pattern, s):
            return name
    return "Other"


def est(obj):
    text = obj if isinstance(obj, str) else json.dumps(obj)
    return len(text) // CHARS_PER_TOKEN


def weigh(u):
    """Return (input side, output side) in regular-input-token equivalents."""
    split = u.get("cache_creation") or {}
    write = u.get("cache_creation_input_tokens") or 0
    five = split.get("ephemeral_5m_input_tokens") or 0
    inp = ((u.get("input_tokens") or 0) + 0.1 * (u.get("cache_read_input_tokens") or 0)
           + 1.25 * five + 2 * max(write - five, 0))
    return inp, 5 * (u.get("output_tokens") or 0)


def server_of(tool):
    if tool.startswith("mcp__") and tool.count("__") >= 2:
        return tool.split("__")[1]
    return None


def group_of(tool):
    server = server_of(tool)
    if server == "claude-in-chrome":
        return "Chrome"
    if server == "Claude_Browser":
        return "Built-in browser"
    if server and (server.startswith("ccd") or server in ("terminal", "visualize")):
        return "Desktop app tools"
    if server:
        return "Connectors and MCP servers"
    if tool in ("WebSearch", "WebFetch"):
        return "Web research"
    if tool in ("Read", "Edit", "Write", "Glob", "Grep", "NotebookEdit"):
        return "File reading and editing"
    if tool == "Bash":
        return "Shell commands"
    return "Other tools"


def label(server, tools):
    if re.match(r"^[0-9a-f]{8}-[0-9a-f-]{27}$", server):
        sample = ", ".join(sorted(tools)[:3])
        return "connector %s (%s)" % (server[:8], sample or "no tool names")
    return server


def clean(text, limit=60):
    return re.sub(r"[\s|`<>\[\]]+", " ", text or "").strip()[:limit]


def parse_time(stamp):
    try:
        return dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def read_rows(path):
    rows = []
    with open(path, encoding="utf-8", errors="ignore") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


class Report:
    def __init__(self, since=None):
        self.since = since
        self.seen = set()
        self.models = C.defaultdict(C.Counter)
        self.sessions = C.Counter()
        self.session_info = {}
        self.asks = C.Counter()
        self.ask_count = C.Counter()
        self.groups = C.Counter()
        self.tool_calls = C.Counter()
        self.tool_result = C.Counter()
        self.big_results = C.Counter()
        self.server_tools = C.defaultdict(set)
        self.server_sessions = C.defaultdict(set)
        self.server_standing = C.Counter()
        self.server_weighted = C.Counter()
        self.skills_listed = set()
        self.skills_used = C.Counter()
        self.skill_listing_tokens = 0
        self.subagents = {}
        self.peak = C.Counter()
        self.cold = []
        self.timeline = C.defaultdict(list)
        self.cwds = set()
        self.logs = 0

    def add_file(self, path, root):
        rows = read_rows(path)
        sub = os.sep + "subagents" + os.sep in path
        sid = path.split(os.sep + "subagents" + os.sep)[0].split(os.sep)[-1]
        sid = sid[:-6] if sid.endswith(".jsonl") else sid
        project = os.path.relpath(path, root).split(os.sep)[0]

        usage, calls_by_msg, names = {}, C.defaultdict(list), {}
        shape_tools, instructions, deferred, title, cwd = {}, {}, set(), None, None
        listing = 0
        for row in rows:
            kind = row.get("type")
            cwd = cwd or row.get("cwd")
            if kind == "assistant":
                msg = row.get("message") or {}
                key = msg.get("id") or row.get("uuid")
                u = msg.get("usage")
                if u and (key not in usage or (u.get("output_tokens") or 0) >= (usage[key].get("output_tokens") or 0)):
                    usage[key] = u
                for block in msg.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        if block.get("id") not in names:
                            names[block.get("id")] = block.get("name", "")
                            calls_by_msg[key].append((block.get("name", ""), block.get("input") or {}))
            elif kind in ("custom-title", "ai-title"):
                title = row.get("customTitle") or row.get("aiTitle") or title
            elif kind == "api-request-shape":
                for tool in (row.get("shape") or {}).get("tools") or []:
                    if tool.get("name"):
                        shape_tools[tool["name"]] = max(est(tool), shape_tools.get(tool["name"], 0))
            elif kind == "attachment":
                att = row.get("attachment") or {}
                if att.get("type") == "mcp_instructions_delta":
                    for name, block in zip(att.get("addedNames") or [], att.get("addedBlocks") or []):
                        instructions[name] = est(block)
                elif att.get("type") == "deferred_tools_delta":
                    deferred.update(att.get("addedNames") or [])
                elif att.get("type") == "skill_listing":
                    self.skills_listed.update(att.get("names") or [])
                    listing = max(listing, est(att.get("content") or ""))

        standing = C.Counter()
        for name, size in shape_tools.items():
            if server_of(name):
                standing[server_of(name)] += size
                self.server_tools[server_of(name)].add(name.split("__", 2)[2])
        for name in deferred - set(shape_tools):
            if server_of(name):
                standing[server_of(name)] += est(name)
                self.server_tools[server_of(name)].add(name.split("__", 2)[2])
        for server, size in instructions.items():
            standing[server] += size

        current, base, waiting = "Other", None, C.Counter()
        session_cost, requests, last_time = 0, 0, None
        for row in rows:
            kind = row.get("type")
            stamp = row.get("timestamp")
            when = parse_time(stamp)
            inside = not (self.since and when and when < self.since)
            if kind == "system" and row.get("subtype") == "compact_boundary":
                waiting.clear()
            if kind == "user":
                content = (row.get("message") or {}).get("content")
                blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
                blocks = [b for b in blocks if isinstance(b, dict)]
                results = [b for b in blocks if b.get("type") == "tool_result"]
                for block in results:
                    tool = names.get(block.get("tool_use_id"), "")
                    size = est(block.get("content") or "")
                    waiting[group_of(tool)] += size
                    if inside:
                        self.tool_result[tool] += size
                        if size >= BIG_RESULT:
                            self.big_results[tool] += 1
                if not results:
                    text = " ".join(b.get("text", "") for b in blocks)
                    waiting["Conversation"] += est(text)
                    text = re.sub(r"<(system-reminder|command-\w+|local-command-\w+)[^>]*>.*?</\1[^>]*>",
                                  "", text, flags=re.S).strip()
                    origin = row.get("origin")
                    origin = origin.get("kind") if isinstance(origin, dict) else None
                    if sub:
                        continue
                    if origin in ("task-notification", "peer"):
                        current = AUTO
                    elif (text and not row.get("isMeta") and not row.get("isCompactSummary")
                          and not text.startswith(("Base directory", "[Request", "Caveat"))):
                        current = classify(text)
                        if inside:
                            self.ask_count[current] += 1
                            self.session_info.setdefault(sid, {}).setdefault("first", clean(text))
            if kind != "assistant":
                continue
            msg = row.get("message") or {}
            key = msg.get("id") or row.get("uuid")
            model = msg.get("model")
            if key not in usage or key in self.seen or model == "<synthetic>":
                continue
            self.seen.add(key)
            u = usage[key]
            read = u.get("cache_read_input_tokens") or 0
            write = u.get("cache_creation_input_tokens") or 0
            context = (u.get("input_tokens") or 0) + read + write
            if base is None:
                base = context
            gap = (when - last_time).total_seconds() if when and last_time else 0
            last_time = when or last_time
            if not inside:
                continue
            inp, out = weigh(u)
            cost = inp + out
            requests += 1
            session_cost += cost
            stats = self.models[model or "unknown"]
            stats["calls"] += 1
            stats["weighted"] += cost
            stats["read"] += read
            stats["write"] += write
            stats["input"] += u.get("input_tokens") or 0
            stats["output"] += u.get("output_tokens") or 0
            self.sessions[sid] += cost
            if cwd:
                self.cwds.add(cwd)
            self.session_info.setdefault(sid, {})["project"] = (
                os.path.basename(cwd.rstrip(os.sep)) if cwd and not sub else
                self.session_info.get(sid, {}).get("project") or project)
            if title:
                self.session_info[sid]["title"] = clean(title)
            calls = calls_by_msg.get(key, [])
            for tool, args in calls:
                self.tool_calls[tool] += 1
                if tool == "Skill":
                    self.skills_used[str(args.get("skill", ""))] += 1
            if sub:
                self.subagents[path] = self.subagents.get(path, 0) + cost
                earlier = [a for t, a in self.timeline[sid] if t <= (stamp or "")]
                self.asks[earlier[-1] if earlier else "Other"] += cost
                self.groups["Helper agents"] += cost
                continue
            self.peak[sid] = max(self.peak[sid], context)
            if gap > COLD_GAP and write >= COLD_WRITE:
                self.cold.append((sid, write))
            self.timeline[sid].append((stamp or "", current))
            self.asks[current] += cost
            fixed = min(1.0, base / context) if context else 0
            self.groups["Instructions and tool list"] += inp * fixed
            total = sum(waiting.values())
            if not total:
                self.groups["Conversation"] += inp * (1 - fixed)
            for group, size in waiting.items():
                if total:
                    self.groups[group] += inp * (1 - fixed) * size / total
            if calls:
                for tool, _ in calls:
                    self.groups[group_of(tool)] += out / len(calls)
            else:
                self.groups["Conversation"] += out

        if requests:
            self.logs += 1
            for server, size in standing.items():
                self.server_sessions[server].add(sid)
                self.server_standing[server] += size * requests
                self.server_weighted[server] += size * (0.1 * requests + 2)
            self.skill_listing_tokens = max(self.skill_listing_tokens, listing)

    # ---- summaries -------------------------------------------------------

    def total(self):
        return sum(s["weighted"] for s in self.models.values())

    def servers(self):
        calls, results = C.Counter(), C.Counter()
        for tool, n in self.tool_calls.items():
            if server_of(tool):
                calls[server_of(tool)] += n
        for tool, n in self.tool_result.items():
            if server_of(tool):
                results[server_of(tool)] += n
        out = []
        for server in set(self.server_sessions) | set(calls):
            out.append({
                "name": label(server, self.server_tools.get(server, ())),
                "sessions": len(self.server_sessions.get(server, ())),
                "calls": calls[server],
                "standing": int(self.server_weighted[server]),
                "results": results[server],
            })
        return sorted(out, key=lambda s: -(s["standing"] + s["results"]))


def instruction_files(cwds, config_dir):
    paths = [os.path.join(config_dir, "CLAUDE.md")]
    for cwd in sorted(cwds):
        paths += [os.path.join(cwd, n) for n in ("CLAUDE.md", os.path.join(".claude", "CLAUDE.md"), "CLAUDE.local.md")]
    paths += glob.glob(os.path.join(config_dir, "projects", "*", "memory", "MEMORY.md"))
    found = []
    for path in dict.fromkeys(paths):
        if os.path.isfile(path):
            with open(path, encoding="utf-8", errors="ignore") as handle:
                text = handle.read()
            found.append((path, text.count("\n") + 1, est(text)))
    return sorted(found, key=lambda f: -f[2])


def load_json(path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def setup_check(cwds, config_dir, home):
    """Names of configured servers, plugins and hooks. Never their values."""
    found = []
    state = load_json(os.path.join(home, ".claude.json"))
    for name in state.get("mcpServers") or {}:
        found.append(("MCP server (all projects)", name))
    for path, project in (state.get("projects") or {}).items():
        for name in (project or {}).get("mcpServers") or {}:
            found.append(("MCP server (%s)" % os.path.basename(path), name))
    for name in state.get("claudeAiMcpEverConnected") or []:
        found.append(("claude.ai connector (connected at some point)", name))
    settings = [os.path.join(config_dir, "settings.json")]
    for cwd in sorted(cwds):
        base = os.path.basename(cwd.rstrip(os.sep))
        for name in load_json(os.path.join(cwd, ".mcp.json")).get("mcpServers") or {}:
            found.append(("MCP server (%s/.mcp.json)" % base, name))
        settings += [os.path.join(cwd, ".claude", n) for n in ("settings.json", "settings.local.json")]
    for path in dict.fromkeys(settings):
        data = load_json(path)
        for name, on in (data.get("enabledPlugins") or {}).items():
            if on:
                found.append(("plugin enabled", name))
        for event in data.get("hooks") or {}:
            found.append(("hook", "%s in %s" % (event, os.path.basename(os.path.dirname(os.path.dirname(path))))))
    return list(dict.fromkeys((k, clean(v)) for k, v in found))


def checks(report, files):
    total = report.total() or 1
    out = []

    def add(flag, name, detail, action):
        out.append({"flag": flag, "check": name, "detail": detail, "action": action})

    servers = report.servers()
    idle = [s for s in servers if s["sessions"] and not s["calls"]]
    add(bool(idle), "Connectors and MCP servers loaded but never called",
        "%d, about %s weighted tokens: %s" % (len(idle), short(sum(s["standing"] for s in idle)),
                                              "; ".join(s["name"] for s in idle[:5])) if idle else "none",
        "Turn off the ones you can; some are built into the app.")
    heavy = [s for s in servers if s["results"] >= 50_000]
    add(bool(heavy), "Connectors returning a lot of text",
        "; ".join("%s ~%s tokens" % (s["name"], short(s["results"])) for s in heavy[:5]) or "none",
        "Ask for narrower queries or fewer results.")
    big = sum(report.big_results.values())
    add(big > 0, "Single tool results over %s tokens" % short(BIG_RESULT),
        "%d (%s)" % (big, ", ".join("%s x%d" % (t or "unknown", n) for t, n in report.big_results.most_common(4)))
        if big else "none", "Read parts of files and trim command output.")
    helpers = sum(report.subagents.values())
    add(helpers / total > 0.2, "Helper agents",
        "%d ran, %.0f%% of usage" % (len(report.subagents), 100 * helpers / total),
        "Ask for helper agents only when needed.")
    top = sum(s["weighted"] for m, s in report.models.items() if re.search("opus|fable|mythos", m))
    add(top / total > 0.8, "Largest models", "%.0f%% of usage" % (100 * top / total),
        "Use a smaller model for routine work.")
    long_ones = [s for s, p in report.peak.items() if p >= LONG_CONTEXT]
    add(bool(long_ones), "Long sessions (over %s tokens of history)" % short(LONG_CONTEXT),
        "%d of %d" % (len(long_ones), len(report.peak)), "Start a new session for each task.")
    cold = sum(w for _, w in report.cold)
    add(bool(report.cold), "Large re-saves after more than an hour idle",
        "%d times, ~%s tokens saved again" % (len(report.cold), short(cold)),
        "Start fresh after a long break instead of resuming.")
    large = [f for f in files if f[2] >= BIG_INSTRUCTIONS or f[1] > 200]
    add(bool(large), "Large instruction or memory files",
        "; ".join("%s ~%s tokens" % (f[0], short(f[2])) for f in large[:4]) or "none",
        "Trim them and link to detail instead.")
    unused = report.skills_listed - set(report.skills_used)
    add(report.skill_listing_tokens >= BIG_INSTRUCTIONS, "Skill list read in each session",
        "~%s tokens, %d skills listed, %d not called through the Skill tool in this period" % (
            short(report.skill_listing_tokens), len(report.skills_listed), len(unused)),
        "Disable plugins or skills you never use.")
    return out


def short(n):
    n = float(n)
    if n >= 1e6:
        return "%.1fM" % (n / 1e6)
    if n >= 1e3:
        return "%.0fk" % (n / 1e3)
    return "%d" % n


def table(head, rows):
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(str(c).replace("|", "/") for c in r) + " |" for r in rows]
    return "\n".join(lines)


def render(report, files, setup, days, top):
    total = report.total()
    if not total:
        return "No usage found in these logs."
    pct = lambda v: "%.1f%%" % (100 * v / total)
    out = ["# Claude Code usage, %s" % ("last %d days" % days if days else "all logs"),
           "%s weighted tokens in %d sessions. Weights: cache read 0.1, cache write 1.25 or 2, output 5. "
           "This computer only; estimates." % (short(total), len(report.sessions))]

    def section(title, head, rows):
        out.append("\n## " + title)
        out.append(table(head, rows) if rows else "Nothing found.")

    section("By model", ["Model", "Calls", "Weighted", "Share"],
            [[m, s["calls"], short(s["weighted"]), pct(s["weighted"])]
             for m, s in sorted(report.models.items(), key=lambda x: -x[1]["weighted"])])
    rows = []
    for sid, value in report.sessions.most_common(top):
        info = report.session_info.get(sid, {})
        rows.append([info.get("title") or info.get("first") or sid[:8], info.get("project", ""), short(value), pct(value)])
    section("By task (top sessions)", ["Session", "Project", "Weighted", "Share"], rows)
    section("By type of ask (keyword guess)", ["Type", "Messages", "Weighted", "Share"],
            [[a, report.ask_count[a], short(v), pct(v)] for a, v in report.asks.most_common()])
    section("By what used it (estimate)", ["Group", "Weighted", "Share"],
            [[g, short(v), pct(v)] for g, v in report.groups.most_common() if v >= 1])
    section("Connectors and MCP servers", ["Server", "Sessions loaded", "Calls", "Standing cost (est.)", "Text returned (est.)"],
            [[s["name"], s["sessions"], s["calls"], short(s["standing"]), short(s["results"])]
             for s in report.servers()[:top]])
    tools = sorted(report.tool_calls, key=lambda t: -report.tool_result[t])[:top]
    section("Tools returning the most text", ["Tool", "Calls", "Text returned (est.)"],
            [[re.sub(r"^mcp__([0-9a-f]{8})[0-9a-f-]{28}__", r"\1:", t), report.tool_calls[t], short(report.tool_result[t])]
             for t in tools])
    section("Checks", ["", "Check", "Found", "What to do"],
            [["FLAG" if c["flag"] else "ok", c["check"], c["detail"], c["action"] if c["flag"] else ""]
             for c in checks(report, files)])
    section("Configured on this computer (names only)", ["Kind", "Name"], [list(s) for s in setup])
    out.append("\nNot counted: runs that save no session log, deleted logs, other computers, and chat outside Claude Code.")
    return "\n".join(out)


def build(logs, days=None, now=None):
    since = None
    if days:
        since = (now or dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=days)
    report = Report(since)
    paths = glob.glob(os.path.join(logs, "**", "*.jsonl"), recursive=True)
    # parents first, so helper agents can be charged to the ask that started them
    for path in sorted(paths, key=lambda p: (os.sep + "subagents" + os.sep in p, p)):
        report.add_file(path, logs)
    return report


def main(argv=None):
    home = os.path.expanduser("~")
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=30, help="look back this many days; 0 means all")
    parser.add_argument("--top", type=int, default=10, help="rows in long tables")
    parser.add_argument("--logs", default=os.path.join(config, "projects"), help="session log folder")
    parser.add_argument("--no-setup", action="store_true", help="skip reading config and instruction files")
    args = parser.parse_args(argv)
    if not os.path.isdir(args.logs):
        sys.exit("No log folder at %s" % args.logs)
    report = build(args.logs, args.days)
    files = [] if args.no_setup else instruction_files(report.cwds, config)
    setup = [] if args.no_setup else setup_check(report.cwds, config, home)
    # A Windows console may not hold every character in a session title.
    sys.stdout.reconfigure(errors="replace")
    print(render(report, files, setup, args.days, args.top))


if __name__ == "__main__":
    main()
